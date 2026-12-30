"""CPU and correctness regressions: all data is temporary, no running Codex needed."""
import asyncio
import base64
import json
import os
from pathlib import Path
import queue
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

from pc import codex_client as cc
from pc import rollout_window
from pc.bridge_performance import BridgePerformance, performance
from pc.starly_bridge import BridgeServer

TID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
META = {"title": "test", "cwd": "repo"}


def entry(kind, **fields):
    return json.dumps({"timestamp": "2026-12-13T01:22:03Z", "ordinal": 1,
                       "type": "response_item" if kind in ("message", "function_call_output") else "event_msg",
                       "payload": {"type": kind, **fields}}, separators=(",", ":")) + "\n"


def body(identity):
    return entry("message", role="user", id=identity,
                 content=[{"type": "input_text", "text": identity}])


class HistoryWindowTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, CODEX_HOME=str(root),
                                         STARLY_ROLLOUT_INDEX_PATH=str(root / "index.json")))
        self.path = root / "sessions" / f"rollout-{TID}.jsonl"
        self.path.parent.mkdir()
        cc._reset_rollout_history_index_cache()
        self.addCleanup(cc._reset_rollout_history_index_cache)

    def append(self, data):
        with self.path.open("ab") as handle:
            handle.write(data.encode())

    def test_concurrent_index_append_after_window_preparation_is_for_next_page(self):
        self.append(body("first"))
        prepare = rollout_window.RolloutWindow.prepare

        def extend_offsets(window, stat, offsets):
            prepare(window, stat, offsets)
            self.append(body("second"))
            updated = cc._ensure_rollout_offsets(TID, self.path)
            self.assertIs(offsets, updated["detailOffsets"])
            self.assertEqual(len(offsets), 2)

        with mock.patch.object(rollout_window.RolloutWindow, "prepare", extend_offsets):
            with cc._open_rollout_window(TID, self.path) as cursor:
                self.assertEqual(cursor.previous()["visible"]["id"], "first")
                self.assertIsNone(cursor.previous())
        with cc._open_rollout_window(TID, self.path) as cursor:
            self.assertEqual(cursor.previous()["visible"]["id"], "second")
            self.assertEqual(cursor.previous()["visible"]["id"], "first")
            self.assertEqual(cursor.hits, 1)

    def test_rewrite_between_index_and_page_does_not_poison_next_read(self):
        self.append(body("a") + body("b"))
        replacement = body("a much longer first row") + body("last")
        original = cc._ensure_rollout_offsets
        changed = False

        def race(*args, **kwargs):
            nonlocal changed
            result = original(*args, **kwargs)
            if not changed:
                changed = True
                self.path.write_bytes(replacement.encode())
            return result

        with mock.patch.object(cc, "_ensure_rollout_offsets", side_effect=race):
            for _ in range(2):
                page = cc.read_rollout_thread_detail(TID, META)
                self.assertEqual([row["id"] for row in page["messages"]], ["a much longer first row", "last"])

    def test_rewrite_during_decode_retries_once_and_streaming_append_does_not_livelock(self):
        self.append(body("original"))
        native = cc.bridge_runtime.core is not None
        owner = cc.bridge_runtime if native else cc
        target = "read_page" if native else "_prepare_rollout_row"
        original = getattr(owner, target)
        calls = []

        def race(*args):
            row = original(*args)
            calls.append(row["page"]["messages"][0]["id"] if native else row["visible"]["id"])
            if len(calls) == 1:
                self.path.write_bytes(body("replacement").encode())
            else:
                self.append(body("next"))
            return row

        with mock.patch.object(owner, target, side_effect=race):
            page = cc.read_rollout_thread_detail(TID, META)
        self.assertEqual(calls, ["original", "replacement"])
        self.assertEqual([row["id"] for row in page["messages"]], ["replacement"])
        followup = cc.read_rollout_thread_detail(TID, META)
        self.assertEqual([row["id"] for row in followup["messages"]], ["replacement", "next"])

    def test_title_cache_is_shared_across_tasks_and_invalidates_on_change(self):
        root = self.path.parent.parent
        index = root / "session_index.jsonl"
        def title(key, value):
            return json.dumps({"id": key, "thread_name": value}) + "\n"
        index.write_text(title(TID, "before") + title("b", "other") + title(TID, "") +
                         'null\n[]\n{"id":', encoding="utf-8")
        with mock.patch.object(cc, "_read_titles", wraps=cc._read_titles) as read:
            self.assertEqual(cc._indexed_thread_title(TID), "before")
            self.assertEqual(cc._indexed_thread_title("b"), "other")
            self.assertEqual(cc._indexed_thread_title("missing"), "")
            self.assertEqual(read.call_count, 1)
            with index.open("a", encoding="utf-8") as handle:
                handle.write("\n" + title(TID, "rename"))
            self.assertEqual(cc._indexed_thread_title(TID), "rename")
            previous = index.stat()
            index.write_bytes(index.read_bytes().replace(b"rename", b"edited"))
            os.utime(index, ns=(previous.st_atime_ns, previous.st_mtime_ns + 2000000000))
            self.assertEqual(cc._indexed_thread_title(TID), "edited")
            second = root / "other"
            second.mkdir()
            with mock.patch.dict(os.environ, CODEX_HOME=str(second)):
                self.assertEqual(cc._indexed_thread_title(TID), "")
                (second / index.name).write_text(title(TID, "another"), encoding="utf-8")
                self.assertEqual(cc._indexed_thread_title(TID), "another")
            self.assertEqual(cc._indexed_thread_title(TID), "edited")
            index.unlink()
            self.assertEqual(cc._indexed_thread_title(TID), "")

    def test_title_cache_does_not_pin_failures_or_oversized_input(self):
        index = self.path.parent.parent / "session_index.jsonl"
        index.write_text(json.dumps({"id": TID, "thread_name": "latest"}), encoding="utf-8")
        with mock.patch.object(cc, "_read_titles", side_effect=OSError("busy")):
            self.assertEqual(cc._indexed_thread_title(TID), "")
        with mock.patch.object(cc, "_TITLE_CACHE_SOURCE_LIMIT", 1):
            self.assertEqual(cc._indexed_thread_title(TID), "latest")
            self.assertEqual(cc._cached_titles.cache_info().currsize, 0)
        self.assertEqual(cc._indexed_thread_title(TID), "latest")

    def test_single_append_reuses_old_rows_but_recomputes_status(self):
        self.append(entry("task_started", turn_id="one") + body("question"))
        detail = cc.read_rollout_thread_detail(TID, META)
        self.assertEqual(detail["activeTurnId"], "one")
        detail["messages"][0]["text"] = "caller mutation"
        decoded = performance.snapshot()["decodedRows"]
        with mock.patch.object(cc, "_prepare_rollout_row", wraps=cc._prepare_rollout_row) as prepare:
            self.assertEqual(cc.read_rollout_thread_detail(TID, META)["messages"][0]["text"], "question")
            prepare.assert_not_called()
            self.assertEqual(performance.snapshot()["decodedRows"], decoded)
            self.append(entry("task_complete", turn_id="one"))
            completed = cc.read_rollout_thread_detail(TID, META)
            self.assertEqual(prepare.call_count, int(cc.bridge_runtime.core is None))
            self.assertEqual(performance.snapshot()["decodedRows"], decoded + 1)
        self.assertEqual(completed["messages"][0]["turnState"], "completed")
        self.assertEqual(completed["status"], "idle")

    def test_long_tail_skips_tool_bodies_and_nonvisible_images(self):
        rows = entry("task_started", turn_id="long") + body("before") + body("answer")
        # Old commentary is not a body and must not invoke the image decoder.
        rows += entry("message", role="assistant", phase="commentary",
                      content=[{"type": "output_text", "text": "![preview](/not-a-real-file.png)"}])
        rows += "".join(entry("function_call_output", call_id=str(i),
                              output=("task_complete " + "x" * 12000)) for i in range(200))
        rows += "".join(entry("item_completed", turn_id="long",
                              item={"type": "CommandExecution", "id": str(i)}) for i in range(70))
        self.append(rows)
        before = performance.snapshot()["historyBytes"]
        with mock.patch.object(cc, "_image_source", side_effect=AssertionError("off-screen preview")):
            value = cc.read_rollout_thread_detail(TID, META, limit=1, text_history=True)
        self.assertEqual(value["activeTurnId"], "long")
        self.assertEqual(value["messages"][0]["text"], "answer")
        self.assertEqual(len(value["messages"]), 65)
        self.assertLess(performance.snapshot()["historyBytes"] - before, 150000)
        self.assertEqual(value["historyCursor"], "rollout:answer")
        with mock.patch.object(cc, "_prepare_rollout_row", wraps=cc._prepare_rollout_row) as decode:
            older = cc.read_rollout_thread_detail(TID, META, "answer", 1, text_history=True)
        self.assertEqual([m["id"] for m in older["messages"]], ["before"])
        self.assertLessEqual(decode.call_count, 1)

    def test_activity_cursor_does_not_reread_newer_tool_output(self):
        self.append(entry("task_started", turn_id="long") + body("first") +
                    "".join(entry("item_completed", turn_id="long",
                                  item={"type": "CommandExecution", "id": str(i)})
                            for i in range(405)) + body("answer") +
                    "".join(entry("function_call_output", call_id=str(i), output="x" * 16000)
                            for i in range(140)) +
                    "".join(entry("item_completed", turn_id="long",
                                  item={"type": "CommandExecution", "id": f"recent-{i}"})
                            for i in range(70)))
        first = cc.read_rollout_thread_detail(TID, META, limit=1, text_history=True)
        self.assertEqual(first["historyCursor"], "rollout:answer")
        second = cc.read_rollout_thread_detail(TID, META, "answer", 1, text_history=True)
        self.assertEqual(second["messages"][0]["role"], "activity")
        start = performance.snapshot()["historyBytes"]
        third = cc.read_rollout_thread_detail(
            TID, META, second["historyCursor"].removeprefix("rollout:"), 1, text_history=True)
        self.assertFalse(third["historyCursorStale"])
        self.assertLess(performance.snapshot()["historyBytes"] - start, 150000)
        self.assertEqual(len({m["id"] for m in second["messages"] + third["messages"]}), 384)

    def test_partial_tail_never_restarts_index_or_drops_completed_line(self):
        self.append(body("before") + body("after")[:25])
        initial = cc.read_rollout_thread_detail(TID, META)
        self.assertEqual([m["id"] for m in initial["messages"]], ["before"])
        with mock.patch.object(cc, "_scan_rollout_offsets", wraps=cc._scan_rollout_offsets) as scan:
            cc.read_rollout_thread_detail(TID, META)
            scan.assert_not_called()
            self.append(body("after")[25:])
            result = cc.read_rollout_thread_detail(TID, META)
            self.assertEqual(scan.call_count, 1)
            self.assertEqual(scan.call_args.args[1], len(body("before").encode()))
        self.assertEqual([m["id"] for m in result["messages"]], ["before", "after"])

    def test_settings_cache_expires_on_new_turn_or_file_replacement(self):
        self.append(entry("turn_context", model="old") + body("initial"))
        with mock.patch.object(cc, "_latest_rollout_settings", wraps=cc._latest_rollout_settings) as read:
            self.assertEqual(cc.read_rollout_thread_detail(TID, META)["model"], "old")
            self.append(body("next"))
            self.assertEqual(cc.read_rollout_thread_detail(TID, META)["model"], "old")
            self.assertEqual(read.call_count, 1)
            self.append(entry("turn_context", model="next"))
            self.assertEqual(cc.read_rollout_thread_detail(TID, META)["model"], "next")
            self.path.write_text(entry("turn_context", model="new") + body("reset"), encoding="utf8")
            self.assertEqual(cc.read_rollout_thread_detail(TID, META)["model"], "new")
            self.assertEqual(read.call_count, 3)

    def test_status_never_prepares_activity_even_with_embedded_fake_end(self):
        self.append(entry("task_started", turn_id="live") +
                    entry("function_call_output", call_id="a", output='{"type":"task_complete"}'))
        with mock.patch.object(cc, "_timeline_image_activity", side_effect=AssertionError("image")):
            status = cc.read_rollout_state(TID, META, required=True)
            self.assertEqual(status["status"], "active")
            self.append(entry("turn_aborted", turn_id="live"))
            self.assertEqual(cc.read_rollout_state(TID, META)["status"], "interrupted")
        self.assertEqual(status["messages"], [])

    def test_status_bypasses_index_and_handles_split_rows_and_incomplete_tail(self):
        for length in (0, 130960, 131072, 280000):
            self.path.write_bytes((entry("task_started", turn_id="t") +
                                  entry("function_call_output", output="Y" * length) +
                                  entry("task_complete", turn_id="t")[:100]).encode())
            with mock.patch.object(cc, "_open_rollout_window", side_effect=AssertionError("locked")):
                self.assertEqual(cc.read_rollout_state(TID, META)["activeTurnId"], "t")
                self.append(entry("task_complete", turn_id="t")[100:])
                self.assertEqual(cc.read_rollout_state(TID, META)["completedTurnId"], "t")

    def test_queue_status_looks_beyond_list_budget_and_never_caches_writer_state(self):
        self.append(entry("task_started", turn_id="a") + entry("function_call_output", output="x"*2300000))
        os.utime(self.path, (1, 1))
        with mock.patch.object(cc, "rollout_writer_active", side_effect=[True, False]):
            self.assertIsNone(cc.read_rollout_state(TID, META))
            self.assertEqual(cc.read_rollout_state(TID, META, required=True)["status"], "active")
            self.assertEqual(cc.read_rollout_state(TID, META, required=True)["status"], "interrupted")

    def test_status_uses_warm_hints_across_large_image_without_hydrating_it(self):
        self.append(entry("task_complete", turn_id="recent") +
                    entry("function_call_output", output="x" * 2300000))
        cc._ensure_rollout_offsets(TID, self.path)
        before = performance.snapshot()["historyBytes"]
        with mock.patch.object(cc, "_ensure_rollout_offsets", side_effect=AssertionError("locked")):
            self.assertEqual(cc.read_rollout_state(TID, META)["completedTurnId"], "recent")
        self.assertLess(performance.snapshot()["historyBytes"] - before, 1024)
        self.append(entry("turn_aborted", turn_id="changed"))
        self.assertEqual(cc.read_rollout_state(TID, META)["status"], "interrupted")

    def test_changed_image_reference_does_not_return_stale_bytes(self):
        def data(image):
            return entry("function_call_output", call_id="view", output=[
                {"type": "input_image", "image_url": "data:image/png;base64," +
                 base64.b64encode(image).decode()}])
        self.append(data(b"one"))
        decoded = performance.snapshot()["decodedRows"]
        with mock.patch.object(cc, "_timeline_image_activity", wraps=cc._timeline_image_activity) as parse:
            a = cc.read_rollout_thread_detail(TID, META)
            self.append(body("next"))
            b = cc.read_rollout_thread_detail(TID, META)
            self.assertEqual(parse.call_count, int(cc.bridge_runtime.core is None))
            self.assertEqual(performance.snapshot()["decodedRows"], decoded + 2)
        self.assertEqual(a["messages"][0]["id"], b["messages"][0]["id"])
        ref = a["messages"][0]["resources"][0]
        resource = {"path": self.path, "offset": ref["rolloutOffset"], "hash": ref["rolloutHash"],
                    "imageIndex": ref["imageIndex"], "mimeType": ref["mimeType"]}
        self.assertEqual(BridgeServer._read_rollout_image(resource), b"one")
        self.path.write_bytes(data(b"two").encode())
        with self.assertRaisesRegex(ValueError, "changed"):
            BridgeServer._read_rollout_image(resource)
        c = cc.read_rollout_thread_detail(TID, META)
        self.assertNotEqual(c["messages"][0]["id"], a["messages"][0]["id"])

    def test_preview_has_no_authority_or_tool_or_hidden_content(self):
        self.append(body("question") + entry("agent_message", message="answer") +
                    entry("function_call_output", output="not public") +
                    entry("message", role="developer", content=[{"type": "input_text", "text": "hidden"}]))
        with mock.patch.object(cc, "_ensure_rollout_offsets", side_effect=AssertionError("index")):
            self.assertEqual(cc.recent_text_preview(TID), {"role": "assistant", "text": "answer"})
        self.append(entry("function_call_output", output="x"*600000))
        self.assertIsNone(cc.recent_text_preview(TID))


class PerformanceTests(unittest.TestCase):
    def test_repeated_references_share_stat_per_projection_but_not_across_reads(self):
        server = BridgeServer.__new__(BridgeServer)
        server.config = SimpleNamespace(token="fixture")
        server.codex_resources = {}
        server._ensure_sync_state()
        with tempfile.TemporaryDirectory() as root, mock.patch("pc.starly_bridge.read_thread_goal",return_value={}):
            path = Path(root) / "sample.txt"
            path.write_text("first", encoding="utf-8")
            refs = [{"kind":"file","line":i+1,"localPath":str(path)} for i in range(64)]
            detail = {"id":TID,"messages":[{"id":"a","role":"assistant","text":"body","resources":refs}]}
            resolve = Path.resolve
            with mock.patch.object(Path,"resolve",autospec=True,side_effect=resolve) as lookup:
                files = server._phone_thread_detail(detail)["messages"][0]["resources"]
                self.assertEqual(lookup.call_count,1)
            self.assertEqual(len({f["resourceId"] for f in files}),64)
            path.write_text("second version",encoding="utf-8")
            self.assertNotEqual(files[0]["version"],server._phone_thread_detail(detail)["messages"][0]["resources"][0]["version"])
            hot = files[0]["resourceId"]
            for i in range(960):
                server._register_resource(str(i), {})
            server._phone_resource(refs[0], TID)
            server._register_resource("new", {})
            self.assertIn(hot,server.codex_resources)
            self.assertNotIn(files[1]["resourceId"],server.codex_resources)
            self.assertEqual(len(server.codex_resources),1024)

    def test_early_tokens_only_charge_their_growth_and_still_obey_eviction(self):
        client = cc.CodexAppServerClient()
        client._remember_native_detail({"id": "t", "status": "idle", "updatedAt": 1, "messages": []})
        def token(text):
            client.consume_native_event("item/agentMessage/delta", {
                "threadId": "t", "turnId": "new", "itemId": "m", "delta": text})
        token("a")
        size = cc._native_detail_size
        with mock.patch.object(cc, "_native_detail_size", side_effect=AssertionError("rescanned history")):
            for text in ("bc", "字", "🌟", "继续流式", "x" * 1000):
                token(text)
        self.assertEqual(client._idle_native_bytes, size(client.native_details["t"]))
        with mock.patch.object(cc, "NATIVE_CACHE_BYTES", client._idle_native_bytes + 1):
            token("growth")
        self.assertNotIn("t", client.native_details)
        self.assertEqual(client._idle_native_bytes, 0)

    def test_idle_native_cache_recency_limits_and_pins(self):
        client = cc.CodexAppServerClient()
        client.native_cache_pins = lambda: {"watch", "queue"}
        client.approval_details["ask"] = ("item/tool/requestUserInput", {"threadId": "question"})
        def update(key, text="text"):
            client._remember_native_detail({"id": key, "status": "idle", "messages": [{"text": text}]})
        with mock.patch.object(cc, "NATIVE_CACHE_THREADS", 5):
            for name in ("watch", "queue", "question", "recent", "other"):
                update(name)
            client.consume_native_event("turn/started", {"threadId":"running","turn":{"id":"B"}})
            client.cached_native_detail("recent")
            update("next")
            self.assertEqual(set(client.native_details), {"watch","queue","question","running","recent","next"})
            with mock.patch.object(cc, "NATIVE_CACHE_BYTES", 4096):
                update("large", "X"*8192)
                self.assertNotIn("large",client.native_details)
                self.assertEqual(client._idle_native_bytes,sum(client._idle_native_sizes.values()))
            client.approval_details.clear()
            client.native_cache_pins = set
            for i in range(50):
                update(str(i))
            self.assertEqual(len(client.native_details),6)
            self.assertEqual(client.cached_native_detail("running")["activeTurnId"],"B")
            with mock.patch.object(cc,"_native_detail_size", side_effect=AssertionError("resized active stream")):
                client.consume_native_event("item/agentMessage/delta",
                    {"threadId":"running", "turnId":"B", "itemId":"m", "delta":"ok"})
            client.consume_native_event("turn/completed", {"threadId":"running","turn":{"id":"B"}})
            self.assertEqual(len(client.native_details),5)
            self.assertEqual(client.cached_native_detail("running")["messages"][0]["text"],"ok")

    def test_diff_signs_once_and_preserves_watch_and_poll_semantics(self):
        old = {"id": "row", "text": "a"}
        detail = {"messages": [None, old, {"text": "no id"}, {"id": "row", "text": "ab"}],
                  "activities": [{"id": "act", "status": "running"}, {"title": "unkeyed"}]}
        baseline = {"row": BridgeServer._message_signature(old), "other": "older"}
        with mock.patch.object(BridgeServer, "_message_signature",
                               wraps=BridgeServer._message_signature) as sign:
            current, delta = BridgeServer._diff_rows(detail, baseline)
        self.assertEqual(sign.call_count, 3)
        self.assertEqual(delta, detail["messages"][2:])
        self.assertEqual(current, BridgeServer._message_signatures(detail))
        self.assertNotIn("other", current)
        self.assertEqual(baseline["row"], BridgeServer._message_signature(old))
        self.assertEqual(BridgeServer._diff_rows(detail, {}, activities=True)[1], detail["activities"])
        poll = {"old": "older"}
        updated, changes = BridgeServer._diff_rows(detail, poll, activities=True, accumulate=True)
        self.assertIs(updated, poll)
        self.assertIn("old", updated)
        self.assertEqual(changes, detail["activities"][:1])
        self.assertEqual(BridgeServer._diff_rows(detail, poll, activities=True, accumulate=True)[1], [])

    def test_process_sample_is_normalized_and_report_resets(self):
        now = [0]
        meter = BridgePerformance(clock=lambda: now[0], cpu=lambda: now[0] * .5,
                                  memory=lambda: 12 * 1024 * 1024, cores=4)
        now[0] = 5
        meter.read(.123)
        meter.record(coalesced=2, cacheHits=7)
        sample = meter.snapshot()
        self.assertEqual(sample["readMs"], 123)
        self.assertEqual(sample["cpuPercent"], 12.5)
        self.assertEqual(sample["workingSetMB"], 12)
        self.assertEqual(meter.report(), "")
        now[0] = 60
        self.assertIn("合并 2", meter.report())
        now[0] = 120
        self.assertEqual(meter.report(), "")


    def test_stage_report_is_bounded_anonymous_and_clears(self):
        now = [0]
        perf = BridgePerformance(clock=lambda: now[0])
        perf.stage("thread/private text here", 1.0)
        perf.stage("gateway/accept", float("nan"))
        readings = ("thread/local", "thread/files", "thread/goal", "codex_snapshot_request/queue",
                    "codex_metrics_request/queue", "codex_resource_request/queue")
        for name in readings:
            perf.stage(name, .012)
        for i in range(300):
            perf.stage("gateway/accept", i / 1000)
        self.assertEqual(perf.report(), "")
        now[0] = 65
        report = perf.report()
        self.assertIn("gateway/accept=171.0/287.0(256)", report)
        for name in readings:
            self.assertIn(name + "=12.0/12.0(1)", report)
        self.assertNotIn("private", report)
        now[0] = 125
        self.assertEqual(perf.report(), "")


class ObserverTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        s = self.server = BridgeServer.__new__(BridgeServer)
        s._ensure_sync_state()
        s.codex = SimpleNamespace(thread_metadata={}, thread_status={})
        s.connections = set()
        s.event_queue = queue.Queue()
        s.rollout_states = {}
        s.rollout_debounce = {}
        s.pending_desktop_open = set()
        s._broadcast = mock.AsyncMock()
        s._schedule_codex_refresh = mock.AsyncMock()
        s._signal_codex_queue_terminal = mock.Mock()
        s._send_json = mock.AsyncMock()
        s._send_error = mock.AsyncMock()

    async def test_offline_drops_fanout_and_invalidates_replay(self):
        s = self.server
        old = s.thread_replay.snapshot_cursor(TID)
        with mock.patch("pc.starly_bridge.read_rollout_thread_detail") as read, \
                mock.patch("pc.starly_bridge.read_rollout_state") as status:
            for _ in range(30):
                s._debounce_rollout_push(TID)
            await s._publish_rollout_change(TID)
            read.assert_not_called()
            status.assert_not_called()
        self.assertFalse(s.rollout_debounce)
        self.assertIsNone(s.thread_replay.after(TID, old))
        self.assertEqual(s.thread_replay.total_bytes, 0)
        self.assertGreater(s.thread_replay.snapshot_cursor(TID), old)

    async def test_offline_queue_still_observes_terminal(self):
        s = self.server
        s.codex_queue = mock.Mock()
        s.codex_queue.next_for_thread.return_value = SimpleNamespace(state="running")
        summary = {"id": TID, "rolloutEvent": "task_complete", "status": "idle",
                   "messages": [], "activities": [], "summaryOnly": True}
        with mock.patch("pc.starly_bridge.read_thread_goal") as goal, \
                mock.patch("pc.starly_bridge.read_rollout_state", return_value=summary) as status, \
                mock.patch("pc.starly_bridge.read_rollout_thread_detail") as read:
            await s._publish_rollout_change(TID)
            status.assert_called_once_with(TID, None, required=True)
            read.assert_not_called()
            goal.assert_not_called()
            self.assertNotIn("goal", s._broadcast.await_args_list[0].args[0]["thread"])
        s._signal_codex_queue_terminal.assert_called_once_with(TID, "completed")

    async def test_watch_first_change_is_fast_and_hot_bursts_are_still_paced(self):
        s = self.server
        peer = object()
        s.connections.add(peer)
        s.connection_watches[peer] = TID
        loop = asyncio.get_running_loop()
        s._read_rollout_change = mock.AsyncMock()
        s._debounce_rollout_push("background")
        background = s.rollout_debounce.pop("background")
        background.cancel()
        self.assertGreater(background.when() - loop.time(), .15)
        before = loop.time()
        s._debounce_rollout_push(TID)
        first = s.rollout_debounce[TID]
        self.assertLess(first.when() - before, .1)
        for _ in range(10):
            s._debounce_rollout_push(TID)
        self.assertIs(s.rollout_debounce[TID], first)
        await s._publish_rollout_change(TID)
        self.assertTrue(first.cancelled())
        s._debounce_rollout_push(TID)
        trailing = s.rollout_debounce[TID]
        self.assertAlmostEqual(trailing.when() - s.rollout_watch_finished[TID], .22, delta=.01)
        trailing.cancel()
        s._read_rollout_change.assert_awaited_once_with(TID, list_sync=False)

    async def test_one_running_and_one_followup_per_burst(self):
        s = self.server
        peer = object()
        s.connections.add(peer)
        s.connection_watches[peer] = TID
        started, finish, trailing = asyncio.Event(), asyncio.Event(), asyncio.Event()
        calls = []

        async def blocked(key, *, list_sync):
            self.assertFalse(list_sync)
            calls.append(key)
            if len(calls) == 1:
                started.set()
                await finish.wait()
            else:
                trailing.set()

        s._read_rollout_change = blocked
        first = asyncio.create_task(s._publish_rollout_change(TID))
        await asyncio.wait_for(started.wait(), 1)
        for _ in range(50):
            s._debounce_rollout_push(TID)
            await s._publish_rollout_change(TID)
        self.assertFalse(s.rollout_debounce)
        finish.set()
        await first
        await asyncio.wait_for(trailing.wait(), 1)
        self.assertEqual(calls, [TID, TID])
        self.assertFalse(s.rollout_running or s.rollout_dirty)

    async def test_concurrent_refreshes_have_one_read_and_independent_replies(self):
        s = self.server
        s.codex.thread_detail = mock.AsyncMock(return_value={
            "id": TID, "messages": [], "status": "idle", "updateMode": "latest"})
        loop_thread = threading.get_ident()

        def goal(key):
            self.assertNotEqual(threading.get_ident(), loop_thread)
            return {"goalId": "one"}

        with mock.patch("pc.starly_bridge.read_thread_goal", side_effect=goal) as lookup:
            await asyncio.gather(*(s._send_codex_thread(object(), TID, str(i)) for i in range(4)))
            lookup.assert_called_once_with(TID)
        s.codex.thread_detail.assert_awaited_once()
        self.assertEqual({c.args[1]["id"] for c in s._send_json.await_args_list}, {"0", "1", "2", "3"})
        self.assertTrue(all(c.args[1]["thread"]["goal"]["goalId"] == "one" for c in s._send_json.await_args_list))
        self.assertEqual(len(s.page_reads), 0)

    async def test_slow_preview_metadata_never_holds_back_the_complete_page(self):
        from pc.starly_bridge import _PageFiles
        s = self.server
        s.codex = cc.CodexAppServerClient()
        s.codex.subscribed_threads.add(TID)
        preview = {"id": TID, "messages": [{"id": "one", "text": "preview", "role": "assistant"}]}
        preparing, retired = asyncio.Event(), asyncio.Event()

        async def page(*args, **kwargs):
            kwargs["local_preview"].set_result(preview)
            await preparing.wait()
            return {"id": TID, "messages": [], "status": "idle"}

        async def prepare(detail):
            if detail is preview:
                preparing.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    retired.set()
            return _PageFiles()

        s.codex.thread_detail = page
        with mock.patch.object(_PageFiles, "for_read", side_effect=prepare):
            await asyncio.wait_for(s._send_codex_thread(
                object(), TID, "open", text_history=True, first_preview=True), 2)
        self.assertTrue(retired.is_set())
        s._send_error.assert_not_awaited()
        s._send_json.assert_awaited_once()
        self.assertEqual(s._send_json.await_args.args[1]["type"], "codex_thread")
