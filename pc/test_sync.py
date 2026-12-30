from __future__ import annotations

import asyncio
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import websockets

from pc.codex_client import CodexAppServerClient, read_local_task_list
from pc.gateway_client import GatewayRelayConnection
from pc.starly_bridge import BridgeServer
from pc.sync_runtime import BroadcastStream, ReadDispatcher, ThreadReplay


class SyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_short_final_survives_different_order_of_log_read_and_completion(self):
        for mode in ("read-first", "wire-first", "disk-first"):
            with self.subTest(mode=mode):
                c = CodexAppServerClient()
                c.turn_paging_supported = False
                c.subscribed_threads.add("t")

                def emit(method, **fields):
                    p = {"threadId": "t", "turnId": "B", **fields}
                    if c._track_status(method, p) is not False:
                        c.consume_native_event(method, p)

                def read(text, status):
                    return {"thread": {"id": "t", "turns": [{"id": "B", "status": status,
                            "items": [{"type": "agentMessage", "text": text, "id": "m"}]}]}}

                emit("turn/started")
                emit("item/agentMessage/delta", itemId="m", delta="final plus draft")
                c.request = mock.AsyncMock(return_value=read("final", "completed"))
                if mode == "wire-first":
                    emit("turn/completed", turn={"id": "B", "status": "completed"})
                if mode == "disk-first":
                    c.request.side_effect = asyncio.TimeoutError
                    disk = {"id": "t", "completedTurnId": "B", "rolloutEvent": "task_complete",
                            "status": "idle", "hasMoreBefore": False,
                            "messages": [{"id": "m", "text": "final", "role": "assistant",
                                          "turnState": "completed", "turnId": "B"}]}
                    with mock.patch("pc.codex_client.read_rollout_thread_detail", return_value=disk):
                        result = await c.thread_detail("t")
                else:
                    result = await c.native_thread_detail("t")
                    if mode == "read-first":
                        c.request.return_value = read("final plus draft", "inProgress")
                        result = await c.native_thread_detail("t")
                for data in (result, c.cached_native_detail("t")):
                    self.assertEqual(data["status"], "idle")
                    self.assertEqual([row["text"] for row in data["messages"]], ["final"])

    async def test_recent_cut_cannot_skip_disk_only_row_before_native_prefix(self):
        c = CodexAppServerClient()
        c.subscribed_threads.add("t")
        c.turn_paging_supported = False
        turns = [{"id": "t" + key, "status": "completed", "startedAt": seq + 1,
                  "items": [{"type": "agentMessage", "id": key, "text": key}]}
                 for seq, key in enumerate(("old", "shared", "latest"))]
        thread = {"id": "t", "turns": turns}
        c.request = mock.AsyncMock(return_value={"thread": thread})
        shared = c._normalize_thread_detail(thread, cache=False)["messages"][1]
        extra = {"id": "disk", "text": "log only", "role": "user", "timestamp": 2}

        def disk(thread, metadata, before, limit, **opts):
            self.assertIn(before, ("", "shared"))
            return {"id": thread, "messages": [extra] if before else [extra, shared],
                    "hasMoreBefore": False, "historyCursor": "", "status": "idle"}

        with mock.patch("pc.codex_client.read_rollout_thread_detail", side_effect=disk):
            page = await c.thread_detail("t", limit=2, text_history=True)
            self.assertEqual(page["historyCursor"], "rollout:shared")
            middle = await c.thread_detail("t", page["historyCursor"], 2, text_history=True)
            self.assertEqual(middle["historyCursor"], "native:shared")
            start = await c.thread_detail("t", middle["historyCursor"], 2, text_history=True)
            self.assertFalse(start["hasMoreBefore"])
            self.assertEqual([m["id"] for p in (start, middle, page) for m in p["messages"]],
                             ["old", "disk", "shared", "latest"])

    async def test_observer_retires_identified_end_but_not_a_timeout_inference(self):
        s = BridgeServer.__new__(BridgeServer)
        c = s.codex = CodexAppServerClient()
        s.rollout_states = {}
        s.pending_desktop_open = set()
        s._broadcast = mock.AsyncMock()
        s._schedule_codex_refresh = mock.AsyncMock()
        s._signal_codex_queue_terminal = mock.Mock()
        start = {"threadId": "t", "turnId": "B"}
        c._track_status("turn/started", start)
        c.consume_native_event("turn/started", start)
        end = {"id": "t", "status": "idle", "rolloutEvent": "task_complete", "completedTurnId": "B",
               "activeTurnId": "", "messages": [], "activities": [], "updatedAt": 2}
        await s._publish_rollout_detail("t", {**end, "inferredAbort": True, "rolloutEvent": "turn_aborted"})
        self.assertEqual(c._wire_turns["t"], "B")
        s._broadcast.assert_not_awaited()
        await s._publish_rollout_detail("t", end)
        self.assertNotIn("t", c._wire_turns)
        self.assertEqual(c.native_details["t"]["status"], "idle")
        await s._publish_rollout_detail("t", {**end, "completedTurnId": "C"})
        await s._publish_rollout_detail("t", end)
        self.assertEqual(s.rollout_states["t"]["completedTurnId"], "C")
        self.assertEqual(s._signal_codex_queue_terminal.call_count, 2)

    async def test_recovered_final_is_stronger_than_a_longer_draft_and_late_start(self):
        c = CodexAppServerClient()
        c.turn_paging_supported = False

        def receive(method, turn="B", **fields):
            params = {"threadId": "t", "turnId": turn, **fields}
            if c._track_status(method, params) is not False:
                return c.consume_native_event(method, params)
            return False

        receive("turn/started")
        receive("item/agentMessage/delta", itemId="m", delta="final plus discarded draft")
        receive("item/started", item={"type": "commandExecution", "id": "cmd", "command": "echo"})
        c.request = mock.AsyncMock(return_value={"thread": {"id": "t", "turns": [{
            "id": "B", "status": "failed", "items": [{"type": "agentMessage", "id": "m", "text": "final"}]}]}})
        row, activity = (await c.native_thread_detail("t"))["messages"]
        self.assertEqual((row["text"], row["turnState"]), ("final", "failed"))
        self.assertEqual((activity["turnState"], activity["activityStatus"]), ("failed", "incomplete"))
        self.assertEqual(c.terminal_status("t", "B"), "systemError")
        receive("turn/started", "C")
        self.assertIs(receive("turn/started"), False)
        self.assertIs(c.consume_native_event("turn/started", {"threadId": "t", "turnId": "B"}), False)
        self.assertEqual(c._wire_turns["t"], "C")
        self.assertEqual(c.native_details["t"]["activeTurnId"], "C")
        end = {"threadId": "t", "turn": {"id": "C", "status": "failed"}}
        c._track_status("turn/completed", end)
        c.consume_native_event("turn/completed", end)
        old = {"threadId": "t", "turn": {"id": "B", "status": "completed"}}
        self.assertIs(c._track_status("turn/completed", old), False)
        self.assertIs(c.consume_native_event("turn/completed", old), False)
        self.assertEqual(c.thread_status["t"], "systemError")
        self.assertEqual(c.native_details["t"]["completedTurnId"], "C")

    async def test_matching_rollout_end_retires_only_its_turn_on_timeout(self):
        for event, status in (("task_complete", "idle"), ("turn_aborted", "interrupted")):
            c = CodexAppServerClient()
            c.subscribed_threads.add("t")
            c.request = mock.AsyncMock(side_effect=asyncio.TimeoutError)
            start = {"threadId": "t", "turnId": "B"}
            c._track_status("turn/started", start)
            c.consume_native_event("turn/started", start)
            c.consume_native_event("item/agentMessage/delta", {**start, "itemId": "m", "delta": "answer"})
            disk = {"id": "t", "status": status, "rolloutEvent": event, "activeTurnId": "",
                    "completedTurnId": "B", "messages": []}
            with mock.patch("pc.codex_client.read_rollout_thread_detail", return_value=disk):
                for _ in range(2):
                    page = await c.thread_detail("t")
                    self.assertEqual((page["status"], page["completedTurnId"]), (status, "B"))
                    self.assertNotIn("t", c._wire_turns)
                    self.assertEqual(c.native_details["t"]["activeTurnId"], "")
                    self.assertEqual(c.terminal_status("t", "B"), status)
                    self.assertEqual(page["messages"][-1]["text"], "answer")
                self.assertIn("t", c._idle_native_sizes)
                self.assertIn("t", c.subscribed_threads)
                self.assertNotIn(("t", "B"), c._wire_finished)
                new = {**start, "turnId": "C"}
                c._track_status("turn/started", new)
                c.consume_native_event("turn/started", new)
                self.assertEqual((await c.thread_detail("t"))["activeTurnId"], "C")
                self.assertEqual(c._wire_turns["t"], "C")
            self.assertEqual([call.args[0] for call in c.request.await_args_list], ["thread/read"] * 3)

    async def test_history_baseline_is_silent_but_next_turn_notifies_once(self):
        server = BridgeServer.__new__(BridgeServer)
        server.codex = CodexAppServerClient()
        server.rollout_states = {}
        server.pending_desktop_open = set()
        server.rollout_live_since = 500
        server._broadcast = mock.AsyncMock()
        server._schedule_codex_refresh = mock.AsyncMock()
        server._signal_codex_queue_terminal = mock.Mock()
        end = {"status": "idle", "rolloutEvent": "task_complete", "activeTurnId": "",
               "messages": [], "activities": [], "updatedAt": 123, "summaryOnly": True}
        for n in range(18):
            await server._publish_rollout_detail(str(n), {
                **end, "id": str(n), "completedTurnId": f"old{n}", "updatedAt": 501 if n == 2 else 123
            }, disk_read=True, list_sync=True)
        await server._publish_rollout_detail("opened", {
            **end, "id": "opened", "summaryOnly": False, "completedTurnId": "old"}, disk_read=True)
        self.assertEqual(len(server.rollout_states), 19)
        self.assertEqual(server._broadcast.await_count, 19)
        server._signal_codex_queue_terminal.assert_not_called()
        server._schedule_codex_refresh.assert_not_awaited()
        for turn in ("live", "live", "fast"):
            await server._publish_rollout_detail("1", {**end, "id": "1", "completedTurnId": turn,
                                                       "updatedAt": 501})
        server.rollout_live_since = 550
        await server._publish_rollout_detail("1", {**end, "id": "1", "completedTurnId": "offline",
                                                   "updatedAt": 520})
        events = [c.args[0]["params"] for c in server._broadcast.await_args_list
                  if c.args[0]["type"] == "codex_event"]
        self.assertEqual([event["turnId"] for event in events if event["liveTurn"]], ["live", "fast"])
        self.assertEqual(server._signal_codex_queue_terminal.call_count, 2)

    async def test_rollout_events_distinguish_fast_turns_and_keep_native_failure(self):
        server = BridgeServer.__new__(BridgeServer)
        server.codex = CodexAppServerClient()
        server.rollout_states = {}
        server.pending_desktop_open = set()
        server._broadcast = mock.AsyncMock()
        server._schedule_codex_refresh = mock.AsyncMock()
        server._signal_codex_queue_terminal = mock.Mock()
        completed = {"id": "t", "status": "idle", "rolloutEvent": "task_complete",
                     "activeTurnId": "", "messages": [], "activities": [], "updatedAt": 123}
        for turn in ("a", "b", "b"):
            await server._publish_rollout_detail("t", {**completed, "completedTurnId": turn})
        server.codex_native_terminal_turns = {"t": "c"}
        server.codex._track_status("turn/completed", {
            "threadId": "t", "turn": {"id": "c", "status": "failed"}})
        await server._publish_rollout_detail("t", {
            **completed, "status": "active", "activeTurnId": "c", "rolloutEvent": "task_started"})
        await server._publish_rollout_detail("t", {**completed, "completedTurnId": "c"})
        packets = [c.args[0] for c in server._broadcast.await_args_list]
        self.assertEqual([(p["event"], p["params"]["turnId"]) for p in packets
                          if p["type"] == "codex_event"], [
                              ("turn/completed", "a"), ("turn/completed", "b"), ("turn/failed", "c")])
        self.assertEqual(server.codex.thread_status["t"], "systemError")
        self.assertEqual(server._signal_codex_queue_terminal.call_count, 3)

    async def test_timeout_preserves_live_text_and_does_not_retry_or_drop_subscription(self):
        for disk in (None, {"id": "t", "status": "idle", "completedTurnId": "A",
                           "messages": [{"id": "a", "role": "user", "turnId": "A",
                                         "text": "before", "timestamp": 10}]}):
            client = CodexAppServerClient()
            client.subscribed_threads.add("t")
            client.request = mock.AsyncMock(side_effect=asyncio.TimeoutError)
            started = {"threadId": "t", "turnId": "B"}
            client._track_status("turn/started", started)
            client.consume_native_event("turn/started", started)
            client.consume_native_event("item/agentMessage/delta", {**started, "itemId": "b", "delta": "live"})
            with mock.patch("pc.codex_client.read_rollout_thread_detail", return_value=disk) as read:
                for _ in range(2):
                    detail = await client.thread_detail("t", text_history=True)
                    self.assertEqual([m["text"] for m in detail["messages"]],
                                     ["before", "live"] if disk else ["live"])
                    self.assertEqual(client.thread_status["t"], "active")
                    self.assertEqual(detail["activeTurnId"], "B")
                    self.assertIn("t", client.subscribed_threads)
                self.assertEqual(read.call_count, 2)
                self.assertEqual([c.args[0] for c in client.request.await_args_list], ["thread/read"] * 2)

    async def test_matching_terminal_read_rejects_delayed_start_on_both_paths(self):
        client = CodexAppServerClient()
        client.turn_paging_supported = False
        started = {"threadId": "t", "turnId": "B"}
        client._track_status("turn/started", started)
        client.consume_native_event("turn/started", started)
        client.request = mock.AsyncMock(return_value={"thread": {"id": "t", "turns": [
            {"id": "B", "status": "failed", "items": []}]}})
        await client.native_thread_detail("t")
        self.assertIs(client._track_status("turn/started", started), False)
        self.assertIs(client.consume_native_event("turn/started", started), False)
        self.assertNotIn("t", client._wire_turns)
        self.assertEqual(client.thread_status["t"], "systemError")

    async def test_confirmed_successor_supersedes_live_turn_but_list_cannot_end_it(self):
        for status, result in (("inProgress", "active"), ("failed", "systemError"), ("completed", "idle")):
            client = CodexAppServerClient()
            client.turn_paging_supported = False
            started = {"threadId": "t", "turnId": "B"}
            client._track_status("turn/started", started)
            client.consume_native_event("turn/started", started)
            await client._reconcile_snapshot_thread_statuses([{"id": "t", "status": "idle"}])
            self.assertEqual(client.thread_status["t"], "active")
            client.request = mock.AsyncMock(return_value={"thread": {"id": "t", "turns": [
                {"id": "B", "status": "completed", "items": []},
                {"id": "C", "status": status, "items": []}]}})
            detail = await client.native_thread_detail("t")
            self.assertEqual(detail["status"], result)
            self.assertEqual(detail.get("activeTurnId") or detail.get("completedTurnId"), "C")
            self.assertNotIn("t", client._wire_turns)

    async def test_preview_can_bridge_to_native_before_cache_is_warm(self):
        from pc import codex_client as module
        c = CodexAppServerClient()
        c.subscribed_threads.add("t")
        turns = [{"id": f"a{i}", "status": "completed", "items": [
            {"id": f"m{i}", "type": "agentMessage", "text": str(i)}]} for i in range(300)]
        c.request = mock.AsyncMock(return_value={"thread": {"id": "t", "turns": turns}})
        for cache in (None, {"hasMoreBefore": True, "messages": [{"id": "m288"}]}):
            if cache:
                c.native_details["t"] = cache
            local = {"messages": [{"id": "cmd"}, {"id": "alias", "aliases": ["m280"]}, {"id": "m288"}]}
            with mock.patch.object(module, "_item_content", wraps=module._item_content) as parse:
                await c._link_native_prefix("t", local)
                self.assertLessEqual(parse.call_count, 2)
            self.assertEqual(local["historyCursor"], "native:m280")
            self.assertIs(c.native_details.get("t"), cache)
        self.assertEqual([call.args[0] for call in c.request.await_args_list], ["thread/read"] * 2)

    async def test_older_native_window_matches_full_normalization_for_long_turns(self):
        from pc import codex_client as module
        c = CodexAppServerClient()
        items = [{"type": "agentMessage", "id": f"m{i}", "text": f"图文 {i} 🎨", "phase": "final_answer"}
                 if i % 4 else {"type": "commandExecution", "id": f"cmd{i}", "status": "completed"}
                 for i in range(289)]
        items[90] = {"type": "imageGeneration", "id": "photo", "result": ""}
        items[97] = {"type": "agentMessage", "text": "no id"}
        for span in (1, 180, 300):
            turns = [{"id": f"t{i}", "items": items[i:i+span], "startedAt": 20 + i, "status": "completed"}
                     for i in range(0, len(items), span)]
            turns[-1]["status"] = "inProgress"
            thread = {"id": "t", "turns": turns}
            c.request = mock.AsyncMock(return_value={"thread": thread})
            reference = c._normalize_thread_detail(thread, cache=False)
            for text_history in (True, False):
                cursor = "m287"
                while cursor:
                    expected = c._page_thread_detail(reference, cursor, 15, text_history=text_history)
                    actual = await c.native_thread_detail("t", cursor, 15, text_history=text_history)
                    self.assertEqual(actual, expected)
                    cursor = expected["historyCursor"]
                self.assertNotIn("t", c.native_details)
            with mock.patch.object(module, "_item_content", wraps=module._item_content) as decode:
                await c.thread_detail("t", "native:m287", 15, text_history=True)
                self.assertLess(decode.call_count, 30)
                decode.reset_mock()
                command = reference["messages"][284]["id"]
                self.assertTrue(command.startswith("activity-item-"))
                self.assertEqual(await c.native_thread_detail("t", command, 15, text_history=True),
                                 c._page_thread_detail(reference, command, 15, text_history=True))
                self.assertLess(decode.call_count, 30)
            for cursor in ("missing", "m1", reference["messages"][97]["id"], "photo"):
                self.assertEqual(await c.native_thread_detail("t", cursor, 15),
                                 c._page_thread_detail(reference, cursor, 15))

    async def test_prefix_uses_earliest_shared_id_even_after_a_local_only_lead(self):
        client = CodexAppServerClient()
        client.native_details["t"] = {"messages": [{"id": "old"}, {"id": "a"}, {"id": "b"}]}
        older = {"messages": [{"id": "cmd"}, {"id": "disk", "aliases": ["a"]}, {"id": "b"}]}
        await client._link_native_prefix("t", older)
        self.assertEqual(older["historyCursor"], "native:a")
        unrelated = {"messages": [{"id": "cmd", "text": "same"}]}
        await client._link_native_prefix("t", unrelated)
        self.assertNotIn("historyCursor", unrelated)

    async def test_weak_hint_reads_only_matching_turn_and_skips_if_already_closed(self):
        server = BridgeServer.__new__(BridgeServer)
        client = server.codex = CodexAppServerClient()
        client.turn_paging_supported = False
        client.subscribed_threads.add("t")
        server._broadcast = mock.AsyncMock()
        server._publish_rollout_detail = mock.AsyncMock()
        server._queue_read = mock.Mock()
        started = {"threadId": "t", "turnId": "B"}
        client._track_status("turn/started", started)
        client.consume_native_event("turn/started", started)
        hint = {"threadId": "t", "status": {"type": "idle"}}
        await server._handle_codex_event("thread/status/changed", hint)
        server._broadcast.assert_not_awaited()
        client.request = mock.AsyncMock(return_value={"thread": {"id": "t", "turns": [
            {"id": "B", "status": "interrupted", "items": []}]}})
        self.assertEqual(server._queue_read.call_args.args[1], "native-final-t")
        verify = server._queue_read.call_args.args[2]
        await verify()
        await verify()
        client.request.assert_awaited_once_with("thread/read", {"threadId": "t", "includeTurns": True})
        self.assertEqual(client.thread_status["t"], "interrupted")
        self.assertNotIn("t", client._wire_turns)
        self.assertEqual(server._publish_rollout_detail.await_count, 1)

    async def test_old_commands_only_update_existing_rows(self):
        client = CodexAppServerClient()
        old = {"threadId": "t", "turnId": "A"}
        command = {"type": "commandExecution", "id": "cmd", "command": "echo"}
        client.consume_native_event("turn/started", old)
        client.consume_native_event("item/started", {**old, "item": command})
        client.consume_native_event("turn/completed", old)
        client.consume_native_event("turn/started", {"threadId": "t", "turnId": "B"})
        client.consume_native_event("item/completed", {**old, "item": {**command, "status": "completed"}})
        client.consume_native_event("item/completed", {**old, "item": {**command, "id": "unseen"}})
        row, = client.native_details["t"]["messages"]
        self.assertEqual((row["activityStatus"], row["turnState"]), ("completed", "completed"))
        self.assertEqual(client.native_details["t"]["activeTurnId"], "B")

    async def test_weak_status_and_late_active_read_preserve_terminal_text_and_status(self):
        client = CodexAppServerClient()
        client.turn_paging_supported = False
        client.subscribed_threads.add("t")

        def receive(method, **fields):
            params = {"threadId": "t", **fields}
            if client._track_status(method, params) is not False:
                return client.consume_native_event(method, params)

        receive("turn/started", turnId="B")
        receive("item/agentMessage/delta", turnId="B", itemId="m", delta="answer")
        receive("thread/status/changed", status={"type": "idle"})
        self.assertEqual(client.thread_status["t"], "active")
        self.assertEqual(client.native_details["t"]["activeTurnId"], "B")
        receive("item/started", turnId="A",
                item={"id": "old", "type": "commandExecution", "command": "old"})
        receive("turn/plan/updated", turnId="A", plan=[{"step": "old", "status": "inProgress"}])
        receive("turn/completed", turn={"id": "B", "status": "failed"})
        receive("thread/status/changed", status={"type": "idle"})
        self.assertEqual(client.thread_status["t"], "systemError")
        client.request = mock.AsyncMock(return_value={"thread": {
            "id": "t", "turns": [{"id": "B", "status": "inProgress", "items": []}]}})
        result = await client.native_thread_detail("t")
        self.assertEqual(result["status"], "systemError")
        self.assertEqual(result["completedTurnId"], "B")
        self.assertEqual([row["text"] for row in result["messages"]], ["answer"])
        self.assertEqual(client.thread_status["t"], "systemError")
        receive("turn/started", turnId="C")
        self.assertEqual(client.native_details["t"]["activeTurnId"], "C")

    async def test_cold_disk_keeps_the_tail_preview_while_native_is_slow(self):
        import threading

        server = BridgeServer.__new__(BridgeServer)
        server._ensure_sync_state()
        server.codex = CodexAppServerClient()
        server.codex.subscribed_threads.add("t")
        server._log_wire = mock.Mock()
        server._send_error = mock.AsyncMock()
        server._phone_thread_detail = lambda detail, **kwargs: dict(detail)
        released_disk = threading.Event()
        released_native = asyncio.Event()
        seen = []
        page = {"id": "t", "status": "idle", "updateMode": "latest", "messages": [
            {"id": "body", "role": "assistant", "text": "fixture", "timestamp": 1}]}

        def read(*args, **kwargs):
            if not released_disk.wait(3):
                raise AssertionError("tail preview was never delivered")
            return page

        async def native(*args, **kwargs):
            await released_native.wait()
            return page

        async def send(peer, packet):
            seen.append((packet["type"], bool(packet.get("page")), packet.get("id")))
            if packet.get("text"):
                released_disk.set()
            if packet.get("page"):
                released_native.set()

        server._send_json = send
        server.codex.native_thread_detail = native
        with mock.patch("pc.codex_client.read_rollout_thread_detail", side_effect=read), \
                mock.patch("pc.starly_bridge.recent_text_preview", return_value={"role": "assistant", "text": "tail"}):
            await asyncio.wait_for(server._send_codex_thread(
                object(), "t", "req", limit=15, text_history=True, first_preview=True), timeout=4)
        self.assertEqual(seen, [("codex_thread_preview", False, None),
                                ("codex_thread_preview", True, None),
                                ("codex_thread", False, "req")])
        server._send_error.assert_not_awaited()

    async def test_read_started_after_new_turn_must_not_restore_previous_terminal(self):
        client = CodexAppServerClient()
        client.turn_paging_supported = False
        client.subscribed_threads.add("t")
        client.request = mock.AsyncMock(return_value={"thread": {"id": "t", "status": "idle",
            "turns": [{"id": "A", "status": "completed", "items": []}]}})
        started = {"threadId": "t", "turn": {"id": "B", "status": "inProgress"}}
        client._track_status("turn/started", started)
        client.consume_native_event("turn/started", started)
        client.consume_native_event("item/agentMessage/delta", {
            "threadId": "t", "turnId": "B", "itemId": "stream", "delta": "visible"})
        detail = await client.native_thread_detail("t")
        self.assertEqual((detail["status"], detail["activeTurnId"]), ("active", "B"))
        self.assertEqual(detail["messages"][-1]["text"], "visible")
        client.request.return_value = {"thread": {"id": "t", "status": "idle",
            "turns": [{"id": "B", "status": "failed", "items": []}]}}
        connected = await client.native_thread_detail("t")
        self.assertEqual(connected["completedTurnId"], "B")
        self.assertEqual(connected["status"], "systemError")

    async def test_poll_waits_for_submitted_turn_instead_of_stale_terminal(self):
        from pc.codex_queue import CodexQueueItem

        server = BridgeServer.__new__(BridgeServer)
        server.codex = CodexAppServerClient()
        server._ensure_codex_queue_runtime()
        server.codex_queue_turns["t"] = "B"
        item = CodexQueueItem("request", "t", "fixture", state="running", delivery_mode="background")
        server.codex.thread_detail = mock.AsyncMock(side_effect=[
            {"status": "interrupted", "completedTurnId": "A"},
            {"status": "active", "activeTurnId": "B"},
            {"status": "idle", "completedTurnId": "A"},
            {"status": "systemError", "completedTurnId": "B"},
        ])

        async def poll_immediately(waiter, timeout):
            waiter.close()
            raise asyncio.TimeoutError

        with mock.patch("pc.starly_bridge.asyncio.wait_for", side_effect=poll_immediately):
            self.assertEqual(await server._await_codex_queue_terminal(item, {}), "failed")
        self.assertEqual(server.codex.thread_detail.await_count, 4)

    def test_wire_lifecycle_replay_cannot_resurrect_closed_turn_before_consumer(self):
        client = CodexAppServerClient()
        a = {"threadId": "t", "turn": {"id": "A", "status": "completed"}}
        client._track_status("turn/started", a)
        client._track_status("turn/completed", a)
        client._track_status("turn/started", {"threadId": "t", "turnId": "B"})
        self.assertIs(client._track_status("turn/started", a), False)
        self.assertIs(client._track_status("turn/completed", a), False)
        self.assertEqual(client._wire_turns["t"], "B")
        self.assertEqual(client.thread_status["t"], "active")

    async def test_last_rollout_page_links_to_native_prefix_without_touching_live_cache(self):
        client = CodexAppServerClient()
        client.subscribed_threads.add("t")
        turns = [{"id": f"t{i}", "status": "completed", "startedAt": 100 + i,
                  "items": [{"type": "agentMessage", "id": f"m{i}", "text": f"body {i}"}]}
                 for i in range(50)]
        full = {"id": "t", "status": "idle", "turns": turns}
        rows = client._normalize_thread_detail(full, cache=False)["messages"]

        async def read(method, params, **kwargs):
            if method == "thread/turns/list":
                return {"data": list(reversed(turns[-20:])), "nextCursor": "older"}
            self.assertEqual(method, "thread/read")
            return {"thread": full if params["includeTurns"] else {**full, "turns": []}}

        client.request = read
        for count in (20, 28, 45, 50):
            with self.subTest(count=count):
                recent = [dict(row) for row in rows[-count:]]
                recent[0].update(id="durable", aliases=[recent[0]["id"]])

                def disk(thread, metadata, cursor, limit, **kwargs):
                    end = next((i for i, row in enumerate(recent) if row["id"] == cursor), len(recent))
                    page = recent[max(0, end - limit):end]
                    return {"id": "t", "status": "idle", "messages": page, "hasMoreBefore": end > limit,
                            "historyCursor": f"rollout:{page[0]['id']}" if end > limit else "",
                            "updateMode": "older" if cursor else "latest"}

                with mock.patch("pc.codex_client.read_rollout_thread_detail", side_effect=disk):
                    page = await client.thread_detail("t", limit=15, text_history=True)
                    client.consume_native_event("turn/started", {"threadId": "t", "turnId": "new"})
                    client.thread_status["t"] = "active"
                    collected = [row["text"] for row in page["messages"]]
                    seen = set()
                    while page["hasMoreBefore"]:
                        cursor = page["historyCursor"]
                        self.assertNotIn(cursor, seen)
                        seen.add(cursor)
                        page = await client.thread_detail("t", cursor, 15, text_history=True)
                        self.assertEqual(page["updateMode"], "older")
                        self.assertTrue(page["messages"])
                        collected[:0] = [row["text"] for row in page["messages"]]
                    self.assertEqual(collected, [f"body {i}" for i in range(50)])
                    self.assertEqual(client.thread_status["t"], "active")
                    self.assertEqual(client.cached_native_detail("t")["activeTurnId"], "new")

    async def test_slow_native_preview_is_read_only_coalesced_and_fenced(self):
        server = BridgeServer.__new__(BridgeServer)
        server._ensure_sync_state()
        server.codex = CodexAppServerClient()
        server.codex.subscribed_threads.add("a")
        server._log_wire = mock.Mock()
        server._send_error = mock.AsyncMock()
        server._phone_thread_detail = lambda detail, **kwargs: dict(detail)
        released = asyncio.Event()
        previewed = asyncio.Event()
        page = {"id": "a", "status": "idle", "updateMode": "latest", "messages": [
            {"id": str(i), "role": "assistant", "text": str(i), "timestamp": i} for i in range(15)]}
        async def slow(*args, **kwargs):
            await released.wait()
            return {**page, "status": "active", "activeTurnId": "B"}
        server.codex.native_thread_detail = mock.AsyncMock(side_effect=slow)
        packets = []
        async def send(peer, packet):
            packets.append(packet)
            if len(packets) == 2:
                previewed.set()
        server._send_json = send
        async def read(name):
            await server._send_codex_thread(object(), "a", name, limit=15, text_history=True, first_preview=True)
        with mock.patch("pc.codex_client.read_rollout_thread_detail", return_value=page) as disk:
            jobs = [asyncio.create_task(read(name)) for name in ("one", "two")]
            await asyncio.wait_for(previewed.wait(), 2)
            self.assertEqual({p["previewFor"] for p in packets}, {"one", "two"})
            self.assertTrue(all(len(p["page"]["messages"]) == 15 and "id" not in p for p in packets))
            self.assertNotIn("a", server.codex.thread_status)
            released.set()
            await asyncio.gather(*jobs)
            self.assertEqual({p["id"] for p in packets[2:]}, {"one", "two"})
            self.assertTrue(all(p["thread"]["status"] == "active" for p in packets[2:]))
            self.assertEqual(disk.call_count, 1)
            self.assertFalse(server.page_previews)
            packets.clear()
            released.clear()
            last = asyncio.create_task(read("stale"))
            await asyncio.sleep(0)
            server.sync_revisions["a"] = 2
            await asyncio.sleep(0.43)
            released.set()
            await asyncio.wait_for(last, 2)
            self.assertEqual([p["type"] for p in packets], ["codex_thread"])
            server._send_error.assert_not_awaited()

    async def test_truncated_rollout_does_not_hide_native_history(self):
        c=CodexAppServerClient()
        c.turn_paging_supported=True
        c.subscribed_threads.add('t')
        def turn(idx):
            return {'id':'turn-'+str(idx),'status':'completed','startedAt':100+idx,'completedAt':101+idx,'items':[{'id':'m-'+str(idx),'type':'agentMessage','text':'body '+str(idx),'phase':'final_answer'}]}
        async def request(method,params=None,timeout=15):
            if method=='thread/read':return {'thread':{'id':'t','status':'idle','turns':[turn(i) for i in range(1,51)] if params['includeTurns'] else []}}
            assert method=='thread/turns/list'
            return {'data':[turn(i) for i in range(50,30,-1)],'nextCursor':'one'}
        c.request=request
        native_page=await c.native_thread_detail('t',limit=15,text_history=True)
        for count in (5, 15):
            rows = [dict(row) for row in native_page['messages'][-count:]]
            rows[0].update(id='durable', aliases=[rows[0]['id']])
            local = {'id':'t','status':'idle','messages':rows,'hasMoreBefore':False,'historyCursor':''}
            with mock.patch('pc.codex_client.read_rollout_thread_detail',return_value=local):
                page = await c.thread_detail('t',limit=15,text_history=True)
                all_text = []
                while True:
                    all_text[:0] = [r['text'] for r in page['messages']]
                    if not page['hasMoreBefore']:
                        break
                    self.assertEqual(len(page['messages']),15)
                    self.assertEqual(page['historyCursor'],f'native:m-{51-len(all_text)}')
                    self.assertLessEqual(len(all_text),50)
                    page = await c.thread_detail('t',page['historyCursor'],limit=15,text_history=True)
                self.assertEqual(all_text,[f'body {i}' for i in range(1,51)])

    async def test_previous_turn_cannot_finish_live_submission_or_append_late_text(self):
        from pc.codex_queue import CodexQueueItem
        s=BridgeServer.__new__(BridgeServer)
        c=s.codex=CodexAppServerClient()
        s._ensure_sync_state()
        s._broadcast=mock.AsyncMock()
        s._schedule_native_thread_push=mock.Mock()
        s._schedule_idle_writer_release=mock.Mock()
        s._wake_codex_queue_worker=mock.Mock()
        s.pending_desktop_open=set()
        item=CodexQueueItem('q','demo','offline',state='running',delivery_mode='background')
        s.codex_queue=mock.Mock()
        s.codex_queue.next_for_thread.return_value=item
        s.codex_native_queue=mock.Mock()
        s.native_daemon_guard=mock.Mock()
        s._ensure_codex_queue_runtime()
        async def ev(m,**extra):
            params={'threadId':'demo',**extra}
            c._track_status(m,params)
            await s._handle_codex_event(m,params)
        await ev('turn/started',turn={'id':'B','status':'inProgress'})
        await ev('item/agentMessage/delta',turnId='B',itemId='mB',delta='active')
        await ev('turn/completed',turn={'id':'A','status':'completed'})
        self.assertEqual(c.thread_status['demo'], 'active')
        self.assertEqual(c.cached_native_detail('demo')['activeTurnId'], 'B')
        self.assertEqual([e.args[0]['event'] for e in s._broadcast.await_args_list], ['turn/started'])
        self.assertNotIn('demo', s.codex_queue_terminal_results)
        s.codex_queue_turns['demo'] = 'B'
        s.rollout_states = {}
        s._schedule_codex_refresh = mock.AsyncMock()
        for event in ('task_complete', 'turn_aborted'):
            await s._publish_rollout_detail('demo', {
                'id': 'demo', 'rolloutEvent': event, 'completedTurnId': 'A',
                'status': 'idle' if event == 'task_complete' else 'interrupted',
                'messages': [], 'activities': [], 'updatedAt': 100,
            })
        await ev('thread/status/changed', turnId='A', status={'type': 'idle'})
        self.assertEqual(c.thread_status['demo'], 'active')
        self.assertEqual(c.cached_native_detail('demo')['activeTurnId'], 'B')
        self.assertEqual(s._broadcast.await_count, 1)
        s._signal_codex_queue_terminal('demo', 'completed', 'A')
        s._signal_codex_queue_terminal('demo', 'completed')
        self.assertNotIn('demo', s.codex_queue_terminal_results)
        await ev('item/completed', turnId='B', item={'id':'mB','type':'agentMessage','text':'final'})
        await ev('item/agentMessage/delta', turnId='B', itemId='mB', delta='1')
        await ev('turn/completed', turn={'id':'B','status':'completed'})
        await ev('item/agentMessage/delta', turnId='B', itemId='mB', delta='2')
        self.assertEqual(c.cached_native_detail('demo')['messages'][-1]['text'], 'final')
        self.assertEqual(s.codex_queue_terminal_results['demo'], 'completed')

    async def test_decoded_requests_never_need_a_second_parse(self):
        server = BridgeServer.__new__(BridgeServer)
        server._handle_message = mock.AsyncMock()
        server.gateway_client = mock.Mock()
        server.connections = set()
        server.config = mock.Mock(revoked_phone_ids=[])
        phone = GatewayRelayConnection(server.gateway_client, "a")
        server.gateway_connections = {"a": phone}
        payload = {"type": "codex_image_chunk", "id": "image", "data": "x" * 262144}
        raw = json.dumps(payload)
        with mock.patch("json.loads", wraps=json.loads) as decode:
            packet = server._decode_request(raw)
            self.assertEqual(server._wire_request_identity(packet), (payload["type"], payload["id"]))
            await server._dispatch_message(object(), packet)
            self.assertIs(server._handle_message.await_args.args[1], packet)
            self.assertEqual(decode.call_count, 1)
            with mock.patch("json.dumps", side_effect=AssertionError("reencoded gateway input")):
                await server._handle_gateway_payload(payload, "a")
            self.assertIs(server._handle_message.await_args.args[1], payload)
            self.assertEqual(decode.call_count, 1)
        self.assertEqual(server._handle_message.await_count, 2)

    async def test_relay_fast_path_keeps_bulk_admission_stream_order_and_target(self):
        server = BridgeServer.__new__(BridgeServer)
        server._log_wire = mock.Mock()
        server._record_sync_timing = mock.Mock()
        client = mock.Mock(send_payload=mock.AsyncMock(return_value=400),
                           wait_for_send_window=mock.AsyncMock())
        peer = GatewayRelayConnection(client, "phone")
        bulk = {"type": "codex_resource_chunk", "data": "a" * 262144}
        stream = BroadcastStream()
        with mock.patch("json.dumps", side_effect=AssertionError("redundant encoding")):
            await server._send_json(peer, bulk)
            await stream.send(peer, {"type": "codex_event", "event": "turn/completed"})
        client.wait_for_send_window.assert_awaited_once()
        first, second = client.send_payload.await_args_list
        self.assertIs(first.args[0], bulk)
        self.assertEqual(second.args[0]["syncStreamSeq"], 1)
        self.assertEqual(first.args[2], second.args[2], "relay target changed")
        self.assertEqual(second.args[2], "phone")
        self.assertNotEqual(first.args[1], second.args[1])
        self.assertEqual(server._record_sync_timing.call_args.args[2], 400)

    async def test_broadcast_timeout_closes_only_affected_lan_session_and_allows_resubscribe(self):
        bridge = BridgeServer.__new__(BridgeServer)
        bridge.config = mock.Mock(token="fixture", revoked_phone_ids=[], gateway_device_id="")
        bridge._is_allowed_address = lambda addr: addr == "127.0.0.1"
        bridge._log_wire = mock.Mock()
        bridge._record_sync_timing = mock.Mock()
        bridge._queue_read = mock.Mock()
        bridge.event_queue = mock.Mock()
        bridge.connections = set()
        bridge._ensure_sync_state()
        async with websockets.serve(bridge._handle_client, "127.0.0.1", 0) as listener:
            url = f"ws://127.0.0.1:{listener.sockets[0].getsockname()[1]}/?token=fixture"
            async with websockets.connect(url, proxy=None) as first:
                self.assertEqual(json.loads(await first.recv())["type"], "hello")
                broken = next(iter(bridge.connections))
                bridge.connection_watches[broken] = "example"
                async with websockets.connect(url, proxy=None) as healthy:
                    self.assertEqual(json.loads(await healthy.recv())["type"], "hello")
                    with mock.patch.object(broken, "send", side_effect=asyncio.TimeoutError):
                        await bridge._broadcast({"type": "codex_event", "event": "turn/started"})
                        self.assertEqual(json.loads(await asyncio.wait_for(healthy.recv(), 2))["syncStreamSeq"], 1)
                        await asyncio.wait_for(first.wait_closed(), 2)
                    self.assertEqual(first.close_code, 1011)
                    async with websockets.connect(url, proxy=None) as fresh:
                        self.assertEqual(json.loads(await fresh.recv())["type"], "hello")
                        await bridge._broadcast({"type": "codex_event", "event": "turn/completed"})
                        self.assertEqual(json.loads(await asyncio.wait_for(fresh.recv(), 2))["syncStreamSeq"], 1)
                        self.assertEqual(json.loads(await asyncio.wait_for(healthy.recv(), 2))["syncStreamSeq"], 2)
        self.assertFalse(bridge.connections)
        self.assertFalse(bridge.connection_watches)
        self.assertFalse(bridge.lan_phone_connections)
        self.assertFalse(bridge.sync_streams)

    async def test_list_in_flight_cannot_relabel_newer_rollout_with_old_data(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        server._ensure_sync_state()
        client = server.codex = CodexAppServerClient()
        fresh = {"id": "task", "title": "Recent", "preview": "Done", "updatedAt": 200,
                 "status": "idle", "statusSource": "local-history",
                 "statusObservedAt": 201, "statusEvent": "task_complete"}
        old = {"id": "task", "name": "Earlier", "preview": "Working", "updatedAt": 100,
               "status": {"type": "active"}}

        async def slow_list(archived):
            # A rollout publication lands between thread/list and its reply.
            server.sync_revisions["task"] = 2
            client.thread_status["task"] = "idle"
            client.thread_metadata["task"] = dict(fresh)
            return {"data": [old]}

        client._list_threads = slow_list
        snapshot = await server._read_codex_snapshot(False)
        self.assertEqual(snapshot["threads"][0]["revision"], 2)
        fallback = client._make_fast_snapshot({"data": [{**old, "archived": True}]}, "local-db")
        self.assertTrue(fallback["threads"][0]["archived"])
        for item in (snapshot["threads"][0], fallback["threads"][0], client.thread_metadata["task"]):
            self.assertEqual({k: item.get(k) for k in fresh}, fresh)
        newer = client._make_fast_snapshot({"data": [{**old, "updatedAt": 250, "name": "Renamed"}]}, "app-server")
        self.assertEqual(newer["threads"][0]["title"], "Renamed")
        self.assertNotIn("statusEvent", newer["threads"][0])

    async def test_catalog_refresh_updates_cached_views_without_restamping_tasks(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        server.codex = CodexAppServerClient()
        server.codex._list_threads = mock.AsyncMock(return_value={"data": []})
        server._broadcast = mock.AsyncMock()
        original = await server._read_codex_snapshot(True)
        before = dict(server.codex_snapshot_cache)
        catalog = {"section": "catalog", "threads": [], "quotaUpdated": True, "quota": {"remainingPercent": 23},
                   "modelsUpdated": False, "models": [{"id": "not-available"}]}
        server.codex.refresh_catalog = mock.AsyncMock(return_value=catalog)
        await server._refresh_catalog()
        sent = server._broadcast.await_args.args[0]
        self.assertEqual(sent.get("syncSession"), server.sync_session)
        self.assertGreater(sent["catalogSequence"], original["catalogSequence"])
        for archived in (True, False):
            stamp, view = server.codex_snapshot_cache[archived]
            self.assertEqual(stamp, before[archived][0])
            self.assertNotIn("section", view)
            self.assertEqual(view["listSequence"], original["listSequence"])
            self.assertEqual(view["catalogSequence"], sent["catalogSequence"])
            self.assertEqual(view["quota"], catalog["quota"])
            self.assertTrue(view["quotaUpdated"])
            self.assertNotEqual(view["models"], catalog["models"])
        self.assertNotEqual(original["quota"], catalog["quota"], "a frame already being sent is immutable")

    def test_readonly_task_catalog_preserves_title_recency_and_archive_scope(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state_5.sqlite"
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE threads (id, cwd, updated_at, archived, name, title, preview, "
                           "updated_at_ms, source, thread_source)")
                rows = [
                    ("10000000-0000-0000-0000-000000000001", "project", 10, 0, "desktop name",
                     "fallback title", "preview", 11000, "vscode", "user"),
                    ("10000000-0000-0000-0000-000000000002", "project", 7, 1, None,
                     "archived title", "", None, "vscode", "user"),
                    ("10000000-0000-0000-0000-000000000003", "project", 20, 0, "subagent",
                     "", "", None, '{"subagent":{}}', "subagent"),
                ]
                db.executemany("INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
            db.close()
            original = path.read_bytes()
            current = read_local_task_list(False, path)["data"]
            archived = read_local_task_list(True, path)["data"]
            self.assertEqual([(row["name"], row["updatedAt"], row["status"]) for row in current],
                             [("desktop name", 11, "notLoaded")])
            self.assertEqual([row["name"] for row in archived], ["desktop name", "archived title"])
            self.assertEqual(path.read_bytes(), original)

    async def test_timed_out_list_returns_local_data_before_safe_background_recovery(self) -> None:
        client = CodexAppServerClient()
        client.thread_status["desktop-owned"] = "active"
        client.thread_metadata["desktop-owned"] = {"status": "active", "updatedAt": 12,
                                                   "statusSource": "local-history", "statusObservedAt": 12}
        release = asyncio.Event()
        recovery_started = asyncio.Event()
        async def restart():
            recovery_started.set()
            await release.wait()
        client.stop = mock.AsyncMock(side_effect=restart)
        initial_read = asyncio.Event()
        async def list_threads(_archived):
            if not initial_read.is_set():
                initial_read.set()
                await asyncio.Future()
            return {"data": []}
        client._list_threads = mock.AsyncMock(side_effect=list_threads)
        client.event_callback = mock.AsyncMock()
        with mock.patch("pc.codex_client.read_local_task_list",
                        return_value={"data": [{"id": "desktop-owned", "updatedAt": 11,
                                                "status": "notLoaded"}]}), \
                mock.patch("pc.codex_client.FAST_LIST_TIMEOUT_SECONDS", 0.04):
            fallback = await asyncio.wait_for(client.fast_snapshot(), timeout=0.3)
            await asyncio.wait_for(recovery_started.wait(), timeout=0.3)
            self.assertEqual(fallback["listSource"], "local-db")
            self.assertEqual(fallback["threads"][0]["status"], "active")
            self.assertTrue(fallback["available"])
            self.assertFalse(client.list_recovery_task.done())
            release.set()
            await client.wait_for_list_recovery()
        client.stop.assert_awaited_once()
        client.event_callback.assert_awaited_once_with("codex/listReaderRecovered", {})

    async def test_recovery_does_not_stop_owned_or_uncertain_writer(self) -> None:
        for reason in ("owned", "uncertain", "approval", "writer-lock", "pending"):
            with self.subTest(reason=reason):
                client = CodexAppServerClient()
                client.stop = mock.AsyncMock()
                if reason == "owned":
                    client.owned_threads.add("bridge-owned")
                    client.thread_status["bridge-owned"] = "active"
                elif reason == "uncertain":
                    client.writer_state_uncertain = True
                elif reason == "approval":
                    client.approval_requests["active"] = (1, "approval", {})
                elif reason == "writer-lock":
                    await client.writer_operation_lock.acquire()
                else:
                    client.pending[1] = asyncio.get_running_loop().create_future()
                client._list_threads = mock.AsyncMock(side_effect=TimeoutError())
                with mock.patch("pc.codex_client.read_local_task_list", return_value={"data": []}):
                    self.assertEqual((await client.fast_snapshot())["listSource"], "local-db")
                    await client.wait_for_list_recovery()
                client.stop.assert_not_awaited()

    async def test_missing_catalog_returns_unavailable_without_faking_empty_success(self) -> None:
        client = CodexAppServerClient()
        client.writer_state_uncertain = True
        client._list_threads = mock.AsyncMock(side_effect=TimeoutError())
        with mock.patch("pc.codex_client.read_local_task_list", side_effect=OSError()):
            failed = await client.fast_snapshot()
            await client.wait_for_list_recovery()
        self.assertFalse(failed["available"])
        self.assertIn("超时", failed["error"])

    async def test_fast_list_paginates_without_optional_endpoints(self) -> None:
        client = CodexAppServerClient()
        calls = []
        async def request(method, params=None, timeout=15):
            self.assertEqual(method, "thread/list")
            calls.append(params)
            if not params.get("cursor"):
                return {"data": [{"id": "first", "status": "idle"}], "nextCursor": "page-2"}
            return {"data": [{"id": "older", "status": "idle"}], "nextCursor": None}
        client.request = request
        client._reconcile_snapshot_thread_statuses = mock.AsyncMock()
        result = await asyncio.wait_for(client.fast_snapshot(), timeout=0.1)
        self.assertEqual([value["id"] for value in result["threads"]], ["first", "older"])
        self.assertTrue(calls[0]["useStateDbOnly"])
        self.assertEqual(calls[0]["sortKey"], "updated_at")
        self.assertFalse(result["quotaUpdated"])
        client._reconcile_snapshot_thread_statuses.assert_not_awaited()

    async def test_bad_task_pages_fall_back_without_claiming_an_empty_success(self) -> None:
        for bad in (None, {"data": [None]}, {"data": [{"id": ""}]},
                    {"data": [{"id": "a"}, 2]}, {"data": [{"id": "a", "updatedAt": {}}]}):
            with self.subTest(bad=bad):
                client = CodexAppServerClient()
                client.request = mock.AsyncMock(return_value=bad)
                client.stop = mock.AsyncMock()
                with mock.patch("pc.codex_client.read_local_task_list",
                                return_value={"data": [{"id": "saved", "status": "idle"}]}):
                    result = await client.fast_snapshot()
                self.assertEqual([task["id"] for task in result["threads"]], ["saved"])
                self.assertEqual(result["listSource"], "local-db")
                client.stop.assert_not_awaited()

    async def test_malformed_optional_catalog_cannot_block_tasks_or_local_fallback(self) -> None:
        for rate in ({"rateLimits": {"primary": {"usedPercent": "unknown"}}},
                     {"rateLimitResetCredits": {"credits": 7}}, ["bad"]):
            client = CodexAppServerClient()
            client.request = mock.AsyncMock(return_value={"data": [{"id": "current"}]})
            client.catalog_cache["account/rateLimits/read"] = (0, rate)
            client.catalog_cache["model/list"] = (0, {"data": [{"id": "good"}]})
            with mock.patch("pc.codex_client.read_local_task_list", return_value={"data": [{"id":"local"}]}):
                live = await client.fast_snapshot()
                fallback = await client._local_task_snapshot(False, "not available")
            for result, expected in ((live, "current"), (fallback, "local")):
                self.assertTrue(result["available"])
                self.assertEqual(result["threads"][0]["id"], expected)
                self.assertFalse(result["quotaUpdated"])
                self.assertEqual(result["models"], [{"id": "good"}])
                self.assertTrue(result["modelsUpdated"])

    async def test_state_database_option_falls_back_for_old_codex(self) -> None:
        client = CodexAppServerClient()
        calls = []
        async def request(method, params=None, timeout=15):
            calls.append(dict(params))
            if params.get("useStateDbOnly"):
                raise RuntimeError("unknown field useStateDbOnly")
            return {"data": []}
        client.request = request
        self.assertTrue((await client.fast_snapshot())["available"])
        self.assertEqual(len(calls), 2)
        self.assertNotIn("useStateDbOnly", calls[1])

    async def test_native_stream_does_not_read_history_per_delta(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        server.codex = CodexAppServerClient()
        server.codex.thread_metadata["thread"] = {"title": "test", "cwd": ""}
        server.rollout_states = {}
        server.codex_native_debounce = {}
        server.pending_desktop_open = set()
        server._schedule_codex_refresh = mock.AsyncMock()
        server.codex.native_thread_detail = mock.AsyncMock(side_effect=AssertionError("full read"))
        pushes = []
        server._broadcast = mock.AsyncMock(side_effect=lambda value: pushes.append(value))
        await server._handle_codex_event("turn/started", {
            "threadId": "thread", "turn": {"id": "turn", "status": "inProgress"},
        })
        for index in range(18):
            await server._handle_codex_event("item/agentMessage/delta", {
                "threadId": "thread", "turnId": "turn", "itemId": "message", "delta": str(index),
            })
            await asyncio.sleep(0.01)
        # Sustained input must produce pushes before the stream ends.
        self.assertTrue(any(value.get("type") == "codex_thread" for value in pushes))
        await asyncio.sleep(0.1)
        details = [value["thread"] for value in pushes if value.get("type") == "codex_thread"]
        self.assertEqual(details[-1]["messages"][0]["text"], "".join(map(str, range(18))))
        server.codex.native_thread_detail.assert_not_awaited()
        self.assertGreater(details[-1]["revision"], 0)

    async def test_delayed_native_read_cannot_erase_newer_delta(self) -> None:
        client = CodexAppServerClient()
        client.consume_native_event("turn/started", {"threadId": "thread", "turn": {"id": "turn"}})
        async def request(method, *args, **kwargs):
            if method == "thread/turns/list":
                return {"data": [], "nextCursor": None}
            client.consume_native_event("item/agentMessage/delta", {
                "threadId": "thread", "itemId": "message", "turnId": "turn", "delta": "new text",
            })
            return {"thread": {"id": "thread", "status": "idle", "turns": []}}
        client.request = request
        detail = await client.native_thread_detail("thread")
        self.assertEqual(detail["status"], "active")
        self.assertEqual(detail["messages"][0]["text"], "new text")

    async def test_slow_read_does_not_delay_stop_command(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        release = asyncio.Event()
        read_started = asyncio.Event()
        handled = []
        async def handle(connection, value):
            if value["type"] == "codex_thread_request":
                read_started.set()
                await release.wait()
            handled.append(value["type"])
        server._handle_message = handle
        await server._dispatch_message(object(), json.dumps({"type": "codex_thread_request", "id": "read"}))
        await read_started.wait()
        await asyncio.wait_for(server._dispatch_message(object(), json.dumps({"type": "codex_interrupt"})), .1)
        self.assertEqual(handled, ["codex_interrupt"])
        release.set()
        await server.read_dispatcher.queue.join()
        await server.read_dispatcher.close()

    async def test_lan_open_gets_body_and_stream_before_list_and_image_finish(self):
        bridge = BridgeServer.__new__(BridgeServer)
        bridge.config = mock.Mock(token="fixture", revoked_phone_ids=[], gateway_device_id="")
        bridge._is_allowed_address = lambda addr: addr == "127.0.0.1"
        bridge._log_wire = mock.Mock()
        bridge.event_queue = mock.Mock()
        bridge.connections = set()
        bridge._ensure_sync_state()
        bridge.codex = mock.Mock()
        bridge.codex.thread_detail = mock.AsyncMock(return_value={
            "id": "demo", "status": "active", "messages": [{"id": "msg", "role": "assistant", "text": "first"}]})
        release = asyncio.Event()
        started = [asyncio.Event() for _ in range(3)]

        def held(index):
            async def send(peer, *args, **kwargs):
                started[index].set()
                await release.wait()
                await bridge._send_json(peer, {"type": "fixture", "part": index})
            return send

        bridge._send_codex_snapshot = held(0)
        bridge._send_codex_queue_snapshot = held(1)
        bridge._send_codex_resource = held(2)
        async with websockets.serve(bridge._handle_client, "127.0.0.1", 0) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/?token=fixture"
            async with websockets.connect(url, proxy=None) as client:
                async def receive():
                    return json.loads(await asyncio.wait_for(client.recv(), 3))

                try:
                    self.assertEqual((await receive())["readLanes"], 1)
                    await client.send(json.dumps({"type": "codex_watch", "threadId": "demo"}))
                    await client.send(json.dumps({"type": "codex_resource_request",
                                                  "resourceId": "img", "id": "thumb"}))
                    await asyncio.wait_for(asyncio.gather(*(s.wait() for s in started)), 3)
                    await client.send(json.dumps({"type": "codex_thread_request", "threadId": "demo",
                                                  "id": "body", "historyMode": "text"}))
                    page = await receive()
                    self.assertEqual(page["id"], "body")
                    self.assertEqual(page["thread"]["messages"][0]["text"], "first")
                    await bridge._broadcast({"type": "codex_thread", "thread": {"id": "demo",
                        "updateMode": "delta", "messages": [{"id": "msg", "text": "first plus live"}]}})
                    delta = (await receive())["thread"]
                    self.assertEqual(delta["messages"][0]["text"], "first plus live")
                    self.assertGreater(delta["contentSequence"], page["thread"]["contentSequence"])
                    release.set()
                    self.assertCountEqual([(await receive())["part"] for _ in started], range(3))
                    bridge.codex.thread_detail.assert_awaited_once()
                finally:
                    release.set()
                    for attr in ("overview_dispatcher", "resource_dispatcher", "read_dispatcher"):
                        pool = getattr(bridge, attr, None)
                        if pool is not None:
                            await pool.close()

    async def test_blocked_pages_and_overview_cannot_starve_each_other(self):
        for busy, count, other in (
            ("codex_thread_request", 3, ("codex_metrics_request", "codex_snapshot_request",
                                         "codex_queue_snapshot_request")),
            ("codex_snapshot_request", 2, ("codex_thread_request",)),
        ):
            server = BridgeServer.__new__(BridgeServer)
            full, release, ready = asyncio.Event(), asyncio.Event(), asyncio.Event()
            started, seen = [], []
            peer = object()

            async def handle(_, request):
                if request["type"] == busy:
                    started.append(request["id"])
                    if len(started) == count:
                        full.set()
                    await release.wait()
                else:
                    seen.append(request["type"])
                    if len(seen) == len(other):
                        ready.set()

            server._handle_message = handle
            for i in range(count):
                await server._dispatch_message(peer, {"type": busy, "id": str(i)})
            await asyncio.wait_for(full.wait(), 1)
            for name in other:
                await server._dispatch_message(peer, {"type": name, "id": "view"})
            try:
                await asyncio.wait_for(ready.wait(), 1)
                self.assertCountEqual(seen, other)
                self.assertEqual(len(started), count)
            finally:
                release.set()
                for pool in (server.read_dispatcher, server.overview_dispatcher):
                    await asyncio.wait_for(pool.queue.join(), 1)
                    await pool.close()
                    self.assertFalse(pool.keys)

    async def test_slow_image_receivers_cannot_starve_thread_reads(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        gate, ready, page = asyncio.Event(), asyncio.Event(), asyncio.Event()
        active = 0
        async def handle(_peer, packet):
            nonlocal active
            if packet["type"] == "codex_thread_request":
                page.set()
                return
            active += 1
            if active == 2:
                ready.set()
            await gate.wait()
        server._handle_message = handle
        for i in range(5):
            await server._dispatch_message(object(), json.dumps({"type": "codex_resource_request", "id": str(i)}))
        self.addAsyncCleanup(server.resource_dispatcher.close)
        await asyncio.wait_for(ready.wait(), 1)
        await server._dispatch_message(object(), json.dumps({"type": "codex_thread_request", "id": "text"}))
        self.addAsyncCleanup(server.read_dispatcher.close)
        await asyncio.wait_for(page.wait(), 1)
        self.assertEqual(active, 2)
        gate.set()
        await asyncio.wait_for(server.resource_dispatcher.queue.join(), 1)
        self.assertEqual(active, 5)

    async def test_resource_cancel_releases_busy_and_queued_slots_on_this_phone_only(self):
        server = BridgeServer.__new__(BridgeServer)
        server._log_wire = mock.Mock()
        server._send_error = mock.AsyncMock()
        first, second = object(), object()
        server.connections = {first, second}
        started, stopped = [], []
        busy, new, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def read(peer, _resource, request_id, *args, **kwargs):
            started.append((peer, request_id))
            if len(started) == 2:
                busy.set()
            if request_id == "visible":
                new.set()
                return
            try:
                await release.wait()
            except asyncio.CancelledError:
                stopped.append((peer, request_id))
                raise

        server._send_codex_resource = read
        for peer, ident in ((first, "same"), (second, "same"), (first, "queued"), (second, "visible")):
            await server._dispatch_message(peer, {"type": "codex_resource_request",
                                                   "resourceId": "pic", "id": ident})
        self.addAsyncCleanup(server.resource_dispatcher.close)
        await asyncio.wait_for(busy.wait(), 1)
        await server._dispatch_message(first, {"type": "codex_thread_read_cancel", "originalRequestId": "same"})
        for ident in ("queued", "same", "same"):
            await server._dispatch_message(first, {"type": "codex_resource_read_cancel", "originalRequestId": ident})
        await asyncio.wait_for(new.wait(), 1)
        self.assertEqual(stopped, [(first, "same")])
        self.assertNotIn((first, "queued"), started)
        release.set()
        await asyncio.wait_for(server.resource_dispatcher.queue.join(), 1)
        self.assertFalse(server.resource_dispatcher.keys)
        server._send_error.assert_not_called()

    async def test_disconnect_retires_image_reads_even_when_blocked_on_gateway_ack(self):
        server = BridgeServer.__new__(BridgeServer)
        server._log_wire = mock.Mock()
        server._send_error = mock.AsyncMock()
        stalled = asyncio.Event()
        async def wait_window():
            stalled.set()
            await asyncio.Event().wait()
        relay = GatewayRelayConnection(mock.Mock(wait_for_send_window=wait_window), "first")
        server.connections = {relay}
        async def send(peer, resource, request_id, *args, **kwargs):
            await server._send_resource_bytes(peer, resource, request_id, b"A" * 524288,
                                              "image.png", "image/png", True)
        server._send_codex_resource = send
        for i in range(4):
            await server._dispatch_message(relay, {"type": "codex_resource_request",
                                                   "resourceId": "pic", "id": str(i)})
        self.addAsyncCleanup(server.resource_dispatcher.close)
        await asyncio.wait_for(stalled.wait(), 1)
        server._forget_phone_connection(relay)
        await asyncio.wait_for(server.resource_dispatcher.queue.join(), 1)
        self.assertFalse(server.resource_dispatcher.keys)
        relay.client.send_payload.assert_not_called()
        server._send_error.assert_not_called()

    async def test_recent_summary_and_page_overlap_and_retire_on_read_error(self):
        for failing in ("", "thread/read", "thread/turns/list"):
            client = CodexAppServerClient()
            starts, pending = set(), set()
            both = asyncio.Event()

            async def request(method, params=None, timeout=15):
                self.assertEqual(params["threadId"], "t")
                starts.add(method)
                pending.add(method)
                if len(starts) == 2:
                    both.set()
                try:
                    await both.wait()
                    if method == failing:
                        raise TimeoutError("fixture")
                    if failing:
                        await asyncio.Event().wait()
                    return {"data": []} if method.endswith("list") else {"thread": {"id": "t"}}
                finally:
                    pending.remove(method)

            client.request = request
            read = asyncio.wait_for(client.native_thread_detail("t"), 1)
            if failing:
                with self.assertRaisesRegex(TimeoutError, "fixture"):
                    await read
            else:
                self.assertEqual((await read)["id"], "t")
            self.assertEqual(starts, {"thread/read", "thread/turns/list"})
            self.assertFalse(pending)

    async def test_native_history_uses_recent_turn_page_when_supported(self) -> None:
        client = CodexAppServerClient()
        calls = []
        async def request(method, params=None, timeout=15):
            calls.append((method, params))
            if method == "thread/read":
                self.assertFalse(params["includeTurns"])
                return {"thread": {"id": "thread", "status": "idle"}}
            return {"data": [{"id": "turn", "status": "completed", "startedAt": 1,
                              "items": [{"id": "msg", "type": "agentMessage", "text": "recent"}]}],
                    "nextCursor": "older"}
        client.request = request
        detail = await client.native_thread_detail("thread")
        self.assertEqual(detail["messages"][0]["text"], "recent")
        self.assertTrue(detail["hasMoreBefore"])
        self.assertEqual([method for method, _ in calls], ["thread/read", "thread/turns/list"])

    async def test_native_history_falls_back_when_turn_paging_is_unsupported(self) -> None:
        client = CodexAppServerClient()
        async def request(method, params=None, timeout=15):
            if method == "thread/turns/list":
                raise RuntimeError("method not found")
            return {"thread": {"id": "thread", "status": "idle", "turns": []}}
        client.request = request
        self.assertEqual((await client.native_thread_detail("thread"))["status"], "idle")
        self.assertFalse(client.turn_paging_supported)

    async def test_read_queue_is_bounded(self) -> None:
        dispatcher = ReadDispatcher(workers=1, capacity=2)
        release = asyncio.Event()
        self.assertTrue(dispatcher.submit("first", release.wait))
        self.assertTrue(dispatcher.submit("second", release.wait))
        self.assertFalse(dispatcher.submit("third", release.wait))
        self.assertTrue(dispatcher.submit("first", release.wait))
        await dispatcher.close()

    async def test_cancel_frees_pending_slot_and_worker_survives(self):
        dispatcher = ReadDispatcher(workers=1, capacity=2)
        self.addAsyncCleanup(dispatcher.close)
        entered, release = asyncio.Event(), asyncio.Event()
        async def waiting():
            entered.set()
            await release.wait()
        self.assertTrue(dispatcher.submit("busy", waiting))
        await entered.wait()
        dropped, kept = mock.AsyncMock(), mock.AsyncMock()
        dispatcher.submit("unused", dropped)
        dispatcher.submit("kept", kept)
        self.assertTrue(dispatcher.cancel("unused"))
        self.assertFalse(dispatcher.cancel("unused"))
        self.assertTrue(dispatcher.submit("new", kept))
        self.assertTrue(dispatcher.cancel("busy"))
        await asyncio.wait_for(dispatcher.queue.join(), 1)
        dropped.assert_not_awaited()
        self.assertEqual(kept.await_count, 2)
        self.assertFalse(dispatcher.keys)

    async def test_read_cancel_cannot_affect_other_phone_or_shared_history(self):
        server = BridgeServer.__new__(BridgeServer)
        server._ensure_sync_state()
        server._log_wire = mock.Mock()
        server._send_json = mock.AsyncMock()
        server._send_error = mock.AsyncMock()
        server._phone_thread_detail = lambda x, **_: x
        first, second = object(), object()
        server.connections = {first, second}
        entered, release = asyncio.Event(), asyncio.Event()
        async def read(*args):
            entered.set()
            await release.wait()
            return {"id": "a", "messages": [], "updateMode": "latest"}
        server.codex = mock.Mock(thread_detail=mock.AsyncMock(side_effect=read))
        wire = json.dumps({"type": "codex_thread_request", "threadId": "a", "id": "same"})
        await server._dispatch_message(first, wire)
        self.addAsyncCleanup(server.read_dispatcher.close)
        await server._dispatch_message(second, wire)
        await asyncio.wait_for(entered.wait(), 1)
        await server._dispatch_message(first, json.dumps({
            "type": "codex_thread_read_cancel", "originalRequestId": "same"}))
        release.set()
        await asyncio.wait_for(server.read_dispatcher.queue.join(), 1)
        server.codex.thread_detail.assert_awaited_once()
        server._send_error.assert_not_called()
        server._send_json.assert_awaited_once()
        self.assertIs(server._send_json.await_args.args[0], second)
        self.assertFalse(server.page_reads)

    async def test_disconnect_keeps_non_cancellable_work_and_other_peer_fifo(self):
        dispatcher = ReadDispatcher(workers=1, capacity=4)
        self.addAsyncCleanup(dispatcher.close)
        entered, release = asyncio.Event(), asyncio.Event()
        seen = []

        async def busy():
            entered.set()
            await release.wait()
            seen.append("active")

        async def record(key):
            seen.append(key)

        dispatcher.submit("1:protected", busy, cancellable=False)
        await asyncio.wait_for(entered.wait(), 1)
        for key in ("1:old", "11:other", "1:keep", "1:unused"):
            self.assertTrue(dispatcher.submit(key, lambda k=key: record(k), cancellable=key != "1:keep"))
        self.assertEqual(dispatcher.cancel_prefix(""), 0)
        self.assertEqual(dispatcher.cancel_prefix("1:"), 2)
        self.assertEqual(dispatcher.cancel_prefix("1:"), 0)
        self.assertTrue(dispatcher.submit("11:new", lambda: record("11:new")))
        release.set()
        await asyncio.wait_for(dispatcher.queue.join(), 1)
        self.assertEqual(seen, ["active", "11:other", "1:keep", "11:new"])
        self.assertFalse(dispatcher.keys)

    async def test_resource_worker_slot_survives_cancellation_until_io_finishes(self):
        entered, release, next_started = asyncio.Event(), asyncio.Event(), asyncio.Event()
        dispatcher = ReadDispatcher(workers=1)
        self.addAsyncCleanup(dispatcher.close)
        replies = []

        async def disk(*_args):
            entered.set()
            await release.wait()
            return b"stale"

        async def read():
            replies.append(await BridgeServer._resource_work(bytes))

        with mock.patch("pc.starly_bridge.asyncio.to_thread", side_effect=disk):
            dispatcher.submit("phone:original", read)
            dispatcher.submit("phone:next", mock.AsyncMock(side_effect=next_started.set))
            await asyncio.wait_for(entered.wait(), 1)
            self.assertEqual(dispatcher.cancel_prefix("phone:o"), 1)
            self.assertFalse(dispatcher.cancel("phone:original"))
            await asyncio.sleep(0)
            self.assertFalse(next_started.is_set())
            release.set()
            await asyncio.wait_for(dispatcher.queue.join(), 1)
        self.assertTrue(next_started.is_set())
        self.assertFalse(replies)

    async def test_only_current_relay_can_cancel_its_webrtc_read(self):
        server = BridgeServer.__new__(BridgeServer)
        server._log_wire = mock.Mock()
        current, retired = (GatewayRelayConnection(mock.Mock(), "phone") for _ in range(2))
        peer = object()
        server.gateway_connections = {"phone": current}
        server.rtc_peers = {"phone": peer}
        server.resource_dispatcher = mock.Mock()
        message = {"type": "codex_resource_read_cancel", "originalRequestId": "same"}
        await server._dispatch_message(retired, message)
        server.resource_dispatcher.cancel.assert_called_once_with(f"{id(retired)}:codex_resource_request:same")
        server.resource_dispatcher.reset_mock()
        await server._dispatch_message(current, message)
        self.assertEqual(server.resource_dispatcher.cancel.call_args_list,
                         [mock.call(f"{id(obj)}:codex_resource_request:same") for obj in (current, peer)])

    async def test_unwatched_phone_only_receives_summary(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        class Connection:
            def __init__(self): self.messages = []
            async def send(self, raw): self.messages.append(json.loads(raw))
        selected, home = Connection(), Connection()
        server.connections = {selected, home}
        server.connection_watches = {selected: "thread", home: ""}
        server._log_wire = mock.Mock()
        await server._broadcast({"type": "codex_thread", "thread": {
            "id": "thread", "title": "test", "status": "active", "revision": 2,
            "messages": [{"text": "large body"}], "activities": [],
        }})
        self.assertEqual(selected.messages[0]["type"], "codex_thread")
        self.assertEqual(home.messages[0]["type"], "codex_task_delta")
        self.assertNotIn("messages", home.messages[0]["thread"])
        self.assertEqual(selected.messages[0]["syncStreamSeq"], 1)
        self.assertEqual(home.messages[0]["syncStreamSeq"], 1)
        self.assertNotEqual(selected.messages[0]["syncStreamId"], home.messages[0]["syncStreamId"])

    async def test_live_text_patches_are_opt_in_and_preserve_utf16_base(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        class Connection:
            def __init__(self): self.messages = []
            async def send(self, raw): self.messages.append(json.loads(raw))
        modern, old = Connection(), Connection()
        server.connections = {modern, old}
        server.connection_watches = {modern: 'thread', old: 'thread'}
        server.live_text_connections = {modern}
        server.live_text_cache = {}
        server._log_wire = mock.Mock()
        original = '测试🙂' * 100
        def update(text):
            return {'type': 'codex_thread', 'thread': {'id': 'thread', 'updateMode': 'delta',
                'messages': [{'id': 'item', 'role': 'assistant', 'text': text, 'renderKey': str(len(text))}]}}
        await server._broadcast(update(original))
        await server._broadcast(update(original + '后续'))
        patch = modern.messages[-1]['thread']['messages'][0]
        self.assertEqual(patch['text'], '')
        self.assertEqual(patch['textAppend'], '后续')
        self.assertEqual(patch['textBaseLength'], len(original.encode('utf-16-le')) // 2)
        self.assertEqual(patch['textBaseTail'], original[-24:])
        self.assertEqual(patch['textBaseRenderKey'], str(len(original)))
        self.assertEqual(patch['renderKey'], str(len(original + '后续')))
        self.assertEqual(old.messages[-1]['thread']['messages'][0]['text'], original + '后续')
        await server._broadcast(update('replacement'))
        self.assertEqual(modern.messages[-1]['thread']['messages'][0]['text'], 'replacement')
        self.assertEqual([m['syncStreamSeq'] for m in modern.messages], [1, 2, 3])
        await server._broadcast(update('🙂' * 65536))
        await server._broadcast(update('🙂' * 65536 + '末'))
        self.assertNotIn('textAppend', modern.messages[-1]['thread']['messages'][0])

    async def test_connection_stream_orders_concurrent_pushes_and_counts_failed_sends(self) -> None:
        class Connection:
            def __init__(self): self.messages = []
            async def send(self, raw):
                await asyncio.sleep(0.001)
                self.messages.append(json.loads(raw))
        connection = Connection()
        stream = BroadcastStream()
        await asyncio.gather(*(stream.send(connection, {"type": "codex_event", "value": i})
                               for i in range(20)))
        self.assertEqual([item["syncStreamSeq"] for item in connection.messages],
                         list(range(1, 21)))
        self.assertEqual(len({item["syncStreamId"] for item in connection.messages}), 1)

        async def fail(_raw):
            raise OSError("delivery uncertain")
        connection.send = fail
        with self.assertRaises(OSError):
            await stream.send(connection, {"type": "codex_event"})
        self.assertEqual(stream.sequence, 21)


class ThreadReplayTests(unittest.IsolatedAsyncioTestCase):
    def test_oversize_barrier_reclaims_unreachable_history_without_evicting_other_threads(self):
        journal = ThreadReplay(max_bytes=500, global_bytes=620)
        start = journal.snapshot_cursor("active")
        old = journal.append("long", {"text": "a" * 380})
        oversize = journal.append("long", {"text": "b" * 1000})
        self.assertEqual(journal.window_bytes["long"], 0)
        delta = journal.append("active", {"text": "next" * 70})
        fresh = journal.append("long", {"text": "fresh"})
        self.assertIsNone(journal.after("long", old["contentSequence"]))
        self.assertEqual(journal.after("active", start), [delta])
        self.assertEqual(journal.after("long", oversize["contentSequence"]), [fresh])

    def test_byte_totals_survive_local_and_global_evictions_and_barriers(self):
        journal = ThreadReplay(threads=4, events=5, max_bytes=510, global_bytes=1050)
        for i in range(500):
            key = str((i // 9) % 7)
            journal.append(key, {"text": "图" * (i % 81 if i % 11 else 500)})
            if i % 17 == 0:
                journal.invalidate(str((i // 9 + 6) % 7))
            totals = {thread: sum(len(data) for _, data in rows)
                      for thread, rows in journal.windows.items()}
            self.assertEqual(journal.window_bytes, totals)
            self.assertEqual(journal.total_bytes, sum(totals.values()))
            self.assertLessEqual(journal.total_bytes, journal.global_bytes)
            self.assertTrue(all(n <= journal.max_bytes for n in totals.values()))

    def test_bounds_identity_and_barriers(self):
        journal = ThreadReplay(threads=2, events=2, max_bytes=280, global_bytes=400)
        start = journal.snapshot_cursor("one")
        a = journal.append("one", {"text": "first"})
        journal.snapshot_cursor("two")
        b = journal.append("one", {"text": "second"})
        self.assertEqual(journal.after("one", start), [a, b])
        self.assertEqual(journal.after("one", b["contentSequence"]), [])
        self.assertIsNone(journal.after("two", b["contentSequence"]))
        huge = journal.append("one", {"text": "X" * 1000})
        self.assertIsNone(journal.after("one", b["contentSequence"]))
        self.assertEqual(journal.after("one", huge["contentSequence"]), [])
        journal.snapshot_cursor("three")
        journal.snapshot_cursor("four")
        self.assertIsNone(journal.after("one", huge["contentSequence"]))
        self.assertGreater(journal.snapshot_cursor("one"), huge["contentSequence"])
        self.assertLessEqual(journal.total_bytes, journal.global_bytes)

    async def test_watch_replay_and_correlated_fallback(self):
        server = BridgeServer.__new__(BridgeServer)
        server._ensure_sync_state()
        server.codex = mock.Mock()
        server._log_wire = mock.Mock()
        server._send_json = mock.AsyncMock()
        server._send_codex_thread = mock.AsyncMock()
        server.connections = set()
        base = server.thread_replay.snapshot_cursor("a")
        await server._broadcast({"type": "codex_thread", "thread": {
            "id": "a", "updateMode": "delta", "revision": 4, "syncSession": server.sync_session,
            "messages": [{"id": "m", "role": "assistant", "text": "canonical body"}]}})
        await server._broadcast({"type": "codex_thread", "thread": {
            "id": "a", "updateMode": "delta", "revision": 5, "syncSession": server.sync_session,
            "messages": [], "activities": []}})
        peer = object()
        request = {"type": "codex_thread_request", "id": "rx", "threadId": "a",
                   "afterContentSequence": base, "contentSession": server.sync_session}
        await server._handle_message(peer, json.dumps(request))
        reply = server._send_json.await_args.args[1]
        self.assertEqual(reply["id"], "rx")
        self.assertEqual(reply["thread"]["updateMode"], "replay")
        self.assertEqual(len(reply["contentReplay"]), 1)
        self.assertEqual(reply["contentReplay"][0]["messages"][0]["text"], "canonical body")
        server._send_codex_thread.assert_not_awaited()
        for patch in ({"contentSession": "before-restart"}, {"threadId": "other"},
                      {"afterContentSequence": 99999}, {"beforeMessageId": "older"}):
            await server._handle_message(peer, json.dumps({**request, **patch}))
        self.assertEqual(server._send_codex_thread.await_count, 4)

    async def test_open_preview_is_provisional_and_only_for_a_slow_unchanged_view(self):
        server = BridgeServer.__new__(BridgeServer)
        server._ensure_sync_state()
        server._send_error = mock.AsyncMock()
        server._phone_thread_detail = lambda x, **_: x
        release = asyncio.Event()
        packets = []

        async def send(peer, message):
            packets.append(message)
            if message["type"] == "codex_thread_preview":
                release.set()

        async def read(*args):
            await release.wait()
            return {"id": "a", "messages": [{"id": "final"}], "updateMode": "latest"}

        server._send_json = send
        server.codex = mock.Mock(thread_detail=mock.AsyncMock(side_effect=read))
        body = {"role": "assistant", "text": "public preview"}
        with mock.patch("pc.starly_bridge.recent_text_preview", return_value=body) as peek:
            await asyncio.wait_for(server._send_codex_thread(object(), "a", "slow", first_preview=True), 2)
            self.assertEqual(packets[0], {**body, "type": "codex_thread_preview",
                                         "previewFor": "slow", "threadId": "a"})
            self.assertEqual(packets[1]["id"], "slow")
            self.assertEqual(packets[1]["thread"]["messages"], [{"id": "final"}])
            self.assertEqual(packets[1]["thread"]["contentSequence"], server.thread_replay.cursor("a"))
            packets.clear()
            await server._send_codex_thread(object(), "a", "fast", first_preview=True)
            self.assertEqual([p["type"] for p in packets], ["codex_thread"])
            peek.assert_called_once_with("a")
            packets.clear()
            release.clear()
            pending = asyncio.create_task(server._send_codex_thread(object(), "a", "stale", first_preview=True))
            await asyncio.sleep(0)
            server.thread_replay.append("a", {"messages": [{"id": "new"}]})
            await asyncio.sleep(0.28)
            release.set()
            await asyncio.wait_for(pending, 2)
            self.assertEqual([p["type"] for p in packets], ["codex_thread"])
        server._send_error.assert_not_awaited()

    async def test_subscribed_page_starts_both_reads_and_reuses_local_on_native_failure(self):
        client = CodexAppServerClient(mock.Mock())
        client.subscribed_threads.add("a")
        started = asyncio.Event()
        loop = asyncio.get_running_loop()

        def local(*args, **kwargs):
            loop.call_soon_threadsafe(started.set)
            return {"id": "a", "messages": [{"id": "local"}], "status": "idle", "activities": []}

        async def native(*args, **kwargs):
            await started.wait()
            raise OSError("lost subscription")

        client.native_thread_detail = mock.AsyncMock(side_effect=native)
        with mock.patch("pc.codex_client.read_rollout_thread_detail", side_effect=local) as read:
            detail = await asyncio.wait_for(client.thread_detail("a"), 2)
            self.assertEqual(detail["messages"][0]["id"], "local")
            read.assert_called_once()
        self.assertNotIn("a", client.subscribed_threads)

    async def test_slow_read_keeps_original_state_and_content_watermarks(self):
        server = BridgeServer.__new__(BridgeServer)
        server._ensure_sync_state()
        server._send_json = mock.AsyncMock()
        server._send_error = mock.AsyncMock()
        server._phone_thread_detail = lambda x, **kwargs: {**x, "syncSession": server.sync_session}
        server.sync_revisions["a"] = 4
        base = server.thread_replay.snapshot_cursor("a")
        async def detail(*args):
            server.sync_revisions["a"] += 1
            server.thread_replay.append("a", {"messages": [{"id": "new"}]})
            return {"id": "a", "messages": [{"id": "old"}], "updateMode": "latest"}
        server.codex = mock.Mock(thread_detail=mock.AsyncMock(side_effect=detail))
        await server._send_codex_thread(object(), "a", "rx")
        response = server._send_json.await_args.args[1]["thread"]
        self.assertEqual((response["revision"], response["contentSequence"]), (4, base))
        self.assertGreater(server.thread_replay.cursor("a"), base)

    async def test_text_history_keeps_context_rows_on_wire_without_touching_replay(self):
        server = BridgeServer.__new__(BridgeServer)
        server._log_wire = mock.Mock()
        server._send_json = mock.AsyncMock()
        server._send_error = mock.AsyncMock()
        server._ensure_sync_state()
        messages = [{"id": f"op-{i}", "role": "activity", "text": "运行命令"} for i in range(25)]
        messages.insert(0, {"id": "body", "role": "user", "text": "问题"})
        page = {"id": "a", "updateMode": "older", "messages": messages,
                "hasMoreBefore": True, "historyCursor": "rollout:body"}
        server.codex = mock.Mock(thread_detail=mock.AsyncMock(return_value=page))
        peer = object()
        request = {"type": "codex_thread_request", "id": "rx", "threadId": "a", "limit": 15,
                   "beforeMessageId": "rollout:newer", "historyMode": "text"}
        with mock.patch("pc.starly_bridge.read_thread_goal", return_value=None):
            await server._handle_message(peer, json.dumps(request))
            server._send_error.assert_not_awaited()
            server.codex.thread_detail.assert_awaited_once_with("a", "rollout:newer", 15, text_history=True)
            response = server._send_json.await_args.args[1]
            self.assertEqual(response["id"], "rx")
            self.assertEqual([item["id"] for item in response["thread"]["messages"]],
                             [item["id"] for item in messages])
            self.assertEqual(response["thread"]["historyCursor"], "rollout:body")
            self.assertNotIn("contentSequence", response["thread"])
            await server._handle_message(peer, json.dumps({**request, "historyMode": ""}))
            self.assertEqual(len(server._send_json.await_args.args[1]["thread"]["messages"]), 15)

    async def test_opening_text_window_keeps_the_whole_page_and_content_cursor(self):
        server = BridgeServer.__new__(BridgeServer)
        server._log_wire = mock.Mock()
        server._send_json = mock.AsyncMock()
        server._send_error = mock.AsyncMock()
        server._ensure_sync_state()
        before = server.thread_replay.snapshot_cursor("a")
        messages = [{"id": f"body-{i}", "role": "user", "text": "消息"} for i in range(15)]
        messages += [{"id": f"op-{i}", "role": "activity", "text": "运行命令"} for i in range(60)]
        latest = {"id": "a", "updateMode": "latest", "messages": messages,
                  "hasMoreBefore": True, "historyCursor": "rollout:body-0"}
        stale = {"id": "a", "updateMode": "older", "messages": [], "historyCursorStale": True}
        server.codex = mock.Mock(thread_detail=mock.AsyncMock(return_value=latest))
        peer = object()
        request = {"type": "codex_thread_request", "id": "open", "threadId": "a", "historyMode": "text", "limit": 15}
        with mock.patch("pc.starly_bridge.read_thread_goal", return_value=None):
            await server._handle_message(peer, json.dumps(request))
            server._send_error.assert_not_awaited()
            server.codex.thread_detail.assert_awaited_once_with("a", "", 15, text_history=True)
            response = server._send_json.await_args.args[1]["thread"]
            self.assertEqual(len(response["messages"]), 75)
            self.assertEqual(response["contentSequence"], before)
            self.assertEqual(response["historyCursor"], "rollout:body-0")
            await server._handle_message(peer, json.dumps({**request, "historyMode": ""}))
            self.assertEqual(len(server._send_json.await_args.args[1]["thread"]["messages"]), 15)
            server.codex.thread_detail.reset_mock()
            server.codex.thread_detail.side_effect = [stale, latest]
            await server._handle_message(peer, json.dumps({**request, "beforeMessageId": "rollout:old", "limit": 1}))
            self.assertEqual(server.codex.thread_detail.await_args_list,
                             [mock.call("a", "rollout:old", 1, text_history=True),
                              mock.call("a", "", 15, text_history=True)])
            self.assertEqual(server._send_json.await_args.args[1]["thread"]["historyCursor"], "rollout:body-0")


if __name__ == "__main__":
    unittest.main()
