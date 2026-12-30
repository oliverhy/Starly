import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock

try:
    from pc.codex_client import CodexAppServerClient
    from pc.codex_native_questions import NativeQuestionObserver
    from pc.desktop_questions import TOOL, DesktopTail, desktop_form
except ImportError:
    from codex_client import CodexAppServerClient
    from codex_native_questions import NativeQuestionObserver
    from desktop_questions import TOOL, DesktopTail, desktop_form


class AsyncDesktopTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "task.jsonl"
        self.path.touch()
        self.index = DesktopTail("test", self.path)
        self.observer = NativeQuestionObserver(lambda _: self.path, Mock(),
                                               candidates=lambda: {"test": self.path})
        self.observer.available = self.observer.synced = True
        self.observer._rpc = AsyncMock(return_value={"thread": {"id": "test", "status": {"type": "active"}}})

    def write(self, kind="response_item", **data):
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(),
                                   "type": kind, "payload": data}) + "\n")

    def call(self, call="call_x", title="颜色？"):
        self.write(type="function_call", name=TOOL, call_id=call, status="completed",
                   internal_chat_message_metadata_passthrough={"turn_id": "t1"},
                   arguments=json.dumps({"questions": [{"title": title, "options": ["蓝色", "绿色"]}]}))

    def accept(self, call="call_x"):
        self.write(type="function_call_output", call_id=call, output='{"accepted":true}')

    def reply(self, value, role="user"):
        self.write(type="message", role=role, content=[{"type": "input_text", "text": value}])

    def test_cold_resume_split_and_pc_answer(self):
        self.call()
        self.assertFalse(self.index.current())
        self.accept()
        line = self.path.read_bytes()
        self.path.write_bytes(line[:-3])
        self.assertFalse(self.index.current())
        with self.path.open("ab") as f:
            f.write(line[-3:])
        form = next(iter(self.index.current().values()))
        self.assertEqual(form.questions[0]["options"][1]["label"], "绿色")
        answer = form.reply({"q0": {"answers": ["绿色"]}})
        self.reply(answer, "assistant")
        self.reply(answer.replace("颜色", "车型"))
        self.reply(answer.replace("call_x", "call_y"))
        self.assertTrue(self.index.current())
        self.assertIn(form.public_id, DesktopTail("test", self.path).current())
        self.reply(answer)
        self.assertFalse(self.index.current())
        self.assertEqual(self.index.receipts[form.public_id], ["绿色"])
        self.assertFalse(DesktopTail("test", self.path).current())

    def test_strict_form_and_terminal_events(self):
        for row in [{"title": "请发送验证码"}, {"title": "输入", "isSecret": True},
                    {"title": "问", "options": ["x", "x"]}, {"title": "问", "options": [1]}]:
            self.assertEqual(desktop_form([row]), [])
        self.call()
        self.accept()
        self.write("event_msg", type="turn_aborted", turn_id="t1")
        self.assertFalse(self.index.current())
        self.call("y")
        self.accept("y")
        self.write("event_msg", type="task_complete", turn_id="t1")
        self.assertFalse(self.index.current())

    async def test_exactly_one_steer_no_new_turn(self):
        self.call()
        self.accept()
        await self.observer.scan_desktop()
        row = self.observer.snapshot()["questions"][0]
        self.assertTrue(row["canReply"])
        self.assertFalse(row["isBlocking"])
        key = row["approvalId"]
        actions = []

        async def rpc(method, data):
            if method == "thread/read":
                return {"thread": {"id": "test", "status": {"type": "active"}}}
            actions.append(method)
            self.assertEqual(data["expectedTurnId"], "t1")
            self.assertEqual(data["threadId"], "test")
            self.reply(data["input"][0]["text"])
            return {"turnId": "t1"}

        self.observer._rpc = rpc
        results = await asyncio.gather(*(self.observer.answer(key, [{"questionId": "q0", "value": "绿色"}])
                                         for _ in range(2)), return_exceptions=True)
        self.assertEqual(actions, ["turn/steer"])
        self.assertEqual(results.count(True), 1)
        self.assertEqual(sum(isinstance(e, ValueError) for e in results), 1)
        await self.observer.scan_desktop()
        self.assertEqual(self.observer.snapshot()["questions"], [])

    def own_turn(self):
        client = CodexAppServerClient(AsyncMock())
        client.process = client.initialized_process = Mock(returncode=None)
        client.owned_threads.add("test")
        client._track_status("turn/started", {"threadId": "test", "turn": {"id": "t1"}})
        client.request = AsyncMock()
        self.observer.owner = client
        return client

    async def test_owned_async_question_without_shared_service_steers_once(self):
        client = self.own_turn()
        self.observer.synced = self.observer.available = False
        self.call()
        self.accept()
        await self.observer.scan_desktop()
        snap = self.observer.snapshot()
        self.assertFalse(snap["sharedAvailable"])
        row = snap["questions"][0]
        self.assertTrue(row["canReply"])
        self.assertEqual(row["replyRoute"], "bridge")
        key = row["approvalId"]

        async def steer(method, params, **kwargs):
            self.assertEqual(method, "turn/steer")
            self.assertEqual(params["threadId"], "test")
            self.assertEqual(params["expectedTurnId"], "t1")
            self.assertEqual(params["clientUserMessageId"], key)
            self.reply(params["input"][0]["text"])
            return {"turnId": "t1"}

        client.request.side_effect = steer
        results = await asyncio.gather(*(self.observer.answer(key, [{"questionId": "q0", "value": "绿色"}])
                                         for _ in range(2)), return_exceptions=True)
        self.assertEqual(results.count(True), 1)
        client.request.assert_awaited_once()
        self.observer._rpc.assert_not_awaited()
        self.assertEqual(self.observer.snapshot()["questions"], [])

    async def test_changed_owner_must_not_fall_through_to_another_server(self):
        client = self.own_turn()
        self.call()
        self.accept()
        await self.observer.scan_desktop()
        row = self.observer.snapshot()["questions"][0]
        client._track_status("turn/completed", {"threadId": "test", "turn": {"id": "t1"}})
        self.assertFalse(client.owns_question_turn("test", "t1"))
        with self.assertRaises(ValueError):
            await self.observer.answer(row["approvalId"], [{"questionId": "q0", "value": "蓝色"}])
        client.request.assert_not_awaited()
        self.assertEqual([call.args[0] for call in self.observer._rpc.await_args_list], ["thread/read"])

    async def test_lost_owner_receipt_never_resends(self):
        client = self.own_turn()
        self.call()
        self.accept()
        await self.observer.scan_desktop()
        key = self.observer.snapshot()["questions"][0]["approvalId"]
        client.request.side_effect = TimeoutError
        answers = [{"questionId": "q0", "value": "蓝色"}]
        self.assertFalse(await self.observer.answer(key, answers))
        await self.observer.scan_desktop()
        with self.assertRaises(ValueError):
            await self.observer.answer(key, answers)
        self.observer._rpc.assert_not_awaited()
        client.request.assert_awaited_once()

    async def test_not_loaded_and_stale_never_write(self):
        self.call()
        self.accept()
        self.observer._rpc.return_value = {"thread": {"id": "test", "status": {"type": "notLoaded"}}}
        await self.observer.scan_desktop()
        row = self.observer.snapshot()["questions"][0]
        self.assertFalse(row["canReply"])
        key = row["approvalId"]
        with self.assertRaises(ValueError):
            await self.observer.answer(key, [{"questionId": "q0", "value": "蓝色"}])
        self.observer._rpc.return_value["thread"]["status"]["type"] = "active"
        self.write("event_msg", type="task_complete", turn_id="t1")
        with self.assertRaises(ValueError):
            await self.observer.answer(key, [{"questionId": "q0", "value": "蓝色"}])
        self.assertEqual(set(c.args[0] for c in self.observer._rpc.await_args_list), {"thread/read"})
