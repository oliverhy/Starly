import asyncio
import json
import time
import unittest

from pc.deepseek_harness import (DeepSeekBridge, HarnessError, HISTORY_BYTES, MAX_TEXT, history_view,
                                 model_selection_view, parse_launch_link, transcript)


def event(role, seq, text, **properties):
    msg = {"role": role, "content": [{"type": "text", "text": text}], **properties}
    return {"type": f"{role}/message", "seq": seq, "time": 1_800_000_000_000,
            "data": msg if role == "user" else {"message": msg}}


def live(name, **properties):
    return {"type": "assistant-stream", "frame": {"type": name, "attemptId": "a", **properties}}


def projection(seq, *, next_model=None, last_model=None):
    return {"asOfSeq": seq, "values": {"modelSelection": {"next": next_model, "lastUsed": last_model}}}


class FakeWire:
    def __init__(self):
        self.ready = True
        self.calls = []
        self.queue = asyncio.Queue()
        self.next_prompt = None
        self.committed = []
        self.snapshot_projections = None
        self.next_projection = None
        self.projection_started = asyncio.Event()

    async def rpc(self, method, args):
        self.calls.append((method, args))
        if method == "session/list":
            return {"items": [{"sessionId": "selected", "projections": {"values": {"title": "Test"}},
                               "cwd": r"C:\private\Example", "updatedAt": 2},
                              {"sessionId": "internal", "origin": "subagent"}]}
        if method == "session/prompt":
            if isinstance(self.next_prompt, asyncio.Future):
                await self.next_prompt
            if isinstance(self.next_prompt, HarnessError):
                raise self.next_prompt
            return {"accepted": True}
        if method == "session/state":
            return {"active": True, "running": False, "queue": [], "pendingInput": []}
        if method == "session/events":
            return {"records": [{"event": row} for row in self.committed]}
        if method == "session/projections":
            self.projection_started.set()
            if isinstance(self.next_projection, asyncio.Future):
                return await self.next_projection
            if isinstance(self.next_projection, HarnessError):
                raise self.next_projection
            return self.next_projection
        raise AssertionError(method)

    async def follow(self, sid):
        self.calls.append(("session/follow", sid))
        yield {"type": "snapshot", "records": [{"event": event("user", 1, "history")}], "cursor": 1,
               "projections": self.snapshot_projections}
        while True:
            yield await self.queue.get()

    async def close(self):
        self.ready = False


class DeepSeekHistoryTests(unittest.TestCase):
    def test_long_unicode_history_uses_whole_rows_and_can_page_to_start(self):
        text = "段🙂" * 46000 + "END"
        events = [event("assistant", seq, text) for seq in range(1, 17)]
        seen = []
        while events:
            page = history_view({"records": [{"event": e} for e in events]})
            self.assertLess(len(json.dumps(page, ensure_ascii=False).encode()), HISTORY_BYTES + 2048)
            self.assertTrue(page["messages"])
            for row in page["messages"]:
                self.assertEqual(row["text"], text)
                self.assertNotIn("truncated", row)
            seen = [m["seq"] for m in page["messages"]] + seen
            events = [e for e in events if e["seq"] < page["before"]]
            self.assertEqual(bool(events), page["hasMore"])
        self.assertEqual(seen, list(range(1, 17)))
        self.assertNotIn("truncated", transcript(event("assistant", 1, "z" * MAX_TEXT)))
        self.assertTrue(transcript(event("assistant", 2, "z" * (MAX_TEXT + 1)))["truncated"])
        hidden = history_view({"hasMore": True, "records": [
            {"event": {"seq": 31, "type": "tool/result", "data": {"text": "private"}}}]})
        self.assertEqual(hidden, {"messages": [], "hasMore": True, "before": 31})

    def test_launch_link_restricted_to_local_dsh_startup(self):
        token = "abcdefghijklmno1234567890_"
        self.assertEqual(parse_launch_link(f"dsh web: http://localhost:3080/?token={token}"),
                         ("http://127.0.0.1:3080", token))
        for url in (f"http://192.168.100.16:3080/?token={token}",
                    f"http://127.0.0.1.attacker.invalid:3080/?token={token}",
                    f"http://user@127.0.0.1:3080/?token={token}", f"http://127.0.0.1:3080/?token={token}&token={token}",
                    f"http://127.0.0.1:3080/connect?token={token}", "http://127.0.0.1:3080/"):
            with self.subTest(), self.assertRaises(HarnessError) as error:
                parse_launch_link(url)
            self.assertEqual(str(error.exception), "invalid-local-link")

    def test_latest_fifteen_only_display_text_in_order(self):
        records = [{"event": event("assistant", seq, f"answer-{seq}")} for seq in range(1, 20)]
        records.extend([{"event": {"type": "tool/result", "seq": 21, "data": {"text": "private"}}},
                        {"event": event("user", 20, "internal", source={"kind": "inject"})}, records[-1]])
        view = history_view({"records": records})
        self.assertEqual([row["seq"] for row in view["messages"]], list(range(5, 20)))
        self.assertEqual(view["before"], 5)
        self.assertTrue(view["hasMore"])

    def test_model_projection_exports_only_routes_at_a_valid_cut(self):
        route = {"provider": "configured-provider", "model": "team/model:fast"}
        pending = route | {"baseUrl": "https://private.test", "apiKey": "not-for-mobile"}
        old = {"provider": "deepseek", "model": "deepseek-v4-pro"}
        baseline = projection(6, next_model=pending, last_model=old)
        baseline["values"]["default"] = {"provider": "unrelated", "model": "global-default"}
        self.assertEqual(model_selection_view(baseline), {"asOfSeq": 6, "next": route, "lastUsed": old})
        self.assertEqual(model_selection_view(projection(6, next_model=route | {"model": "bad\nlabel"}))["next"], None)
        self.assertEqual(model_selection_view(projection(True, next_model=route))["next"], None)
        self.assertEqual(model_selection_view({"asOfSeq": 6, "values": {"default": route}})["next"], None)


class DeepSeekBridgeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.wire = FakeWire()
        self.service = DeepSeekBridge(self.wire)
        self.peer = object()
        self.output = []

    async def asyncTearDown(self):
        await self.service.close()

    async def capture(self, value):
        self.output.append(value)

    async def view(self):
        await self.service.handle(self.peer, {"type": "dsh_list", "id": "list"}, self.capture)
        await self.service.handle(self.peer, {"type": "dsh_follow", "id": "watch", "sessionId": "selected"}, self.capture)
        await asyncio.sleep(0)

    @staticmethod
    def prompt(text="hi", nonce="stable-id"):
        return {"type": "dsh_send", "id": nonce, "watchId": "watch", "sessionId": "selected", "text": text,
                "expiresAt": int(time.time() * 1000) + 15000}

    async def test_subscribes_without_starting_or_resuming_and_hides_thoughts(self):
        await self.view()
        self.assertEqual([row["id"] for row in self.output[0]["sessions"]], ["selected"])
        self.assertEqual(self.output[0]["sessions"][0]["project"], "Example")
        for frame in (live("start"), live("chunk", index=0, chunk={"type": "reasoning-delta", "text": "private"}),
                      live("chunk", index=1, chunk={"type": "text-delta", "text": "公开"}),
                      live("chunk", index=1, chunk={"type": "text-delta", "text": "duplicate"})):
            await self.wire.queue.put(frame)
        await asyncio.sleep(.08)
        self.assertEqual(self.output[-1]["type"], "dsh_delta")
        self.assertEqual(self.output[-1]["text"], "公开")
        await self.wire.queue.put({"type": "event", "event": event("assistant", 2, "公开")})
        await asyncio.sleep(0)
        self.assertEqual(self.output[-1]["type"], "dsh_message")
        self.assertEqual(self.output[-1]["settles"], "a")
        self.assertEqual([x["revision"] for x in self.output[1:]], [1, 2, 3, 4])
        self.assertEqual([m for m, _ in self.wire.calls], ["session/list", "session/follow"])

    async def test_snapshot_replaces_pending_chunks_and_replayed_start(self):
        await self.view()
        def chunk(index, text):
            return live("chunk", index=index, chunk={"type": "text-delta", "text": text})
        def snapshot(size, text):
            return {"type": "snapshot", "assistantStream": {"activeAttempt": {
                "attemptId": "a", "nextIndex": size, "stream": [{"type": "text-chunks", "texts": [text]}]}}}
        for frame in [live("start"), chunk(0, "abc"), snapshot(1, "abc"), live("start"),
                      chunk(0, "duplicate"), chunk(1, "def"), snapshot(1, "abc"),
                      live("end", outcome={"eventType": "assistant/message"})]:
            await self.wire.queue.put(frame)
        await asyncio.sleep(.07)
        self.assertEqual([x["text"] for x in self.output if x["type"] == "dsh_delta"], ["def"])
        self.assertEqual(self.output[-2]["live"], "abc")

    async def test_slow_receiver_coalesces_chunks_before_final_event(self):
        started, release, done = asyncio.Event(), asyncio.Event(), asyncio.Event()
        capture = self.capture

        async def delayed(value):
            if value["type"] == "dsh_delta" and not started.is_set():
                started.set()
                await release.wait()
            await capture(value)
            if value["type"] == "dsh_message":
                done.set()

        self.capture = delayed
        await self.view()
        await self.wire.queue.put(live("start"))
        parts = [str(i) + "段🙂" for i in range(100)]
        for index, part in enumerate(parts):
            await self.wire.queue.put(live("chunk", index=index, chunk={"type": "text-delta", "text": part}))
            if index == 0:
                await asyncio.wait_for(started.wait(), 2)
        await self.wire.queue.put({"type": "event", "event": event("assistant", 2, "".join(parts))})
        await asyncio.sleep(0)
        release.set()
        await asyncio.wait_for(done.wait(), 2)
        self.assertEqual([x["text"] for x in self.output if x["type"] == "dsh_delta"],
                         [parts[0], "".join(parts[1:])])
        self.assertEqual(self.output[-1]["settles"], "a")
        self.assertEqual([x["revision"] for x in self.output[1:]], [1, 2, 3, 4, 5])

    async def test_history_correction_does_not_finish_a_newer_live_reply(self):
        await self.view()
        for frame in [
            {"type": "snapshot", "records": [{"event": event("assistant", 4, "old")}]},
            live("start"), {"type": "event", "event": event("assistant", 4, "corrected")},
            live("chunk", index=0, chunk={"type": "text-delta", "text": "public"}),
            {"type": "event", "event": event("assistant", 5, "public")},
        ]:
            await self.wire.queue.put(frame)
        await asyncio.sleep(0)
        self.assertEqual([x["settles"] for x in self.output if x["type"] == "dsh_message"], ["", "a"])
        self.assertEqual([x["text"] for x in self.output if x["type"] == "dsh_delta"], ["public"])

    async def test_tool_only_response_finishes_without_sharing_hidden_content(self):
        await self.view()
        hidden = event("assistant", 2, "")
        hidden["data"]["message"]["content"] = [{"type": "reasoning", "text": "private"}]
        for frame in [live("start"), live("end", outcome={"eventType": "assistant/message"}),
                      {"type": "event", "event": hidden}]:
            await self.wire.queue.put(frame)
        await asyncio.sleep(0)
        self.assertEqual(self.output[-1]["type"], "dsh_live_end")
        self.assertNotIn("private", str(self.output))

    async def test_gap_flushes_and_signals_resync(self):
        await self.view()
        await self.wire.queue.put(live("start"))
        await self.wire.queue.put(live("chunk", index=2, chunk={"type": "text-delta", "text": "wrong"}))
        await asyncio.sleep(0)
        self.assertEqual(self.output[-1]["code"], "stream-gap")
        self.assertNotIn(self.peer, self.service.watches)

    async def test_actual_model_and_desktop_selection_update_without_delaying_chat(self):
        old = {"provider": "deepseek", "model": "deepseek-v4-pro"}
        new = {"provider": "deepseek", "model": "deepseek-v4-flash"}
        self.wire.snapshot_projections = projection(1, next_model=old, last_model=old)
        await self.view()
        self.assertEqual(self.output[-1]["modelSelection"], {"asOfSeq": 1, "next": old, "lastUsed": old})
        self.wire.next_projection = asyncio.get_running_loop().create_future()
        await self.wire.queue.put({"type": "event", "event": {"type": "model/selection", "seq": 2, "data": new}})
        await asyncio.wait_for(self.wire.projection_started.wait(), 1)
        await self.wire.queue.put(live("start"))
        await asyncio.sleep(0)
        self.assertEqual(self.output[-1]["type"], "dsh_live_start")
        self.assertEqual(self.output[-1]["revision"], 2)
        self.wire.next_projection.set_result({"kind": "sequenced", **projection(2, next_model=new, last_model=old)})
        await asyncio.sleep(0)
        update = self.output[-1]
        self.assertEqual(update, {"type": "dsh_model", "sessionId": "selected", "watchId": "watch",
                                  "modelSelection": {"asOfSeq": 2, "next": new, "lastUsed": old}})
        self.assertEqual(self.wire.calls, [("session/list", {"_request": {}}), ("session/follow", "selected"),
                                           ("session/projections", {"request": {"sessionId": "selected"}})])
        self.wire.next_projection = {"kind": "sequenced", **projection(3, next_model=new, last_model=new)}
        await self.wire.queue.put({"type": "event", "event": {"type": "request/header", "seq": 3}})
        await self.wire.queue.put({"type": "event", "event": event("assistant", 4, "answer")})
        for _ in range(3):
            await asyncio.sleep(0)
        self.assertEqual([x["revision"] for x in self.output if "revision" in x], [1, 2, 3])
        self.assertEqual(self.output[-1]["modelSelection"], {"asOfSeq": 3, "next": new, "lastUsed": new})
        self.assertEqual(self.service.prompt_calls, 0)

    async def test_model_read_failure_clears_unverified_value_without_closing_stream(self):
        old = {"provider": "deepseek", "model": "deepseek-v4-pro"}
        self.wire.snapshot_projections = projection(1, next_model=old, last_model=old)
        self.wire.next_projection = HarnessError("unsupported-version")
        await self.view()
        await self.wire.queue.put({"type": "event", "event": {"type": "model/selection", "seq": 2}})
        for _ in range(2):
            await asyncio.sleep(0)
        self.assertEqual(self.output[-1]["modelSelection"], {"asOfSeq": 2, "next": None, "lastUsed": None})
        self.assertIn(self.peer, self.service.watches)

    async def test_concurrent_model_events_publish_only_newest_read(self):
        await self.view()
        first_read = asyncio.get_running_loop().create_future()
        self.wire.next_projection = first_read
        before = {"provider": "deepseek", "model": "older-choice"}
        after = {"provider": "deepseek", "model": "latest-choice"}
        await self.wire.queue.put({"type": "event", "event": {"type": "model/selection", "seq": 2}})
        await asyncio.wait_for(self.wire.projection_started.wait(), 1)
        await self.wire.queue.put({"type": "event", "event": {"type": "model/selection", "seq": 3}})
        await asyncio.sleep(0)
        self.wire.next_projection = {"kind": "sequenced", **projection(3, next_model=after)}
        first_read.set_result({"kind": "sequenced", **projection(2, next_model=before)})
        await asyncio.sleep(0)
        updates = [frame["modelSelection"] for frame in self.output if frame["type"] == "dsh_model"]
        self.assertEqual(updates, [{"asOfSeq": 3, "next": after, "lastUsed": None}])

    async def test_switching_watch_cancels_old_model_read_and_cannot_write_model(self):
        await self.view()
        pending = asyncio.get_running_loop().create_future()
        self.wire.next_projection = pending
        await self.wire.queue.put({"type": "event", "event": {"type": "model/selection", "seq": 2}})
        await asyncio.wait_for(self.wire.projection_started.wait(), 1)
        await self.service.handle(self.peer, {"type": "dsh_follow", "id": "new-watch", "sessionId": "selected"},
                                  self.capture)
        for _ in range(3):
            await asyncio.sleep(0)
        self.assertTrue(pending.cancelled())
        self.assertEqual(self.output[-1]["watchId"], "new-watch")
        for op in ("dsh_model", "dsh_select_model", "session/selectModel"):
            await self.service.handle(self.peer, {"type": op, "id": "attempted-write", "sessionId": "selected",
                                                 "watchId": "new-watch", "model": "unexpected"}, self.capture)
        self.assertTrue(all(m in ("session/list", "session/follow", "session/projections") for m, _ in self.wire.calls))
        self.assertFalse(any(x["type"] == "dsh_model" for x in self.output))

    async def test_repeated_nonce_is_one_rpc_concurrent_or_after_acceptance(self):
        await self.view()
        self.wire.next_prompt = asyncio.get_running_loop().create_future()
        pending = asyncio.create_task(self.service.handle(self.peer, self.prompt(), self.capture))
        await asyncio.sleep(0)
        await self.service.handle(self.peer, self.prompt(), self.capture)
        self.assertEqual(self.output[-1]["status"], "sending")
        self.wire.next_prompt.set_result(None)
        await pending
        await self.service.handle(self.peer, self.prompt(), self.capture)
        self.assertEqual(self.output[-1]["status"], "accepted")
        await self.service.handle(self.peer, self.prompt("changed"), self.capture)
        self.assertEqual(self.output[-1]["code"], "request-conflict")
        self.assertEqual(self.service.prompt_calls, 1)

    async def test_unknown_receipt_reconciles_without_replaying(self):
        await self.view()
        self.wire.next_prompt = HarnessError("harness-offline", uncertain=True)
        await self.service.handle(self.peer, self.prompt(), self.capture)
        self.assertEqual(self.output[-1]["status"], "uncertain")
        await self.service.handle(self.peer, self.prompt(), self.capture)
        self.assertEqual(self.output[-1]["status"], "uncertain")
        actual = self.service.upstream_id("selected", "stable-id")
        self.wire.committed.append(event("user", 2, "hi", source={"kind": "user", "rpcId": actual}))
        await self.service.handle(self.peer, {"type": "dsh_check", "id": "lookup", "requestId": "stable-id",
                                              "sessionId": "selected"}, self.capture)
        self.assertEqual(self.output[-1]["status"], "accepted")
        self.assertEqual(self.service.prompt_calls, 1)

    async def test_stale_or_other_view_cannot_send(self):
        await self.view()
        request = self.prompt()
        await self.service.handle(object(), request, self.capture)
        self.assertEqual(self.output[-1]["code"], "watch-required")
        await self.service.handle(self.peer, request | {"expiresAt": 1}, self.capture)
        self.assertEqual(self.output[-1]["code"], "request-expired")
        self.assertEqual(self.service.prompt_calls, 0)


if __name__ == "__main__":
    unittest.main()
