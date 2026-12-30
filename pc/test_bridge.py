import asyncio
from contextlib import closing
import base64
import ctypes
import io
import json
import os
import queue
import sqlite3
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from ctypes import wintypes
from unittest import mock

from PIL import Image

from pc.gateway_crypto import GatewayCrypto, generate_device_identity
from pc.gateway_client import GatewayRelayConnection
from pc.starly_bridge import (BridgeApp, BridgeConfig, BridgeServer, CODEX_COMPOSER_FOCUS_SCRIPT,
                              CODEX_COMPOSER_SETTINGS_SCRIPT,
                              DEFAULT_DISCOVERY_PORT, DISCOVERY_PROTOCOL_VERSION,
                              DiscoveryProtocol, MAX_IMAGE_BYTES, MAX_TEXT_LENGTH,
                              WindowsInput, desktop_effort_labels,
                              desktop_model_labels, desktop_permission_labels,
                              desktop_speed_labels, find_available_port,
                              format_paired_devices, normalize_approval, paired_device_rows,
                              normalize_gateway_url)
from pc.codex_client import (SNAPSHOT_STATUS_RECONCILE_LIMIT, SNAPSHOT_THREAD_LIMIT,
                             CodexAppServerClient, _item_content,
                             _recent_rollout_activities,
                             _reset_rollout_history_index_cache,
                             normalize_snapshot, normalize_thread, read_rollout_thread_detail,
                             read_thread_goal)
from pc.codex_queue import CodexQueueItem, CodexQueueStore


class FakeConnection:
    def __init__(self) -> None:
        self.messages: list[str] = []

    async def send(self, message: str) -> None:
        self.messages.append(message)


class BridgeProtocolTests(unittest.TestCase):
    def test_remove_public_phone_closes_only_its_lan_connection_and_denies_reconnect(self) -> None:
        async def exercise() -> None:
            config = BridgeConfig(token="local-test-token")
            config.save = mock.Mock()
            server = BridgeServer(config, queue.Queue())
            target_id = "phone-selected"
            server.gateway_client = mock.Mock(revoke_phone=mock.AsyncMock(return_value=True))
            selected = mock.Mock(close=mock.AsyncMock())
            other = mock.Mock(close=mock.AsyncMock())
            server.lan_phone_connections = {selected: target_id, other: "phone-other"}
            await server._remove_paired_phone(target_id, public=True)
            server.gateway_client.revoke_phone.assert_awaited_once_with(target_id)
            config.save.assert_called_once()
            selected.close.assert_awaited_once_with(code=4003, reason="pairing revoked")
            other.close.assert_not_awaited()
            self.assertEqual(config.revoked_phone_ids, {target_id})
            self.assertEqual(server.event_queue.get_nowait(), ("gateway_phone_removed", target_id))
            reconnect = mock.Mock(
                remote_address=("192.168.2.11", 12345),
                request=mock.Mock(path=f"/?token={config.token}&deviceId={target_id}"),
                close=mock.AsyncMock(), send=mock.AsyncMock())
            await server._handle_client(reconnect)
            reconnect.close.assert_awaited_once_with(code=4003, reason="pairing revoked")
            reconnect.send.assert_not_awaited()
        asyncio.run(exercise())

    def test_remove_phone_ui_requires_selection_confirmation_and_gateway(self) -> None:
        app = BridgeApp.__new__(BridgeApp)
        app.root = mock.Mock()
        app.gateway_devices = {"phone-select": {"displayName": "备用手机", "online": False}}
        app.paired_devices_tree = mock.Mock()
        app.paired_devices_tree.selection.return_value = ("phone-select",)
        app.paired_devices_tree.set.return_value = "备用手机"
        app.server = mock.Mock()
        app.removing_phone_id = ""
        app.remove_phone_button = mock.Mock()
        app.rename_phone_button = mock.Mock()

        with mock.patch("pc.starly_bridge.messagebox.showinfo") as info, mock.patch(
                "pc.starly_bridge.messagebox.askyesno", return_value=False) as confirm:
            app.gateway_online = False
            app._remove_selected_phone()
            info.assert_called_once()
            confirm.assert_not_called()
            app.server.remove_paired_phone.assert_not_called()

            app.gateway_online = True
            app._remove_selected_phone()
            app.server.remove_paired_phone.assert_not_called()
            confirm.return_value = True
            app._remove_selected_phone()
            app.server.remove_paired_phone.assert_called_once_with("phone-select", public=True)
            self.assertEqual(app.removing_phone_id, "phone-select")

    def test_local_phone_name_is_shared_across_routes_without_merging_distinct_ids(self) -> None:
        selected = "phone-same-device"
        other = "phone-other-device"
        names = {selected: "主力手机"}
        gateway = {selected: {"displayName": "旧网关名称", "online": False}}
        self.assertEqual(paired_device_rows({selected}, {}, names),
                         [(selected, "主力手机", "局域网在线")])
        self.assertEqual(paired_device_rows(set(), gateway, names),
                         [(selected, "主力手机", "公网已配对（离线）")])
        rows = paired_device_rows({selected, other}, gateway, names)
        self.assertEqual(len(rows), 2)
        self.assertEqual([row for row in rows if row[0] == selected], [
            (selected, "主力手机", "局域网在线 · 公网已配对（离线）")])
        self.assertEqual([row[1] for row in rows if row[0] == other], [other])

    def test_rename_existing_offline_phone_never_calls_gateway_or_repairs(self) -> None:
        app = BridgeApp.__new__(BridgeApp)
        app.config = BridgeConfig()
        app.config.save = mock.Mock()
        app.root = mock.Mock()
        app.server = mock.Mock()
        app.paired_devices_tree = mock.Mock()
        app.paired_devices_tree.selection.return_value = ("phone-existing",)
        app.connected_devices = {"192.168.2.10:12345"}
        app.gateway_devices = {"phone-existing": {"displayName": "旧名称", "online": False}}
        app.gateway_online = False
        app.removing_phone_id = ""
        app.status_var = mock.Mock()
        app._refresh_paired_devices = mock.Mock()
        with mock.patch("pc.starly_bridge.simpledialog.askstring",
                        side_effect=[None, "  主力手机  ", ""]) as dialog:
            app._rename_selected_phone()
            app.config.save.assert_not_called()
            app._rename_selected_phone()
            self.assertEqual(app.config.phone_display_names, {"phone-existing": "主力手机"})
            app._rename_selected_phone()
            self.assertEqual(app.config.phone_display_names, {})
            app.paired_devices_tree.selection.return_value = ("192.168.2.10:12345",)
            app._rename_selected_phone()
            self.assertEqual(dialog.call_count, 3, "transient LAN socket addresses are not persisted")
        self.assertEqual(app.config.save.call_count, 2)
        self.assertEqual(app.server.mock_calls, [])

    def test_device_name_reports_follow_authenticated_connection_and_manual_override(self) -> None:
        async def exercise() -> None:
            device = "phone-auto-test"
            config = BridgeConfig(gateway_verified_peer_keys={device: "verified-key"},
                                  gateway_peer_public_keys={device: "verified-key"},
                                  phone_display_names={device: "主力机"})
            config.save = mock.Mock()
            server = BridgeServer(config, queue.Queue())
            server._send_codex_queue_snapshot = mock.AsyncMock()
            lan = FakeConnection()
            server.lan_phone_connections[lan] = device
            forged_id = "phone-other-id"
            report = {"type": "codex_queue_snapshot_request", "id": "req",
                      "phoneDisplayName": "设备名称测试", "deviceId": forged_id}
            await server._handle_message(lan, json.dumps(report))
            await server._handle_message(lan, json.dumps(report))
            self.assertEqual(config.reported_phone_names, {device: "设备名称测试"})
            config.save.assert_called_once()
            self.assertEqual(server._send_codex_queue_snapshot.await_count, 2)
            gateway = GatewayRelayConnection(mock.Mock(), device)
            server._accept_phone_display_name(gateway, "公网设备名称测试")
            self.assertEqual(config.reported_phone_names, {device: "公网设备名称测试"})
            self.assertEqual(paired_device_rows({device}, {}, config.phone_display_names,
                                               config.reported_phone_names)[0][1], "主力机")
            config.set_phone_display_name(device, "")
            self.assertEqual(paired_device_rows({device}, {}, config.phone_display_names,
                                               config.reported_phone_names)[0][1], "公网设备名称测试")
            self.assertEqual(paired_device_rows(set(), {device: {"online": True}},
                                               config.phone_display_names, config.reported_phone_names)[0][1],
                             "公网设备名称测试")
            server._accept_phone_display_name(GatewayRelayConnection(mock.Mock(), forged_id), "忽略")
            server._accept_phone_display_name(FakeConnection(), "忽略")
            server._accept_phone_display_name(lan, "不允许\n折行")
            config.revoked_phone_ids.add(device)
            server._accept_phone_display_name(gateway, "已撤销的设备名")
            self.assertEqual(config.reported_phone_names, {device: "公网设备名称测试"})
            log_entries = []
            while not server.event_queue.empty():
                log_entries.append(server.event_queue.get_nowait())
            self.assertNotIn("设备名称测试", str(log_entries))
        asyncio.run(exercise())

    def test_lan_invitation_is_sealed_for_the_pairing_client(self) -> None:
        async def exercise() -> None:
            server = BridgeServer.__new__(BridgeServer)
            server.config = mock.Mock(gateway_url="wss://gateway.example/ws")
            server.lan_public_invites = {}
            private_key, public_key = generate_device_identity()

            async def respond(message: dict[str, object]) -> None:
                self.assertEqual(message["lanPublicKey"], public_key)
                await server._handle_gateway_control({
                    "type": "gateway_pairing_created", "lanRequestId": message["lanRequestId"],
                    "sessionId": "test-session", "secret": "test-secret", "expiresAt": 30,
                })

            server.gateway_client = mock.Mock(send_control=respond, supports_lan_pairing_invite=True)
            invitation = await server.create_lan_public_invitation(public_key)
            self.assertEqual(set(invitation), {"publicInvite", "publicInviteKey"})
            self.assertNotIn("test-secret", json.dumps(invitation))
            envelope = invitation["publicInvite"]
            sender = envelope["senderDeviceId"]
            recipient = GatewayCrypto("x" * 32, "starly-lan-invite-v1", "recipient",
                                      private_key=private_key,
                                      peer_public_keys={sender: invitation["publicInviteKey"]})
            self.assertEqual(recipient.decrypt(envelope)["secret"], "test-secret")
            self.assertFalse(server.lan_public_invites)

        asyncio.run(exercise())

    def test_phone_resource_is_opaque_and_downloads_registered_file(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            attachment = Path(temp_dir) / "report.txt"
            attachment.write_bytes(b"hello resource")
            server = BridgeServer(BridgeConfig(token="test-secret"), queue.Queue())
            detail = {
                "id": "thread-1",
                "messages": [{
                    "id": "message-1", "role": "assistant", "text": "报告",
                    "images": [], "resources": [{
                        "kind": "file", "title": "报告", "name": attachment.name,
                        "mimeType": "text/plain", "size": attachment.stat().st_size,
                        "localPath": str(attachment),
                    }],
                }],
            }

            phone_detail = server._phone_thread_detail(detail)
            resource = phone_detail["messages"][0]["resources"][0]
            self.assertNotIn("localPath", resource)
            self.assertTrue(resource["downloadable"])
            self.assertEqual(len(resource["resourceId"]), 32)

            connection = FakeConnection()
            asyncio.run(server._send_codex_resource(
                connection, resource["resourceId"], "request-1"))
            response = json.loads(connection.messages[-1])
            self.assertEqual(response["type"], "codex_resource")
            self.assertEqual(response["id"], "request-1")
            self.assertEqual(base64.b64decode(response["data"]), b"hello resource")

    def test_lan_rate_limit_is_per_operation_and_correlates_rejection(self) -> None:
        server = BridgeServer.__new__(BridgeServer)

        class Config:
            token = "1234567890abcdef"
            revoked_phone_ids = frozenset()

        class Request:
            path = "/?token=1234567890abcdef&deviceId=phone-rate-limit-test"

        class Connection(FakeConnection):
            remote_address = ("192.168.100.14", 46699)
            request = Request()

            def __init__(self, incoming: list[str]) -> None:
                super().__init__()
                self.incoming = iter(incoming)

            def __aiter__(self):
                return self

            async def __anext__(self) -> str:
                try:
                    return next(self.incoming)
                except StopIteration:
                    raise StopAsyncIteration from None

            async def close(self, **_kwargs) -> None:
                return None

        incoming = [json.dumps(item) for item in [
            {"type": "codex_snapshot_request", "id": "snapshot-1"},
            {"type": "codex_image_send", "id": "image-1"},
            {"type": "codex_image_send", "id": "image-2"},
        ]]
        connection = Connection(incoming)
        handled: list[str] = []
        sent: list[dict[str, object]] = []

        async def handle(_connection, packet: dict) -> None:
            handled.append(str(packet.get("id", "")))

        async def send_json(_connection, message: dict[str, object]) -> None:
            sent.append(message)

        server.config = Config()
        server.event_queue = queue.Queue()
        server.connections = set()
        server._handle_message = handle
        server._send_json = send_json
        server._send_codex_snapshot = mock.AsyncMock()
        server._send_codex_queue_snapshot = mock.AsyncMock()

        with mock.patch("pc.starly_bridge.LAN_MESSAGE_MIN_INTERVAL_SECONDS", 60.0):
            asyncio.run(server._handle_client(connection))

        self.assertEqual(handled, ["image-1", "snapshot-1"])
        errors = [item for item in sent if item.get("type") == "error"]
        self.assertEqual(errors, [{
            "type": "error", "id": "image-2", "message": "操作过于频繁",
            "operation": "codex_image_send",
        }])

    def test_server_rediscovers_executable_after_desktop_update(self) -> None:
        async def run() -> None:
            for initial in (None, Path("old/codex.exe")):
                with self.subTest(initial=initial), mock.patch(
                        "pc.codex_client.find_codex_executable",
                        side_effect=[initial, Path("new/codex.exe")]) as discover:
                    client = CodexAppServerClient()
                    process = mock.Mock(returncode=None, wait=mock.AsyncMock())
                    with mock.patch("pc.codex_client.asyncio.create_subprocess_exec",
                                    new_callable=mock.AsyncMock, return_value=process) as spawn, \
                            mock.patch.object(client, "_reader_loop", new_callable=mock.AsyncMock), \
                            mock.patch.object(client, "_drain_stderr", new_callable=mock.AsyncMock), \
                            mock.patch.object(client, "request", new_callable=mock.AsyncMock), \
                            mock.patch.object(client, "_write", new_callable=mock.AsyncMock):
                        await client.start()
                        self.assertEqual(spawn.call_args.args[0], str(Path("new/codex.exe")))
                        await client.start()  # A live process must not be restarted.
                        self.assertEqual(discover.call_count, 2)
                        self.assertEqual(spawn.call_count, 1)
                        await client.stop()
        asyncio.run(run())

    def test_server_retries_version_removed_during_launch(self) -> None:
        async def run() -> None:
            for failures in (1, 2):
                with self.subTest(failures=failures), mock.patch(
                        "pc.codex_client.find_codex_executable",
                        side_effect=[Path("cached.exe"), Path("old.exe"), Path("new.exe")]):
                    client = CodexAppServerClient()
                    process = mock.Mock(returncode=None, wait=mock.AsyncMock())
                    results = [FileNotFoundError(), process if failures == 1 else FileNotFoundError()]
                    with mock.patch("pc.codex_client.asyncio.create_subprocess_exec",
                                    new_callable=mock.AsyncMock, side_effect=results) as spawn, \
                            mock.patch.object(client, "_reader_loop", new_callable=mock.AsyncMock), \
                            mock.patch.object(client, "_drain_stderr", new_callable=mock.AsyncMock), \
                            mock.patch.object(client, "request", new_callable=mock.AsyncMock), \
                            mock.patch.object(client, "_write", new_callable=mock.AsyncMock):
                        if failures == 1:
                            await client.start()
                            self.assertEqual(client.executable, Path("new.exe"))
                        else:
                            with self.assertRaisesRegex(RuntimeError, "正在更新"):
                                await client.start()
                            self.assertIsNone(client.process)
                        self.assertEqual(spawn.call_count, 2)
                        await client.stop()
        asyncio.run(run())

    @staticmethod
    async def _append_async(target: list[dict[str, object]],
                            message: dict[str, object]) -> None:
        target.append(message)

    @staticmethod
    async def _noop_async() -> None:
        return None

    def test_read_thread_goal_returns_structured_read_only_goal(self) -> None:
        thread_id = "019fda4e-1111-7222-8333-123456789abc"
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "goals_1.sqlite"
            connection = sqlite3.connect(database_path)
            connection.execute(
                """CREATE TABLE thread_goals (
                    thread_id TEXT PRIMARY KEY, goal_id TEXT, objective TEXT,
                    status TEXT, token_budget INTEGER, tokens_used INTEGER,
                    time_used_seconds INTEGER, created_at_ms INTEGER,
                    updated_at_ms INTEGER)""")
            connection.execute(
                "INSERT INTO thread_goals VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (thread_id, "goal-1", "完成手机目标同步", "usage_limited",
                 900000, 12345, 33960, 1000, 2000))
            connection.commit()
            connection.close()

            goal = read_thread_goal(thread_id, database_path)

        self.assertEqual(goal["goalId"], "goal-1")
        self.assertEqual(goal["objective"], "完成手机目标同步")
        self.assertEqual(goal["status"], "usage_limited")
        self.assertEqual(goal["timeUsedSeconds"], 33960)

    def test_phone_thread_detail_includes_goal_without_logging_objective(self) -> None:
        goal = {"goalId": "goal-1", "objective": "敏感目标正文", "status": "active"}
        with mock.patch("pc.starly_bridge.read_thread_goal", return_value=goal):
            server = BridgeServer(BridgeConfig(token="test-secret"), queue.Queue())
            payload = server._phone_thread_detail({
                "id": "019fda4e-1111-7222-8333-123456789abc", "messages": []})

        self.assertEqual(payload["goal"], goal)
        safe = BridgeServer._safe_log_value(payload)
        self.assertEqual(safe["goal"]["objective"], "[已隐藏]")

    def test_wire_log_hides_task_summary_and_conversation_content(self) -> None:
        safe = BridgeServer._safe_log_value({
            "type": "codex_thread",
            "thread": {
                "title": "敏感任务标题",
                "preview": "敏感任务正文",
                "cwd": r"C:\private\project",
                "messages": [{"role": "assistant", "text": "敏感回复"}],
                "activities": [{"title": "执行本地操作", "text": "输出"}],
                "status": "active",
            },
        })

        thread = safe["thread"]
        self.assertEqual(thread["title"], "[已隐藏]")
        self.assertEqual(thread["preview"], "[已隐藏]")
        self.assertEqual(thread["cwd"], "[已隐藏]")
        self.assertEqual(thread["messages"], "[已隐藏]")
        self.assertEqual(thread["activities"], "[已隐藏]")
        self.assertEqual(thread["status"], "active")

    def test_open_log_location_opens_bridge_config_directory(self) -> None:
        app = BridgeApp.__new__(BridgeApp)
        app.root = object()
        with tempfile.TemporaryDirectory() as temp_dir:
            log_dir = Path(temp_dir) / "StarlyBridge"
            with mock.patch("pc.starly_bridge.CONFIG_DIR", log_dir), \
                    mock.patch("pc.starly_bridge.os.startfile") as startfile:
                app.open_log_location()

            self.assertTrue(log_dir.is_dir())
            startfile.assert_called_once_with(str(log_dir))

    def test_oversized_legacy_log_is_removed_instead_of_archived(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            log_path = Path(temp_dir) / "bridge.log"
            backup_path = Path(f"{log_path}.1")
            log_path.write_bytes(b"x" * 129)
            backup_path.write_bytes(b"old")
            with mock.patch("pc.starly_bridge.LOG_PATH", log_path), \
                    mock.patch("pc.starly_bridge.MAX_LOG_BYTES", 32), \
                    mock.patch("pc.starly_bridge.MAX_LOG_BACKUPS", 2):
                BridgeApp._rotate_log_if_needed(0)

            self.assertFalse(log_path.exists())
            self.assertFalse(backup_path.exists())

    def test_paired_device_summary_includes_gateway_online_and_offline_phones(self) -> None:
        summary = format_paired_devices({"192.168.100.15:37287"}, {
            "phone-1": {"displayName": "新手机", "online": True},
            "phone-2": {"displayName": "备用手机", "online": False},
        })
        self.assertIn("已配对 3 部手机 · 在线 2 部", summary)
        self.assertIn("192.168.100.15:37287 · 局域网在线", summary)
        self.assertIn("新手机 · 公网在线", summary)
        self.assertIn("备用手机 · 公网已配对（离线）", summary)

    def test_paired_device_summary_deduplicates_same_phone_across_channels(self) -> None:
        summary = format_paired_devices({"phone-1"}, {
            "phone-1": {"displayName": "主手机", "online": True},
            "phone-2": {"displayName": "备用手机", "online": False},
        })
        self.assertIn("已配对 2 部手机 · 在线 1 部", summary)
        self.assertIn("主手机 · 局域网在线 · 公网在线", summary)

    def test_approval_normalization_extracts_nested_context(self) -> None:
        approval = normalize_approval("item/commandExecution/requestApproval", {
            "approvalId": "approval-1",
            "item": {
                "command": ["python", "-m", "unittest"],
                "workingDirectory": r"C:\work\Starly",
            },
            "justification": "运行项目测试",
        })
        self.assertEqual(approval["command"], "python -m unittest")
        self.assertEqual(approval["cwd"], r"C:\work\Starly")
        self.assertEqual(approval["reason"], "运行项目测试")
        self.assertEqual(approval["riskLevel"], "medium")
        self.assertFalse(approval["highRisk"])

    def test_approval_normalization_flags_destructive_and_permission_requests(self) -> None:
        destructive = normalize_approval("item/commandExecution/requestApproval", {
            "command": "Remove-Item -Recurse C:\\work\\cache",
        })
        write_command = normalize_approval("item/commandExecution/requestApproval", {
            "command": "Set-Content C:\\Windows\\Temp\\probe.txt test",
        })
        permission = normalize_approval("item/permissions/requestApproval", {
            "permissions": {"network": True, "fileSystem": "unrestricted"},
        })
        self.assertEqual(destructive["riskLevel"], "high")
        self.assertTrue(destructive["highRisk"])
        self.assertTrue(write_command["highRisk"])
        self.assertEqual(permission["riskLevel"], "high")
        self.assertIn("network=true", permission["permissionsSummary"])

    def test_token_is_delivery_strength(self) -> None:
        config = BridgeConfig()
        self.assertGreaterEqual(len(config.token), 32)
        self.assertGreaterEqual(len(config.gateway_token), 32)

    def test_gateway_token_can_be_separate_from_lan_token(self) -> None:
        lan_token = "lan-token-with-at-least-32-characters"
        gateway_token = "gateway-token-with-at-least-32-characters"
        config = BridgeConfig(token=lan_token, gateway_token=gateway_token)
        self.assertEqual(config.token, lan_token)
        self.assertEqual(config.gateway_token, gateway_token)

    def test_gateway_uses_persistent_random_device_identity(self) -> None:
        config = BridgeConfig()
        self.assertRegex(config.gateway_device_id, r"^bridge-[0-9a-f]{24}$")

    def test_gateway_url_normalization_requires_secure_public_transport(self) -> None:
        self.assertEqual(normalize_gateway_url("starly.example.com"),
                         "wss://starly.example.com/ws")
        self.assertEqual(normalize_gateway_url("wss://203.0.113.10:9443/"),
                         "wss://203.0.113.10:9443/ws")
        self.assertEqual(normalize_gateway_url("ws://127.0.0.1:8780/ws"),
                         "ws://127.0.0.1:8780/ws")
        with self.assertRaisesRegex(ValueError, "wss"):
            normalize_gateway_url("ws://starly.example.com/ws")
        with self.assertRaises(ValueError):
            normalize_gateway_url("wss://user:secret@starly.example.com/ws")

    def test_pairing_code_has_exactly_six_digits(self) -> None:
        config = BridgeConfig()
        self.assertRegex(config.pairing_code, r"^\d{6}$")
        previous = config.pairing_code
        config.rotate_pairing_code()
        self.assertRegex(config.pairing_code, r"^\d{6}$")
        self.assertNotEqual(config.pairing_code, previous)

    def test_discovery_offer_never_exposes_long_token_or_pairing_code(self) -> None:
        class FakeTransport:
            def __init__(self) -> None:
                self.packets: list[tuple[bytes, tuple[str, int]]] = []

            def sendto(self, data: bytes, addr: tuple[str, int]) -> None:
                self.packets.append((data, addr))

        server = BridgeServer.__new__(BridgeServer)
        server.config = BridgeConfig()
        server.event_queue = queue.Queue()
        protocol = DiscoveryProtocol(server)
        transport = FakeTransport()
        protocol.transport = transport
        request = json.dumps({
            "type": "starly_discover",
            "version": DISCOVERY_PROTOCOL_VERSION,
            "nonce": "discovery-test",
        }).encode("utf-8")

        protocol.datagram_received(request, ("192.168.1.20", 40123))

        self.assertEqual(len(transport.packets), 1)
        offer = json.loads(transport.packets[0][0].decode("utf-8"))
        self.assertEqual(offer["type"], "starly_offer")
        self.assertEqual(offer["pairingPort"], DEFAULT_DISCOVERY_PORT)
        self.assertEqual(offer["deviceId"], server.config.gateway_device_id)
        self.assertNotIn("token", offer)
        self.assertNotIn("code", offer)

    @mock.patch.object(BridgeConfig, "save")
    def test_six_digit_pairing_returns_long_token_then_rotates_code(self, _save: mock.Mock) -> None:
        class FakeTransport:
            def __init__(self) -> None:
                self.packets: list[tuple[bytes, tuple[str, int]]] = []

            def sendto(self, data: bytes, addr: tuple[str, int]) -> None:
                self.packets.append((data, addr))

        server = BridgeServer.__new__(BridgeServer)
        server.config = BridgeConfig(pairing_code="123456")
        server.event_queue = queue.Queue()
        protocol = DiscoveryProtocol(server)
        transport = FakeTransport()
        protocol.transport = transport
        request = json.dumps({
            "type": "starly_pair",
            "version": DISCOVERY_PROTOCOL_VERSION,
            "nonce": "pairing-test",
            "code": "123456",
        }).encode("utf-8")

        protocol.datagram_received(request, ("192.168.1.20", 40123))

        response = json.loads(transport.packets[0][0].decode("utf-8"))
        self.assertEqual(response["type"], "starly_paired")
        self.assertEqual(response["deviceId"], server.config.gateway_device_id)
        self.assertEqual(response["token"], server.config.token)
        self.assertNotEqual(server.config.pairing_code, "123456")

    def test_private_network_filter(self) -> None:
        self.assertTrue(BridgeServer._is_allowed_address("192.168.1.8"))
        self.assertTrue(BridgeServer._is_allowed_address("127.0.0.1"))
        self.assertFalse(BridgeServer._is_allowed_address("8.8.8.8"))

    def test_pairing_uri_round_trip(self) -> None:
        token = BridgeConfig().token
        uri = "starly://pair?" + urllib.parse.urlencode({"host": "192.168.1.2", "port": 8765, "token": token})
        query = urllib.parse.parse_qs(urllib.parse.urlparse(uri).query)
        self.assertEqual(query["token"][0], token)
        self.assertEqual(int(query["port"][0]), 8765)

    def test_text_limit_is_bounded(self) -> None:
        self.assertEqual(MAX_TEXT_LENGTH, 8000)

    def test_codex_image_payload_decodes_with_size_limit(self) -> None:
        encoded = base64.b64encode(b"test-image").decode("ascii")
        decoded = BridgeServer._decode_image_data(f"data:image/jpeg;base64,{encoded}")
        self.assertEqual(decoded, b"test-image")
        self.assertEqual(MAX_IMAGE_BYTES, 6 * 1024 * 1024)

    def test_codex_image_payload_rejects_non_image_data(self) -> None:
        with self.assertRaises(ValueError):
            BridgeServer._decode_image_data("not-an-image")

    def test_port_selection_returns_valid_port(self) -> None:
        selected = find_available_port()
        self.assertGreater(selected, 0)
        self.assertLessEqual(selected, 65535)

    def test_ctrl_enter_uses_balanced_key_sequence(self) -> None:
        windows_input = WindowsInput.__new__(WindowsInput)
        windows_input.foreground_window = lambda: (1, "测试窗口", 99999)
        windows_input._keyboard_input = lambda virtual_key, scan_code, flags: (virtual_key, scan_code, flags)
        sent: list[tuple[int, int, int]] = []
        windows_input._send = lambda inputs: not sent.extend(inputs)

        ok, _message = windows_input.press_submit("ctrl_enter")

        self.assertTrue(ok)
        self.assertEqual(sent, [
            (WindowsInput.VK_CONTROL, WindowsInput.SCAN_CONTROL, 0),
            (WindowsInput.VK_RETURN, WindowsInput.SCAN_RETURN, 0),
            (WindowsInput.VK_RETURN, WindowsInput.SCAN_RETURN, WindowsInput.KEYEVENTF_KEYUP),
            (WindowsInput.VK_CONTROL, WindowsInput.SCAN_CONTROL, WindowsInput.KEYEVENTF_KEYUP),
        ])

    @unittest.skipUnless(os.name == "nt", "Windows API prototype test")
    def test_windows_clipboard_uses_pointer_sized_memory_handles(self) -> None:
        windows_input = WindowsInput()
        self.assertIs(windows_input.kernel32.GlobalAlloc.restype, wintypes.HGLOBAL)
        self.assertIs(windows_input.kernel32.GlobalLock.restype, ctypes.c_void_p)
        self.assertIs(windows_input.user32.SetClipboardData.restype, wintypes.HANDLE)

    def test_codex_desktop_send_opens_focuses_types_and_submits(self) -> None:
        server = BridgeServer.__new__(BridgeServer)

        class FakeInput:
            def type_text(self, text: str, submit_mode: str, target: str) -> tuple[bool, str]:
                assert target == "focused"
                self.received = (text, submit_mode)
                return True, "submitted"

        fake_input = FakeInput()
        server.input = fake_input
        with mock.patch("pc.starly_bridge.open_codex_thread", return_value=True) as opened, \
                mock.patch("pc.starly_bridge.configure_codex_composer",
                           return_value=(True, "configured")) as configured, \
                mock.patch("pc.starly_bridge.focus_codex_composer",
                           return_value=(True, "focused")) as focused:
            ok, message = server._send_to_codex_desktop(
                "thread-1", "指定任务", "继续处理这个要求", "ctrl_enter",
                "gpt-5.6-sol", "high", "fullAccess", "fast")

        self.assertTrue(ok)
        self.assertIn("submitted", message)
        opened.assert_called_once_with("thread-1")
        configured.assert_called_once_with("gpt-5.6-sol", "high", "fullAccess", "fast")
        focused.assert_called_once_with("指定任务")
        self.assertEqual(fake_input.received, ("继续处理这个要求", "ctrl_enter"))

    def test_codex_composer_focus_uses_real_control_bounds_before_coordinates(self) -> None:
        self.assertNotIn("$titleLoaded", CODEX_COMPOSER_FOCUS_SCRIPT)
        self.assertIn("TreeScope]::Descendants", CODEX_COMPOSER_FOCUS_SCRIPT)
        self.assertIn("ClassName -match '(^| )ProseMirror( |$)'",
                      CODEX_COMPOSER_FOCUS_SCRIPT)
        self.assertIn("BoundingRectangle", CODEX_COMPOSER_FOCUS_SCRIPT)
        self.assertIn("IsOffscreen", CODEX_COMPOSER_FOCUS_SCRIPT)
        self.assertIn("@(0.35, 0.50, 0.62, 0.74)", CODEX_COMPOSER_FOCUS_SCRIPT)
        self.assertNotIn("@(0.57, 0.70)", CODEX_COMPOSER_FOCUS_SCRIPT)
        self.assertNotIn("AutomationElement]::RootElement", CODEX_COMPOSER_FOCUS_SCRIPT)

    def test_desktop_setting_labels_match_codex_choices(self) -> None:
        self.assertIn("5.6 sol", [item.lower() for item in desktop_model_labels("gpt-5.6-sol")])
        self.assertIn("High", desktop_effort_labels("high"))
        self.assertIn("Full access", desktop_permission_labels("fullAccess"))
        self.assertIn("Standard", desktop_speed_labels("standard"))
        self.assertIn("Open model picker", CODEX_COMPOSER_SETTINGS_SCRIPT)

    def test_codex_send_uses_background_mode_without_desktop_automation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            server = BridgeServer.__new__(BridgeServer)
            server.codex_queue = CodexQueueStore(
                Path(directory) / "queue.json", lambda value: value, lambda value: value)
            server.connections = set()
            sent: list[tuple[str, str, bool]] = []
            responses: list[dict[str, object]] = []

            class FakeCodex:
                async def thread_detail(self, _thread_id: str) -> dict[str, object]:
                    return {"title": "指定任务", "status": "idle", "messages": []}

                async def send_message(self, thread_id: str, text: str, *_args: object,
                                       allow_steer: bool = True,
                                       **_kwargs: object) -> dict[str, object]:
                    sent.append((thread_id, text, allow_steer))
                    asyncio.get_running_loop().call_soon(
                        server._signal_codex_queue_terminal, thread_id, "completed")
                    return {}

            async def scenario() -> None:
                server.codex = FakeCodex()
                server._send_json = lambda _connection, message: self._append_async(
                    responses, message)
                server._schedule_codex_refresh = lambda: self._noop_async()
                await server._codex_send(
                    object(), "thread-1", "继续处理", "enter", "message-1")
                await asyncio.gather(*list(server.codex_queue_tasks.values()))

            asyncio.run(scenario())

            self.assertEqual(sent, [("thread-1", "继续处理", False)])
            self.assertEqual(responses[0]["type"], "ack")
            self.assertEqual(responses[0]["queueId"], "message-1")
            self.assertEqual(server.codex_queue.get("message-1").state, "completed")

    def test_codex_desktop_mode_failure_never_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            server = BridgeServer.__new__(BridgeServer)
            server.codex_queue = CodexQueueStore(
                Path(directory) / "queue.json", lambda value: value, lambda value: value)
            server.connections = set()
            responses: list[dict[str, object]] = []
            server._send_json = lambda _connection, message: self._append_async(
                responses, message)

            asyncio.run(server._codex_send(
                object(), "thread-1", "继续处理", "enter", "message-1",
                delivery_mode="desktop"))

            self.assertEqual(responses[0]["type"], "ack")
            self.assertEqual(server.codex_queue.get("message-1").state, "queued")

    def test_codex_image_desktop_mode_pastes_image_with_selected_settings(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            server = BridgeServer.__new__(BridgeServer)
            server.codex_queue = CodexQueueStore(
                Path(directory) / "queue.json", lambda value: value, lambda value: value)
            server.connections = set()
            responses: list[dict[str, object]] = []
            image_data = "data:image/jpeg;base64," + base64.b64encode(b"image").decode("ascii")
            server._send_json = lambda _connection, message: self._append_async(
                responses, message)

            asyncio.run(server._codex_image_send(
                object(), "thread-2", "观察图片", "enter", image_data, "message-2",
                "gpt-5.6-sol", "high", "fullAccess", "fast", "desktop"))

            item = server.codex_queue.get("message-2")
            self.assertTrue(item.has_image)
            self.assertEqual(item.model, "gpt-5.6-sol")
            self.assertEqual(responses[0]["operation"], "codex_image_send")

    def test_protocol_rejects_non_object_json(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        server.event_queue = queue.Queue()
        connection = FakeConnection()

        asyncio.run(server._handle_message(connection, "[]"))

        response = json.loads(connection.messages[0])
        self.assertEqual(response["type"], "error")
        self.assertEqual(response["message"], "消息必须是 JSON 对象")

    def test_codex_quota_is_reported_as_remaining_percent(self) -> None:
        snapshot = normalize_snapshot(
            {"rateLimits": {"primary": {"usedPercent": 34, "resetsAt": 123}, "planType": "prolite"}},
            {"summary": {"lifetimeTokens": 9000}},
            {"data": []},
        )
        self.assertEqual(snapshot["quota"]["remainingPercent"], 66)
        self.assertEqual(snapshot["quota"]["plan"], "prolite")
        self.assertEqual(snapshot["quota"]["lifetimeTokens"], 9000)

    def test_codex_snapshot_includes_visible_model_catalog(self) -> None:
        snapshot = normalize_snapshot({}, {}, {"data": []}, {"data": [
            {"model": "gpt-5.6-sol", "hidden": False},
            {"model": "hidden-model", "hidden": True},
        ]})
        self.assertEqual(snapshot["models"], [
            {"model": "gpt-5.6-sol", "hidden": False},
        ])

    def test_codex_snapshot_restarts_stalled_idle_client_once(self) -> None:
        client = CodexAppServerClient()
        failures = 0
        stops = 0

        async def fake_request(method: str, _params: dict[str, object] | None = None,
                               timeout: float = 15) -> dict[str, object]:
            nonlocal failures
            _ = timeout
            if method == "thread/list" and failures == 0:
                failures += 1
                raise TimeoutError()
            if method == "thread/list":
                return {"data": []}
            return {}

        async def fake_stop() -> None:
            nonlocal stops
            stops += 1

        client.request = fake_request
        client.stop = fake_stop
        snapshot = asyncio.run(client.snapshot())

        self.assertTrue(snapshot["available"])
        self.assertEqual(stops, 1)

    def test_optional_snapshot_failures_keep_tasks_without_restarting(self) -> None:
        for endpoint in ("account/usage/read", "account/rateLimits/read", "model/list"):
            with self.subTest(endpoint=endpoint):
                client = CodexAppServerClient()
                client.stop = mock.AsyncMock()

                async def request(method, params=None, timeout=15):
                    if method == endpoint:
                        raise RuntimeError('401 token_expired private-response-body')
                    if method == "thread/list":
                        return {"data": [{"id": "task-1", "status": {"type": "idle"}}]}
                    if method == "model/list":
                        return {"data": [{"model": "test-model"}]}
                    return {"rateLimits": {"primary": {"usedPercent": 34},
                                           "rateLimitResetCredits": {"credits": []}}}

                client.request = request
                snapshot = asyncio.run(client.snapshot())
                self.assertTrue(snapshot["available"])
                self.assertEqual([t["id"] for t in snapshot["threads"]], ["task-1"])
                self.assertIn("登录凭据已过期", snapshot["warning"])
                self.assertNotIn("private-response-body", snapshot["warning"])
                self.assertEqual(snapshot["error"], "")
                self.assertEqual(snapshot["quota"]["remainingPercent"],
                                 -1 if endpoint == "account/rateLimits/read" else 66)
                if endpoint != "model/list":
                    self.assertEqual(snapshot["models"][0]["model"], "test-model")
                client.stop.assert_not_awaited()

    def test_snapshot_optional_failure_recovers_and_clears_warning(self) -> None:
        client = CodexAppServerClient()
        responses = {"data": []}
        client.request = mock.AsyncMock(return_value=responses)
        async def exercise():
            with mock.patch.object(client, "request", side_effect=RuntimeError("401 token_expired")), \
                    mock.patch.object(client, "stop", new_callable=mock.AsyncMock):
                failed = await client.snapshot()
            recovered = await client.snapshot()
            return failed, recovered
        failed, recovered = asyncio.run(exercise())
        self.assertFalse(failed["available"])
        self.assertIn("登录凭据已过期", failed["error"])
        self.assertTrue(recovered["available"])
        self.assertEqual(recovered["threads"], [])
        self.assertEqual(recovered["warning"], "")

    def test_snapshot_task_failure_during_active_turn_does_not_restart(self) -> None:
        client = CodexAppServerClient()
        client.thread_status["running-task"] = "active"
        client.stop = mock.AsyncMock()
        client.request = mock.AsyncMock(side_effect=TimeoutError())
        snapshot = asyncio.run(client.snapshot())
        self.assertFalse(snapshot["available"])
        self.assertIn("任务列表读取超时", snapshot["error"])
        client.stop.assert_not_awaited()

    def test_snapshot_rejects_missing_or_failed_task_list(self) -> None:
        for archived in (False, True):
            with self.subTest(archived=archived):
                client = CodexAppServerClient()
                client.stop = mock.AsyncMock()
                async def request(method, params=None, timeout=15):
                    if method == "thread/list":
                        if bool(params.get("archived")) == archived:
                            return {}  # Missing data is not a successful empty list.
                        return {"data": []}
                    return {}
                client.request = request
                snapshot = asyncio.run(client.snapshot(include_archived=archived))
                self.assertFalse(snapshot["available"])
                self.assertIn("任务列表", snapshot["error"])

    def test_missing_quota_is_unknown_not_full_or_zero_resets(self) -> None:
        quota = normalize_snapshot({}, {}, {"data": []})["quota"]
        self.assertEqual(quota["remainingPercent"], -1)
        self.assertEqual(quota["resetCredits"], -1)
        quota = normalize_snapshot({"rateLimits": {
            "primary": {"usedPercent": 100},
            "rateLimitResetCredits": {"credits": []}}}, {}, {"data": []})["quota"]
        self.assertEqual(quota["remainingPercent"], 0)
        self.assertEqual(quota["resetCredits"], 0)

    def test_codex_snapshot_can_merge_archived_tasks(self) -> None:
        client = CodexAppServerClient()
        requested_archived: list[bool] = []
        requested_limits: list[int] = []

        async def fake_request(method: str, params: dict[str, object] | None = None,
                               timeout: float = 15) -> dict[str, object]:
            _ = timeout
            if method == "thread/list":
                archived = bool((params or {}).get("archived", False))
                requested_archived.append(archived)
                requested_limits.append(int((params or {}).get("limit", 0)))
                suffix = "archived" if archived else "active"
                return {"data": [{"id": suffix, "title": suffix}]}
            return {}

        client.request = fake_request
        snapshot = asyncio.run(client.snapshot(include_archived=True))

        self.assertEqual(requested_archived, [False, True])
        self.assertEqual(requested_limits, [SNAPSHOT_THREAD_LIMIT, SNAPSHOT_THREAD_LIMIT])
        by_id = {item["id"]: item for item in snapshot["threads"]}
        self.assertFalse(by_id["active"]["archived"])
        self.assertTrue(by_id["archived"]["archived"])

    def test_codex_archive_uses_official_app_server_methods(self) -> None:
        client = CodexAppServerClient()
        calls: list[tuple[str, dict[str, object]]] = []

        async def fake_request(method: str, params: dict[str, object] | None = None,
                               timeout: float = 15) -> dict[str, object]:
            _ = timeout
            calls.append((method, params or {}))
            return {}

        client.request = fake_request
        asyncio.run(client.set_archived("thread-1", True))
        asyncio.run(client.set_archived("thread-1", False))

        self.assertEqual(calls, [
            ("thread/archive", {"threadId": "thread-1"}),
            ("thread/unarchive", {"threadId": "thread-1"}),
        ])

    def test_codex_rename_uses_official_app_server_method(self) -> None:
        client = CodexAppServerClient()
        calls: list[tuple[str, dict[str, object]]] = []

        async def fake_request(method: str, params: dict[str, object] | None = None,
                               timeout: float = 15) -> dict[str, object]:
            _ = timeout
            calls.append((method, params or {}))
            return {}

        client.request = fake_request
        asyncio.run(client.rename_thread("thread-1", "新的任务名称"))

        self.assertEqual(calls, [
            ("thread/name/set", {"threadId": "thread-1", "name": "新的任务名称"}),
        ])

    def test_codex_thread_title_falls_back_to_workspace(self) -> None:
        thread = normalize_thread({"id": "t1", "name": "\ufffd\ufffd", "cwd": r"C:\work\Starly"})
        self.assertEqual(thread["title"], "Starly")

    def test_codex_message_resumes_persisted_thread_before_turn(self) -> None:
        client = CodexAppServerClient()
        calls: list[tuple[str, dict[str, object]]] = []

        async def fake_request(method: str, params: dict[str, object] | None = None,
                               timeout: float = 15) -> dict[str, object]:
            _ = timeout
            calls.append((method, params or {}))
            if method == "thread/resume":
                return {"thread": {"id": "thread-1", "turns": []}}
            return {}

        client.request = fake_request
        asyncio.run(client.send_message(
            "thread-1", "继续处理", client_user_message_id="phone-message-1"))

        self.assertEqual([call[0] for call in calls], ["thread/resume", "turn/start"])
        self.assertEqual(calls[1][1]["clientUserMessageId"], "phone-message-1")

    def test_subscribed_thread_reads_native_app_server_before_rollout(self) -> None:
        client = CodexAppServerClient()
        client.subscribed_threads.add("thread-1")
        calls: list[str] = []

        async def fake_request(method: str, _params: dict[str, object] | None = None,
                               timeout: float = 15) -> dict[str, object]:
            _ = timeout
            calls.append(method)
            thread = {
                "id": "thread-1", "status": {"type": "idle"},
                "turns": [{
                    "id": "turn-1", "status": "completed", "startedAt": 10,
                    "completedAt": 11,
                    "items": [{"id": "item-1", "type": "agentMessage",
                               "text": "原生实时回复"}],
                }],
            }
            if method == "thread/turns/list":
                return {"data": thread["turns"], "nextCursor": None}
            return {"thread": thread}

        client.request = fake_request
        detail = asyncio.run(client.thread_detail("thread-1"))

        self.assertEqual(calls, ["thread/read", "thread/turns/list"])
        self.assertEqual(detail["messages"][0]["text"], "原生实时回复")
        self.assertEqual(detail["messages"][0]["id"], "item-1")

    def test_native_and_rollout_views_share_codex_item_id(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        item_id = "msg_shared_assistant_1"
        client = CodexAppServerClient()
        native = client._normalize_thread_detail({
            "id": thread_id, "status": {"type": "idle"},
            "turns": [{
                "id": "turn-1", "status": "completed",
                "startedAt": 10, "completedAt": 11,
                "items": [{"id": item_id, "type": "agentMessage",
                           "text": "同一条回复"}],
            }],
        })
        with tempfile.TemporaryDirectory() as temp_dir:
            session_dir = Path(temp_dir) / "sessions" / "2026" / "07" / "15"
            session_dir.mkdir(parents=True)
            rollout = session_dir / f"rollout-test-{thread_id}.jsonl"
            records = [
                {"timestamp": "2026-07-15T01:00:00Z", "type": "session_meta",
                 "payload": {"session_id": thread_id, "cwd": r"C:\work\Starly"}},
                {"timestamp": "2026-07-15T01:00:01Z", "type": "event_msg",
                 "payload": {"type": "task_started", "turn_id": "turn-1"}},
                {"timestamp": "2026-07-15T01:00:11Z", "type": "response_item",
                 "payload": {"type": "message", "role": "assistant", "id": item_id,
                             "content": [{"type": "output_text",
                                          "text": "同一条回复"}]}},
                {"timestamp": "2026-07-15T01:00:12Z", "type": "event_msg",
                 "payload": {"type": "task_complete", "turn_id": "turn-1"}},
            ]
            rollout.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                            for item in records) + "\n", encoding="utf-8")
            _reset_rollout_history_index_cache()
            with mock.patch.dict(os.environ, {"CODEX_HOME": temp_dir}):
                persisted = read_rollout_thread_detail(thread_id)
            _reset_rollout_history_index_cache()

        assert persisted is not None
        self.assertEqual(native["messages"][0]["id"], item_id)
        self.assertEqual(persisted["messages"][0]["id"], item_id)

    def test_rollout_prefers_latest_valid_continuation_file(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        segment_id = "019f5e51-1111-7222-8333-444444444444"
        with tempfile.TemporaryDirectory() as temp_dir:
            session_dir = Path(temp_dir) / "sessions" / "2026" / "09" / "12"
            session_dir.mkdir(parents=True)
            initial = session_dir / f"rollout-initial-{thread_id}.jsonl"
            continuation = session_dir / \
                f"rollout-continuation-{thread_id}_{segment_id}.jsonl"
            wrong_owner = session_dir / \
                f"rollout-wrong-{thread_id}_ffffffff-ffff-ffff-ffff-ffffffffffff.jsonl"
            initial.write_text("\n".join(json.dumps(item, ensure_ascii=False) for item in [
                {"timestamp": "2026-09-12T01:00:00Z", "type": "session_meta",
                 "payload": {"id": thread_id, "session_id": thread_id}},
                {"timestamp": "2026-09-12T01:00:01Z", "type": "response_item",
                 "payload": {"type": "message", "role": "user", "content": [
                     {"type": "input_text", "text": "<environment_context>ignored"}]}},
                {"timestamp": "2026-09-12T01:00:02Z", "type": "event_msg",
                 "payload": {"type": "turn_aborted", "turn_id": "turn-old"}},
            ]) + "\n", encoding="utf-8")
            continuation.write_text("\n".join(
                json.dumps(item, ensure_ascii=False) for item in [
                    {"timestamp": "2026-09-12T02:00:00Z", "type": "session_meta",
                     "payload": {"id": thread_id, "session_id": thread_id}},
                    {"timestamp": "2026-09-12T02:00:01Z", "type": "response_item",
                     "payload": {"type": "message", "role": "assistant",
                                 "id": "msg-continuation", "content": [
                                     {"type": "output_text", "text": "分段中的真实回复"}]}},
                    {"timestamp": "2026-09-12T02:00:02Z", "type": "event_msg",
                     "payload": {"type": "task_complete", "turn_id": "turn-new"}},
                ]) + "\n", encoding="utf-8")
            wrong_owner.write_text(json.dumps({
                "timestamp": "2026-09-12T03:00:00Z", "type": "session_meta",
                "payload": {"id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                            "session_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"},
            }) + "\n", encoding="utf-8")
            os.utime(initial, (10, 10))
            os.utime(continuation, (20, 20))
            os.utime(wrong_owner, (30, 30))

            _reset_rollout_history_index_cache()
            with mock.patch.dict(os.environ, {"CODEX_HOME": temp_dir}):
                detail = read_rollout_thread_detail(thread_id)
            _reset_rollout_history_index_cache()

        assert detail is not None
        self.assertEqual([item["text"] for item in detail["messages"]],
                         ["分段中的真实回复"])
        self.assertEqual(detail["status"], "idle")

    def test_queue_send_refuses_to_steer_an_active_turn(self) -> None:
        client = CodexAppServerClient()
        calls: list[str] = []

        async def fake_request(method: str, _params: dict[str, object] | None = None,
                               timeout: float = 15) -> dict[str, object]:
            _ = timeout
            calls.append(method)
            if method == "thread/resume":
                return {"thread": {"id": "thread-1", "turns": [
                    {"id": "turn-active", "status": "inProgress", "items": []},
                ]}}
            return {}

        client.request = fake_request
        with self.assertRaisesRegex(RuntimeError, "queue must wait"):
            asyncio.run(client.send_message(
                "thread-1", "第二条", allow_steer=False))

        self.assertEqual(calls, ["thread/resume"])

    def test_codex_message_applies_remote_model_effort_and_read_only_mode(self) -> None:
        client = CodexAppServerClient()
        calls: list[tuple[str, dict[str, object]]] = []

        async def fake_request(method: str, params: dict[str, object] | None = None,
                               timeout: float = 15) -> dict[str, object]:
            _ = timeout
            calls.append((method, params or {}))
            if method == "thread/resume":
                return {"thread": {"id": "thread-1", "turns": []}}
            return {}

        client.request = fake_request
        asyncio.run(client.send_message(
            "thread-1", "继续处理", "gpt-5.6-sol", "high", "readOnly", "", "priority"))

        settings = calls[1][1]
        self.assertEqual(calls[1][0], "thread/settings/update")
        self.assertEqual(settings["model"], "gpt-5.6-sol")
        self.assertEqual(settings["effort"], "high")
        self.assertEqual(settings["serviceTier"], "priority")
        self.assertEqual(settings["approvalPolicy"], "on-request")
        self.assertEqual(settings["sandboxPolicy"], {
            "type": "readOnly", "networkAccess": False,
        })
        self.assertEqual(calls[2][0], "turn/start")

    def test_full_access_mode_disables_approval_and_sandbox(self) -> None:
        settings = CodexAppServerClient._turn_settings(
            "gpt-5.6-sol", "medium", "fullAccess")
        self.assertEqual(settings["approvalPolicy"], "never")
        self.assertEqual(settings["sandboxPolicy"], {"type": "dangerFullAccess"})

    def test_codex_history_preserves_remote_images(self) -> None:
        role, text, images, resources = _item_content({
            "type": "userMessage",
            "content": [
                {"type": "text", "text": "看看这张图"},
                {"type": "image", "url": "https://example.com/test.png"},
            ],
        })
        self.assertEqual(role, "user")
        self.assertEqual(text, "看看这张图")
        self.assertEqual(images, ["https://example.com/test.png"])

    def test_codex_history_extracts_markdown_images(self) -> None:
        role, text, images, resources = _item_content({
            "type": "agentMessage",
            "text": "结果如下：![预览](https://example.com/result.png)",
        })
        self.assertEqual(role, "assistant")
        self.assertEqual(text, "结果如下：预览")
        self.assertEqual(images, ["https://example.com/result.png"])
        self.assertEqual(resources[0]["kind"], "web")
        self.assertEqual(resources[0]["url"], "https://example.com/result.png")

    def test_codex_history_preserves_literal_code_and_extracts_only_prose_resources(self) -> None:
        source = ("`[example](https://example.com/inline)`\n\n"
                  "```markdown\n![example](https://example.com/code.png)\n"
                  "[text](https://example.com/code)\n```\n\n"
                  "[report](https://example.com/report)")
        role, text, images, resources = _item_content({
            "type": "agentMessage", "text": source,
        })
        self.assertEqual(role, "assistant")
        self.assertEqual(text, source.replace("[report](https://example.com/report)", "report"))
        self.assertEqual(images, [])
        self.assertEqual([item["url"] for item in resources], ["https://example.com/report"])

    def test_codex_history_preserves_unfinished_streaming_code_fence(self) -> None:
        source = "前文\n\n~~~js\nconst link = 'https://example.com';\n"
        _, text, images, resources = _item_content({"type": "agentMessage", "text": source})
        self.assertEqual(text, source.strip())
        self.assertEqual(images, [])
        self.assertEqual(resources, [])

    def test_codex_history_extracts_web_and_local_file_resources(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            report = Path(temp_dir) / "result.csv"
            report.write_text("value\n1\n", encoding="utf-8")
            role, text, images, resources = _item_content({
                "type": "agentMessage",
                "text": f"[查看网页](https://example.com/report) [下载结果](<{report}>)",
            })

        self.assertEqual(role, "assistant")
        self.assertEqual(text, "查看网页 下载结果")
        self.assertEqual(images, [])
        self.assertEqual([item["kind"] for item in resources], ["web", "file"])
        self.assertEqual(resources[0]["url"], "https://example.com/report")
        self.assertEqual(Path(resources[1]["localPath"]).name, "result.csv")

    def test_source_references_keep_line_and_use_opaque_ids(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "source file.ets"
            source.write_text("first\nsecond\nthird\n", encoding="utf-8")
            link = source.as_posix()
            text = f"[源码](<{link}:2>)、[另一个位置](<{link}:3:1>)"
            role, cleaned, images, resources = _item_content({
                "type": "agentMessage", "text": text,
            })
            self.assertEqual(role, "assistant")
            self.assertEqual(cleaned, "源码、另一个位置")
            self.assertEqual(images, [])
            self.assertEqual([r["line"] for r in resources], [2, 3])
            self.assertEqual([Path(r["localPath"]) for r in resources], [source, source])
            server = BridgeServer(BridgeConfig(token="test-secret"), queue.Queue())
            rendered = [server._phone_resource(resource) for resource in resources]
            self.assertTrue(all(item is not None for item in rendered))
            self.assertNotEqual(rendered[0]["resourceId"], rendered[1]["resourceId"])
            self.assertEqual([item["line"] for item in rendered], [2, 3])
            self.assertTrue(all("localPath" not in item for item in rendered))
            connection = FakeConnection()
            asyncio.run(server._send_codex_resource(connection, rendered[0]["resourceId"], "req"))
            self.assertEqual(base64.b64decode(json.loads(connection.messages[-1])["data"]),
                             source.read_bytes())

    def test_source_reference_supports_file_uri_and_missing_targets(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "hello source.py"
            source.write_text("print('ok')\n", encoding="utf-8")
            role, text, _, resources = _item_content({
                "type": "agentMessage", "text": f"[源码](<{source.as_uri()}#L17>)",
            })
            self.assertEqual((role, text), ("assistant", "源码"))
            self.assertEqual(resources[0]["line"], 17)
            self.assertEqual(Path(resources[0]["localPath"]), source)
            missing = source.with_name("missing.py")
            _, text, _, resources = _item_content({
                "type": "agentMessage", "text": f"[缺失](<{missing}:4>)",
            })
            self.assertEqual(text, "缺失")
            self.assertEqual(resources[0]["unavailableReason"], "missing")
            self.assertNotIn(str(missing), json.dumps(resources, ensure_ascii=False))

    def test_codex_history_preserves_structured_resource_links(self) -> None:
        role, text, images, resources = _item_content({
            "type": "agentMessage",
            "content": [{
                "type": "resource_link",
                "name": "查看报告",
                "uri": "https://example.com/report.html",
                "mimeType": "text/html",
            }],
        })

        self.assertEqual(role, "assistant")
        self.assertEqual(text, "")
        self.assertEqual(images, [])
        self.assertEqual(resources, [{
            "kind": "web",
            "title": "查看报告",
            "url": "https://example.com/report.html",
        }])

    @unittest.skipUnless(os.name == "nt", "Windows Markdown path compatibility test")
    def test_codex_history_extracts_slash_prefixed_windows_image(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            image_path = Path(temp_dir) / "result image.png"
            Image.new("RGB", (24, 16), "#4477AA").save(image_path)
            markdown_path = "/" + image_path.as_posix()
            role, text, images, resources = _item_content({
                "type": "agentMessage",
                "text": f"最终截图：![预览](<{markdown_path}>)",
            })

        self.assertEqual(role, "assistant")
        self.assertEqual(text, "最终截图：预览")
        self.assertEqual(len(images), 1)
        self.assertTrue(images[0].startswith("data:image/jpeg;base64,"))
        self.assertEqual(resources[0]["kind"], "image")
        self.assertEqual(Path(resources[0]["localPath"]).name, "result image.png")

    def test_rollout_exposes_generated_image_as_paginated_message(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        with tempfile.TemporaryDirectory() as temp_dir:
            session_dir = Path(temp_dir) / "sessions" / "2026" / "07" / "15"
            session_dir.mkdir(parents=True)
            generated = Path(temp_dir) / "generated.png"
            Image.new("RGB", (32, 24), "#336699").save(generated)
            rollout = session_dir / f"rollout-test-{thread_id}.jsonl"
            records = [
                {"timestamp": "2026-07-15T01:00:00Z", "type": "session_meta",
                 "payload": {"session_id": thread_id, "cwd": r"C:\work\Starly"}},
                {"timestamp": "2026-07-15T01:00:01Z", "type": "event_msg",
                 "payload": {"type": "task_started", "turn_id": "turn-1"}},
                {"timestamp": "2026-07-15T01:00:02Z", "type": "event_msg",
                 "payload": {"type": "image_generation_end", "turn_id": "turn-1",
                             "status": "completed", "saved_path": str(generated)}},
                {"timestamp": "2026-07-15T01:00:03Z", "type": "event_msg",
                 "payload": {"type": "task_complete", "turn_id": "turn-1"}},
            ]
            rollout.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                           for item in records) + "\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"CODEX_HOME": temp_dir}):
                detail = read_rollout_thread_detail(thread_id)

        assert detail is not None
        self.assertEqual(len(detail["messages"]), 1)
        self.assertEqual(detail["messages"][0]["text"], "生成的图片")
        self.assertTrue(detail["messages"][0]["images"][0].startswith(
            "data:image/jpeg;base64,"))
        self.assertEqual(detail["activities"], [], "generated images are shown once in chat")

    def test_rollout_exposes_view_image_tool_output_as_message(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        with tempfile.TemporaryDirectory() as temp_dir:
            session_dir = Path(temp_dir) / "sessions" / "2026" / "07" / "15"
            session_dir.mkdir(parents=True)
            output = io.BytesIO()
            Image.new("RGB", (20, 20), "#CC8844").save(output, format="PNG")
            data_url = "data:image/png;base64," + base64.b64encode(
                output.getvalue()).decode("ascii")
            rollout = session_dir / f"rollout-test-{thread_id}.jsonl"
            records = [
                {"timestamp": "2026-07-15T01:00:00Z", "type": "session_meta",
                 "payload": {"session_id": thread_id, "cwd": r"C:\work\Starly"}},
                {"timestamp": "2026-07-15T01:00:01Z", "type": "event_msg",
                 "payload": {"type": "task_started", "turn_id": "turn-1"}},
                {"timestamp": "2026-07-15T01:00:02Z", "type": "response_item",
                 "payload": {"type": "function_call", "call_id": "call-image",
                             "name": "view_image", "arguments": "{}"}},
                {"timestamp": "2026-07-15T01:00:03Z", "type": "response_item",
                 "payload": {"type": "function_call_output", "call_id": "call-image",
                             "output": [{"type": "input_image", "image_url": data_url}],
                             "internal_chat_message_metadata_passthrough": {
                                 "turn_id": "turn-1"}}},
                {"timestamp": "2026-07-15T01:00:04Z", "type": "event_msg",
                 "payload": {"type": "task_complete", "turn_id": "turn-1"}},
            ]
            rollout.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                           for item in records) + "\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"CODEX_HOME": temp_dir}):
                detail = read_rollout_thread_detail(thread_id)
                assert detail is not None
                self.assertEqual(len(detail["messages"]), 1)
                item = detail["messages"][0]
                self.assertEqual(item["text"], "已查看 1 张图像")
                self.assertEqual(item["role"], "activity")
                self.assertEqual(item["activityStatus"], "completed")
                self.assertEqual(item["images"], [])
                self.assertEqual(len(item["resources"]), 1)
                server = BridgeServer(BridgeConfig(token="test-secret"), queue.Queue())
                phone = server._phone_thread_detail(detail)
                encoded = json.dumps(phone, ensure_ascii=False)
                self.assertNotIn(data_url, encoded)
                self.assertNotIn("rolloutPath", encoded)
                self.assertNotIn(str(rollout), encoded)
                resource = phone["messages"][0]["resources"][0]
                connection = FakeConnection()
                self.assertTrue(resource["hasThumbnail"])
                request = {"threadId": thread_id, "version": resource["version"], "previewMode": "thumbnail"}
                for bad in ({"threadId": "other"}, {"version": "stale"}, {"previewMode": "range"}):
                    asyncio.run(server._send_codex_resource(connection, resource["resourceId"], "bad",
                                                            preview={**request, **bad}))
                    self.assertEqual(json.loads(connection.messages[-1])["type"], "error")
                asyncio.run(server._send_codex_resource(connection, resource["resourceId"], "thumb", preview=request))
                small = json.loads(connection.messages[-1])
                self.assertEqual(small["previewMode"], "thumbnail")
                self.assertEqual(small["total"], len(output.getvalue()))
                with mock.patch.object(BridgeServer, "_decode_rollout_image", side_effect=AssertionError("decoded twice")):
                    asyncio.run(server._send_codex_resource(connection, resource["resourceId"], "cached", preview=request))
                    self.assertEqual(json.loads(connection.messages[-1])["data"], small["data"])
                self.assertEqual(small["mimeType"], "image/jpeg")
                with Image.open(io.BytesIO(base64.b64decode(small["data"]))) as frame:
                    self.assertEqual(frame.size, (20, 20))
                asyncio.run(server._send_codex_resource(connection, resource["resourceId"], "req"))
                response = json.loads(connection.messages[-1])
                self.assertEqual(base64.b64decode(response["data"]), output.getvalue())
                # A rewritten history must not serve different image bytes under an old id.
                rollout.write_bytes(rollout.read_bytes().replace(b"call-image", b"call-imagE"))
                asyncio.run(server._send_codex_resource(connection, resource["resourceId"], "req2"))
                self.assertEqual(json.loads(connection.messages[-1])["type"], "error")
                asyncio.run(server._send_codex_resource(connection, resource["resourceId"], "stale", preview=request))
                self.assertEqual(json.loads(connection.messages[-1])["type"], "error")
                self.assertEqual(detail["activities"], [], "viewed images are shown once in chat")

    def test_timeline_paginates_commands_and_multiple_images_without_tool_input(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002f"
        with tempfile.TemporaryDirectory() as temp_dir:
            session_dir = Path(temp_dir) / "sessions" / "2026"
            session_dir.mkdir(parents=True)
            image = "data:image/png;base64," + base64.b64encode(b"sample image").decode("ascii")
            rollout = session_dir / f"rollout-test-{thread_id}.jsonl"
            records = [
                {"timestamp": "2026-07-15T01:00:00Z", "type": "session_meta",
                 "payload": {"session_id": thread_id}},
                {"timestamp": "2026-07-15T01:00:01Z", "type": "event_msg",
                 "payload": {"type": "task_started", "turn_id": "t1"}},
                {"timestamp": "2026-07-15T01:00:02Z", "type": "event_msg",
                 "payload": {"type": "agent_message", "message": "准备检查", "turn_id": "t1"}},
                {"timestamp": "2026-07-15T01:00:03Z", "type": "response_item",
                 "payload": {"type": "custom_tool_call", "call_id": "cmd1", "name": "exec",
                             "input": "tools.exec_command({password: 'private'})"}},
                {"timestamp": "2026-07-15T01:00:04Z", "type": "response_item",
                 "payload": {"type": "custom_tool_call_output", "call_id": "cmd1",
                             "output": [{"type": "input_text", "text": "secret output"},
                                        {"type": "input_image", "image_url": image},
                                        {"type": "input_image", "image_url": image}]}},
                {"timestamp": "2026-07-15T01:00:05Z", "type": "event_msg",
                 "payload": {"type": "agent_message", "message": "检查完毕", "turn_id": "t1"}},
                {"timestamp": "2026-07-15T01:00:06Z", "type": "event_msg",
                 "payload": {"type": "task_complete", "turn_id": "t1"}},
            ]
            rollout.write_text("\n".join(json.dumps(item, ensure_ascii=False) for item in records) + "\n",
                               encoding="utf-8")
            with mock.patch.dict(os.environ, {"CODEX_HOME": temp_dir}):
                detail = read_rollout_thread_detail(thread_id, limit=2)
                assert detail is not None
                self.assertEqual([m["text"] for m in detail["messages"]], ["已查看 2 张图像", "检查完毕"])
                self.assertTrue(detail["hasMoreBefore"])
                older = read_rollout_thread_detail(thread_id, before_message_id=detail["messages"][0]["id"], limit=2)
                assert older is not None
                self.assertEqual([m["text"] for m in older["messages"]], ["准备检查", "已运行命令"])
                combined = json.dumps([detail["messages"], older["messages"]], ensure_ascii=False)
                self.assertNotIn("private", combined)
                self.assertNotIn("secret output", combined)
                self.assertNotIn(image, combined)
                server = BridgeServer(BridgeConfig(token="test-secret"), queue.Queue())
                phone = server._phone_thread_detail(detail)
                resources = phone["messages"][0]["resources"]
                self.assertEqual(len(resources), 2)
                self.assertNotEqual(resources[0]["resourceId"], resources[1]["resourceId"])
                connection = FakeConnection()
                for resource in resources:
                    asyncio.run(server._send_codex_resource(connection, resource["resourceId"], "req"))
                    self.assertEqual(base64.b64decode(json.loads(connection.messages[-1])["data"]), b"sample image")

    def test_native_live_message_keeps_inline_history_and_status(self) -> None:
        local = {"messages": [
            {"id": "m1", "role": "assistant", "text": "开始", "timestamp": 10, "turnId": "t"},
            {"id": "a1", "role": "activity", "text": "已运行命令", "timestamp": 11}],
            "hasMoreBefore": True}
        native = {"status": "active", "activeTurnId": "t", "messages": [
            {"id": "m2", "role": "assistant", "text": "实时内容", "timestamp": 12, "turnId": "t"}]}
        merged = CodexAppServerClient._merge_native_timeline(native, local)
        self.assertEqual([m["id"] for m in merged["messages"]], ["m1", "a1", "m2"])
        self.assertEqual(merged["status"], "active")
        self.assertTrue(merged["hasMoreBefore"])
        native["messages"] = [{"id": "m1", "role": "assistant", "text": "开始", "timestamp": 10, "turnId": "t"}]
        self.assertEqual(len(CodexAppServerClient._merge_native_timeline(native, local)["messages"]), 2)

    def test_mixed_history_keeps_multiple_live_items_and_rollout_cursor(self) -> None:
        def message(identity: str, timestamp: int) -> dict:
            return {"id": identity, "role": "assistant", "text": identity,
                    "timestamp": timestamp, "turnId": "turn"}
        older = message("rollout-1", 100)
        newest = message("rollout-2", 106)
        local = {"messages": [older, newest], "hasMoreBefore": True,
                 "historyCursor": "rollout:rollout-1"}
        native = {"messages": [older, message("live-1", 102), newest,
                               message("live-2", 106), message("live-3", 107)]}
        merged = CodexAppServerClient._merge_native_timeline(native, local)
        self.assertEqual([item["id"] for item in merged["messages"]],
                         ["rollout-1", "live-1", "rollout-2", "live-2", "live-3"])
        self.assertEqual(merged["historyCursor"], "rollout:rollout-1")
        self.assertTrue(merged["hasMoreBefore"])

    def test_history_cursor_miss_is_distinct_from_first_page_boundary(self) -> None:
        detail = {"messages": [{"id": "oldest", "aliases": ["legacy-oldest"]}, {"id": "after"}]}
        first = CodexAppServerClient._page_thread_detail(detail, "", 1)
        self.assertEqual(first["historyCursor"], "native:after")
        valid = CodexAppServerClient._page_thread_detail(detail, "legacy-oldest", 1)
        self.assertFalse(valid["historyCursorStale"])
        self.assertFalse(valid["hasMoreBefore"])
        stale = CodexAppServerClient._page_thread_detail(detail, "different-source", 1)
        self.assertTrue(stale["historyCursorStale"])

    def test_recent_summary_is_bounded_for_long_running_turns(self) -> None:
        scanned = 0
        def records(*_args: object):
            nonlocal scanned
            for index in range(5000):
                scanned += 1
                yield json.dumps({"timestamp": "2026-07-15T01:00:01Z", "type": "response_item",
                                  "payload": {"type": "function_call", "name": "exec",
                                              "call_id": str(index)}}).encode()
        with mock.patch("pc.codex_client._indexed_reverse_jsonl_lines", side_effect=records):
            activity = _recent_rollout_activities(Path("unused"), "thread", limit=30)
        self.assertLessEqual(scanned, 513)
        self.assertEqual(len(activity), 30)

    def test_rollout_exposes_public_activity_without_tool_io_or_encrypted_reasoning(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        with tempfile.TemporaryDirectory() as temp_dir:
            session_dir = Path(temp_dir) / "sessions" / "2026" / "07" / "15"
            session_dir.mkdir(parents=True)
            rollout = session_dir / f"rollout-test-{thread_id}.jsonl"
            records = [
                {"timestamp": "2026-07-15T01:00:00Z", "type": "session_meta",
                 "payload": {"session_id": thread_id, "cwd": r"C:\work\Starly"}},
                {"timestamp": "2026-07-15T01:00:01Z", "type": "event_msg",
                 "payload": {"type": "task_started", "turn_id": "turn-1"}},
                {"timestamp": "2026-07-15T01:00:02Z", "type": "event_msg",
                 "payload": {"type": "agent_reasoning", "text": "正在检查消息同步逻辑"}},
                {"timestamp": "2026-07-15T01:00:03Z", "type": "response_item",
                 "payload": {"type": "reasoning", "summary": ["公开摘要"],
                             "encrypted_content": "hidden-chain"}},
                {"timestamp": "2026-07-15T01:00:04Z", "type": "response_item",
                 "payload": {"type": "custom_tool_call", "call_id": "call-1",
                             "name": "exec", "input": "token=super-secret"}},
                {"timestamp": "2026-07-15T01:00:05Z", "type": "response_item",
                 "payload": {"type": "custom_tool_call_output", "call_id": "call-1",
                             "output": "password=also-secret"}},
                {"timestamp": "2026-07-15T01:00:06Z", "type": "event_msg",
                 "payload": {"type": "task_complete", "turn_id": "turn-1"}},
            ]
            rollout.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                           for item in records) + "\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"CODEX_HOME": temp_dir}):
                detail = read_rollout_thread_detail(thread_id)

        self.assertIsNotNone(detail)
        self.assertEqual(detail["activities"], [])
        activities = [item for item in detail["messages"] if item.get("role") == "activity"]
        self.assertEqual([item["text"] for item in activities], ["思考摘要"])
        encoded = json.dumps(detail, ensure_ascii=False)
        self.assertIn("正在检查消息同步逻辑", encoded)
        self.assertNotIn("hidden-chain", encoded)
        self.assertNotIn("super-secret", encoded)
        self.assertNotIn("also-secret", encoded)

    def test_large_codex_history_uses_recent_local_messages(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        with tempfile.TemporaryDirectory() as temp_dir:
            codex_home = Path(temp_dir)
            session_dir = codex_home / "sessions" / "2026" / "07" / "15"
            session_dir.mkdir(parents=True)
            rollout = session_dir / f"rollout-test-{thread_id}.jsonl"
            records = [
                {"timestamp": "2026-07-15T01:00:00Z", "type": "session_meta",
                 "payload": {"session_id": thread_id, "cwd": r"C:\work\Starly"}},
                {"timestamp": "2026-07-15T01:00:01Z", "type": "event_msg",
                 "payload": {"type": "task_started", "turn_id": "turn-1"}},
                {"timestamp": "2026-07-15T01:00:02Z", "type": "response_item",
                 "payload": {"type": "message", "role": "user",
                             "content": [{"type": "input_text", "text": "测试任务"}],
                             "internal_chat_message_metadata_passthrough": {
                                 "turn_id": "turn-1"}}},
                {"timestamp": "2026-07-15T01:00:03Z", "type": "event_msg",
                 "payload": {"type": "agent_message", "message": "正在处理",
                             "phase": "commentary"}},
            ]
            rollout.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                           for item in records) + "\n", encoding="utf-8")
            (codex_home / "session_index.jsonl").write_text(json.dumps({
                "id": thread_id, "thread_name": "本地大任务",
            }, ensure_ascii=False) + "\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"CODEX_HOME": temp_dir}):
                detail = read_rollout_thread_detail(thread_id)

        self.assertIsNotNone(detail)
        assert detail is not None
        self.assertEqual(detail["title"], "本地大任务")
        self.assertEqual(detail["status"], "active")
        self.assertEqual(detail["activeTurnId"], "turn-1")
        self.assertEqual([item["text"] for item in detail["messages"]],
                         ["测试任务", "正在处理"])

    def test_rollout_supports_response_item_assistant_and_hides_control_messages(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        with tempfile.TemporaryDirectory() as temp_dir:
            session_dir = Path(temp_dir) / "sessions" / "2026" / "07" / "15"
            session_dir.mkdir(parents=True)
            rollout = session_dir / f"rollout-test-{thread_id}.jsonl"
            records = [
                {"timestamp": "2026-07-15T01:00:00Z", "type": "session_meta",
                 "payload": {"session_id": thread_id, "cwd": r"C:\work\Starly"}},
                {"timestamp": "2026-07-15T01:00:01Z", "type": "event_msg",
                 "payload": {"type": "task_started", "turn_id": "turn-1"}},
                {"timestamp": "2026-07-15T01:00:02Z", "type": "response_item",
                 "payload": {"type": "message", "role": "user",
                             "content": [{"type": "input_text", "text": "真实问题"}]}},
                {"timestamp": "2026-07-15T01:00:03Z", "type": "response_item",
                 "payload": {"type": "message", "role": "assistant",
                             "id": "item-assistant-1",
                             "content": [{"type": "output_text", "text":
                                          "新版回复\n<oai-mem-citation>内部索引</oai-mem-citation>"}]}},
                {"timestamp": "2026-07-15T01:00:04Z", "type": "response_item",
                 "payload": {"type": "message", "role": "user",
                             "content": [{"type": "input_text",
                                          "text": "<turn_aborted>内部控制记录</turn_aborted>"}]}},
                {"timestamp": "2026-07-15T01:00:05Z", "type": "event_msg",
                 "payload": {"type": "task_complete", "turn_id": "turn-1"}},
            ]
            rollout.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                            for item in records) + "\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"CODEX_HOME": temp_dir}):
                detail = read_rollout_thread_detail(thread_id)

        assert detail is not None
        self.assertEqual([(item["role"], item["text"]) for item in detail["messages"]],
                         [("user", "真实问题"), ("assistant", "新版回复")])
        self.assertEqual(detail["messages"][-1]["id"], "item-assistant-1")
        self.assertEqual(detail["status"], "idle")

    def test_rollout_pairs_cross_second_event_with_canonical_reply(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        def record(time, kind, payload):
            return {"timestamp": "2026-09-05T23:43:" + time + "Z",
                    "type": kind, "payload": payload}
        def response(item_id, turn):
            return {"type": "message", "role": "assistant", "id": item_id,
                    "content": [{"type": "output_text", "text": "同样的回复"}],
                    "internal_chat_message_metadata_passthrough": {"turn_id": turn}}
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sessions" / f"rollout-{thread_id}.jsonl"
            path.parent.mkdir()
            records = [record("47.000", "event_msg", {"type": "task_started", "turn_id": "t1"}),
                       record("48.986", "event_msg", {"type": "agent_message", "message": "同样的回复"})]
            def save():
                path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"CODEX_HOME": temp}):
                save()
                # The live event can arrive before the canonical item is written.
                old = read_rollout_thread_detail(thread_id)["messages"][0]["id"]
                records.append(record("49.012", "response_item", response("msg-first", "t1")))
                save()
                detail = read_rollout_thread_detail(thread_id)
                self.assertEqual(len(detail["messages"]), 1)
                self.assertEqual(detail["messages"][0]["id"], "msg-first")
                self.assertEqual(detail["messages"][0]["aliases"], [old])
                self.assertEqual(read_rollout_thread_detail(thread_id, before_message_id=old)["messages"], [])
                # A distinct canonical item must not be lost, even in the same turn.
                records.append(record("49.100", "response_item", response("msg-second", "t1")))
                records.extend([
                    record("49.200", "event_msg", {"type": "task_complete", "turn_id": "t1"}),
                    record("49.300", "event_msg", {"type": "task_started", "turn_id": "t2"}),
                    record("49.400", "event_msg", {"type": "agent_message", "message": "同样的回复", "turn_id": "t2"}),
                    record("49.500", "response_item", response("msg-third", "t2"))])
                save()
                detail = read_rollout_thread_detail(thread_id)
                self.assertEqual([m["id"] for m in detail["messages"]],
                                 ["msg-first", "msg-second", "msg-third"])
                older = read_rollout_thread_detail(thread_id, before_message_id="msg-third", limit=1)
                self.assertEqual([m["id"] for m in older["messages"]], ["msg-second"])

    def test_thread_detail_uses_latest_desktop_model_effort_and_permissions(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        with tempfile.TemporaryDirectory() as temp_dir:
            session_dir = Path(temp_dir) / "sessions" / "2026" / "07" / "15"
            session_dir.mkdir(parents=True)
            rollout = session_dir / f"rollout-test-{thread_id}.jsonl"
            records = [
                {"timestamp": "2026-07-15T01:00:00Z", "type": "session_meta",
                 "payload": {"session_id": thread_id, "cwd": r"C:\work\Starly"}},
                {"timestamp": "2026-07-15T01:00:01Z", "type": "turn_context",
                 "payload": {
                     "model": "gpt-5.5", "effort": "low",
                     "approval_policy": "on-request",
                     "sandbox_policy": {"type": "workspace-write"},
                 }},
                {"timestamp": "2026-07-15T01:00:02Z", "type": "turn_context",
                 "payload": {
                     "model": "gpt-5.6-sol", "effort": "medium",
                     "approval_policy": "never",
                     "sandbox_policy": {"type": "danger-full-access"},
                 }},
                {"timestamp": "2026-07-15T01:00:03Z", "type": "event_msg",
                 "payload": {"type": "task_complete", "turn_id": "turn-2"}},
            ]
            rollout.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                            for item in records) + "\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"CODEX_HOME": temp_dir}):
                detail = read_rollout_thread_detail(thread_id)

        assert detail is not None
        self.assertEqual(detail["model"], "gpt-5.6-sol")
        self.assertEqual(detail["effort"], "medium")
        self.assertEqual(detail["permissionMode"], "fullAccess")

    def test_codex_history_pages_backward_in_stable_groups_of_fifteen(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        with tempfile.TemporaryDirectory() as temp_dir:
            codex_home = Path(temp_dir)
            session_dir = codex_home / "sessions" / "2026" / "07" / "15"
            session_dir.mkdir(parents=True)
            rollout = session_dir / f"rollout-test-{thread_id}.jsonl"
            records = [
                {"timestamp": "2026-07-15T01:00:00Z", "type": "session_meta",
                 "payload": {"session_id": thread_id, "cwd": r"C:\work\Starly"}},
                {"timestamp": "2026-07-15T01:00:01Z", "type": "event_msg",
                 "payload": {"type": "task_started", "turn_id": "turn-1"}},
            ]
            for index in range(35):
                records.append({
                    "timestamp": f"2026-07-15T01:{index + 1:02d}:02Z",
                    "type": "event_msg",
                    "payload": {"type": "agent_message", "message": f"消息-{index}",
                                "turn_id": "turn-1"},
                })
            records.append({
                "timestamp": "2026-07-15T02:00:00Z", "type": "event_msg",
                "payload": {"type": "task_complete", "turn_id": "turn-1"},
            })
            rollout.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                            for item in records) + "\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"CODEX_HOME": temp_dir}):
                latest = read_rollout_thread_detail(thread_id)
                assert latest is not None
                older = read_rollout_thread_detail(
                    thread_id, before_message_id=latest["messages"][0]["id"])
                assert older is not None
                oldest = read_rollout_thread_detail(
                    thread_id, before_message_id=older["messages"][0]["id"])
                stale = read_rollout_thread_detail(thread_id, before_message_id="native-only-id")

        assert oldest is not None
        self.assertEqual([item["text"] for item in latest["messages"]],
                         [f"消息-{index}" for index in range(20, 35)])
        self.assertEqual([item["text"] for item in older["messages"]],
                         [f"消息-{index}" for index in range(5, 20)])
        self.assertEqual([item["text"] for item in oldest["messages"]],
                         [f"消息-{index}" for index in range(5)])
        self.assertTrue(latest["hasMoreBefore"])
        self.assertTrue(older["hasMoreBefore"])
        self.assertFalse(oldest["hasMoreBefore"])
        self.assertEqual(latest["historyCursor"], "rollout:" + latest["messages"][0]["id"])
        self.assertEqual(older["historyCursor"], "rollout:" + older["messages"][0]["id"])
        self.assertTrue(stale["historyCursorStale"])

    def test_rollout_history_index_only_scans_appended_bytes(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        with tempfile.TemporaryDirectory() as temp_dir:
            codex_home = Path(temp_dir)
            session_dir = codex_home / "sessions" / "2026" / "07" / "15"
            session_dir.mkdir(parents=True)
            rollout = session_dir / f"rollout-test-{thread_id}.jsonl"
            index_path = codex_home / "rollout-index.json"
            first_records = [
                {"timestamp": "2026-07-15T01:00:00Z", "type": "session_meta",
                 "payload": {"session_id": thread_id, "cwd": r"C:\work\Starly"}},
                {"timestamp": "2026-07-15T01:00:01Z", "type": "event_msg",
                 "payload": {"type": "task_started", "turn_id": "turn-1"}},
                {"timestamp": "2026-07-15T01:00:02Z", "type": "event_msg",
                 "payload": {"type": "agent_message", "message": "第一条回复",
                             "turn_id": "turn-1"}},
                {"timestamp": "2026-07-15T01:00:03Z", "type": "event_msg",
                 "payload": {"type": "task_complete", "turn_id": "turn-1"}},
            ]
            rollout.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                            for item in first_records) + "\n",
                               encoding="utf-8")
            environment = {
                "CODEX_HOME": temp_dir,
                "STARLY_ROLLOUT_INDEX_PATH": str(index_path),
            }
            _reset_rollout_history_index_cache()
            with mock.patch.dict(os.environ, environment):
                first = read_rollout_thread_detail(thread_id)
                with closing(sqlite3.connect(index_path.with_suffix(".sqlite3"))) as connection:
                    first_entry = json.loads(connection.execute(
                        "SELECT entry FROM thread_offsets WHERE thread_id=?", (thread_id,)
                    ).fetchone()[0])
                first_offsets = list(first_entry["detailOffsets"])
                first_size = int(first_entry["sourceSize"])

                appended_records = [
                    {"timestamp": "2026-07-15T01:01:01Z", "type": "event_msg",
                     "payload": {"type": "task_started", "turn_id": "turn-2"}},
                    {"timestamp": "2026-07-15T01:01:02Z", "type": "event_msg",
                     "payload": {"type": "agent_message", "message": "增量回复",
                                 "turn_id": "turn-2"}},
                    {"timestamp": "2026-07-15T01:01:03Z", "type": "event_msg",
                     "payload": {"type": "task_complete", "turn_id": "turn-2"}},
                ]
                with rollout.open("a", encoding="utf-8") as handle:
                    handle.write("\n".join(json.dumps(item, ensure_ascii=False)
                                              for item in appended_records) + "\n")
                second = read_rollout_thread_detail(thread_id)
                with closing(sqlite3.connect(index_path.with_suffix(".sqlite3"))) as connection:
                    second_entry = json.loads(connection.execute(
                        "SELECT entry FROM thread_offsets WHERE thread_id=?", (thread_id,)
                    ).fetchone()[0])

            _reset_rollout_history_index_cache()

        assert first is not None and second is not None
        self.assertEqual(first["messages"][-1]["text"], "第一条回复")
        self.assertEqual(second["messages"][-1]["text"], "增量回复")
        self.assertEqual(second["status"], "idle")
        self.assertGreater(int(second_entry["sourceSize"]), first_size)
        second_offsets = second_entry["detailOffsets"]
        self.assertEqual(second_offsets[:len(first_offsets)], first_offsets)
        self.assertTrue(all(offset >= first_size
                            for offset in second_offsets[len(first_offsets):]))

    def test_persisted_completion_replaces_stale_active_cache(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        with tempfile.TemporaryDirectory() as temp_dir:
            codex_home = Path(temp_dir)
            session_dir = codex_home / "sessions" / "2026" / "07" / "15"
            session_dir.mkdir(parents=True)
            rollout = session_dir / f"rollout-test-{thread_id}.jsonl"
            records = [
                {"timestamp": "2026-07-15T01:00:00Z", "type": "session_meta",
                 "payload": {"session_id": thread_id, "cwd": r"C:\work\Starly"}},
                {"timestamp": "2026-07-15T01:00:01Z", "type": "event_msg",
                 "payload": {"type": "task_started", "turn_id": "turn-1"}},
                {"timestamp": "2026-07-15T01:00:02Z", "type": "event_msg",
                 "payload": {"type": "agent_message", "message": "completed"}},
                {"timestamp": "2026-07-15T01:00:03Z", "type": "event_msg",
                 "payload": {"type": "task_complete", "turn_id": "turn-1"}},
            ]
            rollout.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                           for item in records) + "\n", encoding="utf-8")
            client = CodexAppServerClient()
            client.thread_status[thread_id] = "active"

            with mock.patch.dict(os.environ, {"CODEX_HOME": temp_dir}):
                detail = asyncio.run(client.thread_detail(thread_id))

        self.assertEqual(detail["status"], "idle")
        self.assertEqual(detail["activeTurnId"], "")
        self.assertEqual(client.thread_status[thread_id], "idle")

    def test_snapshot_reconciles_stale_active_cache_from_rollout(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        with tempfile.TemporaryDirectory() as temp_dir:
            session_dir = Path(temp_dir) / "sessions" / "2026" / "07" / "15"
            session_dir.mkdir(parents=True)
            rollout = session_dir / f"rollout-test-{thread_id}.jsonl"
            records = [
                {"timestamp": "2026-07-15T01:00:00Z", "type": "session_meta",
                 "payload": {"session_id": thread_id, "cwd": r"C:\work\Starly"}},
                {"timestamp": "2026-07-15T01:00:01Z", "type": "event_msg",
                 "payload": {"type": "task_started", "turn_id": "turn-1"}},
                {"timestamp": "2026-07-15T01:00:02Z", "type": "event_msg",
                 "payload": {"type": "task_complete", "turn_id": "turn-1"}},
            ]
            rollout.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                           for item in records) + "\n", encoding="utf-8")
            client = CodexAppServerClient()
            client.thread_status[thread_id] = "active"
            # The app-server list can itself remain active after a task owned by
            # Codex Desktop has completed, so active list entries must also be
            # reconciled against the append-only rollout.
            thread = {"id": thread_id, "status": "active", "updatedAt": 0}
            client.thread_metadata[thread_id] = dict(thread)

            with mock.patch.dict(os.environ, {"CODEX_HOME": temp_dir}):
                asyncio.run(client._reconcile_snapshot_thread_statuses([thread]))

        self.assertEqual(client.thread_status[thread_id], "idle")

    def test_snapshot_resolves_not_loaded_after_bridge_restart(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        with tempfile.TemporaryDirectory() as temp_dir:
            session_dir = Path(temp_dir) / "sessions" / "2026" / "07" / "15"
            session_dir.mkdir(parents=True)
            rollout = session_dir / f"rollout-test-{thread_id}.jsonl"
            records = [
                {"timestamp": "2026-07-15T01:00:00Z", "type": "session_meta",
                 "payload": {"session_id": thread_id, "cwd": r"C:\work\Starly"}},
                {"timestamp": "2026-07-15T01:00:01Z", "type": "event_msg",
                 "payload": {"type": "task_started", "turn_id": "turn-1"}},
                {"timestamp": "2026-07-15T01:00:02Z", "type": "event_msg",
                 "payload": {"type": "task_complete", "turn_id": "turn-1"}},
            ]
            rollout.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                           for item in records) + "\n", encoding="utf-8")
            client = CodexAppServerClient()
            thread = {
                "id": thread_id,
                "status": "notLoaded",
                "updatedAt": int(rollout.stat().st_mtime),
            }
            client.thread_metadata[thread_id] = dict(thread)

            with mock.patch.dict(os.environ, {"CODEX_HOME": temp_dir}):
                asyncio.run(client._reconcile_snapshot_thread_statuses([thread]))

        self.assertEqual(client.thread_status[thread_id], "idle")

    def test_cold_snapshot_reconciles_only_recent_unloaded_threads(self) -> None:
        client = CodexAppServerClient()
        threads = [{
            "id": f"00000000-0000-0000-0000-{index:012d}",
            "status": "notLoaded", "updatedAt": 100 - index,
        } for index in range(SNAPSHOT_STATUS_RECONCILE_LIMIT + 5)]

        with mock.patch(
                "pc.codex_client.read_rollout_state",
                return_value=None) as reader:
            asyncio.run(client._reconcile_snapshot_thread_statuses(threads))

        self.assertEqual(reader.call_count, SNAPSHOT_STATUS_RECONCILE_LIMIT)
        self.assertEqual(
            client.thread_status[threads[-1]["id"]], "idle")

    def test_snapshot_does_not_apply_older_completed_rollout_to_new_turn(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        with tempfile.TemporaryDirectory() as temp_dir:
            session_dir = Path(temp_dir) / "sessions" / "2026" / "07" / "15"
            session_dir.mkdir(parents=True)
            rollout = session_dir / f"rollout-test-{thread_id}.jsonl"
            records = [
                {"timestamp": "2026-07-15T01:00:00Z", "type": "session_meta",
                 "payload": {"session_id": thread_id, "cwd": r"C:\work\Starly"}},
                {"timestamp": "2026-07-15T01:00:01Z", "type": "event_msg",
                 "payload": {"type": "task_complete", "turn_id": "turn-1"}},
            ]
            rollout.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                           for item in records) + "\n", encoding="utf-8")
            client = CodexAppServerClient()
            client.thread_status[thread_id] = "active"
            thread = {
                "id": thread_id,
                "status": "notLoaded",
                "updatedAt": int(rollout.stat().st_mtime) + 10,
            }
            client.thread_metadata[thread_id] = dict(thread)

            with mock.patch.dict(os.environ, {"CODEX_HOME": temp_dir}):
                asyncio.run(client._reconcile_snapshot_thread_statuses([thread]))

        self.assertEqual(client.thread_status[thread_id], "active")

    def test_persisted_aborted_turn_is_interrupted(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        with tempfile.TemporaryDirectory() as temp_dir:
            codex_home = Path(temp_dir)
            session_dir = codex_home / "sessions" / "2026" / "07" / "15"
            session_dir.mkdir(parents=True)
            rollout = session_dir / f"rollout-test-{thread_id}.jsonl"
            records = [
                {"timestamp": "2026-07-15T01:00:00Z", "type": "session_meta",
                 "payload": {"session_id": thread_id, "cwd": r"C:\work\Starly"}},
                {"timestamp": "2026-07-15T01:00:01Z", "type": "event_msg",
                 "payload": {"type": "task_started", "turn_id": "turn-1"}},
                {"timestamp": "2026-07-15T01:00:02Z", "type": "event_msg",
                 "payload": {"type": "turn_aborted", "turn_id": "turn-1"}},
            ]
            rollout.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                            for item in records) + "\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"CODEX_HOME": temp_dir}):
                detail = read_rollout_thread_detail(thread_id)

        self.assertIsNotNone(detail)
        assert detail is not None
        self.assertEqual(detail["status"], "interrupted")
        self.assertEqual(detail["activeTurnId"], "")

    def test_orphan_writer_status_and_startup_grace(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir) / "sessions"
            directory.mkdir()
            path = directory / f"rollout-test-{thread_id}.jsonl"
            path.write_text(json.dumps({"timestamp": "2026-07-15T01:00:01Z",
                "type": "event_msg", "payload": {
                    "type": "task_started", "turn_id": "turn-1"}}) + "\n", encoding="utf-8")
            for writer, age, expected in [(False, 60, "interrupted"),
                    (True, 86400, "active"), (None, 86400, "active"), (False, 0, "active")]:
                with self.subTest(writer=writer, age=age), \
                        mock.patch.dict(os.environ, {"CODEX_HOME": temp_dir}), \
                        mock.patch("pc.codex_client.rollout_writer_active", return_value=writer), \
                        mock.patch("pc.codex_client.time.time", return_value=path.stat().st_mtime + age):
                    detail = read_rollout_thread_detail(thread_id)
                    self.assertEqual(detail["status"], expected)
                    self.assertEqual(bool(detail["activeTurnId"]), expected == "active")
                    client = CodexAppServerClient()
                    thread = {"id": thread_id, "status": "active", "updatedAt": 0}
                    asyncio.run(client._reconcile_snapshot_thread_statuses([thread]))
                    self.assertEqual(client.thread_status[thread_id], expected)

    def test_latest_native_turn_overrides_stale_in_progress(self) -> None:
        client = CodexAppServerClient()
        thread = {"id": "task", "status": "active", "turns": [
            {"id": "old", "status": "inProgress", "items": []},
            {"id": "new", "status": "interrupted", "items": []}]}
        detail = client._normalize_thread_detail(thread)
        self.assertEqual(detail["status"], "interrupted")
        self.assertEqual(detail["activeTurnId"], "")
        thread["turns"].append({"id": "next", "status": "inProgress", "items": []})
        detail = client._normalize_thread_detail(thread)
        self.assertEqual(detail["status"], "active")
        self.assertEqual(detail["activeTurnId"], "next")
        self.assertEqual(BridgeServer._terminal_poll_event("interrupted", True), "turn/interrupted")

    def test_rollout_change_pushes_incremental_start_and_completion(self) -> None:
        thread_id = "01900000-1111-7222-8333-00000000002e"
        with tempfile.TemporaryDirectory() as temp_dir:
            session_dir = Path(temp_dir) / "sessions" / "2026" / "08" / "07"
            session_dir.mkdir(parents=True)
            rollout = session_dir / f"rollout-test-{thread_id}.jsonl"
            records = [
                {"timestamp": "2026-08-07T01:00:00Z", "type": "session_meta",
                 "payload": {"session_id": thread_id, "cwd": r"C:\work\Starly"}},
                {"timestamp": "2026-08-07T01:00:01Z", "type": "event_msg",
                 "payload": {"type": "task_started", "turn_id": "turn-1"}},
                {"timestamp": "2026-08-07T01:00:02Z", "type": "response_item",
                 "payload": {"type": "message", "role": "user",
                             "content": [{"type": "input_text", "text": "run now"}]}},
            ]
            rollout.write_text("\n".join(json.dumps(item) for item in records) + "\n",
                               encoding="utf-8")

            server = BridgeServer.__new__(BridgeServer)
            broadcasts: list[dict[str, object]] = []

            class FakeCodex:
                def __init__(self) -> None:
                    self.thread_metadata: dict[str, dict[str, object]] = {}
                    self.thread_status: dict[str, str] = {}

            async def fake_broadcast(message: dict[str, object]) -> None:
                broadcasts.append(message)

            async def fake_refresh() -> None:
                return None

            server.codex = FakeCodex()
            server.rollout_states = {}
            server.rollout_debounce = {}
            server.pending_desktop_open = set()
            server._broadcast = fake_broadcast
            server._schedule_codex_refresh = fake_refresh

            with mock.patch.dict(os.environ, {"CODEX_HOME": temp_dir}):
                asyncio.run(server._publish_rollout_change(thread_id))
                records.extend([
                    {"timestamp": "2026-08-07T01:00:03Z", "type": "event_msg",
                     "payload": {"type": "agent_message", "message": "finished",
                                 "turn_id": "turn-1"}},
                    {"timestamp": "2026-08-07T01:00:04Z", "type": "event_msg",
                     "payload": {"type": "task_complete", "turn_id": "turn-1"}},
                ])
                rollout.write_text("\n".join(json.dumps(item) for item in records) + "\n",
                                   encoding="utf-8")
                asyncio.run(server._publish_rollout_change(thread_id))

        deltas = [message["thread"] for message in broadcasts
                  if message.get("type") == "codex_thread"]
        events = [message["event"] for message in broadcasts
                  if message.get("type") == "codex_event"]
        self.assertEqual(len(deltas), 2)
        self.assertEqual(deltas[0]["updateMode"], "delta")
        self.assertEqual(deltas[0]["status"], "active")
        self.assertEqual([item["text"] for item in deltas[1]["messages"]], ["finished"])
        self.assertEqual(deltas[1]["status"], "idle")
        self.assertEqual(deltas[1]["completedTurnId"], "turn-1")
        self.assertEqual(events, ["turn/started", "turn/completed"])

    def test_first_completion_without_start_in_memory_has_its_own_turn_id(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        server.codex = CodexAppServerClient()
        server.rollout_states = {}
        server.pending_desktop_open = set()
        server._broadcast = mock.AsyncMock()
        server._schedule_codex_refresh = mock.AsyncMock()
        server._signal_codex_queue_terminal = mock.Mock()
        asyncio.run(server._publish_rollout_detail("task", {
            "id": "task", "status": "idle", "rolloutEvent": "task_complete",
            "activeTurnId": "", "completedTurnId": "finished", "messages": [], "activities": []}))
        event = server._broadcast.call_args.args[0]
        self.assertEqual(event["event"], "turn/completed")
        self.assertEqual(event["params"]["turnId"], "finished")

    def test_interruption_push_is_not_a_success_notification(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        server.codex = CodexAppServerClient()
        server.rollout_states = {"task": {"status": "active", "rolloutEvent": "task_started"}}
        server.pending_desktop_open = set()
        server._broadcast = mock.AsyncMock()
        server._schedule_codex_refresh = mock.AsyncMock()
        server._signal_codex_queue_terminal = mock.Mock()
        asyncio.run(server._publish_rollout_detail("task", {
            "id": "task", "status": "interrupted", "rolloutEvent": "turn_aborted",
            "activeTurnId": "", "messages": [], "activities": []}))
        messages = [call.args[0] for call in server._broadcast.call_args_list]
        self.assertEqual(messages[0]["thread"]["status"], "interrupted")
        self.assertEqual(messages[1]["event"], "turn/interrupted")
        server._signal_codex_queue_terminal.assert_called_once_with("task", "canceled")

    def test_canceled_queue_signal_is_preserved(self) -> None:
        async def run() -> None:
            server = BridgeServer.__new__(BridgeServer)
            server.codex = CodexAppServerClient()
            event = asyncio.Event()
            event.set()
            server.codex_queue_terminal_events = {"task": event}
            server.codex_queue_terminal_results = {"task": "canceled"}
            item = CodexQueueItem("queue", "task", "test", state="running")
            result = await server._await_codex_queue_terminal(item, {"status": "active"})
            self.assertEqual(result, "canceled")
        asyncio.run(run())

    def test_rollout_change_retries_a_transient_file_read(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        thread_id = "01900000-1111-7222-8333-00000000002e"
        broadcasts: list[dict[str, object]] = []

        class FakeCodex:
            thread_metadata: dict[str, dict[str, object]] = {}
            thread_status: dict[str, str] = {}

        async def fake_broadcast(message: dict[str, object]) -> None:
            broadcasts.append(message)

        async def fake_sleep(_seconds: float) -> None:
            return None

        detail = {
            "id": thread_id, "title": "任务", "preview": "", "cwd": "",
            "status": "active", "updatedAt": 1, "archived": False,
            "messages": [], "activities": [], "activeTurnId": "turn-1",
            "rolloutEvent": "task_started",
        }
        server.codex = FakeCodex()
        server.rollout_debounce = {}
        server.rollout_publish_locks = {}
        server.rollout_states = {}
        server.pending_desktop_open = set()
        server.event_queue = queue.Queue()
        server._broadcast = fake_broadcast
        server._schedule_codex_refresh = self._noop_async

        with mock.patch("pc.starly_bridge.read_rollout_thread_detail",
                        side_effect=[OSError("temporarily locked"), detail]) as read_detail, \
                mock.patch("pc.starly_bridge.asyncio.sleep", new=fake_sleep):
            asyncio.run(server._publish_rollout_change(thread_id))

        self.assertEqual(read_detail.call_count, 2)
        self.assertTrue(any(item.get("type") == "codex_thread" for item in broadcasts))
        self.assertTrue(any(item.get("event") == "turn/started" for item in broadcasts))

    def test_offline_gateway_phone_connection_is_removed_from_broadcasts(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        connection = object()
        server.connections = {connection}
        server.gateway_connections = {"phone-1": connection}
        server.event_queue = queue.Queue()

        asyncio.run(server._handle_gateway_control({
            "type": "gateway_presence", "role": "phone",
            "deviceId": "phone-1", "online": False,
        }))

        self.assertEqual(server.gateway_connections, {})
        self.assertEqual(server.connections, set())

    def test_desktop_thread_opens_only_after_turn_completed(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        server.pending_desktop_open = {"thread-1"}
        broadcasts: list[str] = []
        opened: list[str] = []

        async def fake_broadcast(message: dict[str, object]) -> None:
            broadcasts.append(str(message.get("event", "")))

        async def fake_refresh() -> None:
            return None

        async def fake_open(thread_id: str) -> None:
            opened.append(thread_id)

        server._broadcast = fake_broadcast
        server._schedule_codex_refresh = fake_refresh
        server._open_completed_codex_thread = fake_open

        async def exercise() -> None:
            await server._handle_codex_event("turn/started", {"threadId": "thread-1"})
            await asyncio.sleep(0)
            self.assertEqual(opened, [])
            self.assertIn("thread-1", server.pending_desktop_open)

            await server._handle_codex_event("turn/completed", {"threadId": "thread-1"})
            await asyncio.sleep(0)

        asyncio.run(exercise())

        self.assertEqual(opened, ["thread-1"])
        self.assertNotIn("thread-1", server.pending_desktop_open)
        self.assertEqual(broadcasts, ["turn/started", "turn/completed"])

    def test_poll_detects_completion_when_history_stays_capped(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        thread_id = "thread-long-history"
        old_messages = [
            {"role": "assistant", "text": f"old-{index}", "timestamp": index,
             "turnId": f"turn-{index}", "images": []}
            for index in range(15)
        ]
        active_messages = old_messages[1:] + [
            {"role": "user", "text": "new request", "timestamp": 16,
             "turnId": "turn-new", "images": []},
        ]
        completed_messages = active_messages[1:] + [
            {"role": "assistant", "text": "new reply", "timestamp": 17,
             "turnId": "turn-new", "images": []},
        ]

        class FakeCodex:
            def __init__(self) -> None:
                self.details = [
                    {"id": thread_id, "status": "active", "activeTurnId": "turn-new",
                     "messages": active_messages},
                    {"id": thread_id, "status": "idle", "activeTurnId": "",
                     "messages": completed_messages},
                ]

            async def thread_detail(self, requested_id: str) -> dict[str, object]:
                self_test.assertEqual(requested_id, thread_id)
                return self.details.pop(0)

        self_test = self
        broadcasts: list[dict[str, object]] = []

        async def fake_broadcast(message: dict[str, object]) -> None:
            broadcasts.append(message)

        async def fake_refresh() -> None:
            return None

        async def fake_sleep(_seconds: float) -> None:
            return None

        server.codex = FakeCodex()
        server.codex_poll_tasks = {}
        server._broadcast = fake_broadcast
        server._schedule_codex_refresh = fake_refresh
        baseline = {
            "id": thread_id, "status": "idle", "activeTurnId": "",
            "messages": old_messages,
        }

        async def exercise() -> None:
            server.codex_poll_tasks[thread_id] = asyncio.current_task()
            await server._poll_desktop_codex_thread(thread_id, baseline)

        with mock.patch("pc.starly_bridge.asyncio.sleep", new=fake_sleep):
            asyncio.run(exercise())

        deltas = [item["thread"] for item in broadcasts
                  if item.get("type") == "codex_thread"]
        self.assertTrue(deltas)
        self.assertTrue(all(item.get("updateMode") == "delta" for item in deltas))
        self.assertTrue(all(len(item["messages"]) == 1 for item in deltas))
        self.assertTrue(any(item.get("event") == "turn/completed" for item in broadcasts))
        self.assertNotIn(thread_id, server.codex_poll_tasks)

    def test_poll_terminal_event_preserves_failures_and_unknown_states(self) -> None:
        self.assertEqual(BridgeServer._terminal_poll_event("idle", True), "turn/completed")
        self.assertEqual(BridgeServer._terminal_poll_event("systemError", True), "turn/failed")
        self.assertEqual(BridgeServer._terminal_poll_event("idle", False), "")
        self.assertEqual(BridgeServer._terminal_poll_event("notLoaded", True), "")
        self.assertEqual(BridgeServer._terminal_poll_event("queued", True), "")

    def test_poll_recovers_after_transient_detail_read_failure(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        thread_id = "thread-transient-read"

        class FakeCodex:
            def __init__(self) -> None:
                self.calls = 0

            async def thread_detail(self, requested_id: str) -> dict[str, object]:
                self_test.assertEqual(requested_id, thread_id)
                self.calls += 1
                if self.calls == 1:
                    raise OSError("rollout temporarily locked")
                if self.calls == 2:
                    return {
                        "id": thread_id, "status": "active", "activeTurnId": "turn-1",
                        "messages": [], "activities": [],
                    }
                return {
                    "id": thread_id, "status": "idle", "activeTurnId": "",
                    "messages": [{"id": "reply", "role": "assistant", "text": "done"}],
                    "activities": [],
                }

        self_test = self
        broadcasts: list[dict[str, object]] = []
        refreshes: list[bool] = []

        async def fake_broadcast(message: dict[str, object]) -> None:
            broadcasts.append(message)

        async def fake_refresh() -> None:
            refreshes.append(True)

        async def fake_sleep(_seconds: float) -> None:
            return None

        server.codex = FakeCodex()
        server.codex_poll_tasks = {}
        server._broadcast = fake_broadcast
        server._schedule_codex_refresh = fake_refresh
        baseline = {
            "id": thread_id, "status": "idle", "activeTurnId": "",
            "messages": [], "activities": [],
        }

        async def exercise() -> None:
            server.codex_poll_tasks[thread_id] = asyncio.current_task()
            await server._poll_desktop_codex_thread(thread_id, baseline)

        with mock.patch("pc.starly_bridge.asyncio.sleep", new=fake_sleep):
            asyncio.run(exercise())

        self.assertEqual(server.codex.calls, 3)
        self.assertTrue(refreshes)
        self.assertTrue(any(item.get("event") == "turn/completed" for item in broadcasts))
        self.assertFalse(any(item.get("type") == "error" for item in broadcasts))
        self.assertNotIn(thread_id, server.codex_poll_tasks)

    def test_latest_message_detects_fast_turn_without_assistant_reply(self) -> None:
        before = {"messages": [
            {"role": "assistant", "text": "old reply", "timestamp": 1,
             "turnId": "turn-old", "images": []},
        ]}
        after = {"messages": [
            {"role": "assistant", "text": "old reply", "timestamp": 1,
             "turnId": "turn-old", "images": []},
            {"role": "user", "text": "new request", "timestamp": 2,
             "turnId": "turn-new", "images": []},
        ]}
        self.assertNotEqual(BridgeServer._latest_message_signature(before),
                            BridgeServer._latest_message_signature(after))

    def test_failed_codex_event_is_not_reported_as_success(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        server.pending_desktop_open = set()
        broadcasts: list[str] = []

        async def fake_broadcast(message: dict[str, object]) -> None:
            broadcasts.append(str(message.get("event", "")))

        async def fake_refresh() -> None:
            return None

        server._broadcast = fake_broadcast
        server._schedule_codex_refresh = fake_refresh

        asyncio.run(server._handle_codex_event("turn/completed", {
            "threadId": "thread-failed", "turn": {"status": "failed"},
        }))

        self.assertEqual(broadcasts, ["turn/failed"])

    def test_completed_turn_keeps_bridge_runtime_alive_before_desktop_open(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        server.codex_refresh_task = None
        order: list[str] = []

        class FakeCodex:
            async def release_thread(self, thread_id: str) -> None:
                order.append(f"release:{thread_id}")

            async def stop(self) -> None:
                order.append("stop")

        async def fake_broadcast(message: dict[str, object]) -> None:
            order.append(str(message.get("event", "")))

        async def fake_refresh() -> None:
            order.append("refresh")

        server.codex = FakeCodex()
        server._broadcast = fake_broadcast
        server._schedule_codex_refresh = fake_refresh

        import pc.starly_bridge as bridge_module
        original_open = bridge_module.open_codex_thread
        bridge_module.open_codex_thread = lambda thread_id: not order.append(f"open:{thread_id}")
        try:
            asyncio.run(server._open_completed_codex_thread("thread-1"))
        finally:
            bridge_module.open_codex_thread = original_open

        self.assertEqual(order, [
            "release:thread-1", "open:thread-1", "desktop/opened", "refresh",
        ])

    def test_codex_refresh_announces_when_reads_are_safe_again(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        server.connections = {object()}
        events: list[str] = []

        class FakeCodex:
            async def snapshot(self) -> dict[str, object]:
                return {"available": True, "quota": {}, "threads": []}

        async def fake_broadcast(message: dict[str, object]) -> None:
            events.append(str(message.get("event", message.get("type", ""))))

        server.codex = FakeCodex()
        server._broadcast = fake_broadcast

        asyncio.run(server._delayed_codex_refresh())

        self.assertEqual(events, ["codex_snapshot", "codex/refreshReady"])

    def test_duplicate_snapshot_requests_share_recent_bridge_result(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        snapshots: list[dict[str, object]] = []

        class FakeCodex:
            def __init__(self) -> None:
                self.calls = 0

            async def snapshot(self, include_archived: bool = False) -> dict[str, object]:
                self.calls += 1
                await asyncio.sleep(0.01)
                return {"available": True, "threads": [], "models": [],
                        "includeArchived": include_archived}

        async def fake_send_json(_connection: object,
                                 message: dict[str, object]) -> None:
            snapshots.append(message)

        server.codex = FakeCodex()
        server.codex_snapshot_lock = None
        server.codex_snapshot_cache = {}
        server._send_json = fake_send_json

        async def exercise() -> None:
            await asyncio.gather(
                server._send_codex_snapshot(object(), False, "snapshot-1"),
                server._send_codex_snapshot(object(), False, "snapshot-2"),
            )

        asyncio.run(exercise())

        self.assertEqual(server.codex.calls, 1)
        self.assertEqual(len(snapshots), 2)
        self.assertEqual({item["id"] for item in snapshots}, {"snapshot-1", "snapshot-2"})

    def test_fresh_list_push_supersedes_both_cached_views(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        server.codex_snapshot_lock = None
        server.codex_snapshot_cache = {}
        server.connections = {object()}
        replies, pushes = [], []

        class FakeCodex:
            title = "old"
            calls = 0

            async def snapshot(self, include_archived=False):
                self.calls += 1
                rows = [{"id": "A", "title": self.title, "status": "idle"}]
                if include_archived:
                    rows.append({"id": "B", "status": "idle", "archived": True})
                return {"available": True, "threads": rows}

        async def send(_connection, frame):
            replies.append(frame)

        async def broadcast(frame):
            if frame["type"] == "codex_snapshot":
                pushes.append(frame)

        async def exercise():
            server.codex = FakeCodex()
            server._send_json = send
            server._broadcast = broadcast
            await server._send_codex_snapshot(object(), False, "active-before")
            await server._send_codex_snapshot(object(), True, "archive-before")
            server.codex.title = "new"
            await server._delayed_codex_refresh()
            reads = server.codex.calls
            await server._send_codex_snapshot(object(), False, "active-after")
            self.assertEqual(server.codex.calls, reads, "reuse the list just broadcast")
            await server._send_codex_snapshot(object(), True, "archive-after")

        asyncio.run(exercise())
        self.assertEqual([row["threads"][0]["title"] for row in replies], ["old", "old", "new", "new"])
        self.assertEqual([len(row["threads"]) for row in replies], [1, 2, 1, 2])
        self.assertEqual(len(pushes), 1)
        self.assertEqual(pushes[0]["listSequence"], replies[2]["listSequence"])
        self.assertLess(replies[1]["listSequence"], replies[2]["listSequence"])
        self.assertGreater(replies[3]["listSequence"], replies[2]["listSequence"])
        self.assertTrue(all(row["syncSession"] == server.sync_session for row in replies + pushes))

    def test_empty_catalog_has_a_version_and_failure_is_not_cached(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        server.codex_snapshot_lock = None
        server.codex_snapshot_cache = {}
        server._send_json = mock.AsyncMock()
        server.codex = mock.Mock(spec=["snapshot"])
        server.codex.snapshot = mock.AsyncMock(side_effect=[
            {"available": False, "error": "busy", "threads": []},
            {"available": True, "threads": []}])

        async def exercise():
            for i in range(3):
                await server._send_codex_snapshot(object(), False, str(i))

        asyncio.run(exercise())
        replies = [call.args[1] for call in server._send_json.await_args_list]
        self.assertEqual([row["available"] for row in replies], [False, True, True])
        self.assertEqual(server.codex.snapshot.await_count, 2)
        self.assertEqual(replies[1]["syncSession"], server.sync_session)
        self.assertGreater(replies[1]["listSequence"], 0)
        self.assertEqual(replies[1]["listSequence"], replies[2]["listSequence"])

    def test_failed_turn_is_announced_as_failed_phone_event(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        server.connections = {object()}
        broadcasts: list[dict[str, object]] = []

        async def fake_broadcast(message: dict[str, object]) -> None:
            broadcasts.append(message)

        async def fake_refresh() -> None:
            return None

        server._broadcast = fake_broadcast
        server._schedule_codex_refresh = fake_refresh
        server.pending_desktop_open = set()

        asyncio.run(server._handle_codex_event("turn/completed", {
            "threadId": "thread-failed",
            "turn": {"id": "turn-1", "status": "failed"},
        }))

        self.assertEqual(broadcasts[0]["event"], "turn/failed")

    def test_new_codex_task_uses_workspace_sandbox_and_remote_approvals(self) -> None:
        client = CodexAppServerClient()
        calls: list[tuple[str, dict[str, object]]] = []

        async def fake_request(method: str, params: dict[str, object] | None = None,
                               timeout: float = 15) -> dict[str, object]:
            calls.append((method, params or {}))
            if method == "thread/start":
                return {"thread": {"id": "thread-new", "cwd": r"C:\work\Starly"}}
            return {"turn": {"id": "turn-new"}}

        client.request = fake_request
        result = asyncio.run(client.create_thread(
            r"C:\work\Starly", "run tests",
            client_user_message_id="phone-create-1"))

        self.assertEqual(result["threadId"], "thread-new")
        self.assertEqual(calls[0], ("thread/start", {
            "cwd": r"C:\work\Starly",
            "approvalPolicy": "on-request",
            "sandbox": "workspace-write",
        }))
        self.assertEqual(calls[1][0], "turn/start")
        self.assertEqual(calls[1][1]["clientUserMessageId"], "phone-create-1")

    def test_native_thread_push_broadcasts_detail_without_snapshot_poll(self) -> None:
        server = BridgeServer.__new__(BridgeServer)
        server.rollout_states = {}
        server.codex_snapshot_cache = {False: (0.0, {})}
        server.codex_native_debounce = {}
        server.codex_native_push_locks = {}
        broadcasts: list[dict[str, object]] = []

        class FakeCodex:
            def __init__(self) -> None:
                self.thread_status: dict[str, str] = {}
                self.thread_metadata: dict[str, dict[str, object]] = {}

            async def native_thread_detail(self, thread_id: str) -> dict[str, object]:
                return {
                    "id": thread_id, "title": "实时任务", "preview": "",
                    "cwd": r"C:\work\Starly", "status": "active",
                    "activeTurnId": "turn-live", "updatedAt": 20,
                    "messages": [{
                        "id": "message-live", "role": "assistant", "text": "流式回复",
                        "images": [], "timestamp": 20, "turnId": "turn-live",
                    }], "activities": [],
                }

        async def fake_broadcast(message: dict[str, object]) -> None:
            broadcasts.append(message)

        server.codex = FakeCodex()
        server._broadcast = fake_broadcast
        asyncio.run(server._publish_native_thread_change("thread-1"))

        self.assertEqual(broadcasts[0]["type"], "codex_thread")
        self.assertEqual(broadcasts[0]["thread"]["messages"][0]["text"], "流式回复")
        self.assertEqual(server.codex.thread_status["thread-1"], "active")
        self.assertEqual(server.codex_snapshot_cache, {})

    def test_message_signature_ignores_timestamp_but_preserves_turn_assignment(self) -> None:
        native = {
            "id": "msg-shared", "role": "assistant", "text": "同一条回复",
            "images": [], "timestamp": 20, "turnId": "turn-native",
        }
        self.assertEqual(
            BridgeServer._message_signature(native),
            BridgeServer._message_signature({**native, "timestamp": 21}))
        self.assertNotEqual(
            BridgeServer._message_signature(native),
            BridgeServer._message_signature({**native, "turnId": ""}))
        prompt = {**native, "role": "user", "turnState": "active"}
        self.assertEqual(BridgeServer._message_signature(prompt),
                         BridgeServer._message_signature({**prompt, "turnState": "completed"}))
        self.assertNotEqual(BridgeServer._message_signature(prompt),
                            BridgeServer._message_signature({**prompt, "turnState": "interrupted"}))

    def test_remote_approval_is_answered_once(self) -> None:
        client = CodexAppServerClient()
        writes: list[dict[str, object]] = []
        client.approval_requests["approval-7"] = (7, "item/commandExecution/requestApproval", {})

        async def fake_write(value: dict[str, object]) -> None:
            writes.append(value)

        client._write = fake_write
        asyncio.run(client.resolve_approval("approval-7", "accept"))

        self.assertEqual(writes, [{"id": 7, "result": {"decision": "accept"}}])
        with self.assertRaisesRegex(RuntimeError, "已失效"):
            asyncio.run(client.resolve_approval("approval-7", "accept"))

    def test_background_send_falls_back_when_desktop_owns_thread_writer(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            server = BridgeServer.__new__(BridgeServer)
            server.codex_queue = CodexQueueStore(
                Path(directory) / "queue.json", lambda value: value, lambda value: value)
            server.connections = set()
            sent: list[dict[str, object]] = []
            server._send_json = lambda _connection, message: self._append_async(sent, message)

            async def scenario() -> None:
                await server._codex_send(
                    object(), "thread-1", "你好", "enter", "message-1")
                await server._codex_send(
                    object(), "thread-1", "你好", "enter", "message-1")

            asyncio.run(scenario())

            self.assertEqual(len(server.codex_queue.items), 1)
            self.assertFalse(bool(sent[0]["duplicate"]))
            self.assertTrue(bool(sent[1]["duplicate"]))

    def test_background_image_send_falls_back_on_active_writer(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            protect = lambda value: base64.b64encode(value.encode("utf-8")).decode("ascii")
            unprotect = lambda value: base64.b64decode(value).decode("utf-8")
            store = CodexQueueStore(
                Path(directory) / "queue.json", protect, unprotect)
            image = "data:image/png;base64," + base64.b64encode(b"image").decode("ascii")
            store.enqueue(CodexQueueItem(
                queue_id="message-2", thread_id="thread-2", text="秘密图片任务",
                image_data=image))
            raw = store.path.read_text(encoding="utf-8")
            loaded = CodexQueueStore(
                store.path, protect, unprotect)

            self.assertNotIn("秘密图片任务", raw)
            self.assertNotIn(image, raw)
            self.assertEqual(loaded.get("message-2").text, "秘密图片任务")
            self.assertTrue(loaded.get("message-2").has_image)

    def test_queue_runs_same_thread_fifo(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            server = BridgeServer.__new__(BridgeServer)
            server.codex_queue = CodexQueueStore(
                Path(directory) / "queue.json", lambda value: value, lambda value: value)
            server.connections = set()
            sent: list[str] = []

            class FakeCodex:
                async def thread_detail(self, _thread_id: str) -> dict[str, object]:
                    return {"status": "idle", "messages": []}

                async def send_message(self, thread_id: str, text: str, *_args: object,
                                       allow_steer: bool = True,
                                       **_kwargs: object) -> dict[str, object]:
                    self_outer.assertFalse(allow_steer)
                    sent.append(text)
                    asyncio.get_running_loop().call_soon(
                        server._signal_codex_queue_terminal, thread_id, "completed")
                    return {}

            self_outer = self

            async def scenario() -> None:
                server.codex = FakeCodex()
                server._send_json = lambda _connection, _message: self._noop_async()
                server._schedule_codex_refresh = self._noop_async
                await server._codex_send(
                    object(), "thread-1", "第一条", "enter", "queue-1")
                await server._codex_send(
                    object(), "thread-1", "第二条", "enter", "queue-2")
                await asyncio.gather(*list(server.codex_queue_tasks.values()))

            asyncio.run(scenario())

            self.assertEqual(sent, ["第一条", "第二条"])
            self.assertEqual([item.state for item in server.codex_queue.items],
                             ["completed", "completed"])

    def test_queue_runs_different_threads_concurrently(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            server = BridgeServer.__new__(BridgeServer)
            server.codex_queue = CodexQueueStore(
                Path(directory) / "queue.json", lambda value: value, lambda value: value)
            server.connections = set()
            started: list[str] = []
            both_started = asyncio.Event()

            class FakeCodex:
                async def thread_detail(self, _thread_id: str) -> dict[str, object]:
                    return {"status": "idle", "messages": []}

                async def send_message(self, thread_id: str, _text: str, *_args: object,
                                       **_kwargs: object) -> dict[str, object]:
                    started.append(thread_id)
                    if len(started) == 2:
                        both_started.set()
                    await asyncio.wait_for(both_started.wait(), timeout=1)
                    asyncio.get_running_loop().call_soon(
                        server._signal_codex_queue_terminal, thread_id, "completed")
                    return {}

            async def scenario() -> None:
                server.codex = FakeCodex()
                server._send_json = lambda _connection, _message: self._noop_async()
                server._schedule_codex_refresh = self._noop_async
                await server._codex_send(object(), "thread-a", "A", "enter", "queue-a")
                await server._codex_send(object(), "thread-b", "B", "enter", "queue-b")
                await asyncio.gather(*list(server.codex_queue_tasks.values()))

            asyncio.run(scenario())

            self.assertCountEqual(started, ["thread-a", "thread-b"])

    def test_active_thread_stays_queued_and_never_calls_steer(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            server = BridgeServer.__new__(BridgeServer)
            server.codex_queue = CodexQueueStore(
                Path(directory) / "queue.json", lambda value: value, lambda value: value)
            server.connections = set()
            sends = 0

            class FakeCodex:
                async def thread_detail(self, _thread_id: str) -> dict[str, object]:
                    return {"status": "active", "activeTurnId": "turn-1", "messages": []}

                async def send_message(self, *_args: object, **_kwargs: object) -> dict[str, object]:
                    nonlocal sends
                    sends += 1
                    return {}

            async def scenario() -> None:
                server.codex = FakeCodex()
                server._send_json = lambda _connection, _message: self._noop_async()
                await server._codex_send(
                    object(), "thread-1", "排队内容", "enter", "queue-active")
                await asyncio.sleep(0.05)
                for task in server.codex_queue_tasks.values():
                    task.cancel()
                await asyncio.gather(*server.codex_queue_tasks.values(), return_exceptions=True)

            asyncio.run(scenario())

            self.assertEqual(sends, 0)
            self.assertEqual(server.codex_queue.get("queue-active").state, "queued")

    def test_restart_preserves_running_item_without_resending(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.json"
            store = CodexQueueStore(path, lambda value: value, lambda value: value)
            store.enqueue(CodexQueueItem(
                queue_id="queue-running", thread_id="thread-1", text="只执行一次"))
            store.transition("queue-running", "running")
            server = BridgeServer.__new__(BridgeServer)
            server.codex_queue = CodexQueueStore(path, lambda value: value, lambda value: value)
            server.connections = set()
            sends = 0

            class FakeCodex:
                async def thread_detail(self, _thread_id: str) -> dict[str, object]:
                    return {"status": "active", "activeTurnId": "turn-1", "messages": []}

                async def send_message(self, *_args: object, **_kwargs: object) -> dict[str, object]:
                    nonlocal sends
                    sends += 1
                    return {}

            async def scenario() -> None:
                server.codex = FakeCodex()
                server._start_codex_queue_workers()
                await asyncio.sleep(0)
                server._signal_codex_queue_terminal("thread-1", "completed")
                await asyncio.gather(*list(server.codex_queue_tasks.values()))

            asyncio.run(scenario())

            self.assertEqual(sends, 0)
            self.assertEqual(server.codex_queue.get("queue-running").state, "completed")

    def test_queued_item_ignores_stale_idle_terminal_event(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            server = BridgeServer.__new__(BridgeServer)
            server.codex_queue = CodexQueueStore(
                Path(directory) / "queue.json", lambda value: value, lambda value: value)
            item, _created = server.codex_queue.enqueue(CodexQueueItem(
                queue_id="queue-stale", thread_id="thread-1", text="第二条"))

            server._signal_codex_queue_terminal("thread-1", "completed")

            self.assertNotIn("thread-1", server.codex_queue_terminal_results)
            self.assertNotIn("thread-1", server.codex_queue_terminal_events)
            server.codex_queue.transition(item.queue_id, "running")
            server._signal_codex_queue_terminal("thread-1", "completed")
            self.assertEqual(server.codex_queue_terminal_results["thread-1"], "completed")
            self.assertTrue(server.codex_queue_terminal_events["thread-1"].is_set())

    def test_late_queue_controls_cannot_change_an_existing_task(self) -> None:
        async def scenario():
            server = BridgeServer.__new__(BridgeServer)
            server.event_queue = queue.Queue()
            server.connections = set()
            server._retry_codex_queue_item = mock.AsyncMock()
            server._cancel_codex_queue_item = mock.AsyncMock()
            for operation in ("codex_queue_cancel", "codex_queue_retry"):
                for expiry in (999999, 1000000, 1020001, None, "0", False, 0.1):
                    connection = FakeConnection()
                    await server._handle_message(connection, json.dumps({
                        "type": operation, "id": "control", "queueId": "existing", "expiresAt": expiry,
                    }))
                    server._retry_codex_queue_item.assert_not_awaited()
                    server._cancel_codex_queue_item.assert_not_awaited()
                    reply, = map(json.loads, connection.messages)
                    self.assertEqual((reply["type"], reply["id"], reply["operation"]), ("error", "control", operation))
                for expiry in (0, 1010000):
                    await server._handle_message(FakeConnection(), json.dumps({
                        "type": operation, "id": "fresh", "queueId": "existing", "expiresAt": expiry,
                    }))
                handler = server._cancel_codex_queue_item if operation == "codex_queue_cancel" else server._retry_codex_queue_item
                self.assertEqual(handler.await_count, 2)
                handler.reset_mock()

        with mock.patch("time.time", return_value=1000):
            asyncio.run(scenario())

    def test_queue_snapshot_and_cancel_protocol(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            server = BridgeServer.__new__(BridgeServer)
            server.codex_queue = CodexQueueStore(
                Path(directory) / "queue.json", lambda value: value, lambda value: value)
            server.codex_queue.enqueue(CodexQueueItem(
                queue_id="queue-1", thread_id="thread-1", text="稍后执行"))
            server.connections = set()
            server.event_queue = queue.Queue()
            connection = FakeConnection()

            async def scenario() -> None:
                await server._handle_message(connection, json.dumps({
                    "type": "codex_queue_cancel", "id": "cancel-1", "queueId": "queue-1",
                }))
                await server._handle_message(connection, json.dumps({
                    "type": "codex_queue_snapshot_request", "id": "snapshot-1",
                }))

            asyncio.run(scenario())
            messages = [json.loads(value) for value in connection.messages]

            self.assertEqual(messages[0]["operation"], "codex_queue_cancel")
            self.assertEqual(messages[1]["type"], "codex_queue_snapshot")
            self.assertEqual(messages[1]["items"][0]["state"], "canceled")

    def test_desktop_queue_restart_requires_explicit_retry(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.json"
            store = CodexQueueStore(path, lambda value: value, lambda value: value)
            store.enqueue(CodexQueueItem(
                queue_id="desktop-1", thread_id="thread-1", text="desktop",
                delivery_mode="desktop"))
            store.enqueue(CodexQueueItem(
                queue_id="background-1", thread_id="thread-2", text="background"))
            store.enqueue(CodexQueueItem(
                queue_id="locked-1", thread_id="thread-3", text="locked",
                delivery_mode="desktop", state="waiting_unlock",
                error="电脑已锁屏，等待解锁"))

            reloaded = CodexQueueStore(path, lambda value: value, lambda value: value)
            paused = reloaded.pause_desktop_items_on_startup()
            self.assertEqual([item.queue_id for item in paused], ["desktop-1"])
            self.assertEqual(reloaded.get("desktop-1").state, "waiting_user")
            self.assertEqual(reloaded.get("background-1").state, "queued")
            self.assertEqual(reloaded.get("locked-1").state, "waiting_unlock")
            self.assertEqual(reloaded.retry("desktop-1")[1], True)
            self.assertEqual(reloaded.get("desktop-1").state, "queued")

    def test_failed_desktop_send_pauses_without_reopening_task(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            server = BridgeServer.__new__(BridgeServer)
            server.codex_queue = CodexQueueStore(
                Path(directory) / "queue.json", lambda value: value, lambda value: value)
            item, _ = server.codex_queue.enqueue(CodexQueueItem(
                queue_id="desktop-1", thread_id="thread-1", text="send",
                delivery_mode="desktop"))
            server.connections = set()
            server.codex = mock.Mock()
            server.codex.thread_detail = mock.AsyncMock(return_value={"status": "idle"})
            server._ensure_codex_queue_runtime()
            server._send_codex_queue_item_to_desktop = mock.AsyncMock(
                return_value=(False, "SETTING_FAILED|trigger:effort"))

            async def scenario() -> None:
                with mock.patch("pc.starly_bridge.is_workstation_locked", return_value=False):
                    worker = asyncio.create_task(server._codex_queue_worker("thread-1"))
                    async def wait_paused() -> None:
                        while item.state == "queued":
                            await asyncio.sleep(0.01)
                    await asyncio.wait_for(wait_paused(), timeout=3)
                    await asyncio.sleep(0.05)
                    self.assertEqual(item.state, "waiting_user")
                    self.assertEqual(server._send_codex_queue_item_to_desktop.await_count, 1)
                    worker.cancel()
                    await asyncio.gather(worker, return_exceptions=True)

            asyncio.run(scenario())

    def test_paused_desktop_queue_can_be_retried_from_phone(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            server = BridgeServer.__new__(BridgeServer)
            server.codex_queue = CodexQueueStore(
                Path(directory) / "queue.json", lambda value: value, lambda value: value)
            server.codex_queue.enqueue(CodexQueueItem(
                queue_id="desktop-1", thread_id="thread-1", text="send",
                delivery_mode="desktop", state="waiting_user"))
            server.connections = set()
            server.event_queue = queue.Queue()
            server._start_codex_queue_worker = mock.Mock()
            connection = FakeConnection()

            asyncio.run(server._handle_message(connection, json.dumps({
                "type": "codex_queue_retry", "id": "retry-1", "queueId": "desktop-1",
            })))

            messages = [json.loads(value) for value in connection.messages]
            self.assertEqual(messages[0]["operation"], "codex_queue_retry")
            self.assertEqual(server.codex_queue.get("desktop-1").state, "queued")
            server._start_codex_queue_worker.assert_called_once_with("thread-1")

    def test_uncertain_desktop_submission_is_not_replayed_after_restart(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            server = BridgeServer.__new__(BridgeServer)
            server.codex_queue = CodexQueueStore(
                Path(directory) / "queue.json", lambda value: value, lambda value: value)
            item, _ = server.codex_queue.enqueue(CodexQueueItem(
                queue_id="desktop-1", thread_id="thread-1", text="send",
                delivery_mode="desktop", state="running"))
            server.connections = set()
            server.codex = mock.Mock()
            server.codex.thread_detail = mock.AsyncMock(return_value={
                "status": "idle", "messages": [],
            })

            asyncio.run(server._recover_running_codex_queue_item(item))

            self.assertEqual(item.state, "waiting_user")
            self.assertIn("未确认此前", item.error)


if __name__ == "__main__":
    unittest.main()
