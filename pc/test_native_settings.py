"""Only in-memory clients and queues: never connect to the installed daemon."""
import asyncio
from pathlib import Path
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from pc.codex_native_queue import NativeQueueError, NativeQueueRejected
from pc.codex_native_settings import (NativeSettingsService, TemporarySettingsClient,
                                      GET_SETTINGS, APPLY_SETTINGS, GET_QUEUED, APPLY_QUEUED)
from pc.codex_queue import CodexQueueItem, CodexQueueStore
from pc.starly_bridge import BridgeServer

THREAD = "01234567-1234-1234-aaaa-000000000001"
OTHER = "01234567-1234-1234-aaaa-000000000002"


class FakeClient:
    def __init__(self):
        self.live = {"model": "astra", "effort": "medium", "serviceTier": "default"}
        self.models = [{"model": name, "supportedReasoningEfforts": [
            {"reasoningEffort": v} for v in ("low", "medium", "high", "persistent")],
            "defaultReasoningEffort": "medium", "serviceTiers": [{"id": "priority"}]}
            for name in ("astra", "sol", "hidden")]
        self.models[1]["serviceTiers"].append({"id": "ultrafast"})
        self.models[2]["hidden"] = True
        self.entries = []
        self.writes = []
        self.fail = None
        self.closed = 0
        self.status = "idle"
        self.latest = {"turnId": "last", "state": "completed"}
        self.goal = None
        self.resumes = 0
        self.after_resume = None

    async def read_settings(self, thread, *, inspect_unloaded=False):
        if inspect_unloaded:
            return {**self.live, "status": self.status}
        return dict(self.live) if self.status != "notLoaded" else {}

    async def latest_turn(self, thread):
        return self.latest

    async def thread_status(self, thread):
        return self.status

    async def goal_status(self, thread):
        return self.goal

    async def resume_thread(self, thread):
        self.resumes += 1
        self.status = "idle"
        if self.after_resume:
            self.after_resume()

    async def list(self, thread, *, ids_only=False):
        assert ids_only
        return self.entries

    async def request(self, method, params):
        if method == "model/list":
            return {"data": self.models}
        if method != "thread/settings/update":
            raise AssertionError(method)
        self.writes.append(params)
        if self.fail:
            raise self.fail
        self.live.update({k: v for k, v in params.items() if k != "threadId"})
        return {}

    async def close(self):
        self.closed += 1


class NativeSettingsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = FakeClient()
        self.service = NativeSettingsService(lambda _: None, lambda: self.client,
                                             temporary_factory=lambda: self.client)
        self.addAsyncCleanup(self.service.close)
        self.lock = asyncio.Lock()
        self.valid = True
        self.local = ()

    async def execute(self, packet, peer="phone"):
        return await self.service.execute(peer, packet, self.lock, lambda: self.valid, lambda: self.local)

    async def read(self, peer="phone"):
        return await self.execute({"type": GET_SETTINGS, "threadId": THREAD}, peer)

    def edit(self, view, **changes):
        return {"type": APPLY_SETTINGS, "threadId": THREAD, "ticket": view["ticket"],
                "model": "sol", "effort": "low", "serviceTier": "priority", **changes}

    async def test_apply_only_requested_settings_and_never_replay(self):
        view = await self.read()
        self.assertFalse(view["queued"])
        self.assertEqual([o["model"] for o in view["models"]], ["astra", "sol"])
        self.assertNotIn("persistent", view["models"][0]["efforts"])
        packet = self.edit(view, permissions="admin", text="do not send", approvalPolicy="never")
        first, duplicate = await asyncio.gather(self.execute(packet), self.execute(packet))
        self.assertTrue(first["applied"])
        self.assertEqual(first["serviceTier"], "priority")
        self.assertIn("error", duplicate)
        self.assertEqual(self.client.writes, [{"threadId": THREAD, "model": "sol", "effort": "low",
                                              "serviceTier": "priority"}])
        await self.execute(self.edit(await self.read(), serviceTier="default"))
        self.assertEqual(self.client.writes[-1], {"threadId": THREAD, "serviceTier": "default"})

    async def test_speed_catalog_fallback_only_when_modern_field_is_missing(self):
        for model in self.client.models:
            model["additionalSpeedTiers"] = ["fast", "ultrafast", "unknown"]
        del self.client.models[0]["serviceTiers"]
        self.client.models[1]["serviceTiers"] = []
        options = (await self.read())["models"]
        self.assertEqual(options[0]["tiers"], ["default", "fast", "ultrafast"])
        self.assertEqual(options[1]["tiers"], ["default"])

    async def test_background_worker_dispatches_override_once_with_original_id_and_permissions(self):
        bridge = object.__new__(BridgeServer)
        bridge.codex = SimpleNamespace(send_message=AsyncMock(return_value={}))
        bridge._ensure_codex_queue_runtime = Mock()
        bridge.codex_queue_turns = {}
        bridge.codex_queue_terminal_events = {}
        bridge.codex_queue_terminal_results = {}
        bridge._transition_codex_queue_item = AsyncMock()
        bridge._schedule_codex_refresh = AsyncMock()
        bridge._await_codex_queue_terminal = AsyncMock(return_value="completed")
        bridge._finish_queue_submission = AsyncMock()
        item = CodexQueueItem("original", THREAD, "question", model="old", permission_mode="readOnly",
                              queued_settings=("sol", "low", "priority"))
        await bridge._execute_codex_queue_item(item, {})
        bridge.codex.send_message.assert_awaited_once_with(
            THREAD, "question", "sol", "low", "readOnly", "", "priority", allow_steer=False,
            client_user_message_id="original")
        self.assertFalse(item.dispatching)
        bridge._finish_queue_submission.assert_awaited_once_with(item, "completed")

    async def test_unknown_speed_omits_tier_on_effort_only_changes(self):
        del self.client.live["serviceTier"]
        view = await self.read()
        self.assertEqual(view["serviceTier"], "")
        result = await self.execute(self.edit(view, model="astra", serviceTier=""))
        self.assertTrue(result["applied"])
        self.assertEqual(self.client.writes, [{"threadId": THREAD, "effort": "low"}])

    async def test_unsupported_model_effort_and_speed_and_changed_catalog_fail_closed(self):
        for patch in ({"model": "hidden"}, {"model": "unknown"}, {"model": []}, {"effort": "persistent"},
                      {"effort": "invented"}, {"serviceTier": "ultra"}, {"serviceTier": ""},
                      {"model": "astra", "serviceTier": "ultrafast"}):
            self.assertIn("error", await self.execute(self.edit(await self.read(), **patch)))
        view = await self.read()
        self.client.models[1]["serviceTiers"] = []
        self.assertIn("error", await self.execute(self.edit(view)))
        self.assertFalse(self.client.writes)

    async def test_different_peer_thread_and_switch_cannot_reuse_view(self):
        packet = self.edit(await self.read())
        self.assertIn("error", await self.execute(packet, "other-phone"))
        self.assertIn("error", await self.execute({**packet, "threadId": OTHER}))
        packet = self.edit(await self.read())
        self.service.detach("phone")
        self.assertIn("error", await self.execute(packet))
        self.assertFalse(self.client.writes)

    async def test_queued_requires_explicit_confirmation_and_detects_late_change(self):
        view = await self.read()
        self.local = ("unsent",)
        self.assertIn("error", await self.execute(self.edit(view)))
        self.client.entries = [{"id": "first", "input": ["private"]}]
        view = await self.read()
        self.assertTrue(view["queued"])
        self.assertNotIn("private", str(view))
        self.assertIn("error", await self.execute(self.edit(view)))
        view = await self.read()
        self.client.entries = [{"id": "second"}]
        self.assertIn("error", await self.execute(self.edit(view, confirmQueued=True)))
        self.assertFalse(self.client.writes)
        self.assertTrue((await self.execute(self.edit(await self.read(), confirmQueued=True)))["applied"])
        self.assertEqual(len(self.client.writes), 1)

    async def test_temporary_attach_is_explicit_single_use_and_closes(self):
        self.client.status = "notLoaded"
        self.service.writer_probe = Mock(return_value=False)
        view = await self.read()
        self.assertTrue(view["temporary"])
        self.assertIn("error", await self.execute(self.edit(view)))
        self.assertIn("error", await self.execute(self.edit(await self.read(), confirmTemporary=1)))
        self.assertFalse(self.client.resumes)
        stale = self.edit(view, confirmTemporary=True)
        current = self.edit(await self.read(), confirmTemporary=True)
        self.assertIn("error", await self.execute(stale))
        before = self.client.closed
        self.assertTrue((await self.execute(current))["applied"])
        self.assertEqual(self.client.resumes, 1)
        self.assertEqual(self.client.closed, before + 1)
        self.assertIn("error", await self.execute(current))
        self.assertEqual(len(self.client.writes), 1)
        self.assertNotIn(view["ticket"], str(BridgeServer._safe_log_value(stale)))

    async def test_unloaded_with_writer_uncertainty_pending_turn_goal_or_queue_is_read_only(self):
        self.client.status = "notLoaded"
        for writer, latest, goal, entries, local in [
                (True, self.client.latest, None, [], ()), (None, self.client.latest, None, [], ()),
                (False, None, None, [], ()), (False, {"turnId": "last", "state": "inProgress"}, None, [], ()),
                (False, self.client.latest, "paused", [], ()),
                (False, self.client.latest, None, [{"id": "q"}], ()),
                (False, self.client.latest, None, [], ("in-flight",))]:
            self.service.writer_probe = Mock(return_value=writer)
            self.client.latest, self.client.goal, self.client.entries = latest, goal, entries
            self.local = local
            result = await self.read()
            self.assertIn("readOnly", result)
            self.assertNotIn("ticket", result)
            self.assertEqual([m["model"] for m in result["models"]], ["astra", "sol"])
            self.assertIn("error", await self.execute(self.edit({**result, "ticket": "0" * 32})))
            self.assertEqual(result["model"], "astra")
        self.assertFalse(self.client.resumes or self.client.writes)

    async def test_short_lived_helper_is_only_writer_and_shared_reads_after_close(self):
        self.client.status = "notLoaded"
        helper = FakeClient()
        helper.status = "notLoaded"
        def flush():
            self.client.live = dict(helper.live)
        helper.close = AsyncMock(side_effect=flush)
        self.service.temporary_factory = Mock(return_value=helper)
        self.service.writer_probe = Mock(return_value=False)
        view = await self.read()
        self.service.temporary_factory.assert_not_called()
        response = await self.execute(self.edit(view, confirmTemporary=True))
        self.assertTrue(response["temporary"] and response["applied"])
        self.assertFalse(self.client.writes or self.client.resumes)
        self.assertEqual(helper.resumes, 1)
        self.assertEqual(len(helper.writes), 1)
        helper.close.assert_awaited_once()
        self.assertEqual((await self.read())["serviceTier"], "priority")
        writer = TemporarySettingsClient()
        for forbidden in ("turn/start", "turn/steer", "thread/queue/add", "thread/queue/start", "thread/archive"):
            with self.assertRaises(NativeQueueError):
                await writer._send_json({"method": forbidden})

    async def test_delayed_or_expired_confirmation_does_not_open_a_writer(self):
        self.client.status = "notLoaded"
        self.service.writer_probe = Mock(return_value=False)
        view = await self.read()
        ticket, _, before = self.service.views["phone"]
        self.service.views["phone"] = (ticket, time.monotonic() - 1, before)
        self.assertIn("error", await self.execute(self.edit(view, confirmTemporary=True)))
        view = await self.read()
        self.client.latest = {"turnId": "different", "state": "completed"}
        self.assertIn("error", await self.execute(self.edit(view, confirmTemporary=True)))
        self.assertFalse(self.client.resumes or self.client.writes)

    async def test_temporary_attach_blocks_races_before_and_after_resume(self):
        self.client.status = "notLoaded"
        self.service.writer_probe = Mock(side_effect=[False, False, True])
        result = await self.execute(self.edit(await self.read(), confirmTemporary=True))
        self.assertIn("error", result)
        self.assertFalse(self.client.resumes)
        self.service.writer_probe = Mock(return_value=False)
        for event in [
                lambda: setattr(self.client, "status", "active"),
                lambda: setattr(self.client, "latest", {"turnId": "other", "state": "completed"}),
                lambda: setattr(self.client, "goal", "active"),
                lambda: setattr(self.client, "entries", [{"id": "late"}]),
                lambda: setattr(self, "local", ("other",)),
                lambda: setattr(self, "valid", False),
                lambda: self.client.live.update({"model": "sol"}),
                Mock(side_effect=NativeQueueRejected("writer"))]:
            self.client = FakeClient()
            self.valid = True
            self.local = ()
            self.client.status = "notLoaded"
            self.client.after_resume = event
            result = await self.execute(self.edit(await self.read(), confirmTemporary=True))
            self.assertIn("error", result)
            self.assertEqual(self.client.resumes, 1)
            self.assertEqual(self.client.closed, 2)
            self.assertFalse(self.client.writes)

    async def test_detects_desktop_changes_and_rechecks_authority_inside_lock(self):
        view = await self.read()
        self.client.live["serviceTier"] = "priority"
        self.assertIn("error", await self.execute(self.edit(view)))
        packet = self.edit(await self.read())
        async with self.lock:
            action = asyncio.create_task(self.execute(packet))
            await asyncio.sleep(0)
            self.valid = False
        self.assertIn("error", await action)
        self.assertFalse(self.client.writes)

    async def test_unloaded_never_resumes_and_lost_reply_is_not_retried(self):
        self.client.live = {}
        self.assertIn("未加载", (await self.read())["error"])
        self.client.live = {"model": "astra", "effort": "low"}
        self.client.fail = NativeQueueError("sensitive detail")
        packet = self.edit(await self.read())
        result = await self.execute(packet)
        self.assertTrue(result["uncertain"])
        self.assertNotIn("sensitive", str(result))
        self.assertIn("error", await self.execute(packet))
        self.assertEqual(len(self.client.writes), 1)
        self.client.fail = NativeQueueRejected("no")
        self.assertIn("拒绝", (await self.execute(self.edit(await self.read())))["error"])

    async def test_background_override_does_not_change_original_receipt_or_session(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "queue.json"
            store = CodexQueueStore(path, lambda s: s[::-1], lambda s: s[::-1])
            def original():
                return CodexQueueItem("q", THREAD, "hello", model="astra", effort="medium",
                                      permission_mode="readOnly", service_tier="default")
            item, _ = store.enqueue(original())
            get = {"type": GET_QUEUED, "queueId": "q", "threadId": THREAD}
            async def run(packet, who="phone"):
                return await self.service.execute_queued(who, packet, lambda: True, store)
            def edit(view):
                return {**self.edit(view), "type": APPLY_QUEUED, "queueId": "q"}
            first = await run(get)
            late = await run(get, "tablet")
            self.assertTrue(item.public()["canEditSettings"])
            self.assertTrue((await run(edit(first)))["applied"])
            self.assertIn("error", await run(edit(first)))
            self.assertIn("error", await run({**edit(late), "effort": "high"}, "tablet"))
            self.assertNotIn("sol", path.read_text(encoding="utf8"))
            store.load()
            restored, created = store.enqueue(original())
            self.assertFalse(created)
            self.assertEqual(restored.effective_settings(), ("sol", "low", "priority"))
            self.assertEqual(restored.permission_mode, "readOnly")
            self.assertEqual(len(store.items), 1)
            self.assertIn("error", await self.execute(self.edit(await run(get))))
            self.assertIn("error", await run(edit(await self.read())))
            change = edit(await run(get))
            restored.dispatching = True
            self.assertIn("error", await run(change))
            self.assertNotIn("canEditSettings", restored.public())
            restored.dispatching = False
            store.transition("q", "running")
            self.assertIn("error", await run(get))
            self.assertFalse(self.client.writes)
            self.assertFalse(self.client.resumes)

    async def test_background_editor_rechecks_target_after_model_discovery(self):
        item = CodexQueueItem("q", THREAD, "hello", model="sol", effort="low")
        store = SimpleNamespace(get=lambda _: item, update_settings=Mock())
        get = {"type": GET_QUEUED, "queueId": "q", "threadId": THREAD}
        async def run(packet):
            return await self.service.execute_queued("phone", packet, lambda: True, store)
        for mode in ("native_queue", "cdp", "desktop"):
            item.delivery_mode = mode
            self.assertIn("error", await run(get))
        item.delivery_mode = "background"
        view = await run(get)
        async def race(method, params):
            item.dispatching = True
            return {"data": self.client.models}
        self.client.request = race
        result = await run({**self.edit(view), "type": APPLY_QUEUED, "queueId": "q"})
        self.assertIn("error", result)
        store.update_settings.assert_not_called()

    async def test_bridge_requires_current_authenticated_watch_session_and_deadline(self):
        bridge = object.__new__(BridgeServer)
        bridge.connection_watches = {"phone": THREAD}
        bridge.connections = {"phone"}
        bridge.lan_phone_connections = {"phone": "phone-id"}
        bridge.config = SimpleNamespace(revoked_phone_ids=set())
        bridge.native_settings = self.service
        bridge.codex_queue = SimpleNamespace(items=[], load_error="")
        bridge.sync_session = "session"
        bridge.codex_native_queue_locks = {}
        bridge._log_wire = lambda *_args: None
        bridge._send_json = AsyncMock()
        bridge._send_error = AsyncMock()
        meta = {"syncSession": "session", "expiresAt": int(time.time()*1000)+15000}
        request = {**meta, "type": GET_SETTINGS, "id": "open", "threadId": THREAD}
        await bridge._handle_message("stranger", request)
        for changes in ({"threadId": OTHER}, {"syncSession": "old"}, {"expiresAt": 1}):
            await bridge._handle_message("phone", {**request, **changes})
        self.assertFalse(self.service.jobs)
        self.assertFalse(self.client.closed)
        await bridge._handle_message("phone", request)
        await self.service.jobs["phone"]
        response = bridge._send_json.await_args.args[1]
        self.assertEqual(response["id"], "open")
        self.assertEqual(response["type"], "codex_native_settings")
        apply = {**self.edit(response), **meta, "id": "apply"}
        bridge.config.revoked_phone_ids.add("phone-id")
        await bridge._handle_message("phone", apply)
        self.assertFalse(self.service.jobs)
        bridge.config.revoked_phone_ids.clear()
        await bridge._handle_message("phone", apply)
        await self.service.jobs["phone"]
        result = bridge._send_json.await_args.args[1]
        self.assertTrue(result["applied"])
        self.assertEqual(result["id"], "apply")
        self.assertEqual(result["operation"], APPLY_SETTINGS)
        self.assertEqual(len(self.client.writes), 1)

    async def test_concurrent_editor_cannot_silently_replace_a_pending_edit(self):
        gate = asyncio.Event()
        send = AsyncMock()
        self.assertTrue(self.service.start("phone", gate.wait, send))
        self.assertFalse(self.service.start("phone", gate.wait, send))
        await asyncio.sleep(0)
        self.service.detach("phone")
        gate.set()
        await asyncio.sleep(0)
        send.assert_not_awaited()
