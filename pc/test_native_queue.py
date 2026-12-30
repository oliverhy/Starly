from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from pc.codex_client import native_submission_status
from pc.codex_native_questions import NativeQuestionObserver
from pc.gateway_client import GatewayRelayConnection
from pc.codex_native_queue import (CodexNativeQueueClient, NativeDaemonGuard, NativeQueueError, NativeQueueRejected,
                                   NativeQueueUnavailable, _OversizedReply)
from pc.codex_queue import (NATIVE_QUEUE_START_ACCEPTED, NATIVE_QUEUE_START_UNCERTAIN,
                            NATIVE_QUEUE_WAIT_IDLE, NATIVE_QUEUE_WAIT_UNLOADED,
                            CodexQueueItem, CodexQueueStore)
from pc.starly_bridge import (BridgeServer, NATIVE_STEER_ACCEPTED, NATIVE_STEER_DETACHED,
                              NATIVE_STEER_SENDING)


def native_entry(client_id: str, text: str, native_id: str = "native-id") -> dict[str, object]:
    return {"id": native_id, "clientUserMessageId": client_id,
            "input": [{"type": "text", "text": text}]}


PHOTOS = ["data:image/jpeg;base64,QQ==", "data:image/jpeg;base64,Qg=="]


def photo_entry(client_id, caption="describe", images=PHOTOS):
    parts = [{"type": "text", "text": caption, "text_elements": []}] if caption else []
    return {"id": "photo-native", "clientUserMessageId": client_id,
            "input": parts + [{"type": "image", "url": url, "detail": "auto"} for url in images]}


class NativeDaemonGuardTests(unittest.IsolatedAsyncioTestCase):
    offline = (1, b"failed to connect to app-server-control.sock (os error 10061)")

    async def test_running_daemon_and_uncertain_diagnostics_never_start(self) -> None:
        guard = NativeDaemonGuard(lambda: Path("managed-cli"))
        for answer, expected in [((0, b""), "online"), ((1, b"app-server-control (os error 5)"), "unknown"),
                                 ((1, b"missing config (os error 2)"), "unknown"),
                                 (asyncio.TimeoutError(), "unknown"), (OSError(), "unknown")]:
            with mock.patch.object(guard, "_run", side_effect=[answer]) as command:
                self.assertEqual(await guard.recover(lambda: True), expected)
                command.assert_awaited_once_with(Path("managed-cli"), "version", guard.PROBE_TIMEOUT)
        self.assertEqual(await NativeDaemonGuard(lambda: None).recover(lambda: True), "missing")

    async def test_concurrent_threads_share_one_start_and_verify_readiness(self) -> None:
        guard = NativeDaemonGuard(lambda: Path("managed-cli"))
        actions = []

        async def run(_exe, action, _timeout):
            actions.append(action)
            await asyncio.sleep(0)
            return (0, b"") if "start" in actions else self.offline

        with mock.patch.object(guard, "_run", side_effect=run):
            results = await asyncio.gather(*(guard.recover(lambda: True) for _ in range(4)))
        self.assertEqual(results.count("started"), 1)
        self.assertEqual(results.count("online"), 3)
        self.assertEqual(actions[:3], ["version", "start", "version"])
        self.assertEqual(actions.count("start"), 1)

    async def test_failed_start_cools_down_and_cancel_before_launch_is_respected(self) -> None:
        guard = NativeDaemonGuard(lambda: Path("managed-cli"))
        with mock.patch.object(guard, "_run", return_value=self.offline) as command:
            self.assertEqual(await guard.recover(mock.Mock(side_effect=[True, False])), "canceled")
            self.assertEqual(await guard.recover(lambda: True), "failed")
            self.assertEqual(await guard.recover(lambda: True), "cooldown")
            self.assertEqual([c.args[1] for c in command.await_args_list].count("start"), 1)
            guard.next_start = time.monotonic() - 1
            self.assertEqual(await guard.recover(lambda: True), "failed")
            self.assertEqual([c.args[1] for c in command.await_args_list].count("start"), 2)

    async def test_cli_timeout_reaps_only_the_child(self) -> None:
        child = mock.Mock(returncode=None, communicate=mock.AsyncMock(side_effect=asyncio.TimeoutError),
                          wait=mock.AsyncMock())
        with mock.patch("asyncio.create_subprocess_exec", return_value=child) as launch:
            with self.assertRaises(asyncio.TimeoutError):
                await NativeDaemonGuard._run(Path("managed-cli"), "start", 1)
            self.assertEqual(launch.call_args.args, ("managed-cli", "app-server", "daemon", "start"))
            child.kill.assert_called_once()
            child.wait.assert_awaited_once()


class NativeQueueClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_edit_keeps_id_and_images_and_checks_response(self):
        client = CodexNativeQueueClient()
        entry = photo_entry("client", "new")
        client.request = mock.AsyncMock(return_value={"queuedSubmission": entry})
        await client.update("thread", "photo-native", "client", "new", PHOTOS)
        client.request.assert_awaited_once_with("thread/queue/update", {
            "threadId": "thread", "queuedSubmissionId": "photo-native",
            "input": [{"type": "text", "text": "new"}] + [{"type": "image", "url": url} for url in PHOTOS],
        })
        for bad in ({"id": "other"}, {"clientUserMessageId": "other"}, {"input": []}):
            client.request.return_value = {"queuedSubmission": {**entry, **bad}}
            with self.assertRaises(NativeQueueError):
                await client.update("thread", "photo-native", "client", "new", PHOTOS)

    async def test_stale_proxy_preflight_reconnects_before_only_add(self):
        for probe in (OSError("broken"), asyncio.TimeoutError(), {"data": None}):
            client = CodexNativeQueueClient()
            client.process = mock.Mock()
            client._connect = mock.AsyncMock()
            client._close_unlocked = mock.AsyncMock()
            client._request_unlocked = mock.AsyncMock(side_effect=[
                probe, {"queuedSubmission": photo_entry("once")}])
            await client.add("thread", "once", "describe", PHOTOS)
            self.assertEqual(client._connect.await_count, 2)
            client._close_unlocked.assert_awaited_once()
            calls = client._request_unlocked.await_args_list
            self.assertEqual(calls[0], mock.call("thread/loaded/list", {"limit": 1}))
            self.assertEqual([c.args[0] for c in calls], ["thread/loaded/list", "thread/queue/add"])
            self.assertEqual(calls[1].args[1]["clientUserMessageId"], "once")

    async def test_only_preflight_failure_can_be_reported_as_unsent(self):
        for lost_after_write in (True, False):
            client = CodexNativeQueueClient()
            client.process = mock.Mock()
            client._connect = mock.AsyncMock(side_effect=[None, OSError("daemon gone")])
            client._close_unlocked = mock.AsyncMock()
            client._request_unlocked = mock.AsyncMock(side_effect=(
                [{"data": []}, OSError("ack lost")] if lost_after_write else [OSError("proxy gone")]))
            with self.assertRaises(NativeQueueError) as caught:
                await client.add("thread", "once", "hello")
            self.assertEqual(isinstance(caught.exception, NativeQueueUnavailable), not lost_after_write)
            self.assertEqual(sum(c.args[0] == "thread/queue/add" for c in
                                 client._request_unlocked.await_args_list), int(lost_after_write))

    async def test_full_size_image_batch_is_one_fragmented_message(self):
        client = CodexNativeQueueClient()
        frames = []
        async def frame(opcode, data, *, final=True):
            frames.append((opcode, len(data), final))
        client._send_frame = frame
        image = "data:image/jpeg;base64," + "A" * (8 * 1024 * 1024)
        await client._send_json({"id": 1, "method": "thread/queue/add", "params": {
            "input": [{"type": "image", "url": image}] * 2}})
        self.assertEqual(sum(op for op, _, _ in frames), 1)
        self.assertEqual(frames[0][0], 1)
        self.assertEqual(sum(int(final) for _, _, final in frames), 1)
        self.assertTrue(frames[-1][2])
        self.assertLessEqual(max(size for _, size, _ in frames), 1024*1024)

    async def test_large_page_falls_back_to_single_items_but_add_is_not_retried(self):
        client = CodexNativeQueueClient()
        client._connect = mock.AsyncMock()
        client._request_unlocked = mock.AsyncMock(side_effect=[
            _OversizedReply(), {"data": [photo_entry("1")], "nextCursor": "next"},
            {"data": [photo_entry("2")]}, _OversizedReply()])
        self.assertEqual(len(await client.list("thread")), 2)
        self.assertEqual([c.args[1]["limit"] for c in client._request_unlocked.await_args_list], [100, 1, 1])
        with self.assertRaises(NativeQueueError):
            await client.add("thread", "key", "describe", PHOTOS)
        self.assertEqual(client._request_unlocked.await_count, 4)
    async def test_ordered_photos_use_one_rpc_including_without_caption(self):
        for caption, images in [("describe", PHOTOS), ("", PHOTOS), ("", PHOTOS[0]),
                                ("compare", PHOTOS * 4 + PHOTOS[:1])]:
            batch = [images] if isinstance(images, str) else images
            client = CodexNativeQueueClient()
            client.request = mock.AsyncMock(return_value={"queuedSubmission": photo_entry("key", caption, batch)})
            await client.add("thread", "key", caption, images)
            parts = [{"type": "text", "text": caption}] if caption else []
            client.request.assert_awaited_once_with("thread/queue/add", {
                "threadId": "thread", "clientUserMessageId": "key",
                "input": parts + [{"type": "image", "url": u} for u in batch]})

    async def test_incomplete_or_reordered_photo_receipt_is_uncertain_not_a_retry(self):
        client = CodexNativeQueueClient()
        for returned in [PHOTOS[::-1], PHOTOS[:1], [], PHOTOS + PHOTOS, [PHOTOS[0], PHOTOS[0]]]:
            client.request = mock.AsyncMock(return_value={"queuedSubmission": photo_entry("key", images=returned)})
            with self.assertRaises(NativeQueueError):
                await client.add("thread", "key", "describe", PHOTOS)
            client.request.assert_awaited_once()

    async def test_pagination_and_exact_client_identity(self) -> None:
        client = CodexNativeQueueClient()
        client.request = mock.AsyncMock(side_effect=[
            {"data": [native_entry("one", "a")], "nextCursor": "next"},
            {"data": [native_entry("two", "b")], "nextCursor": None},
            {"queuedSubmission": native_entry("three", "c")},
        ])
        self.assertEqual(len(await client.list("thread")), 2)
        await client.add("thread", "three", "c")
        params = client.request.await_args_list[-1].args[1]
        self.assertEqual(params["clientUserMessageId"], "three")
        self.assertEqual(params["input"], [{"type": "text", "text": "c"}])

    async def test_invalid_ack_and_repeated_cursor_fail_closed(self) -> None:
        client = CodexNativeQueueClient()
        client.request = mock.AsyncMock(return_value={"queuedSubmission": native_entry("other", "x")})
        with self.assertRaises(NativeQueueError):
            await client.add("thread", "expected", "x")
        client.request = mock.AsyncMock(return_value={"data": [], "nextCursor": "again"})
        with self.assertRaises(NativeQueueError):
            await client.list("thread")

    async def test_connect_failure_is_distinct_from_uncertain_request(self) -> None:
        client = CodexNativeQueueClient()
        client._connect = mock.AsyncMock(side_effect=NativeQueueError("offline"))
        with self.assertRaises(NativeQueueUnavailable):
            await client.request("thread/queue/add", {})
        client._connect = mock.AsyncMock()
        client._request_unlocked = mock.AsyncMock(side_effect=OSError("lost after write"))
        with self.assertRaises(NativeQueueError) as result:
            await client.request("thread/queue/add", {})
        self.assertNotIsInstance(result.exception, NativeQueueUnavailable)
        self.assertEqual(client._request_unlocked.await_count, 1)

    async def test_delete_must_confirm_deleted_true(self) -> None:
        client = CodexNativeQueueClient()
        client.request = mock.AsyncMock(return_value={"deleted": False})
        with self.assertRaises(NativeQueueError):
            await client.delete("thread", "native-id")
        client.request.return_value = {"deleted": True}
        await client.delete("thread", "native-id")

    async def test_start_uses_only_exact_existing_queue_id(self) -> None:
        client = CodexNativeQueueClient()
        client.request = mock.AsyncMock(return_value={"turn": {"id": "turn", "status": "inProgress"}})
        self.assertEqual(await client.start_queued("thread", "native-id"), "turn")
        client.request.assert_awaited_once_with("thread/queue/start", {
            "threadId": "thread", "queuedSubmissionId": "native-id",
        })
        with self.assertRaises(ValueError):
            await client.start_queued("thread", "")
        client.request.return_value = {"turn": {"id": "turn", "status": "completed"}}
        with self.assertRaises(NativeQueueError):
            await client.start_queued("thread", "native-id")

    async def test_steer_binds_the_original_prompt_to_the_expected_turn(self) -> None:
        client = CodexNativeQueueClient()
        client.request = mock.AsyncMock(return_value={"turnId": "current-turn"})
        await client.steer("thread", "current-turn", "phone-id", "follow-up")
        client.request.assert_awaited_once_with("turn/steer", {
            "threadId": "thread", "expectedTurnId": "current-turn", "clientUserMessageId": "phone-id",
            "input": [{"type": "text", "text": "follow-up"}],
        })
        client.request.return_value = {"turnId": "other-turn"}
        with self.assertRaises(NativeQueueError):
            await client.steer("thread", "current-turn", "phone-id", "follow-up")

    async def test_resume_requests_only_existing_thread_metadata_and_validates_identity(self) -> None:
        client = CodexNativeQueueClient()
        client.request = mock.AsyncMock(return_value={"thread": {"id": "thread"}})
        await client.resume_thread("thread")
        client.request.assert_awaited_once_with("thread/resume", {
            "threadId": "thread", "excludeTurns": True,
        })
        client.request.return_value = {"thread": {"id": "other"}}
        with self.assertRaises(NativeQueueError):
            await client.resume_thread("thread")

    async def test_read_only_status_queries(self) -> None:
        client = CodexNativeQueueClient()
        client.request = mock.AsyncMock(side_effect=[
            {"thread": {"id": "thread", "status": {"type": "notLoaded"}}},
            {"data": [{"id": "turn", "status": "completed"}]},
            {"goal": None},
        ])
        self.assertEqual(await client.thread_status("thread"), "notLoaded")
        self.assertEqual(await client.latest_turn("thread"), {"turnId": "turn", "state": "completed"})
        self.assertIsNone(await client.goal_status("thread"))
        self.assertEqual(client.request.await_args_list[1].args[1]["itemsView"], "notLoaded")
        self.assertEqual([call.args[0] for call in client.request.await_args_list],
                         ["thread/read", "thread/turns/list", "thread/goal/get"])

    async def test_invalid_status_response_fails_closed(self) -> None:
        client = CodexNativeQueueClient()
        client.request = mock.AsyncMock(return_value={"thread": {"id": "other", "status": {"type": "idle"}}})
        with self.assertRaises(NativeQueueError):
            await client.thread_status("thread")
        client.request.return_value = {}
        with self.assertRaises(NativeQueueError):
            await client.goal_status("thread")
        client.request.return_value = {"data": [{"status": "completed"}]}
        with self.assertRaises(NativeQueueError):
            await client.latest_turn("thread")


class NativeQueueBridgeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.server = BridgeServer.__new__(BridgeServer)
        self.server.event_queue = mock.Mock()
        self.server.native_daemon_guard = mock.Mock(recover=mock.AsyncMock(return_value="failed"))
        self.server.codex_queue = CodexQueueStore(
            Path(self.directory.name) / "queue.json", lambda value: value, lambda value: value)
        self.server.codex_native_queue = mock.Mock()
        self.server.codex_native_queue.add = mock.AsyncMock()
        self.server.codex_native_queue.list = mock.AsyncMock(return_value=[])
        self.server.codex_native_queue.delete = mock.AsyncMock()
        self.server.codex_native_queue.steer = mock.AsyncMock()
        self.server.codex_native_queue.start_queued = mock.AsyncMock(return_value="started-turn")
        self.server.codex_native_queue.thread_status = mock.AsyncMock(return_value="notLoaded")
        self.server.codex_native_queue.latest_turn = mock.AsyncMock(
            return_value={"state": "completed", "turnId": "last-turn"})
        self.server.codex_native_queue.goal_status = mock.AsyncMock(return_value=None)
        self.server.codex_native_queue.resume_thread = mock.AsyncMock()
        self.server.codex_native_queue.close = mock.AsyncMock()
        self.server._send_json = mock.AsyncMock()
        self.server._send_error = mock.AsyncMock()
        self.server._broadcast = mock.AsyncMock()
        self.server._log_wire = mock.Mock()
        self.server._ensure_codex_queue_runtime()

    async def asyncTearDown(self) -> None:
        self.directory.cleanup()

    def item(self, queue_id: str = "phone-1", text: str = "hello") -> CodexQueueItem:
        item = CodexQueueItem(queue_id, "thread-1", text, delivery_mode="native_queue")
        self.server.codex_queue.enqueue(item)
        return item

    def continuable_item(self, *, loaded: bool = False) -> CodexQueueItem:
        item = self.item()
        item.native_position = 1
        self.server.codex_queue.transition(
            item.queue_id, "native_queued", NATIVE_QUEUE_WAIT_IDLE if loaded else NATIVE_QUEUE_WAIT_UNLOADED)
        self.server.codex_native_queue.list.return_value = [native_entry(item.queue_id, item.text)]
        self.server.codex_native_queue.thread_status.side_effect = None
        self.server.codex_native_queue.thread_status.return_value = "idle" if loaded else "notLoaded"
        self.server._start_codex_queue_worker = mock.Mock()
        return item

    async def continue_item(self, item: CodexQueueItem, **changes: object) -> None:
        message = {
            "type": "codex_queue_continue", "id": "user-action", "queueId": item.queue_id,
            "threadId": item.thread_id, "expiresAt": int(time.time() * 1000) + 45000, **changes,
        }
        await self.server._handle_message(object(), json.dumps(message))

    async def steerable_item(self) -> CodexQueueItem:
        item = self.continuable_item(loaded=True)
        client = self.server.codex_native_queue
        client.thread_status.return_value = "active"
        client.latest_turn.return_value = {"state": "inProgress", "turnId": "live-turn"}
        await self.server._reconcile_native_queue(item.thread_id)
        self.assertEqual(self.server.codex_queue.public_item(item)["steerTurnId"], "live-turn")
        self.assertFalse(item.can_continue())
        return item

    async def steer_item(self, item: CodexQueueItem, **changes: object) -> None:
        message = {
            "type": "codex_queue_steer", "id": "steer-click", "queueId": item.queue_id,
            "threadId": item.thread_id, "turnId": "live-turn",
            "expiresAt": int(time.time() * 1000) + 45000, **changes,
        }
        await self.server._handle_message(object(), json.dumps(message))

    def edit_request(self, item, text="edited"):
        item.thread_id = "11111111-1111-1111-1111-111111111111"
        self.server.sync_session = "session"
        self.server.connection_watches = {"phone": item.thread_id}
        self.server._question_peer = mock.Mock(return_value=True)
        self.server.codex_native_queue.update = mock.AsyncMock()
        return dict(type="codex_queue_edit", id="click", queueId=item.queue_id, threadId=item.thread_id,
                    syncSession="session", text=text, textRevision=0, expiresAt=int(time.time()*1000)+45000)

    def reorder_case(self):
        a = self.continuable_item()
        p = self.edit_request(a)
        b = self.item("phone-2")
        b.thread_id = a.thread_id
        b.native_position = 3
        self.server.codex_queue.transition(b.queue_id, "native_queued")
        p.update(type="codex_queue_reorder", queueEpoch=self.server.codex_queue_epoch,
                 queueBefore=[a.queue_id, b.queue_id], queueAfter=[b.queue_id, a.queue_id],
                 queueVersions=[0, 0], queuePositions=[1, 3])
        c = self.server.codex_native_queue
        c.reorder = mock.AsyncMock()
        c.list.return_value.extend([native_entry("desktop","hello","desk"),
                                    native_entry(b.queue_id,b.text,"native-2")])
        return a, b, p, c

    async def test_reorder_identical_prompts_keeps_desktop_slot_and_no_resend(self):
        a, b, packet, c = self.reorder_case()
        c.list.side_effect = [c.list.return_value, c.list.return_value[::-1]]
        await self.server._handle_message("phone", packet)
        c.reorder.assert_awaited_once_with(a.thread_id, ["native-2","desk","native-id"])
        self.assertEqual((a.native_position, b.native_position), (3,1))
        self.assertEqual(self.server._send_json.await_args.args[1]["operation"], "codex_queue_reorder")
        await self.server._handle_message("phone", packet)
        self.assertEqual(c.reorder.await_count, 1)
        c.add.assert_not_called()
        c.delete.assert_not_called()
        c.start_queued.assert_not_called()

    async def test_reorder_rejects_stale_order_edit_expiration_and_untrusted_peer(self):
        a, b, packet, c = self.reorder_case()
        for change in (dict(queueVersions=[0,1]),dict(queueEpoch="bad"),dict(expiresAt=0),
                       dict(queueAfter=["phone-2","phone-2"]), dict(queuePositions=[1,2]),
                       dict(queueBefore=["remote","phone-1"]),dict(syncSession="old")):
            await self.server._handle_message("phone", {**packet, **change})
        self.server._question_peer.return_value = False
        await self.server._handle_message("phone", packet)
        self.server._question_peer.return_value = True
        c.list.assert_not_called()
        c.list.return_value.pop()
        await self.server._handle_message("phone", packet)
        c.reorder.assert_not_called()

    async def test_reorder_missing_ack_never_resubmits(self):
        a, b, packet, c = self.reorder_case()
        c.reorder.side_effect = RuntimeError("gone")
        await self.server._handle_message("phone", packet)
        self.assertEqual((a.native_position, b.native_position), (1,3))
        self.server._send_error.assert_awaited_once()
        c.reorder.assert_awaited_once()
        c.add.assert_not_called()
        c.delete.assert_not_called()

    async def test_reorder_local_persists_and_does_not_move_other_thread(self):
        a = self.item()
        self.item("other")
        b = self.item("phone-2")
        p = self.edit_request(a)
        b.thread_id = a.thread_id
        p.update(type="codex_queue_reorder", queueEpoch=self.server.codex_queue_epoch,
                 queueBefore=[a.queue_id, b.queue_id], queueAfter=[b.queue_id, a.queue_id],
                 queueVersions=[0, 0], queuePositions=[1, 2])
        await self.server._handle_message("phone", p)
        self.assertEqual([r.queue_id for r in self.reload_steer_store().items], [b.queue_id,"other",a.queue_id])
        self.server.codex_native_queue.list.assert_not_called()

    async def test_edit_original_in_place_and_deduplicate_across_restart(self):
        item = self.continuable_item()
        request = self.edit_request(item)
        client = self.server.codex_native_queue
        client.list.return_value.insert(0, native_entry("other", "hello", "other-native"))
        item.native_position = 2
        await self.server._handle_message("phone", request)
        client.update.assert_awaited_once_with(item.thread_id, "native-id", item.queue_id, "edited", "")
        client.add.assert_not_called()
        client.delete.assert_not_called()
        client.start_queued.assert_not_called()
        self.assertEqual((item.text, item.text_revision, item.native_position), ("edited", 1, 2))
        self.assertEqual(self.server._send_json.await_args.args[1]["operation"], "codex_queue_edit")
        await self.server._handle_message("phone", {**request, "id":"other", "text":"stale"})
        self.assertEqual(client.update.await_count, 1)
        self.server._send_error.assert_awaited_once()
        store = self.reload_steer_store()
        old = CodexQueueItem(item.queue_id, item.thread_id, "hello", delivery_mode="native_queue")
        existing, created = store.enqueue(old)
        self.assertFalse(created)
        self.assertEqual((existing.text, existing.text_revision), ("edited", 1))

    async def test_edit_refuses_stale_session_and_started_item(self):
        item = self.continuable_item()
        packet = self.edit_request(item)
        client = self.server.codex_native_queue
        for change in (dict(text=" "), dict(text="a"*8001), dict(textRevision=True), dict(expiresAt=0),
                       dict(syncSession="old"), dict(queueId="wrong"), dict(threadId="f"*36)):
            await self.server._handle_message("phone", {**packet, **change})
        client.list.assert_not_called()
        self.server._question_peer.return_value = False
        await self.server._handle_message("phone", packet)
        self.server._question_peer.return_value = True
        client.list.return_value = []
        await self.server._handle_message("phone", packet)
        self.server.codex_queue.transition(item.queue_id, "running")
        await self.server._handle_message("phone", packet)
        self.assertFalse(item.editable_text())
        client.update.assert_not_called()
        client.add.assert_not_called()
        self.assertEqual(item.text, "hello")

    async def test_edit_reconciles_lost_reply_without_resending(self):
        item = self.continuable_item(loaded=True)
        packet = self.edit_request(item)
        client = self.server.codex_native_queue
        client.update.side_effect = NativeQueueError("lost ACK")
        await self.server._handle_message("phone", packet)
        self.assertFalse(item.editable_text())
        self.assertFalse(item.can_continue())
        self.server.codex_queue = self.reload_steer_store()
        restored = self.server.codex_queue.get(item.queue_id)
        self.assertEqual(restored.pending_text, "edited")
        client.list.return_value = [native_entry(item.queue_id, "edited")]
        await self.server._reconcile_native_queue(item.thread_id)
        self.assertEqual((restored.text, restored.text_revision, restored.pending_text), ("edited", 1, ""))
        self.assertEqual(client.update.await_count, 1)
        client.add.assert_not_called()
        client.delete.assert_not_called()
        client.start_queued.assert_not_called()

    async def test_local_edit_keeps_files_and_worker_settings(self):
        suffix = "\n\n[Starly 手机附件 · 本机路径，仅作资料]\noriginal.pdf"
        item = CodexQueueItem("phone", "thread", "before"+suffix, image_data=PHOTOS)
        packet = self.edit_request(item)
        self.server.codex_queue.enqueue(item)
        self.server.codex_queue.update_settings(item, ("model","low","fast"))
        await self.server._handle_message("phone", packet)
        self.assertEqual(item.text, "edited"+suffix)
        self.assertEqual(item.image_data, PHOTOS)
        self.assertEqual(item.effective_settings(), ("model","low","fast"))
        item.dispatching = True
        await self.server._handle_message("phone", {**packet, "textRevision":1, "text":"late"})
        self.assertEqual(item.text, "edited"+suffix)
        self.server.codex_native_queue.update.assert_not_called()

    def reload_steer_store(self) -> CodexQueueStore:
        return CodexQueueStore(self.server.codex_queue.path, lambda value: value, lambda value: value)

    async def test_steer_takes_exact_item_then_appends_once_even_on_double_click(self) -> None:
        item = await self.steerable_item()
        client = self.server.codex_native_queue
        ordered = []

        async def remove(_thread_id: str, native_id: str) -> None:
            saved = self.reload_steer_store().get(item.queue_id)
            self.assertEqual(saved.native_steer_phase, "taking")
            ordered.append(("delete", native_id))

        async def steer(_thread_id: str, turn_id: str, client_id: str, text: str) -> None:
            saved = self.reload_steer_store().get(item.queue_id)
            self.assertEqual((saved.native_steer_phase, saved.native_steer_turn_id), ("sending", "live-turn"))
            ordered.append(("steer", turn_id, client_id, text))

        client.delete.side_effect = remove
        client.steer.side_effect = steer
        with mock.patch("pc.starly_bridge.native_submission_status", return_value=None):
            await asyncio.gather(self.steer_item(item), self.steer_item(item, id="second-click"))
        self.assertEqual(ordered, [("delete", "native-id"), ("steer", "live-turn", item.queue_id, item.text)])
        self.assertEqual((item.state, item.error, item.native_steer_phase), ("running", NATIVE_STEER_ACCEPTED, "accepted"))
        self.assertEqual(self.server._send_json.await_args.args[1]["operation"], "codex_queue_steer")
        self.server._send_error.assert_awaited_once()
        client.resume_thread.assert_not_awaited()
        client.start_queued.assert_not_awaited()
        client.add.assert_not_awaited()

    async def test_stale_wrong_thread_and_foreign_payload_never_move_queue_item(self) -> None:
        item = await self.steerable_item()
        client = self.server.codex_native_queue
        client.list.return_value = [native_entry(item.queue_id, "edited on desktop")]
        with mock.patch("pc.starly_bridge.native_submission_status", return_value=None):
            await self.steer_item(item, threadId="another-task")
            await self.steer_item(item, expiresAt=int(time.time() * 1000) - 1000)
            await self.steer_item(item, turnId="another-turn")
            await self.steer_item(item)
        self.assertEqual(item.native_steer_phase, "")
        self.assertEqual(item.state, "native_queued")
        self.assertEqual(self.server._send_error.await_count, 4)
        client.delete.assert_not_awaited()
        client.steer.assert_not_awaited()

    async def test_running_turn_changes_after_tap_and_before_delete(self) -> None:
        item = await self.steerable_item()
        client = self.server.codex_native_queue
        client.latest_turn.return_value = {"state": "inProgress", "turnId": "next-turn"}
        await self.steer_item(item)
        self.assertEqual(item.steer_target(), "")
        client.delete.assert_not_awaited()
        client.steer.assert_not_awaited()

    async def test_uncertain_delete_never_steers_and_only_observes_original_after_restart(self) -> None:
        item = await self.steerable_item()
        client = self.server.codex_native_queue
        client.delete.side_effect = NativeQueueError("delete reply lost")
        with mock.patch("pc.starly_bridge.native_submission_status", return_value=None):
            await self.steer_item(item)
            saved = self.reload_steer_store().get(item.queue_id)
            self.assertEqual(saved.native_steer_phase, "taking")
            self.assertFalse(saved.can_restore_to_queue())
            # The original item is still there; observing it is not re-adding it.
            self.server.codex_queue = self.reload_steer_store()
            await self.server._reconcile_native_queue(item.thread_id)
        self.assertEqual(self.server.codex_queue.get(item.queue_id).state, "native_queued")
        client.delete.assert_awaited_once()
        client.steer.assert_not_awaited()
        client.add.assert_not_awaited()

    async def test_definite_steer_rejection_retains_original_until_explicit_restore(self) -> None:
        item = await self.steerable_item()
        client = self.server.codex_native_queue
        client.steer.side_effect = NativeQueueRejected("expected turn already finished")
        with mock.patch("pc.starly_bridge.native_submission_status", return_value=None):
            await self.steer_item(item)
            self.assertEqual(item.error, NATIVE_STEER_DETACHED)
            self.assertTrue(self.reload_steer_store().get(item.queue_id).can_restore_to_queue())
            client.list.return_value = []
            await self.continue_item(item)  # Ordinary continue is not permission to restore.
            self.assertEqual(item.state, "waiting_user")
            await self.continue_item(item, restoreQueuedItem=True)
        self.assertEqual((item.state, item.native_steer_phase), ("queued", ""))
        self.assertEqual(item.text, "hello")
        client.add.assert_not_awaited()  # The normal worker alone will send the restored entry.
        client.steer.assert_awaited_once()

    async def test_lost_steer_reply_cannot_be_restored_or_replayed_after_restart(self) -> None:
        item = await self.steerable_item()
        client = self.server.codex_native_queue
        client.steer.side_effect = NativeQueueError("reply lost after write")
        with mock.patch("pc.starly_bridge.native_submission_status", return_value=None):
            await self.steer_item(item)
            self.assertEqual(item.error, NATIVE_STEER_SENDING)
            self.server.codex_queue = self.reload_steer_store()
            client.list.return_value = []
            await self.continue_item(item, restoreQueuedItem=True)
            await self.steer_item(item, id="late-duplicate")
            await self.server._reconcile_native_queue(item.thread_id)
        saved = self.server.codex_queue.get(item.queue_id)
        self.assertEqual((saved.state, saved.native_steer_phase), ("waiting_user", "sending"))
        with mock.patch("pc.starly_bridge.native_submission_status", return_value={"state": "completed"}):
            await self.server._reconcile_native_queue(item.thread_id)
        self.assertEqual((saved.state, saved.native_steer_phase), ("completed", ""))
        client.delete.assert_awaited_once()
        client.steer.assert_awaited_once()
        client.add.assert_not_awaited()

    async def test_explicit_continue_resumes_old_unloaded_head_and_starts_existing_id_once(self) -> None:
        item = self.continuable_item()
        client = self.server.codex_native_queue
        # Even an old item can be continued by the user without re-enabling
        # the automatic fast-start window or adding a second native entry.
        self.assertTrue(self.server.codex_queue.public_item(item)["canContinue"])
        client.thread_status.side_effect = ["notLoaded", "idle"]
        async def resumed(_thread_id: str) -> None:
            saved = CodexQueueStore(self.server.codex_queue.path, lambda value: value, lambda value: value)
            self.assertTrue(saved.get(item.queue_id).native_dispatch_pending)
        client.resume_thread.side_effect = resumed
        with mock.patch("pc.starly_bridge.CodexNativeQueueClient", return_value=client), \
                mock.patch("pc.starly_bridge.rollout_writer_active", return_value=False), \
                mock.patch("pc.starly_bridge.native_submission_status", return_value=None):
            await self.continue_item(item)
            await self.continue_item(item, id="duplicate-user-action")
        client.resume_thread.assert_awaited_once_with(item.thread_id)
        client.start_queued.assert_awaited_once_with(item.thread_id, "native-id")
        client.close.assert_awaited_once()
        client.add.assert_not_awaited()
        client.delete.assert_not_awaited()
        self.assertEqual(item.error, NATIVE_QUEUE_START_ACCEPTED)
        self.assertEqual(item.state, "native_queued")  # wait for exact execution evidence
        self.assertFalse(self.server.codex_queue.public_item(item)["canContinue"])
        ack = self.server._send_json.await_args.args[1]
        self.assertEqual((ack["operation"], ack["queueId"]), ("codex_queue_continue", item.queue_id))
        self.server._send_error.assert_awaited_once()

    async def test_continue_never_starts_again_when_resume_has_taken_original(self) -> None:
        item = self.continuable_item()
        client = self.server.codex_native_queue
        entry = native_entry(item.queue_id, item.text)
        client.list.side_effect = [[entry], [entry], []]
        client.thread_status.side_effect = ["notLoaded", "idle"]
        with mock.patch("pc.starly_bridge.CodexNativeQueueClient", return_value=client), \
                mock.patch("pc.starly_bridge.rollout_writer_active", return_value=False), \
                mock.patch("pc.starly_bridge.native_submission_status", return_value=None):
            await self.continue_item(item)
        client.resume_thread.assert_awaited_once()
        client.start_queued.assert_not_awaited()
        client.add.assert_not_awaited()
        client.close.assert_awaited_once()
        self.assertIn("正在核对原指令", item.error)
        client.list.side_effect = None
        client.list.return_value = []
        with mock.patch("pc.starly_bridge.native_submission_status",
                        return_value={"state": "completed", "turnId": "started-turn"}):
            await self.server._reconcile_native_queue(item.thread_id)
        self.assertEqual(item.state, "completed")

    async def test_continue_refuses_occupied_unknown_and_multiple_cold_queue_entries(self) -> None:
        item = self.continuable_item()
        client = self.server.codex_native_queue
        with mock.patch("pc.starly_bridge.CodexNativeQueueClient", return_value=client), \
                mock.patch("pc.starly_bridge.native_submission_status", return_value=None), \
                mock.patch("pc.starly_bridge.rollout_writer_active", return_value=True) as writer:
            await self.continue_item(item)
            self.assertIn("不会抢占", self.server._send_error.await_args.args[1])
            writer.return_value = None
            await self.continue_item(item)
            self.assertIn("无法核验", self.server._send_error.await_args.args[1])
            writer.return_value = False
            client.list.return_value += [native_entry("desktop", "desktop", "desktop-id")]
            await self.continue_item(item)
            self.assertIn("其他排队指令", self.server._send_error.await_args.args[1])
        client.resume_thread.assert_not_awaited()
        client.start_queued.assert_not_awaited()
        client.add.assert_not_awaited()
        self.assertFalse(item.native_dispatch_pending)

    async def test_continue_rechecks_identity_and_never_overtakes_another_entry(self) -> None:
        item = self.continuable_item(loaded=True)
        client = self.server.codex_native_queue
        entry = native_entry(item.queue_id, item.text)
        client.list.side_effect = [[entry], [native_entry("desktop", "desktop", "desktop-id"), entry]]
        with mock.patch("pc.starly_bridge.CodexNativeQueueClient", return_value=client), \
                mock.patch("pc.starly_bridge.native_submission_status", return_value=None):
            await self.continue_item(item)
        client.resume_thread.assert_not_awaited()
        client.start_queued.assert_not_awaited()
        self.assertIn("队首已变化", self.server._send_error.await_args.args[1])

    async def test_loaded_head_continues_without_resuming_or_changing_queue(self) -> None:
        item = self.continuable_item(loaded=True)
        client = self.server.codex_native_queue
        with mock.patch("pc.starly_bridge.CodexNativeQueueClient", return_value=client), \
                mock.patch("pc.starly_bridge.native_submission_status", return_value=None):
            await self.continue_item(item)
        client.resume_thread.assert_not_awaited()
        client.add.assert_not_awaited()
        client.start_queued.assert_awaited_once_with(item.thread_id, "native-id")
        self.assertEqual(item.error, NATIVE_QUEUE_START_ACCEPTED)

    async def test_queue_poll_advertises_old_head_after_restart_without_auto_resuming(self) -> None:
        item = self.continuable_item()
        client = self.server.codex_native_queue
        item.native_position = 0  # derived from the native queue, not persisted
        self.assertFalse(self.server.codex_queue.public_item(item)["canContinue"])
        with mock.patch("pc.starly_bridge.rollout_writer_active", return_value=False):
            await self.server._reconcile_native_queue(item.thread_id)
        event = self.server._broadcast.await_args.args[0]
        self.assertEqual(event["event"], "position_changed")
        self.assertTrue(event["item"]["canContinue"])
        client.resume_thread.assert_not_awaited()
        client.start_queued.assert_not_awaited()

    async def test_continue_expires_before_mutation_even_if_preflight_was_fresh(self) -> None:
        item = self.continuable_item(loaded=True)
        client = self.server.codex_native_queue
        with mock.patch("pc.starly_bridge.CodexNativeQueueClient", return_value=client), \
                mock.patch("pc.starly_bridge.native_submission_status", return_value=None), \
                mock.patch.object(self.server, "_native_continue_is_fresh",
                                  side_effect=[True, True, True, False]):
            await self.continue_item(item)
        client.resume_thread.assert_not_awaited()
        client.start_queued.assert_not_awaited()
        self.assertFalse(item.native_dispatch_pending)
        self.assertIn("已过期", self.server._send_error.await_args.args[1])

    async def test_continue_requires_fresh_confirmation_and_same_waiting_thread(self) -> None:
        item = self.continuable_item()
        with mock.patch("pc.starly_bridge.CodexNativeQueueClient") as client:
            await self.continue_item(item, expiresAt=0)
            self.assertIn("已过期", self.server._send_error.await_args.args[1])
            await self.continue_item(item, expiresAt=int(time.time() * 1000) + 100000)
            self.assertIn("已过期", self.server._send_error.await_args.args[1])
            await self.continue_item(item, threadId="wrong-thread")
            self.assertIn("当前会话", self.server._send_error.await_args.args[1])
            self.server.codex_queue.transition(item.queue_id, "canceled")
            await self.continue_item(item)
            client.assert_not_called()

    async def test_resume_timeout_survives_restart_and_refresh_without_resuming_again(self) -> None:
        item = self.continuable_item()
        client = self.server.codex_native_queue
        client.resume_thread.side_effect = NativeQueueError("lost after sending resume")
        with mock.patch("pc.starly_bridge.CodexNativeQueueClient", return_value=client), \
                mock.patch("pc.starly_bridge.rollout_writer_active", return_value=False), \
                mock.patch("pc.starly_bridge.native_submission_status", return_value=None):
            await self.continue_item(item)
        self.assertEqual(item.error, NATIVE_QUEUE_START_UNCERTAIN)
        saved = CodexQueueStore(self.server.codex_queue.path, lambda value: value, lambda value: value)
        self.server.codex_queue = saved
        recovered = saved.get(item.queue_id)
        self.assertTrue(recovered.native_dispatch_pending)
        client.list.side_effect = NativeQueueError("disconnected")
        await self.server._reconcile_native_queue(item.thread_id)
        self.assertEqual(recovered.error, NATIVE_QUEUE_START_UNCERTAIN)
        client.list.side_effect = None
        await self.server._reconcile_native_queue(item.thread_id)
        with mock.patch("pc.starly_bridge.CodexNativeQueueClient") as proxy:
            await self.continue_item(recovered)
            proxy.assert_not_called()
        client.start_queued.assert_not_awaited()
        client.add.assert_not_awaited()
        client.resume_thread.assert_awaited_once()

    async def test_lost_ack_recovers_queue_identity_without_resending(self) -> None:
        item = self.item()
        self.server.codex_native_queue.add.side_effect = NativeQueueError("connection lost")
        await self.server._submit_native_queue_item(item)
        self.assertEqual(item.state, "native_submitting")
        self.server.codex_native_queue.list.return_value = [native_entry(item.queue_id, item.text)]
        await self.server._reconcile_native_queue(item.thread_id)
        self.assertEqual(item.state, "native_queued")
        self.assertEqual(item.native_position, 1)
        self.assertEqual(self.server.codex_native_queue.add.await_count, 1)
        self.server.codex_native_queue.resume_thread.assert_not_awaited()
        self.assertTrue(item.error.startswith("已入队"))
        loaded = CodexQueueStore(self.server.codex_queue.path, lambda value: value, lambda value: value)
        self.assertEqual(loaded.get(item.queue_id).state, "native_queued")

    async def test_lost_ack_after_execution_recovers_exact_history(self) -> None:
        item = self.item()
        self.server.codex_queue.transition(item.queue_id, "native_submitting")
        with mock.patch("pc.starly_bridge.native_submission_status",
                        return_value={"state": "completed", "turnId": "turn-1"}):
            await self.server._reconcile_native_queue(item.thread_id)
        self.assertEqual(item.state, "completed")
        self.server.codex_native_queue.add.assert_not_awaited()

    async def test_absent_unknown_submission_pauses_without_retry(self) -> None:
        item = self.item()
        self.server.codex_queue.transition(item.queue_id, "native_submitting")
        with mock.patch("pc.starly_bridge.native_submission_status", return_value=None), \
                mock.patch("pc.starly_bridge.time") as clock:
            for t in (0, 2, 4, 6, 8):
                clock.monotonic.return_value = t
                await self.server._reconcile_native_queue(item.thread_id)
            self.assertEqual(item.state, "native_submitting")
            self.assertTrue(item.public()["verifying"])
            self.server.codex_native_queue.list.side_effect = NativeQueueError("offline")
            clock.monotonic.return_value = 9
            await self.server._reconcile_native_queue(item.thread_id)
            self.server.codex_native_queue.list.side_effect = None
            for t in (99, 101, 103, 105, 107, 109):
                clock.monotonic.return_value = t
                await self.server._reconcile_native_queue(item.thread_id)
            self.assertEqual(item.state, "native_submitting")
            clock.monotonic.return_value = 111
            await self.server._reconcile_native_queue(item.thread_id)
        self.assertEqual(item.state, "waiting_user")
        self.assertIn("不确定", item.error)
        await self.server._retry_codex_queue_item(object(), item.queue_id, "retry")
        self.assertEqual(item.state, "waiting_user")
        self.server.codex_native_queue.add.assert_not_awaited()
        # Delayed history may eventually resolve the uncertainty without a resend.
        with mock.patch("pc.starly_bridge.native_submission_status",
                        return_value={"state": "completed", "turnId": "turn-1"}):
            await self.server._reconcile_native_queue(item.thread_id)
        self.assertEqual(item.state, "completed")
        self.server.codex_native_queue.add.assert_not_awaited()

    async def test_receipt_window_pauses_across_sleep_and_clears_when_entry_returns(self) -> None:
        item = self.continuable_item()
        client = self.server.codex_native_queue
        client.list.return_value = []
        with mock.patch("pc.starly_bridge.native_submission_status", return_value=None), \
                mock.patch("pc.starly_bridge.time") as clock, \
                mock.patch.object(self.server.codex_queue, "save", side_effect=AssertionError("poll wrote to disk")):
            for t in (100, 102, 104, 700, 702):
                clock.monotonic.return_value = t
                await self.server._reconcile_native_queue(item.thread_id)
            self.assertEqual(item.receipt_elapsed, 6)
            self.assertEqual(item.state, "native_queued")
            self.assertFalse(item.can_continue())
            self.assertEqual(self.server._broadcast.await_count, 1)
        client.list.return_value = [native_entry(item.queue_id, item.text)]
        with mock.patch("pc.starly_bridge.rollout_writer_active", return_value=None):
            await self.server._reconcile_native_queue(item.thread_id)
        self.assertFalse(item.can_continue(), "uncertain ownership must remain read-only")
        self.server.codex_native_status_checked_at.clear()
        with mock.patch("pc.starly_bridge.rollout_writer_active", return_value=False):
            await self.server._reconcile_native_queue(item.thread_id)
        self.assertNotIn("verifying", item.public())
        self.assertEqual(item.receipt_elapsed, 0)
        self.assertTrue(item.can_continue())
        client.add.assert_not_awaited()

    async def test_receipt_read_is_paired_scoped_read_only_and_survives_compaction(self) -> None:
        server = self.server
        thread = "a" * 36
        item = CodexQueueItem("phone-key", thread, "test", delivery_mode="native_queue")
        server.codex_queue.enqueue(item)
        server._paired_private_connection = mock.Mock(return_value=True)
        request = {"type": "codex_queue_receipt_request", "id": "probe", "threadId": thread, "queueId": item.queue_id}
        await server._handle_message(object(), request)
        reply = server._send_json.call_args.args[1]
        self.assertEqual((reply["type"], reply["item"]["state"]), ("codex_queue_receipt", "queued"))
        server.codex_queue.terminal_limit = 0
        server.codex_queue.transition(item.queue_id, "completed", native_receipt_turn_id="turn-1")
        server.codex_queue = self.reload_steer_store()
        self.assertIsNone(server.codex_queue.get(item.queue_id))
        with mock.patch.object(server.codex_queue, "save", side_effect=AssertionError("unexpected write")):
            await server._handle_message(object(), request)
            reply = server._send_json.call_args.args[1]
            self.assertEqual(reply["status"], "found")
            self.assertEqual(reply["item"]["receiptTurnId"], "turn-1")
            self.assertEqual(reply["item"]["state"], "completed")
            self.assertEqual(reply["item"]["text"], "")
            self.assertNotIn("signatureProtected", str(reply))
            for mismatch in ({"threadId": "b" * 36}, {"queueId": "not-there"}):
                await server._handle_message(object(), {**request, **mismatch})
                self.assertEqual(server._send_json.call_args.args[1]["status"], "unknown")
            server._paired_private_connection.return_value = False
            await server._handle_message(object(), request)
            server._send_error.assert_awaited_once()
        self.assertFalse(server.codex_queue_tasks)
        server.codex_native_queue.add.assert_not_awaited()
        server.codex_native_queue.list.assert_not_awaited()

    async def test_running_receipt_survives_restart_rotation_and_offline_daemon(self) -> None:
        item = self.item()
        self.server.codex_queue.transition(item.queue_id, "native_submitting")
        self.server.codex_queue.transition(item.queue_id, "native_queued", native_dispatch_pending=True)
        with mock.patch("pc.starly_bridge.native_submission_status",
                        return_value={"state": "running", "turnId": "original"}):
            await self.server._reconcile_native_queue(item.thread_id)
        self.server.codex_queue = self.reload_steer_store()
        item = self.server.codex_queue.get(item.queue_id)
        self.assertEqual((item.state, item.native_receipt_turn_id), ("running", "original"))
        self.assertFalse(item.native_dispatch_pending)
        self.server.codex_native_queue.list.reset_mock()
        self.server.codex_native_queue.list.side_effect = NativeQueueError("offline")
        self.server.codex_native_missing_since[item.queue_id] = time.monotonic() - 3600
        with mock.patch("pc.starly_bridge.native_submission_status", side_effect=[
                None, {"state": "completed", "turnId": "different"},
                {"state": "completed", "turnId": "original"}]) as lookup:
            for _ in range(2):
                await self.server._reconcile_native_queue(item.thread_id)
                self.assertEqual(item.state, "running")
            await self.server._reconcile_native_queue(item.thread_id)
            lookup.assert_called_with(item.thread_id, item.queue_id, item.enqueued_at, "original")
        self.assertEqual(item.state, "completed")
        self.server.codex_native_queue.list.assert_not_awaited()
        self.server.codex_native_queue.add.assert_not_awaited()
        self.server.codex_native_queue.start_queued.assert_not_awaited()

    async def test_legacy_missing_becomes_delivered_not_completed_and_never_resent(self) -> None:
        item = self.item()
        self.server.codex_queue.transition(item.queue_id, "native_submitting")
        self.server.codex_queue.transition(item.queue_id, "waiting_user", "missing", native_dispatch_pending=True)
        with mock.patch("pc.starly_bridge.native_submission_status",
                        return_value={"state": "delivered", "turnId": "original"}):
            await self.server._reconcile_native_queue(item.thread_id)
        self.assertEqual(item.state, "delivered")
        self.assertIn("未找到本轮结束记录", item.error)
        self.assertEqual(self.server._broadcast.await_args.args[0]["event"], "delivered")
        self.server.codex_queue = self.reload_steer_store()
        self.assertFalse(self.server.codex_queue.threads_with_pending())
        self.assertIsNone(self.server._next_dispatchable_codex_queue_item(item.thread_id))
        saved = self.server.codex_queue.get(item.queue_id)
        self.assertTrue(saved.public()["deliveryConfirmed"])
        self.assertEqual(saved.public()["state"], "unconfirmed")  # closed on old phones, not completed
        self.assertFalse(saved.native_dispatch_pending)
        self.assertFalse(self.server.codex_queue.retry(item.queue_id)[1])
        self.assertFalse(self.server.codex_queue.cancel(item.queue_id)[1])
        duplicate = CodexQueueItem(item.queue_id, item.thread_id, item.text, delivery_mode="native_queue")
        self.assertEqual(self.server.codex_queue.enqueue(duplicate), (saved, False))
        await self.server._submit_native_queue_item(saved)
        self.server.codex_native_queue.add.assert_not_awaited()
        self.server.codex_native_queue.delete.assert_not_awaited()
        self.server.codex_native_queue.steer.assert_not_awaited()
        self.server.codex_native_queue.start_queued.assert_not_awaited()

    async def test_daemon_loss_after_write_resolves_only_exact_local_receipts(self):
        client = self.server.codex_native_queue
        client.list.side_effect = NativeQueueUnavailable("offline")
        first, second, lost = (self.item(key) for key in ("first", "second", "lost"))
        for item in (first, second, lost):
            self.server.codex_queue.transition(item.queue_id, "native_submitting")
        self.server.codex_queue.transition(second.queue_id, "native_queued")
        with mock.patch("pc.starly_bridge.native_submission_status", side_effect=[
                {"state": "running", "turnId": "A"}, {"state": "completed", "turnId": "B"}, None]):
            await self.server._reconcile_native_queue("thread-1")
        self.assertEqual((first.state, first.native_receipt_turn_id), ("running", "A"))
        self.assertEqual((second.state, second.native_receipt_turn_id), ("completed", "B"))
        self.assertEqual(lost.state, "native_submitting")
        self.assertFalse(lost.can_retry_native())
        client.add.assert_not_awaited()
        client.start_queued.assert_not_awaited()
        self.server.native_daemon_guard.recover.assert_not_awaited()

    async def test_old_missing_notice_can_recover_offline_but_conflict_and_unknown_stay(self) -> None:
        from pc.starly_bridge import NATIVE_QUEUE_MISSING_NOTICE
        client = self.server.codex_native_queue
        client.list.side_effect = NativeQueueUnavailable("offline")
        saved = [self.item(id_) for id_ in ("old", "lost", "conflict")]
        for item in saved:
            self.server.codex_queue.transition(item.queue_id, "native_submitting")
            notice = "conflicting entry" if item.queue_id == "conflict" else NATIVE_QUEUE_MISSING_NOTICE
            self.server.codex_queue.transition(item.queue_id, "waiting_user", notice)
        with mock.patch("pc.starly_bridge.native_submission_status", side_effect=[
                {"state": "delivered", "turnId": "confirmed"}, None]) as history:
            await self.server._reconcile_native_queue("thread-1")
        self.assertEqual(history.call_count, 2)
        self.assertEqual([i.state for i in saved], ["delivered", "waiting_user", "waiting_user"])
        self.assertEqual(saved[2].error, "conflicting entry")
        client.add.assert_not_awaited()
        client.start_queued.assert_not_awaited()
        client.resume_thread.assert_not_awaited()
        client.delete.assert_not_awaited()
        self.server.native_daemon_guard.recover.assert_not_awaited()

    async def test_unavailable_pauses_and_manual_retry_preserves_identity(self) -> None:
        item = self.item()
        item.native_wake_allowed = True
        self.server.codex_native_queue.add.side_effect = NativeQueueUnavailable("offline")
        await self.server._submit_native_queue_item(item)
        self.assertEqual(item.state, "waiting_user")
        self.assertEqual(item.started_at, 0)
        self.assertIn("尚未提交", item.error)
        self.assertTrue(item.public()["canRetryNative"])
        self.assertTrue(self.reload_steer_store().get(item.queue_id).can_retry_native())
        await self.server._submit_native_queue_item(item)
        self.server.native_daemon_guard.recover.assert_awaited_once()
        self.server.codex_native_queue.add.assert_awaited_once()
        self.server._start_codex_queue_worker = mock.Mock()
        await self.server._retry_codex_queue_item(object(), item.queue_id, "retry")
        self.assertEqual(item.state, "queued")
        self.assertTrue(item.native_wake_allowed)
        self.assertEqual(len(self.server.codex_queue.items), 1)

    async def test_fresh_wake_only_reconnects_before_first_write(self) -> None:
        self.server._start_codex_queue_worker = mock.Mock()
        await self.server._enqueue_codex_message(object(), "fresh", "thread-1", "test", "", "enter",
                                                 "", "", "default", "", "native_queue", "codex_send")
        item = self.server.codex_queue.get("fresh")
        self.server.native_daemon_guard.recover.return_value = "started"
        client = CodexNativeQueueClient()
        client._connect = mock.AsyncMock(side_effect=[OSError(), None])
        client._request_unlocked = mock.AsyncMock(return_value={"queuedSubmission": native_entry("fresh", "test")})
        self.server.codex_native_queue = client
        self.server._native_queue_wait_notice = mock.AsyncMock(return_value="已入队")
        await self.server._submit_native_queue_item(item)
        self.assertEqual(item.state, "native_queued")
        client._request_unlocked.assert_awaited_once()
        self.assertEqual(client._request_unlocked.await_args.args[1]["clientUserMessageId"], "fresh")
        self.server.native_daemon_guard.recover.assert_awaited_once()

    async def test_cancel_during_wake_stops_submission(self) -> None:
        item = self.item()
        item.native_wake_allowed = True
        self.server.codex_native_queue.add.side_effect = NativeQueueUnavailable("offline")

        async def cancel(pending):
            self.assertTrue(pending())
            await self.server._cancel_codex_queue_item(object(), item.queue_id, "cancel")
            self.assertFalse(pending())
            return "started"

        self.server.native_daemon_guard.recover.side_effect = cancel
        await self.server._submit_native_queue_item(item)
        self.assertEqual(item.state, "canceled")
        self.server.codex_native_queue.add.assert_awaited_once()
        self.server.codex_native_queue.delete.assert_not_awaited()

    async def test_failed_reconnect_and_restart_cannot_loop(self) -> None:
        item = self.item()
        item.native_wake_allowed = True
        self.server.codex_native_queue.add.side_effect = NativeQueueUnavailable("offline")
        self.server.native_daemon_guard.recover.return_value = "online"
        await self.server._submit_native_queue_item(item)
        self.assertEqual(item.state, "waiting_user")
        self.assertEqual(self.server.codex_native_queue.add.await_count, 2)
        self.server.native_daemon_guard.recover.assert_awaited_once()
        self.server.codex_queue.transition(item.queue_id, "queued", "等待 Codex 本机后台服务，指令尚未提交")
        self.server.codex_queue = self.reload_steer_store()
        restored = self.server.codex_queue.get(item.queue_id)
        await self.server._submit_native_queue_item(restored)
        self.assertEqual(restored.state, "waiting_user")
        self.assertEqual(self.server.codex_native_queue.add.await_count, 2)
        self.server.native_daemon_guard.recover.assert_awaited_once()

    async def test_uncertain_rpc_never_wakes_or_replays(self) -> None:
        legacy = self.item("old-unknown")
        self.server.codex_queue.transition(legacy.queue_id, "waiting_user", "结果不确定")
        self.assertFalse(legacy.can_retry_native(), "a missing start time alone is not proof of non-submission")
        item = self.item()
        item.native_wake_allowed = True
        self.server.codex_native_queue.add.side_effect = NativeQueueError("reply lost")
        await self.server._submit_native_queue_item(item)
        self.assertEqual(item.state, "native_submitting")
        self.server.native_daemon_guard.recover.assert_not_awaited()
        self.server.codex_queue.transition(item.queue_id, "waiting_user")
        self.assertFalse(item.public()["canRetryNative"])
        self.assertFalse(self.server.codex_queue.retry(item.queue_id)[1])

    async def test_unloaded_thread_is_explained_without_resume_or_resend(self) -> None:
        item = self.item()
        self.server.codex_native_queue.list.return_value = [native_entry(item.queue_id, item.text)]
        with mock.patch("pc.starly_bridge.rollout_writer_active", return_value=False):
            await self.server._submit_native_queue_item(item)
            await self.server._reconcile_native_queue(item.thread_id)
        self.assertEqual(item.state, "native_queued")
        self.assertIn("任务未加载", item.error)
        self.assertIn("桌面打开不代表已就绪", item.error)
        self.assertIn("可等待或取消", item.error)
        self.server.codex_native_queue.add.assert_awaited_once()
        self.server.codex_native_queue.start_queued.assert_not_awaited()
        self.server.codex_native_queue.resume_thread.assert_not_awaited()

    async def test_fresh_item_starts_only_after_shared_daemon_loads_it(self) -> None:
        item = self.item()
        client = self.server.codex_native_queue
        client.list.return_value = [native_entry(item.queue_id, item.text, "exact-native-id")]
        with mock.patch("pc.starly_bridge.rollout_writer_active", return_value=False):
            await self.server._submit_native_queue_item(item)
        client.start_queued.assert_not_awaited()
        self.assertFalse(item.error.startswith("已完成"))
        client.thread_status.return_value = "idle"
        # The recently submitted head is not held for the 10-second diagnostics cache.
        await self.server._reconcile_native_queue(item.thread_id)
        await self.server._reconcile_native_queue(item.thread_id)
        client.start_queued.assert_awaited_once_with(item.thread_id, "exact-native-id")
        client.add.assert_awaited_once()
        client.resume_thread.assert_not_awaited()
        self.assertEqual(item.state, "native_queued")
        self.assertIn("已接受启动", item.error)
        client.list.return_value = []
        with mock.patch("pc.starly_bridge.native_submission_status",
                        return_value={"state": "completed", "turnId": "started-turn"}):
            await self.server._reconcile_native_queue(item.thread_id)
        self.assertEqual(item.state, "completed")

    async def test_lost_start_reply_does_not_retry_or_reenqueue(self) -> None:
        item = self.item()
        client = self.server.codex_native_queue
        client.list.return_value = [native_entry(item.queue_id, item.text)]
        client.thread_status.return_value = "idle"
        client.start_queued.side_effect = NativeQueueError("connection dropped after write")
        await self.server._submit_native_queue_item(item)
        self.assertIn("启动结果待核对", item.error)
        for _ in range(2):
            self.server.codex_native_status_checked_at[item.thread_id] = 0
            await self.server._reconcile_native_queue(item.thread_id)
        client.start_queued.assert_awaited_once()
        client.add.assert_awaited_once()
        self.assertEqual(item.state, "native_queued")

    async def test_busy_start_rejection_leaves_native_entry_unchanged(self) -> None:
        item = self.item()
        client = self.server.codex_native_queue
        client.thread_status.return_value = "idle"
        client.list.return_value = [native_entry(item.queue_id, item.text)]
        client.start_queued.side_effect = NativeQueueRejected("became active")
        await self.server._submit_native_queue_item(item)
        self.server.codex_native_status_checked_at[item.thread_id] = 0
        await self.server._reconcile_native_queue(item.thread_id)
        self.assertEqual(item.state, "native_queued")
        self.assertTrue(item.native_dispatch_pending)
        self.assertEqual(item.error, NATIVE_QUEUE_START_UNCERTAIN)
        client.start_queued.assert_awaited_once()
        client.add.assert_awaited_once()
        client.delete.assert_not_awaited()

    async def test_rechecks_head_after_readiness_without_overtaking_desktop(self) -> None:
        item = self.item()
        client = self.server.codex_native_queue
        client.thread_status.return_value = "idle"
        exact = native_entry(item.queue_id, item.text, "exact")
        client.list.side_effect = [[exact], [native_entry("desktop", "other", "desktop-id"), exact]]
        await self.server._submit_native_queue_item(item)
        client.start_queued.assert_not_awaited()
        client.add.assert_awaited_once()
        self.assertEqual(item.state, "native_queued")

    async def test_does_not_start_persisted_items_or_unfinished_goals(self) -> None:
        item = self.item()
        client = self.server.codex_native_queue
        client.thread_status.return_value = "idle"
        client.goal_status.return_value = "paused"
        client.list.return_value = [native_entry(item.queue_id, item.text)]
        await self.server._submit_native_queue_item(item)
        self.assertIn("未结束的目标", item.error)
        client.start_queued.assert_not_awaited()
        self.server.codex_native_fast_until.clear()  # a new Bridge never opts old items in
        client.goal_status.return_value = None
        self.server.codex_native_status_checked_at[item.thread_id] = 0
        await self.server._reconcile_native_queue(item.thread_id)
        client.start_queued.assert_not_awaited()
        client.add.assert_awaited_once()

    async def test_desktop_writer_and_unknown_writer_are_explained(self) -> None:
        for writer, expected in ((True, "电脑正在使用"), (None, "无法确认")):
            with self.subTest(writer=writer):
                item = self.item("phone-" + str(writer))
                self.server.codex_native_queue.list.return_value = [native_entry(item.queue_id, item.text)]
                with mock.patch("pc.starly_bridge.rollout_writer_active", return_value=writer):
                    await self.server._submit_native_queue_item(item)
                self.assertIn(expected, item.error)
                self.server.codex_native_queue.resume_thread.assert_not_awaited()

    async def test_interrupted_thread_and_unfinished_goal_are_explained(self) -> None:
        for reason in ("interrupted", "goal"):
            with self.subTest(reason=reason):
                item = self.item("phone-" + reason)
                self.server.codex_native_queue.list.return_value = [native_entry(item.queue_id, item.text)]
                self.server.codex_native_queue.latest_turn.return_value = {
                    "state": "interrupted" if reason == "interrupted" else "completed", "turnId": "turn"}
                self.server.codex_native_queue.goal_status.return_value = "active" if reason == "goal" else None
                with mock.patch("pc.starly_bridge.rollout_writer_active", return_value=False):
                    await self.server._submit_native_queue_item(item)
                self.assertIn("已中断" if reason == "interrupted" else "未结束的目标", item.error)
                self.server.codex_native_queue.resume_thread.assert_not_awaited()

    async def test_read_failure_preserves_accepted_queue_without_retry(self) -> None:
        item = self.item()
        self.server.codex_native_queue.list.return_value = [native_entry(item.queue_id, item.text)]
        self.server.codex_native_queue.thread_status.side_effect = NativeQueueError("connection lost")
        await self.server._submit_native_queue_item(item)
        self.assertEqual(item.state, "native_queued")
        self.assertIn("不会自动重发", item.error)
        self.server.codex_native_queue.add.assert_awaited_once()
        self.server.codex_native_queue.resume_thread.assert_not_awaited()

    async def test_pending_notice_refreshes_when_thread_becomes_active(self) -> None:
        item = self.item()
        self.server.codex_native_queue.list.return_value = [native_entry(item.queue_id, item.text)]
        with mock.patch("pc.starly_bridge.rollout_writer_active", return_value=False):
            await self.server._submit_native_queue_item(item)
        self.assertIn("任务未加载", item.error)
        self.server.codex_native_queue.thread_status.return_value = "active"
        self.server.codex_native_status_checked_at[item.thread_id] = time.monotonic() - 11
        await self.server._reconcile_native_queue(item.thread_id)
        self.assertIn("等待当前任务结束", item.error)
        self.server.codex_native_queue.add.assert_awaited_once()
        self.server.codex_native_queue.resume_thread.assert_not_awaited()

    async def test_multiple_pending_items_share_one_thread_status_read(self) -> None:
        first = self.item("first", "first")
        second = self.item("second", "second")
        for item in (first, second):
            self.server.codex_queue.transition(item.queue_id, "native_queued", "已入队，正在确认任务状态")
        self.server.codex_native_queue.list.return_value = [
            native_entry(first.queue_id, first.text, "native-1"),
            native_entry(second.queue_id, second.text, "native-2"),
        ]
        self.server.codex_native_queue.thread_status.return_value = "active"
        await self.server._reconcile_native_queue(first.thread_id)
        self.server.codex_native_queue.thread_status.assert_awaited_once_with(first.thread_id)
        self.assertEqual(first.error, second.error)
        self.server.codex_native_queue.resume_thread.assert_not_awaited()

    async def test_submission_uses_read_only_diagnostics_and_never_resumes(self) -> None:
        item = self.item()
        client = CodexNativeQueueClient()
        entry = native_entry(item.queue_id, item.text)
        responses = {
            "thread/queue/add": {"queuedSubmission": entry},
            "thread/queue/list": {"data": [entry]},
            "thread/read": {"thread": {"id": item.thread_id, "status": {"type": "notLoaded"}}},
            "thread/turns/list": {"data": [{"id": "turn", "status": "completed"}]},
            "thread/goal/get": {"goal": None},
        }
        async def request(method: str, _params: dict[str, object]) -> dict[str, object]:
            return responses[method]
        client.request = mock.AsyncMock(side_effect=request)
        self.server.codex_native_queue = client
        with mock.patch("pc.starly_bridge.rollout_writer_active", return_value=False):
            await self.server._submit_native_queue_item(item)
        self.assertEqual([call.args[0] for call in client.request.await_args_list], [
            "thread/queue/add", "thread/queue/list", "thread/read", "thread/turns/list", "thread/goal/get"])
        self.assertIn("任务未加载", item.error)

    async def test_cancel_expiring_during_native_lookup_does_not_delete(self) -> None:
        item = self.item()
        self.server.codex_queue.transition(item.queue_id, "native_submitting")
        self.server.codex_queue.transition(item.queue_id, "native_queued")
        with mock.patch("time.time", return_value=1000) as clock:
            async def slow_list(_thread_id):
                clock.return_value = 1012
                return [native_entry(item.queue_id, item.text, "owned-native")]

            self.server.codex_native_queue.list.side_effect = slow_list
            with mock.patch("pc.starly_bridge.native_submission_status", return_value=None):
                await self.server._cancel_codex_queue_item(object(), item.queue_id, "cancel", 1010000)
        self.server.codex_native_queue.list.assert_awaited_once()
        self.server.codex_native_queue.delete.assert_not_awaited()
        self.assertEqual(item.state, "native_queued")
        self.assertEqual(self.server._send_error.await_args.args[-2:], ("cancel", "codex_queue_cancel"))

    async def test_cancel_deletes_only_exact_native_item(self) -> None:
        item = self.item()
        self.server.codex_queue.transition(item.queue_id, "native_submitting")
        self.server.codex_queue.transition(item.queue_id, "native_queued")
        self.server.codex_native_queue.list.return_value = [
            native_entry("other", "other text", "other-native"),
            native_entry(item.queue_id, item.text, "owned-native"),
        ]
        await self.server._cancel_codex_queue_item(object(), item.queue_id, "cancel")
        self.server.codex_native_queue.delete.assert_awaited_once_with("thread-1", "owned-native")
        self.assertEqual(item.state, "canceled")
        self.assertEqual(self.server._send_json.await_args.args[1]["operation"], "codex_queue_cancel")

    async def test_cancel_race_with_started_turn_is_not_reported_canceled(self) -> None:
        item = self.item()
        self.server.codex_queue.transition(item.queue_id, "native_submitting")
        self.server.codex_queue.transition(item.queue_id, "native_queued")
        with mock.patch("pc.starly_bridge.native_submission_status",
                        return_value={"state": "running", "turnId": "turn-1"}):
            await self.server._cancel_codex_queue_item(object(), item.queue_id, "cancel")
        self.assertEqual(item.state, "running")
        self.server.codex_native_queue.delete.assert_not_awaited()
        self.server._send_error.assert_awaited_once()

    async def test_missing_native_item_can_be_closed_without_claiming_cancellation(self) -> None:
        item = self.item()
        self.server.codex_queue.transition(item.queue_id, "native_submitting")
        self.server.codex_queue.transition(item.queue_id, "waiting_user")
        with mock.patch("pc.starly_bridge.native_submission_status", return_value=None):
            await self.server._cancel_codex_queue_item(object(), item.queue_id, "cancel")
        self.assertEqual(item.state, "unconfirmed")
        self.assertIn("未知", item.error)
        self.server.codex_native_queue.delete.assert_not_awaited()
        self.server.codex_native_queue.add.assert_not_awaited()
        self.server._send_error.assert_not_awaited()
        self.assertEqual(self.server._send_json.await_args.args[1]["queueItem"]["state"],
                         "unconfirmed")
        self.assertFalse(await self.server._reconcile_native_queue(item.thread_id))
        self.assertIsNone(self.server._next_dispatchable_codex_queue_item(item.thread_id))

    async def test_unconfirmed_submission_can_cancel_exact_native_entry(self) -> None:
        item = self.item()
        self.server.codex_queue.transition(item.queue_id, "native_submitting")
        self.server.codex_native_queue.list.return_value = [native_entry(item.queue_id, item.text)]
        with mock.patch("pc.starly_bridge.native_submission_status", return_value=None):
            await self.server._cancel_codex_queue_item(object(), item.queue_id, "cancel")
        self.server.codex_native_queue.delete.assert_awaited_once()
        self.assertEqual(item.state, "canceled")

    async def test_conflicting_client_identity_never_deletes_other_entry(self) -> None:
        item = self.item()
        self.server.codex_queue.transition(item.queue_id, "native_submitting")
        self.server.codex_queue.transition(item.queue_id, "native_queued")
        self.server.codex_native_queue.list.return_value = [native_entry(item.queue_id, "different")]
        await self.server._cancel_codex_queue_item(object(), item.queue_id, "cancel")
        self.server.codex_native_queue.delete.assert_not_awaited()
        self.assertNotEqual(item.state, "canceled")

    async def test_unconfirmed_delete_is_not_reported_as_canceled(self) -> None:
        item = self.item()
        self.server.codex_queue.transition(item.queue_id, "native_submitting")
        self.server.codex_queue.transition(item.queue_id, "native_queued")
        self.server.codex_native_queue.list.return_value = [native_entry(item.queue_id, item.text)]
        self.server.codex_native_queue.delete.side_effect = NativeQueueError("already consumed")
        with mock.patch("pc.starly_bridge.native_submission_status", return_value=None):
            await self.server._cancel_codex_queue_item(object(), item.queue_id, "cancel")
        self.assertEqual(item.state, "native_queued")
        self.assertIn("待核对", item.error)
        self.server._send_error.assert_awaited_once()

    async def test_native_items_can_queue_behind_active_native_turn(self) -> None:
        first = self.item("first", "first")
        self.server.codex_queue.transition(first.queue_id, "native_submitting")
        self.server.codex_queue.transition(first.queue_id, "running")
        second = self.item("second", "second")
        self.assertIs(self.server._next_dispatchable_codex_queue_item("thread-1"), second)
        legacy = CodexQueueItem("legacy", "thread-1", "legacy", delivery_mode="background")
        self.server.codex_queue.enqueue(legacy)
        self.server.codex_queue.transition(second.queue_id, "native_queued")
        self.assertIsNone(self.server._next_dispatchable_codex_queue_item("thread-1"))

    async def test_preuploaded_native_photos_one_submission_and_exact_receipt(self) -> None:
        server = self.server
        owner = object()
        server._start_codex_queue_worker = mock.Mock()
        for i in (1, 0):
            encoded = PHOTOS[i].split(",")[1]
            raw = base64.b64decode(encoded)
            await server._handle_message(owner, json.dumps({
                "id": f"frame-{i}", "type": "codex_image_stage", "transferId": f"img-{i}",
                "originalRequestId": f"img-{i}", "originalOperation": "codex_image_stage",
                "imageMimeType": "image/jpeg", "imageBytes": len(raw), "chunkCount": 1, "chunkIndex": 0,
                "sha256": hashlib.sha256(raw).hexdigest(), "data": encoded}))
        self.addCleanup(server._stage_expiry.cancel)
        self.assertFalse(server.codex_queue.items)
        send = dict(type="codex_image_send", id="phone-key", deliveryMode="native_queue", threadId="thread-1",
                    imageStageIds=["img-0", "img-1"], imageBatchCount=2, text="describe")
        for duplicate in (False, True):
            await server._handle_message(owner, json.dumps(send))
            ack = server._send_json.await_args.args[1]
            self.assertEqual(ack["type"], "ack")
            self.assertEqual(ack["duplicate"], duplicate)
            self.assertEqual(ack["queueItem"]["imageCount"], 2)
            self.assertNotIn("base64", json.dumps(ack))
        server._send_error.assert_not_awaited()
        await server._handle_message(owner, json.dumps(dict(send, imageStageIds=["img-1", "img-0"])))
        server._send_error.assert_awaited_once()
        self.assertEqual(len(server.codex_queue.items), 1)
        item = server.codex_queue.items[0]
        client = server.codex_native_queue
        client.list.return_value = [photo_entry(item.queue_id)]
        client.thread_status.side_effect = None
        client.thread_status.return_value = "active"
        client.latest_turn.return_value = {"state": "inProgress", "turnId": "busy"}
        await asyncio.gather(server._submit_native_queue_item(item), server._submit_native_queue_item(item))
        client.add.assert_awaited_once_with("thread-1", item.queue_id, "describe", PHOTOS)
        self.assertEqual(item.state, "native_queued")
        self.assertEqual(item.steer_target(), "")
        self.assertNotIn("引导", item.public()["error"])
        client.start_queued.assert_not_awaited()
        client.resume_thread.assert_not_awaited()
        client.list.return_value = []
        with mock.patch("pc.starly_bridge.native_submission_status",
                        return_value={"state": "completed", "turnId": "exact"}) as status:
            await server._reconcile_native_queue(item.thread_id)
            status.assert_called_once_with(item.thread_id, item.queue_id, item.enqueued_at)
        self.assertEqual(item.state, "completed")
        client.add.assert_awaited_once()

    async def test_native_image_ack_loss_restart_cancel_checks_each_photo(self):
        server = self.server
        item = CodexQueueItem("photos-only", "thread-1", "", image_data=PHOTOS, delivery_mode="native_queue")
        server.codex_queue.enqueue(item)
        client = server.codex_native_queue
        client.add.side_effect = NativeQueueError("lost receipt")
        await server._submit_native_queue_item(item)
        server.codex_queue = self.reload_steer_store()
        recovered = server.codex_queue.get(item.queue_id)
        self.assertEqual(recovered.state, "native_submitting")
        self.assertEqual(recovered.image_data, PHOTOS)
        client.list.return_value = [photo_entry(item.queue_id, "")]
        await server._reconcile_native_queue(item.thread_id)
        self.assertEqual(recovered.state, "native_queued")
        client.add.assert_awaited_once()
        for images in [PHOTOS[:1], PHOTOS[::-1], [PHOTOS[0], PHOTOS[0]]]:
            client.list.return_value = [photo_entry(item.queue_id, "", images)]
            await server._cancel_codex_queue_item(object(), item.queue_id, "cancel-wrong")
            client.delete.assert_not_awaited()
        client.list.return_value = [photo_entry(item.queue_id, "")]
        with mock.patch("pc.starly_bridge.native_submission_status", return_value=None):
            await server._cancel_codex_queue_item(object(), item.queue_id, "cancel-owned")
        client.delete.assert_awaited_once_with(item.thread_id, "photo-native")
        self.assertEqual(recovered.state, "canceled")
        client.add.assert_awaited_once()

    async def test_duplicate_request_does_not_create_second_native_item(self) -> None:
        first = self.item()
        duplicate, created = self.server.codex_queue.enqueue(
            CodexQueueItem(first.queue_id, first.thread_id, first.text, delivery_mode="native_queue"))
        self.assertFalse(created)
        self.assertIs(first, duplicate)
        with self.assertRaises(ValueError):
            self.server.codex_queue.enqueue(
                CodexQueueItem(first.queue_id, first.thread_id, "other", delivery_mode="native_queue"))

    async def test_desktop_question_switch_syncs_to_paired_routes_only(self) -> None:
        server = self.server
        server.loop = asyncio.get_running_loop()
        server.stop_event = asyncio.Event()
        server.native_question_task = None
        server.native_question_publish_task = None
        server.codex = None
        server.config = mock.Mock(native_questions_enabled=True, revoked_phone_ids=set(),
                                  gateway_peer_public_keys={"phone": "key"}, gateway_verified_peer_keys={})
        server.native_questions = NativeQuestionObserver(lambda _: None, server._native_questions_changed,
                                                        wire=mock.Mock())
        lan = mock.Mock(send=mock.AsyncMock())
        public = GatewayRelayConnection(mock.Mock(connection=object(), send_payload=mock.AsyncMock()), "phone")
        server.connections = {public}
        server.gateway_connections = {"phone": public}
        server.lan_phone_connections = {lan: "local"}
        server._log_wire = mock.Mock()
        server._broadcast = BridgeServer._broadcast.__get__(server)
        self.assertFalse(server._has_question_peer(), "unverified relay cannot start the listener")
        server.connections.add(lan)
        self.assertTrue(server._has_question_peer())
        self.assertEqual(server.question_status(), "等待手机")
        observer = server.native_questions
        observer.peer_online = True
        self.assertEqual(server.question_status(), "等待共享服务")
        observer.available = observer.synced = True
        self.assertEqual(server.question_status(), "监听就绪")
        observer.attached.add("task")
        observer.waiting.add("task")
        observer.consume({"method": "item/tool/requestUserInput", "id": 2, "params": {
            "threadId": "task", "turnId": "turn", "itemId": "item", "isBlocking": True,
            "questions": [{"id": "one", "question": "Example?"}]}})
        await server.native_question_publish_task
        self.assertEqual(server.question_status(), "等待回答")
        first = json.loads(lan.send.await_args.args[0])
        self.assertEqual(len(first["questions"]), 1)
        public.client.send_payload.assert_not_awaited()
        await server._send_codex_queue_snapshot(public)
        self.assertEqual(server._send_json.await_args.args[1]["nativeQuestions"]["questions"], [])
        server.config.gateway_verified_peer_keys["phone"] = "key"
        self.assertTrue(server._question_peer(public))
        await server._send_codex_queue_snapshot(public)
        self.assertEqual(server._send_json.await_args.args[1]["nativeQuestions"]["questions"], first["questions"])
        server.config.native_questions_enabled = False
        server.apply_question_preference()
        await asyncio.sleep(0)
        await server.native_question_publish_task
        off = json.loads(lan.send.await_args.args[0])
        self.assertEqual(off["epoch"], first["epoch"])
        self.assertGreater(off["revision"], first["revision"])
        self.assertFalse(off["enabled"])
        self.assertEqual(off["questions"], [])
        self.assertEqual(public.client.send_payload.await_args.args[0], off)
        self.assertEqual(server.question_status(), "已关闭")
        server.config.revoked_phone_ids.add("local")
        public.client.connection = None
        self.assertFalse(server._has_question_peer())
        server.codex_native_queue.add.assert_not_awaited()
        server.codex_native_queue.start_queued.assert_not_awaited()
        server.native_daemon_guard.recover.assert_not_awaited()

    async def test_completion_emitted_once_even_without_terminal_retention(self) -> None:
        q = self.server.codex_queue
        q.terminal_limit = 0
        item = CodexQueueItem("old", "t", "fixture")
        q.enqueue(item)
        q.transition("old", "completed")
        self.assertNotIn(item, q.items)
        await self.server._broadcast_codex_queue_thread("completed", item)
        self.server._broadcast.assert_awaited_once()
        receipt = self.server._broadcast.await_args.args[0]["item"]
        self.assertEqual((receipt["queueId"], receipt["state"]), ("old", "completed"))
        self.assertFalse(q.enqueue(CodexQueueItem("old", "t", "fixture"))[1])
        self.server.codex_native_queue.add.assert_not_awaited()

    async def test_snapshot_and_events_have_monotonic_queue_versions(self) -> None:
        item = self.item()
        self.server.codex = None
        await self.server._broadcast_codex_queue_thread("queued", item)
        first = self.server._broadcast.await_args.args[0]
        await self.server._send_codex_queue_snapshot(object(), "snapshot")
        snapshot = self.server._send_json.await_args.args[1]
        self.assertEqual(snapshot["nativeQuestions"], {
            "epoch": "disabled-" + snapshot["queueEpoch"], "revision": 0,
            "enabled": False, "available": False, "questions": [],
        })
        await self.server._broadcast_codex_queue_thread("position_changed", item)
        second = self.server._broadcast.await_args.args[0]
        self.assertEqual(first["queueEpoch"], snapshot["queueEpoch"])
        self.assertEqual(first["queueRevision"], snapshot["queueRevision"])
        self.assertEqual(second["queueRevision"], first["queueRevision"] + 1)


class NativeHistoryTests(unittest.TestCase):
    def test_exact_client_id_controls_turn_terminal_status(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "history.jsonl"
            records = [
                {"timestamp": "2026-11-13T05:00:00Z", "type": "event_msg",
                 "payload": {"type": "item_completed", "turn_id": "first",
                             "item": {"type": "UserMessage", "client_id": "client-a"}}},
                {"timestamp": "2026-11-13T05:00:01Z", "type": "event_msg",
                 "payload": {"type": "task_complete", "turn_id": "first"}},
                {"timestamp": "2026-11-13T05:00:02Z", "type": "event_msg",
                 "payload": {"type": "item_completed", "turn_id": "second",
                             "item": {"type": "UserMessage", "client_id": "client-b"}}},
            ]
            path.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")
            with mock.patch("pc.codex_client._find_rollout_file", return_value=path):
                self.assertEqual(native_submission_status("thread", "client-a"),
                                 {"state": "completed", "turnId": "first"})
                self.assertEqual(native_submission_status("thread", "client-b"),
                                 {"state": "running", "turnId": "second"})
                self.assertIsNone(native_submission_status("thread", "different"))
                with mock.patch("pc.codex_client.rollout_writer_active", return_value=False), \
                        mock.patch("pc.codex_client.time.time", return_value=path.stat().st_mtime + 10):
                    self.assertEqual(native_submission_status("thread", "client-b"),
                                     {"state": "delivered", "turnId": "second"})


if __name__ == "__main__":
    unittest.main()
