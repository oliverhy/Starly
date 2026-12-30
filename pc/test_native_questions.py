import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

try:
    from pc.codex_native_questions import (QUESTION_METHOD, NativeQuestionObserver, NativeQueueRejected, ordinary_questions,
                                           question_answer_payload, question_result_in_rollout)
except ImportError:
    from codex_native_questions import (QUESTION_METHOD, NativeQuestionObserver, NativeQueueRejected, ordinary_questions,
                                        question_answer_payload, question_result_in_rollout)


FORM = [{"id": "link", "question": "Which link?", "options": [{"label": "LAN"}, {"label": "WAN"}]}]
ANSWER = [{"questionId": "link", "value": "LAN"}]
EXPECTED = {"answers": {"link": {"answers": ["LAN"]}}}
WAITING = {"type": "active", "activeFlags": ["waitingOnUserInput"]}


def packet(**extra):
    return {"method": QUESTION_METHOD, "id": 0, "params": {
        "threadId": "waiting", "turnId": "original-turn", "itemId": "original-tool", "questions": FORM,
        "isBlocking": True, **extra,
    }}


class NativeQuestionTests(unittest.IsolatedAsyncioTestCase):
    def observer(self):
        wire = Mock()
        wire._send_json = AsyncMock()
        wire.close = AsyncMock()
        result = NativeQuestionObserver(lambda _thread: None, Mock(), wire=wire)
        result.available = True
        result.synced = True
        return result

    async def test_disabling_during_metadata_read_prevents_attach_then_can_reenable(self):
        observer = self.observer()
        calls = []
        read = asyncio.Event()
        release = asyncio.Event()
        resumed = asyncio.Event()

        async def rpc(method, params):
            calls.append(method)
            if method == "thread/loaded/list":
                return {"data": ["waiting"]}
            if method == "thread/read":
                read.set()
                await release.wait()
                return {"thread": {"id": "waiting", "status": WAITING}}
            if method == "thread/resume":
                observer.consume(packet())
                resumed.set()
            return {}

        async def reconnect():
            observer.available = True

        observer.connect = AsyncMock(side_effect=reconnect)
        observer._rpc = AsyncMock(side_effect=rpc)
        closed = asyncio.Event()
        observer.wire.close.side_effect = closed.set
        task = asyncio.create_task(observer.run(lambda: True))
        try:
            await asyncio.wait_for(read.wait(), 1)
            observer.set_enabled(False)
            disabled = observer.snapshot()
            self.assertFalse(disabled["available"])
            self.assertFalse(disabled["enabled"])
            release.set()
            await asyncio.wait_for(closed.wait(), 1)
            self.assertNotIn("thread/resume", calls)
            observer.set_enabled(True)
            observer.set_enabled(False)
            observer.set_enabled(True)
            await asyncio.wait_for(resumed.wait(), 1)
            self.assertEqual(calls.count("thread/resume"), 1)
            self.assertTrue(observer.snapshot()["available"])
            self.assertEqual(len(observer.questions), 1)
            self.assertEqual(observer.epoch, disabled["epoch"])
            self.assertGreater(observer.revision, disabled["revision"])
            observer.set_enabled(False)
            observer.consume(packet())
            self.assertEqual(observer.snapshot()["questions"], [])
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_disable_rejects_new_answers_but_drains_an_in_flight_receipt(self):
        observer = self.observer()
        observer.attached.add("waiting")
        observer.waiting.add("waiting")
        observer.consume(packet())
        key = next(iter(observer.questions))
        sent = asyncio.Event()
        closed = asyncio.Event()
        observer.wire.close.side_effect = closed.set
        observer.wire._send_json.side_effect = lambda _: sent.set()
        observer._has_result = Mock(return_value=True)
        observer.scan = AsyncMock()
        task = asyncio.create_task(observer.run(lambda: True))
        try:
            answer = asyncio.create_task(observer.answer(key, ANSWER))
            await asyncio.wait_for(sent.wait(), 1)
            observer.set_enabled(False)
            await asyncio.sleep(0)
            self.assertFalse(closed.is_set())
            with self.assertRaises(ValueError):
                await observer.answer(key, ANSWER)
            observer.consume({"method": "serverRequest/resolved",
                              "params": {"threadId": "waiting", "requestId": 0}})
            self.assertTrue(await asyncio.wait_for(answer, 1))
            await asyncio.wait_for(closed.wait(), 1)
            observer.wire._send_json.assert_awaited_once()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_rotating_loaded_pages_keep_watching_previous_waiting_turn(self):
        observer = self.observer()
        self.assertTrue(observer.snapshot()["enabled"])
        self.assertTrue(observer.snapshot()["available"])
        pages, resumed, unsubscribed = [], [], []
        async def rpc(method, params):
            if method == "thread/loaded/list":
                pages.append(params.get("cursor"))
                self.assertEqual(params["limit"], 32)
                if params.get("cursor") == "next":
                    return {"data": ["waiting"], "nextCursor": None}
                return {"data": [f"idle-{i}" for i in range(32)], "nextCursor": "next"}
            thread = params["threadId"]
            if method == "thread/read":
                self.assertFalse(params["includeTurns"])
                return {"thread": {"id": thread, "status": WAITING if thread == "waiting" else {"type": "idle"}}}
            if method == "thread/resume":
                resumed.append(thread)
                observer.consume(packet())
            if method == "thread/unsubscribe":
                unsubscribed.append(thread)
            return {}
        observer._rpc = AsyncMock(side_effect=rpc)
        for _ in range(3):
            await observer.scan()
        self.assertEqual(pages, [None, "next", None])
        self.assertEqual(resumed, ["waiting"])
        self.assertEqual(unsubscribed, [])
        self.assertEqual(len(observer.snapshot()["questions"]), 1)

    async def test_invalid_cursor_recovers_and_transient_refusal_allows_verified_replay(self):
        observer = self.observer()
        observer.attached.add("waiting")
        observer.waiting.add("waiting")
        observer.consume(packet())
        original = observer.snapshot()["questions"]
        observer.loaded_cursor = "expired"
        observer.loaded_cursors.add("expired")
        cursors = []
        reads = 0

        async def rpc(method, params):
            nonlocal reads
            if method == "thread/loaded/list":
                cursors.append(params.get("cursor"))
                if params.get("cursor") == "expired":
                    raise NativeQueueRejected("stale cursor")
                return {"data": ["waiting"], "nextCursor": "loop"}
            if method == "thread/read":
                reads += 1
                if reads == 1:
                    raise NativeQueueRejected("transient")
                return {"thread": {"id": "waiting", "status": WAITING}}
            if method == "thread/resume":
                self.assertEqual(reads, 3, "recheck status before reattaching")
                observer.consume(packet())
            return {}

        observer._rpc = AsyncMock(side_effect=rpc)
        await observer.scan()
        self.assertEqual(observer.snapshot()["questions"], [])
        self.assertNotIn("waiting", observer.attached)
        await observer.scan()
        self.assertEqual(cursors, ["expired", None, "loop"])
        self.assertIsNone(observer.loaded_cursor)
        self.assertEqual(observer.snapshot()["questions"], original)
        observer.wire._send_json.assert_not_called()

    async def test_closed_and_expired_questions_are_not_republished(self):
        observer = self.observer()
        observer.attached.add("waiting")
        observer.waiting.add("waiting")
        observer.consume(packet())
        observer.consume({"method": "serverRequest/resolved",
                          "params": {"threadId": "waiting", "requestId": 0}})
        observer.consume(packet())
        self.assertEqual(observer.snapshot()["questions"], [], "late packet resurrected a closed question")
        expiring = packet(itemId="expiring-tool", autoResolutionMs=1000)
        observer.consume(expiring)
        key = next(iter(observer.questions))
        observer.questions[key].expires_at = 1
        async def rpc(method, params):
            if method == "thread/loaded/list":
                return {"data": ["waiting"]}
            if method == "thread/read":
                return {"thread": {"id": "waiting", "status": WAITING}}
            return {}
        observer._rpc = AsyncMock(side_effect=rpc)
        revision = observer.revision
        await observer.scan()
        self.assertGreater(observer.revision, revision)
        self.assertFalse(observer.snapshot()["questions"])
        self.assertNotIn("waiting", observer.attached)
        with self.assertRaises(ValueError):
            await observer.answer(key, ANSWER)
        observer.wire._send_json.assert_not_called()

    def test_not_waiting_cannot_publish_a_late_question(self):
        observer = self.observer()
        observer.attached.add("waiting")
        observer.waiting.add("waiting")
        observer.consume({"method":"thread/status/changed",
                          "params":{"threadId":"waiting","status":{"type":"idle"}}})
        observer.consume(packet())
        self.assertFalse(observer.snapshot()["questions"])
        self.assertFalse(ordinary_questions([{**FORM[0], "isSecret": "true"}]))

    async def test_attach_only_to_locally_waiting_thread_and_release(self):
        observer = self.observer()
        statuses = {"waiting": WAITING, "idle": {"type": "idle"}, "unloaded": {"type": "notLoaded"},
                    "approval": {"type": "active", "activeFlags": ["waitingOnApproval"]}}
        async def rpc(method, params):
            if method == "thread/loaded/list":
                return {"data": list(statuses)}
            if method == "thread/read":
                thread = params["threadId"]
                return {"thread": {"id": thread, "status": statuses[thread]}}
            if method == "thread/resume":
                observer.consume(packet())
            return {}
        observer._rpc = AsyncMock(side_effect=rpc)
        await observer.scan()
        resumes = [call.args for call in observer._rpc.await_args_list if call.args[0] == "thread/resume"]
        self.assertEqual(resumes, [("thread/resume", {"threadId": "waiting", "excludeTurns": True})])
        self.assertEqual(observer.snapshot()["questions"][0]["turnId"], "original-turn")
        statuses["waiting"] = {"type": "idle"}
        await observer.scan()
        observer._rpc.assert_any_await("thread/unsubscribe", {"threadId": "waiting"})
        self.assertFalse(observer.attached)
        self.assertFalse(observer.questions)

    async def test_blocking_form_and_original_request_id_zero(self):
        observer = self.observer()
        observer.waiting.add("waiting")
        observer.attached.add("waiting")
        observer.consume(packet(isBlocking=False))
        observer.consume(packet(questions=[{**FORM[0], "isSecret": True}]))
        observer.consume(packet(threadId="elsewhere"))
        self.assertFalse(observer.questions)
        observer.consume(packet())
        observer.consume(packet())
        key, question = next(iter(observer.questions.items()))
        self.assertEqual(question.request_id, 0)
        self.assertEqual(len(observer.questions), 1)
        with self.assertRaises(ValueError):
            await observer.answer(key, [{"questionId": "link", "value": "invalid"}])
        observer.wire._send_json.assert_not_called()

        async def write(value):
            self.assertEqual(value, {"id": 0, "result": EXPECTED})
            with self.assertRaises(ValueError):
                await observer.answer(key, ANSWER)
            observer.consume({"method": "serverRequest/resolved", "params": {
                "threadId": "waiting", "requestId": "0"}})
            self.assertFalse(question.closed.is_set(), "JSON-RPC id types are distinct")
            observer.consume({"method": "serverRequest/resolved", "params": {
                "threadId": "waiting", "requestId": 0}})
        observer.wire._send_json.side_effect = write
        observer._has_result = Mock(return_value=True)
        self.assertTrue(await observer.answer(key, ANSWER))
        observer.consume(packet())
        self.assertFalse(observer.questions, "late replay cannot restore a sent question")
        observer.wire._send_json.assert_awaited_once()

    async def test_resolved_without_original_tool_output_is_not_success(self):
        observer = self.observer()
        observer.waiting.add("waiting")
        observer.attached.add("waiting")
        observer.consume(packet())
        key, question = next(iter(observer.questions.items()))
        question.closed.set()
        observer._has_result = Mock(return_value=False)
        with patch("asyncio.sleep", new_callable=AsyncMock):
            self.assertFalse(await observer.answer(key, ANSWER))
        with self.assertRaises(ValueError):
            await observer.answer(key, ANSWER)

    def test_rollout_requires_exact_call_and_answers(self):
        form = ordinary_questions(FORM)
        self.assertEqual(question_answer_payload(form, ANSWER), EXPECTED)
        with tempfile.TemporaryDirectory(prefix="starly-test-question-") as directory:
            log = Path(directory) / "fixture.jsonl"
            log.write_text(json.dumps({"type": "response_item", "payload": {
                "type": "function_call_output", "call_id": "original-tool", "output": json.dumps(EXPECTED),
            }}) + "\n", encoding="utf-8")
            self.assertTrue(question_result_in_rollout(log, "original-tool", EXPECTED))
            self.assertFalse(question_result_in_rollout(log, "foreign-tool", EXPECTED))
            self.assertFalse(question_result_in_rollout(log, "original-tool",
                {"answers": {"link": {"answers": ["WAN"]}}}))


if __name__ == "__main__":
    unittest.main()
