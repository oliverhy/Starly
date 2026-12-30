from types import SimpleNamespace
import json
import unittest
from unittest.mock import AsyncMock, patch

from pc.activity_details import ActivityDetailCache, public_activity_detail, public_command_action
from pc.codex_client import _structured_timeline_activity
from pc.gateway_client import GatewayRelayConnection
from pc.starly_bridge import BridgeServer


class ActivityDetailTests(unittest.TestCase):
    def test_descriptive_titles_are_fixed_and_keep_the_original_id(self):
        item = {"id": "a", "type": "CommandExecution", "command": [
            r"C:\Program Files\PowerShell\pwsh.exe", "-Command", "hdc -t private-target shell snapshot_display -f secret"]}
        started = _structured_timeline_activity(item, "t", 1000, False)
        finished = _structured_timeline_activity({**item, "exitCode": 0}, "t", 1002, True)
        self.assertEqual(started["text"], "正在截取设备画面")
        self.assertEqual(finished["text"], "已截取设备画面")
        self.assertEqual(started["id"], finished["id"])
        self.assertNotIn("private", json.dumps(finished))
        self.assertNotIn("secret", json.dumps(finished))
        self.assertEqual(public_command_action({"command": 'pwsh.exe -Command "Get-Content private"'}), "读取文件")
        self.assertEqual(public_command_action({"commandActions": [{"type": "listFiles", "path": "private"}]}), "列出文件")
        self.assertEqual(public_command_action({"command": "echo rg private"}), "")
        self.assertEqual(public_command_action({"command": "unknown", "title": "private"}), "")
        failure = _structured_timeline_activity({**item, "command": "rg word", "exitCode": 2}, "t", 1002, True)
        self.assertEqual(failure["text"], "搜索代码失败")
        self.assertEqual(failure["activityStatus"], "failed")

    def test_only_bounded_numeric_command_metadata_leaves_pc(self):
        detail = public_activity_detail("command", "failed", {
            "command": "secret command", "cwd": "/private/path",
            "exitCode": 2, "duration": {"secs": 1, "nanos": 250_000_000},
            "aggregatedOutput": "password=private\n" + "x\n" * 40000})
        self.assertEqual(detail["exitCode"], 2)
        self.assertEqual(detail["durationMs"], 1250)
        self.assertGreater(detail["outputLines"], 0)
        self.assertTrue(detail["outputCountPartial"])
        self.assertNotIn("secret", json.dumps(detail))
        self.assertNotIn("private", json.dumps(detail))
        self.assertIsNone(public_activity_detail("command", "running", {"exitCode": True}))

    def test_only_safe_file_basenames_and_change_types(self):
        detail = public_activity_detail("file", "completed", {"changes": [
            {"path": r"C:\Users\private\app.py", "kind": {"type": "update"}, "diff": "private content"},
            {"path": "/work/.env.production", "kind": "delete"},
            {"path": "/work/credentials.json", "kind": "add"},
            {"path": "/work/" + "A" * 45, "kind": "add"},
        ]})
        self.assertEqual(detail["changeCount"], 4)
        self.assertEqual(detail["files"], [{"name": "app.py", "change": "update"}])

    def test_cache_is_bounded_expires_and_never_retargets_an_id(self):
        cache = ActivityDetailCache(capacity=1, max_age=5)
        item = {"id": "item", "turnId": "turn"}
        with patch("pc.activity_details.time.monotonic", return_value=10) as clock:
            detail = public_activity_detail("command", "completed", {"exitCode": 0})
            cache.remember("thread1", item, detail)
            self.assertEqual(item["activityDetailVersion"], 1)
            self.assertEqual(cache.get("thread1", "turn", "item"), detail)
            self.assertIsNone(cache.get("thread2", "turn", "item"))
            self.assertIsNone(cache.get("thread1", "different-turn", "item"))
            cache.remember("thread2", item, detail)
            self.assertIsNone(cache.get("thread1", "turn", "item"))
            clock.return_value = 16
            self.assertIsNone(cache.get("thread2", "turn", "item"))


class ActivityDetailProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_request_requires_authenticated_scope_and_exact_thread_turn_item(self):
        srv = BridgeServer.__new__(BridgeServer)
        lan = object()
        srv.config = SimpleNamespace(revoked_phone_ids=set(), gateway_verified_peer_keys={},
                                     gateway_peer_public_keys={})
        srv.lan_phone_connections = {lan: "phone-local"}
        srv._send_json = AsyncMock()
        srv._send_error = AsyncMock()
        packet = {"threadId": "thread", "turnId": "turn", "activityId": "item"}
        cache = ActivityDetailCache()
        cache.remember("thread", {"id": "item", "turnId": "turn"},
                       public_activity_detail("command", "completed", {"exitCode": 0}))
        gateway = GatewayRelayConnection(SimpleNamespace(crypto=SimpleNamespace(private_key=object())), "phone")
        with patch("pc.starly_bridge.activity_details", cache):
            await srv._send_codex_activity_detail(lan, "req", packet)
            sent = srv._send_json.await_args.args[1]
            self.assertEqual((sent["type"], sent["id"], sent["detail"]["exitCode"]),
                             ("codex_activity_detail", "req", 0))
            await srv._send_codex_activity_detail(lan, "foreign", {**packet, "turnId": "foreign"})
            await srv._send_codex_activity_detail(object(), "unpaired", packet)
            await srv._send_codex_activity_detail(gateway, "unverified", packet)
            self.assertEqual(srv._send_json.await_count, 1)
            self.assertEqual(srv._send_error.await_count, 3)
            srv.config.gateway_verified_peer_keys["phone"] = "pinned-public-key"
            srv.config.gateway_peer_public_keys["phone"] = "pinned-public-key"
            await srv._send_codex_activity_detail(gateway, "pinned", packet)
            self.assertEqual(srv._send_json.await_count, 2)
            srv.config.revoked_phone_ids.add("phone")
            await srv._send_codex_activity_detail(gateway, "revoked", packet)
            self.assertEqual(srv._send_json.await_count, 2)
            self.assertEqual(srv._send_error.await_count, 4)
            self.assertEqual(srv._safe_log_value(sent)["detail"], "[已隐藏]")


if __name__ == "__main__":
    unittest.main()
