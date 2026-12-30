import asyncio
import json
from types import SimpleNamespace
import time
import unittest
from unittest.mock import AsyncMock

from pc.codex_predictions import PredictionClient, PredictionService, parse_suggestion
from pc.starly_bridge import BridgeServer


PARENT = "00000000-0000-0000-0000-000000000001"
SOURCE = "turn-1"


class ScriptedClient(PredictionClient):
    def __init__(self):
        super().__init__()
        self.calls = []
        self.status = "idle"
        self.goal = None
        self.queue = []
        self.fork = {"ephemeral": True, "id": "scratch", "forkedFromId": PARENT}
        self.isolated = {"ephemeral": True, "id": "temporary"}
        self.summary = {"id": SOURCE, "status": "completed", "items": [
            {"type": "userMessage", "content": [{"type": "text", "text": "列两个主题"},
                                                {"type": "image", "url": "image-data"}]},
            {"type": "commandExecution", "aggregatedOutput": "tool-output"},
            {"type": "agentMessage", "phase": "commentary", "text": "过程"},
            {"type": "agentMessage", "phase": "final_answer", "text": "阅读与家庭"}]}
        self.process = SimpleNamespace(returncode=None)
        self.close = AsyncMock()
        self._receive_json = AsyncMock(side_effect=AssertionError("unexpected extra read"))

    async def request(self, method, params):
        self.calls.append((method, params))
        if method == "thread/read":
            return {"thread": {"id": PARENT, "status": {"type": self.status}}}
        if method == "thread/turns/list":
            if params["itemsView"] == "summary":
                return {"data": [self.summary]}
            return {"data": [{"id": SOURCE, "status": "completed"}]}
        if method == "thread/goal/get":
            return {"goal": self.goal}
        if method == "thread/queue/list":
            return {"data": self.queue}
        if method == "thread/fork":
            return {"thread": self.fork}
        if method == "thread/start":
            return {"thread": self.isolated}
        if method == "turn/start":
            # Intentionally available before the turn/start response.
            self.events.extend([
                {"method": "item/completed", "params": {"turnId": "test",
                 "item": {"type": "agentMessage", "text": '{"suggestion":"继续写邀请函"}'}}},
                {"method": "turn/completed", "params": {"turn": {"id": "test", "status": "completed"}}}
            ])
            return {"turn": {"id": "test"}}
        if method in ("thread/unsubscribe", "turn/interrupt"):
            return {}
        raise AssertionError(method)


class PredictionsTest(unittest.IsolatedAsyncioTestCase):
    async def test_only_writes_to_validated_fork(self):
        c = ScriptedClient()
        self.assertEqual(await c.predict(PARENT, SOURCE, lambda: True), "继续写邀请函")
        await c.release()
        fork = dict(c.calls)["thread/fork"]
        for field in ("ephemeral", "experimentalPredictionMode", "experimentalDisablePredictionMcp"):
            self.assertTrue(fork[field])
        start = dict(c.calls)["turn/start"]
        self.assertEqual(start["sandboxPolicy"], {"type": "readOnly", "networkAccess": False})
        self.assertEqual(start["environments"], [])
        self.assertEqual([(m, p["threadId"]) for m, p in c.calls if p["threadId"] != PARENT],
                         [("turn/start", "scratch"), ("thread/unsubscribe", "scratch")])
        self.assertNotIn("turn/interrupt", dict(c.calls))

    async def test_skip_ineligible_and_unsafe_forks(self):
        for status, turn, queue, goal in [
            ("active", SOURCE, [], None), ("systemError", SOURCE, [], None),
            ("idle", "stale", [], None), ("idle", SOURCE, [{}], None),
            ("idle", SOURCE, [], {"status": "active"})
        ]:
            c = ScriptedClient()
            c.status, c.queue, c.goal = status, queue, goal
            self.assertFalse(await c.predict(PARENT, turn, lambda: True))
            self.assertNotIn("thread/fork", dict(c.calls))
            self.assertNotIn("thread/start", dict(c.calls))
        for change in [{"ephemeral": False}, {"id": PARENT}, {"forkedFromId": "wrong"},
                       {"attachedToThreadId": PARENT}]:
            c = ScriptedClient()
            c.fork.update(change)
            self.assertFalse(await c.predict(PARENT, SOURCE, lambda: True))
            await c.release()
            self.assertNotIn("turn/start", dict(c.calls))
            self.assertNotIn("thread/unsubscribe", dict(c.calls))

    async def test_unloaded_source_uses_only_latest_visible_pair(self):
        c = ScriptedClient()
        c.status = "notLoaded"
        self.assertEqual(await c.predict(PARENT, SOURCE, lambda: True), "继续写邀请函")
        await c.release()
        self.assertEqual(c.mode, "isolated")
        scratch = dict(c.calls)["thread/start"]
        self.assertTrue(scratch["ephemeral"])
        self.assertEqual(scratch["sandbox"], "read-only")
        self.assertEqual(scratch["environments"], [])
        self.assertNotIn("threadId", scratch)
        self.assertNotIn("thread/fork", dict(c.calls))
        self.assertNotIn("thread/resume", dict(c.calls))
        summaries = [p for m, p in c.calls if m == "thread/turns/list" and p["itemsView"] == "summary"]
        self.assertEqual(summaries, [{"threadId": PARENT, "limit": 1, "sortDirection": "desc",
                                      "itemsView": "summary", "deferImages": True}])
        start = dict(c.calls)["turn/start"]
        self.assertEqual(start["threadId"], "temporary")
        self.assertEqual(json.loads(start["input"][0]["text"].split("\n", 1)[1]),
                         {"user": "列两个主题", "assistant": "阅读与家庭"})
        self.assertEqual(dict(c.calls)["thread/unsubscribe"]["threadId"], "temporary")

    async def test_unloaded_rejects_incomplete_context_and_untrusted_children(self):
        for change in [{"id": "new"}, {"items": []}, {"status": "interrupted"}]:
            c = ScriptedClient()
            c.status = "notLoaded"
            c.summary.update(change)
            self.assertFalse(await c.predict(PARENT, SOURCE, lambda: True))
            self.assertNotIn("thread/start", dict(c.calls))
        for change in [{"ephemeral": False}, {"id": PARENT}, {"forkedFromId": PARENT},
                       {"attachedToThreadId": PARENT}]:
            c = ScriptedClient()
            c.status = "notLoaded"
            c.isolated.update(change)
            self.assertFalse(await c.predict(PARENT, SOURCE, lambda: True))
            await c.release()
            self.assertNotIn("turn/start", dict(c.calls))
            self.assertNotIn("thread/unsubscribe", dict(c.calls))

    async def test_source_rechecked_after_fork_and_before_reply(self):
        for results, started in [([True, False], False), ([True, True, False], True)]:
            c = ScriptedClient()
            c.eligible = AsyncMock(side_effect=results)
            self.assertFalse(await c.predict(PARENT, SOURCE, lambda: True))
            self.assertEqual("turn/start" in dict(c.calls), started)
            await c.release()
            self.assertEqual(dict(c.calls)["thread/unsubscribe"]["threadId"], "scratch")

    async def test_interrupt_only_own_scratch_turn_on_disconnect(self):
        owner = object()
        client = ScriptedClient()
        client.events.clear()
        waiting = asyncio.Event()

        async def stalled(*args):
            client.child = "scratch"
            client.turn = "child-turn"
            waiting.set()
            await asyncio.Event().wait()

        client.predict = stalled
        service = PredictionService(lambda: client)
        send = AsyncMock()
        service.submit(owner, PARENT, SOURCE, lambda: True, send)
        await asyncio.wait_for(waiting.wait(), 1)
        service.detach(object())
        self.assertFalse(service.task.cancelling())
        service.detach(owner)
        await service.close()
        send.assert_not_awaited()
        self.assertEqual(dict(client.calls)["turn/interrupt"], {"threadId": "scratch", "turnId": "child-turn"})
        client.close.assert_awaited_once()

    async def test_scope_expiry_auth_and_deduplication(self):
        b = object.__new__(BridgeServer)
        peer = object()
        b.predictions = PredictionService(ScriptedClient)
        b.connection_watches = {peer: PARENT}
        b.connections = {peer}
        b.lan_phone_connections = {peer: "test"}
        b.config = SimpleNamespace(revoked_phone_ids=["test"])
        b.codex_queue = None
        b._send_json = AsyncMock()
        b._log_wire = lambda *args: None
        req = {"type": "codex_prediction_request", "id": "r", "threadId": PARENT,
               "turnId": SOURCE, "expiresAt": int(time.time() * 1000) + 20000}
        await b._handle_message(peer, json.dumps(req))
        b.config.revoked_phone_ids.clear()
        await b._handle_message(peer, json.dumps(dict(req, expiresAt=0)))
        await b._handle_message(object(), json.dumps(req))
        b._send_json.assert_not_awaited()
        b.codex_queue = SimpleNamespace(threads_with_pending=lambda: [PARENT])
        await b._handle_message(peer, json.dumps(req))
        self.assertIsNone(b.predictions.task)
        b._send_json.assert_awaited_once()
        self.assertEqual(b._send_json.await_args.args[1]["status"], "queued")
        b._send_json.reset_mock()
        b.codex_queue = None
        await b._handle_message(peer, json.dumps(req))
        await b._handle_message(peer, json.dumps(req))
        await b.predictions.task
        b.predictions.next_at = 0
        await b._handle_message(peer, json.dumps(req))
        b._send_json.assert_awaited_once_with(peer, {"type": "codex_prediction", "id": "r",
            "threadId": PARENT, "turnId": SOURCE, "text": "继续写邀请函", "status": "ready", "mode": "native"})
        self.assertIsNone(b.predictions.task)

    async def test_retry_after_error_is_bounded_and_does_not_log_payload(self):
        c = ScriptedClient()
        c.predict = AsyncMock(side_effect=RuntimeError("secret text from a message"))
        service, send, traces = PredictionService(lambda: c), AsyncMock(), []
        def submit(request_id):
            return service.submit(self, PARENT, SOURCE, lambda: True, send, traces.append, request_id)

        self.assertEqual(submit("1"), "accepted")
        await service.task
        send.assert_awaited_once_with("", "failed", "check")
        self.assertEqual(submit("1"), "replay")
        self.assertEqual(submit("2"), "busy")
        service.next_at = 0
        self.assertEqual(submit("2"), "accepted")
        await service.task
        service.next_at = 0
        self.assertEqual(submit("3"), "duplicate")
        self.assertEqual(c.predict.await_count, 2)
        self.assertIn("error=RuntimeError", " ".join(traces))
        self.assertIn("attempt=2", " ".join(traces))
        self.assertNotIn("secret", " ".join(traces))

    async def test_timeout_can_recover_but_success_is_terminal(self):
        c = ScriptedClient()
        async def stalled(*args):
            await asyncio.Event().wait()

        service, send = PredictionService(lambda: c), AsyncMock()
        service.TIMEOUT = 0.01
        c.predict = stalled
        service.submit(self, PARENT, SOURCE, lambda: True, send, request_id="a")
        await service.task
        send.assert_awaited_once_with("", "timeout", "check")
        service.next_at = 0
        service.TIMEOUT = 1
        service.factory = ScriptedClient
        self.assertEqual(service.submit(self, PARENT, SOURCE, lambda: True, send, request_id="b"), "accepted")
        await service.task
        send.assert_awaited_with("继续写邀请函", "ready", "native")
        self.assertEqual(service.submit(self, PARENT, SOURCE, lambda: True, send, request_id="c"), "duplicate")

    def test_no_unstructured_or_control_text(self):
        for raw in ["not JSON", "[]", "{}", '{"suggestion":2}', json.dumps({"suggestion": "a" * 161}),
                    json.dumps({"suggestion": "a\nb"}), '{"suggestion":" /exit"}']:
            self.assertEqual(parse_suggestion(raw), "")
