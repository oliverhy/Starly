import asyncio
import json
import time
import unittest
from unittest import mock

from pc.codex_client import CodexAppServerClient
from pc.starly_bridge import BridgeServer


class ApprovalSafetyTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_decision_does_not_consume_approval(self):
        client = CodexAppServerClient()
        client.approval_requests["approval-test"] = (7, "item/commandExecution/requestApproval", {})
        with self.assertRaisesRegex(RuntimeError, "无效"):
            await client.resolve_approval("approval-test", "not-a-decision")
        self.assertIn("approval-test", client.approval_requests)

    async def test_simultaneous_decisions_never_write_twice(self):
        client = CodexAppServerClient()
        client.approval_requests["approval-test"] = (7, "item/commandExecution/requestApproval", {})
        entered = asyncio.Event()
        release = asyncio.Event()
        writes = []

        async def write(value):
            writes.append(value)
            entered.set()
            await release.wait()

        client._write = write
        first = asyncio.create_task(client.resolve_approval("approval-test", "accept"))
        await entered.wait()
        with self.assertRaisesRegex(RuntimeError, "已失效"):
            await client.resolve_approval("approval-test", "decline")
        release.set()
        await first
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0]["result"], {"decision": "accept"})

    async def test_uncertain_write_is_not_replayed(self):
        client = CodexAppServerClient()
        client.approval_requests["approval-test"] = (7, "item/commandExecution/requestApproval", {})
        client.approval_details["approval-test"] = ("method", {})

        async def write(value):
            raise OSError("pipe closed after write")

        client._write = write
        with self.assertRaisesRegex(RuntimeError, "结果不确定"):
            await client.resolve_approval("approval-test", "accept")
        self.assertNotIn("approval-test", client.approval_requests)
        self.assertNotIn("approval-test", client.approval_details)
        with self.assertRaisesRegex(RuntimeError, "已失效"):
            await client.resolve_approval("approval-test", "accept")

    async def test_user_input_validated_and_serialized_using_codex_schema(self):
        client = CodexAppServerClient()
        client.approval_requests["input-test"] = (9, "item/tool/requestUserInput", {})
        client.approval_details["input-test"] = ("item/tool/requestUserInput", {"questions": [
            {"id": "choice", "question": "Choose", "options": [{"label": "A"}, {"label": "B"}]},
            {"id": "note", "question": "Explain", "options": None},
        ]})
        writes = []

        async def write(value):
            writes.append(value)

        client._write = write
        with self.assertRaisesRegex(ValueError, "允许的选项"):
            await client.resolve_user_input("input-test", [
                {"questionId": "choice", "value": "C"}, {"questionId": "note", "value": "ok"}])
        self.assertIn("input-test", client.approval_requests)
        await client.resolve_user_input("input-test", [
            {"questionId": "choice", "value": "A"}, {"questionId": "note", "value": "text"}])
        self.assertEqual(writes, [{"id": 9, "result": {"answers": {
            "choice": {"answers": ["A"]}, "note": {"answers": ["text"]}}}}])
        with self.assertRaisesRegex(RuntimeError, "已失效"):
            await client.resolve_user_input("input-test", [])

    async def test_secret_user_input_never_reaches_remote_write(self):
        client = CodexAppServerClient()
        client.approval_requests["secret-test"] = (10, "item/tool/requestUserInput", {})
        client.approval_details["secret-test"] = ("item/tool/requestUserInput", {"questions": [
            {"id": "password", "question": "Secret", "isSecret": True}]})
        with self.assertRaisesRegex(ValueError, "敏感"):
            await client.resolve_user_input("secret-test", [{"questionId": "password", "value": "x"}])
        self.assertIn("secret-test", client.approval_requests)

    async def test_user_input_round_trip_through_bridge_dispatch(self):
        client = CodexAppServerClient()
        method = "item/tool/requestUserInput"
        params = {"approvalId": "input-test", "approvalEpoch": client.approval_epoch,
                  "approvalRevision": 1, "threadId": "thread", "questions": [
                      {"id": "q1", "question": "Choose", "options": [{"label": "A"}]}]}
        client.approval_requests["input-test"] = (9, method, {})
        client.approval_details["input-test"] = (method, params)
        client.approval_revision = 1
        client.consume_native_event = lambda *_args: None
        client._write = mock.AsyncMock()
        server = BridgeServer.__new__(BridgeServer)
        server.codex = client
        server._log_wire = mock.Mock()
        server._broadcast = mock.AsyncMock()
        server._send_json = mock.AsyncMock()
        server._send_error = mock.AsyncMock()
        await server._handle_codex_event(method, params)
        self.assertEqual(server._broadcast.await_args.args[0]["type"], "codex_approval")
        await server._handle_message(object(), json.dumps({"type": "codex_user_input", "id": "req",
            "approvalId": "input-test", "expiresAt": int(time.time() * 1000) + 10000,
            "answers": [{"questionId": "q1", "value": "A"}]}))
        client._write.assert_awaited_once_with({"id": 9, "result": {
            "answers": {"q1": {"answers": ["A"]}}}})
        self.assertEqual(server._broadcast.await_args.args[0]["type"], "codex_approval_resolved")
        self.assertEqual(server._send_json.await_args.args[1]["operation"], "codex_user_input")
        server._send_error.assert_not_awaited()

    def test_approval_details_and_invalid_wire_are_redacted(self):
        result = BridgeServer._safe_log_value({
            "type": "codex_approval", "approval": {"command": "secret command",
            "reason": "private reason", "permissionsSummary": "private permission",
            "message": "private response"}})
        for key in ("command", "reason", "permissionsSummary", "message"):
            self.assertEqual(result["approval"][key], "[已隐藏]")

    def test_interactive_deadline_rejects_delayed_and_bad_clock_requests(self):
        with mock.patch("pc.starly_bridge.time.time", return_value=1000):
            self.assertTrue(BridgeServer._interactive_request_is_fresh({"expiresAt": 1010000}))
            self.assertFalse(BridgeServer._interactive_request_is_fresh({"expiresAt": 999999}))
            self.assertFalse(BridgeServer._interactive_request_is_fresh({"expiresAt": 1020001}))
            self.assertFalse(BridgeServer._interactive_request_is_fresh({"expiresAt": "invalid"}))
            self.assertTrue(BridgeServer._interactive_request_is_fresh({}))  # legacy bridge compatibility


if __name__ == "__main__":
    unittest.main()
