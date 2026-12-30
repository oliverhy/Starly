from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import websockets

from gateway.starly_gateway import GatewayRateLimiter, GatewayStore, StarlyGateway, _token_hash
from pc.gateway_client import GatewayBridgeClient, GatewayRelayConnection
from pc.gateway_crypto import GatewayCrypto, generate_device_identity


TOKEN = "bridge-test-token-with-at-least-32-characters"
PAIRING_ID = "bridge-test-pair"


class GatewayBridgeClientTests(unittest.TestCase):
    def test_relay_waits_for_ready_before_replaying_then_reports_clean_disconnect(self) -> None:
        async def exercise() -> None:
            received = []
            states = []
            auth_received = asyncio.Event()
            allow_ready = asyncio.Event()
            closed = asyncio.Event()

            async def handle(connection):
                received.append(json.loads(await connection.recv())["type"])
                auth_received.set()
                await allow_ready.wait()
                await connection.send(json.dumps({"type": "gateway_ready"}))
                first = json.loads(await connection.recv())
                received.append(first["clientMessageId"])
                await connection.send(json.dumps({"type": "gateway_accepted",
                                                  "clientMessageId": first["clientMessageId"]}))
                await connection.close(code=1001)
                closed.set()

            async with websockets.serve(handle, "127.0.0.1", 0) as server:
                client = GatewayBridgeClient(
                    f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/ws",
                    PAIRING_ID, "pc-1", TOKEN, mock.AsyncMock(),
                    lambda online, _: states.append(online))
                task = asyncio.create_task(client.run())
                try:
                    await asyncio.wait_for(auth_received.wait(), 2)
                    await client.send_payload({"text": "hold"}, "first", "phone")
                    await asyncio.sleep(0.02)
                    before_ready = client.inflight_id
                    allow_ready.set()
                    await asyncio.wait_for(closed.wait(), 2)
                    await asyncio.sleep(0.02)
                    self.assertEqual(before_ready, "")
                    self.assertEqual(received, ["gateway_auth", "first"])
                    self.assertEqual(states, [True, False])
                    self.assertFalse(client.pending_sends)
                finally:
                    allow_ready.set()
                    await client.stop()
                    await asyncio.wait_for(task, 2)
        asyncio.run(exercise())

    def test_offline_burst_uses_one_sender_and_frees_exact_wire_bytes(self) -> None:
        async def exercise() -> None:
            client = GatewayBridgeClient("ws://127.0.0.1/ws", PAIRING_ID, "pc-1", TOKEN,
                                         mock.AsyncMock(), lambda *_: None)
            try:
                for number in range(30):
                    await client.send_payload({"text": "☁️文件" * 10}, str(number), f"phone-{number % 2}")
                self.assertEqual(len(client.send_tasks), 0)
                await client.send_payload({"text": "duplicate"}, "0", "phone-1")
                self.assertEqual(len(client.pending_sends), 30)
                self.assertEqual(client.pending_send_bytes,
                                 sum(len(w.encode()) for w in client.pending_sends.values()))
                client.connection = mock.AsyncMock()
                await client._resend_pending()
                for number in range(30, 40):
                    await client.send_payload({"text": "☁️"}, str(number), "phone-1")
                self.assertEqual(len(client.send_tasks), 1)
                await asyncio.sleep(0)
                client._mark_phone_revoked("phone-0")
                await asyncio.sleep(0)
                self.assertEqual(client.inflight_id, "1")
                self.assertEqual(client.pending_send_bytes,
                                 sum(len(w.encode()) for w in client.pending_sends.values()))
                for message_id in list(client.pending_sends):
                    self.assertEqual(client.inflight_id, message_id)
                    await client._handle(json.dumps({"type": "gateway_accepted", "clientMessageId": message_id}))
                    await asyncio.sleep(0)
                self.assertEqual(client.pending_send_bytes, 0)
                self.assertFalse(client.pending_send_targets)
            finally:
                await client.stop()
        asyncio.run(exercise())

    def test_unpaired_phone_does_not_block_another_paired_offline_phone(self) -> None:
        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as directory:
                store = GatewayStore(Path(directory) / "gateway.sqlite3")
                private, public = generate_device_identity()
                phone_private, phone_public = generate_device_identity()
                keys = {"removed": generate_device_identity()[1], "kept": phone_public}
                for device_id, key in keys.items():
                    store.register_device(PAIRING_ID, device_id, "phone", 0, key)
                gateway = StarlyGateway({PAIRING_ID: _token_hash(TOKEN)}, store)
                ready = asyncio.Event()
                accepted = asyncio.Event()
                async with websockets.serve(gateway.handle, "127.0.0.1", 0) as server:
                    client = GatewayBridgeClient(
                        f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/ws",
                        PAIRING_ID, "pc-1", TOKEN, mock.AsyncMock(),
                        lambda online, _: ready.set() if online else None,
                        crypto=GatewayCrypto(TOKEN, PAIRING_ID, "pc-1", private_key=private,
                                             peer_public_keys=keys),
                        device_public_key=public, warning_handler=mock.Mock(),
                        timing_handler=lambda op, *_: accepted.set() if op == "gateway/accept" else None)
                    task = asyncio.create_task(client.run())
                    try:
                        await asyncio.wait_for(ready.wait(), 2)
                        self.assertTrue(store.revoke_device(PAIRING_ID, "removed"))
                        await client.send_payload({"note": "removed"}, "old-1", "removed")
                        await client.send_payload({"note": "keep"}, "good", "kept")
                        await client.send_payload({"note": "removed"}, "old-2", "removed")
                        await asyncio.wait_for(accepted.wait(), 2)
                        self.assertFalse(client.pending_sends)
                        self.assertEqual(client.pending_send_bytes, 0)
                        self.assertEqual(client.revoked_phone_ids, {"removed"})
                        received = list(store.iter_replay(PAIRING_ID, "phone", "kept", 0))
                        self.assertEqual(len(received), 1)
                        crypto = GatewayCrypto(TOKEN, PAIRING_ID, "kept", private_key=phone_private,
                                               peer_public_keys={"pc-1": public})
                        self.assertEqual(crypto.decrypt(received[0]["payload"])["note"], "keep")
                    finally:
                        await client.stop()
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                        store.close()
        asyncio.run(exercise())

    def test_unpaired_error_requires_matching_rejection_and_valid_device_list(self) -> None:
        async def exercise() -> None:
            client = GatewayBridgeClient("ws://127.0.0.1/ws", PAIRING_ID, "pc-1", TOKEN,
                                         mock.AsyncMock(), lambda *_: None)
            client.connection = mock.AsyncMock()
            client.send_control = mock.AsyncMock()
            try:
                await client.send_payload({"text": "one"}, "current", "phone")
                await asyncio.sleep(0)
                error = {"type": "gateway_error", "message": "target device is not paired"}
                await client._handle(json.dumps({**error, "clientMessageId": "old"}))
                client.send_control.assert_not_called()
                await client._handle(json.dumps(error))
                client.send_control.assert_awaited_once_with({"type": "gateway_device_list"})
                for devices in (None, [{}], [{"deviceId": "other", "role": "bridge"}],
                                [{"deviceId": "phone"}], []):
                    await client._handle(json.dumps({"type": "gateway_devices", "devices": devices}))
                    self.assertEqual(client.inflight_id, "current")
                    self.assertNotIn("phone", client.revoked_phone_ids)
            finally:
                await client.stop()
        asyncio.run(exercise())

    def test_early_acceptance_schedules_next_even_if_send_is_still_waiting(self) -> None:
        async def exercise() -> None:
            client = GatewayBridgeClient("ws://127.0.0.1/ws", PAIRING_ID, "pc-1", TOKEN,
                                         mock.AsyncMock(), lambda *_: None)
            sent = []
            done = asyncio.Event()
            async def send(wire):
                message_id = json.loads(wire)["clientMessageId"]
                sent.append(message_id)
                await client._handle(json.dumps({"type": "gateway_accepted", "clientMessageId": message_id}))
                await asyncio.sleep(0)
                if message_id == "19":
                    done.set()

            client.connection = mock.AsyncMock()
            client.connection.send.side_effect = send
            try:
                with mock.patch.object(client, "_ensure_retry_task"):
                    for n in range(20):
                        await client.send_payload({"n": n}, str(n), "phone")
                    await asyncio.wait_for(done.wait(), 1)
                    self.assertEqual(sent, [str(i) for i in range(20)])
                    self.assertEqual(client.pending_send_bytes, 0)
            finally:
                await client.stop()
        asyncio.run(exercise())

    def test_transient_close_keeps_session_but_auth_rejection_retires_it(self) -> None:
        async def exercise(ready: bool, close_code: int) -> None:
            async def handle(connection):
                await connection.recv()
                if ready:
                    await connection.send(json.dumps({"type": "gateway_ready"}))
                await connection.close(code=close_code)

            async with websockets.serve(handle, "127.0.0.1", 0) as server:
                changed = []
                client = GatewayBridgeClient(
                    f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/ws",
                    PAIRING_ID, "pc-1", TOKEN, mock.AsyncMock(),
                    lambda online, _: None if online else client.stop_event.set(),
                    session_token="existing", session_handler=changed.append)
                await asyncio.wait_for(client.run(), 2)
                self.assertEqual(changed, [""] if close_code == 4001 else [])
                self.assertEqual(client.session_token, "" if close_code == 4001 else "existing")

        for ready, close_code in ((True, 1011), (False, 4008), (False, 4001)):
            with self.subTest(ready=ready, close_code=close_code):
                asyncio.run(exercise(ready, close_code))

    def test_stuck_write_releases_locks_and_reconnect_reuses_original_frame(self) -> None:
        async def exercise() -> None:
            client = GatewayBridgeClient("ws://127.0.0.1/ws", PAIRING_ID, "pc-1", TOKEN,
                                         mock.AsyncMock(), lambda *_: None)
            old = mock.Mock()
            old.close = mock.AsyncMock()
            stuck = asyncio.Event()
            aborted = asyncio.Event()
            old.transport.abort.side_effect = aborted.set
            async def never_returns(_wire):
                await stuck.wait()
            old.send = mock.AsyncMock(side_effect=never_returns)
            client.connection = old
            try:
                with mock.patch("pc.gateway_client.GATEWAY_WRITE_TIMEOUT", 0.03):
                    await client.send_payload({"text": "first"}, "first", "phone")
                    await client.send_payload({"text": "later"}, "later", "phone")
                    original = client.pending_sends["first"]
                    await asyncio.wait_for(aborted.wait(), 1)
                self.assertIsNone(client.connection)
                self.assertFalse(client.send_lock.locked())
                self.assertFalse(client.delivery_lock.locked())
                self.assertEqual(list(client.pending_sends), ["first", "later"])
                client.connection = mock.AsyncMock()
                await client._resend_pending()
                await asyncio.sleep(0)
                client.connection.send.assert_awaited_once_with(original)
                self.assertEqual(client.inflight_id, "first")
            finally:
                await client.stop()
        asyncio.run(exercise())

    def test_remove_offline_phone_revokes_its_access_and_keeps_other_phones(self) -> None:
        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as directory:
                store = GatewayStore(Path(directory) / "gateway.sqlite3")
                private_key, public_key = generate_device_identity()
                public_keys = {device: generate_device_identity()[1] for device in ("offline", "online", "other")}
                credentials = {}
                for device_id, key in public_keys.items():
                    store.register_device(PAIRING_ID, device_id, "phone", 0, key)
                    credentials[device_id] = store.issue_device_credential(PAIRING_ID, device_id, "phone")
                gateway = StarlyGateway({PAIRING_ID: _token_hash(TOKEN)}, store)
                ready = asyncio.Event()
                delivered = []

                async def handle(payload, device_id):
                    delivered.append((payload, device_id))

                async with websockets.serve(gateway.handle, "127.0.0.1", 0) as server:
                    url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/ws"
                    client = GatewayBridgeClient(
                        url, PAIRING_ID, "pc-1", TOKEN, handle,
                        lambda connected, _: ready.set() if connected else None,
                        crypto=GatewayCrypto(TOKEN, PAIRING_ID, "pc-1", private_key=private_key,
                                             peer_public_keys=public_keys),
                        device_public_key=public_key)
                    task = asyncio.create_task(client.run())

                    async def authenticate(phone, device_id):
                        await phone.send(json.dumps({
                            "type": "gateway_auth", "role": "phone", "pairingId": PAIRING_ID,
                            "deviceId": device_id, "deviceCredential": credentials[device_id],
                            "devicePublicKey": public_keys[device_id],
                        }))
                        return json.loads(await asyncio.wait_for(phone.recv(), 2))

                    try:
                        await asyncio.wait_for(ready.wait(), 2)
                        async with websockets.connect(url) as phone:
                            self.assertEqual((await authenticate(phone, "online"))["type"], "gateway_ready")
                            self.assertTrue(await client.revoke_phone("offline"))
                            self.assertTrue(store.device_exists(PAIRING_ID, "online", "phone"))
                            self.assertTrue(await client.revoke_phone("online"))
                            await asyncio.wait_for(phone.wait_closed(), 2)
                            self.assertEqual(phone.close_code, 4003)
                        async with websockets.connect(url) as phone:
                            with self.assertRaises(websockets.ConnectionClosed):
                                await authenticate(phone, "offline")
                        async with websockets.connect(url) as phone:
                            self.assertEqual((await authenticate(phone, "other"))["type"], "gateway_ready")
                        previous_seq = client.last_received_seq
                        await client._handle(json.dumps({"type": "gateway_message", "seq": previous_seq + 1,
                            "fromDeviceId": "offline", "payload": {"type": "e2ee"}}))
                        self.assertEqual(client.last_received_seq, previous_seq + 1)
                        self.assertEqual(delivered, [])
                        self.assertEqual(client.revoked_phone_ids, {"offline", "online"})
                    finally:
                        await client.stop()
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                store.close()

        asyncio.run(exercise())

    def test_gateway_list_must_confirm_revocation_before_dropping_targeted_frames(self) -> None:
        async def exercise() -> None:
            handled = mock.AsyncMock()
            client = GatewayBridgeClient("ws://127.0.0.1/ws", PAIRING_ID, "pc-1", TOKEN, handled, lambda *_: None)
            client.connection = mock.AsyncMock()
            client.pending_sends = {"a": "phone-1 wire", "b": "phone-2 wire"}
            client.pending_send_bytes = sum(len(w.encode()) for w in client.pending_sends.values())
            client.pending_send_targets = {"a": "phone-1", "b": "phone-2"}
            client.inflight_id = "a"

            async def still_paired(_message):
                await client._handle(json.dumps({"type": "gateway_devices",
                    "devices": [{"deviceId": "phone-1"}, {"deviceId": "phone-2"}]}))

            client.send_control = mock.AsyncMock(side_effect=still_paired)
            self.assertFalse(await client.revoke_phone("phone-1"))
            self.assertEqual(client.revoked_phone_ids, set())
            self.assertEqual(client.pending_sends, {"a": "phone-1 wire", "b": "phone-2 wire"})

            async def now_revoked(_message):
                await client._handle(json.dumps({"type": "gateway_devices", "devices": [{"deviceId": "phone-2"}]}))

            client.send_control = mock.AsyncMock(side_effect=now_revoked)
            self.assertTrue(await client.revoke_phone("phone-1"))
            self.assertEqual(client.revoked_phone_ids, {"phone-1"})
            self.assertEqual(client.pending_sends, {"b": "phone-2 wire"})
            await asyncio.sleep(0)
            client.connection.send.assert_awaited_once_with("phone-2 wire")

        asyncio.run(exercise())

    def test_bridge_receives_phone_payload_and_replies(self) -> None:
        asyncio.run(self._round_trip())

    def test_replayed_encrypted_payload_is_acked_without_reexecution(self) -> None:
        phone_crypto = GatewayCrypto(TOKEN, PAIRING_ID, "phone-1")
        bridge_crypto = GatewayCrypto(TOKEN, PAIRING_ID, "pc-1")
        envelope = phone_crypto.encrypt({"type": "ping", "id": "duplicate"})
        self.assertEqual(bridge_crypto.decrypt(envelope)["id"], "duplicate")
        handled: list[dict[str, object]] = []
        sent: list[dict[str, object]] = []

        async def handle(payload: dict[str, object], _source: str) -> None:
            handled.append(payload)

        class FakeConnection:
            async def send(self, raw: str) -> None:
                sent.append(json.loads(raw))

        client = GatewayBridgeClient(
            "ws://127.0.0.1/ws", PAIRING_ID, "pc-1", TOKEN,
            handle, lambda _connected, _message: None, crypto=bridge_crypto)
        client.connection = FakeConnection()  # type: ignore[assignment]
        asyncio.run(client._handle(json.dumps({
            "type": "gateway_message", "seq": 7,
            "fromDeviceId": "phone-1", "payload": envelope,
        })))

        self.assertEqual(handled, [])
        self.assertEqual(client.last_received_seq, 7)
        self.assertEqual(sent, [{"type": "gateway_ack", "seq": 7}])

    def test_presence_is_forwarded_to_bridge_ui_control_handler(self) -> None:
        controls: list[dict[str, object]] = []

        async def handle(_payload: dict[str, object], _source: str) -> None:
            return None

        async def control(message: dict[str, object]) -> None:
            controls.append(message)

        client = GatewayBridgeClient(
            "ws://127.0.0.1/ws", PAIRING_ID, "pc-1", TOKEN,
            handle, lambda _connected, _message: None, control_handler=control)
        asyncio.run(client._handle(json.dumps({
            "type": "gateway_presence", "role": "phone",
            "deviceId": "phone-1", "online": True,
        })))

        self.assertEqual(len(controls), 1)
        self.assertEqual(controls[0]["type"], "gateway_presence")
        self.assertEqual(controls[0]["deviceId"], "phone-1")

    def test_relay_assigns_unique_retryable_transport_ids(self) -> None:
        sends: list[tuple[dict[str, object], str, str]] = []

        class FakeClient:
            async def send_payload(self, payload: dict[str, object],
                                   client_message_id: str = "",
                                   target_device_id: str = "") -> None:
                sends.append((payload, client_message_id, target_device_id))

        async def exercise() -> None:
            client = FakeClient()
            await GatewayRelayConnection(client, "phone-1").send(  # type: ignore[arg-type]
                json.dumps({"type": "codex_event", "event": "turn/started"}))
            await GatewayRelayConnection(client, "phone-2").send(  # type: ignore[arg-type]
                json.dumps({"type": "codex_event", "event": "turn/started"}))

        asyncio.run(exercise())

        self.assertEqual([item[2] for item in sends], ["phone-1", "phone-2"])
        self.assertTrue(all(item[1].startswith("bridge-") for item in sends))
        self.assertNotEqual(sends[0][1], sends[1][1])

    def test_retryable_bridge_push_is_queued_while_gateway_is_offline(self) -> None:
        async def handle(_payload: dict[str, object], _source: str) -> None:
            return None

        client = GatewayBridgeClient(
            "ws://127.0.0.1/ws", PAIRING_ID, "pc-1", TOKEN,
            handle, lambda _connected, _message: None)

        asyncio.run(client.send_payload(
            {"type": "codex_event", "event": "turn/completed"},
            "bridge-offline-message", "phone-1"))

        self.assertIn("bridge-offline-message", client.pending_sends)

    def test_pending_frames_wait_for_acceptance_and_reconnect_in_order(self) -> None:
        async def exercise() -> None:
            pc_private, pc_public = generate_device_identity()
            phone_private, phone_public = generate_device_identity()
            bridge_crypto = GatewayCrypto(TOKEN, PAIRING_ID, 'pc-1', private_key=pc_private,
                                          peer_public_keys={'phone-1': phone_public})
            phone_crypto = GatewayCrypto(TOKEN, PAIRING_ID, 'phone-1', private_key=phone_private,
                                         peer_public_keys={'pc-1': pc_public})
            sent: list[dict[str, object]] = []

            class Connection:
                async def send(self, raw: str) -> None:
                    sent.append(json.loads(raw))
                async def close(self) -> None:
                    return None

            async def handle(_payload: dict[str, object], _source: str) -> None:
                return None

            client = GatewayBridgeClient('ws://127.0.0.1/ws', PAIRING_ID, 'pc-1', TOKEN,
                                         handle, lambda *_: None, crypto=bridge_crypto)
            client.connection = Connection()  # type: ignore[assignment]
            try:
                for number in (1, 2, 3):
                    await client.send_payload({'number': number}, f'id-{number}', 'phone-1')
                await asyncio.sleep(0.02)
                self.assertEqual([x['clientMessageId'] for x in sent], ['id-1'])
                self.assertEqual(phone_crypto.decrypt(sent[0]['payload'])['number'], 1)
                await client._handle(json.dumps({'type': 'gateway_accepted', 'clientMessageId': 'id-1'}))
                await asyncio.sleep(0.02)
                self.assertEqual([x['clientMessageId'] for x in sent], ['id-1', 'id-2'])
                second_wire = json.dumps(sent[-1], sort_keys=True)
                await client._handle(json.dumps({'type': 'gateway_error', 'code': 'rate_limited',
                                                 'clientMessageId': 'id-2', 'retryAfterMs': 100}))
                self.assertEqual(client.inflight_id, 'id-2')
                self.assertEqual(list(client.pending_sends), ['id-2', 'id-3'])
                # Simulate disconnect before acknowledgement; retry exactly the
                # same ciphertext and id before the later counter is sent.
                client.connection = None
                client.inflight_id = ''
                client.retry_not_before = 0
                client.connection = Connection()  # type: ignore[assignment]
                await client._resend_pending()
                await asyncio.sleep(0.02)
                self.assertEqual(json.dumps(sent[-1], sort_keys=True), second_wire)
                self.assertEqual(phone_crypto.decrypt(sent[-1]['payload'])['number'], 2)
                await client._handle(json.dumps({'type': 'gateway_accepted', 'clientMessageId': 'id-2'}))
                await asyncio.sleep(0.02)
                self.assertEqual(sent[-1]['clientMessageId'], 'id-3')
                self.assertEqual(phone_crypto.decrypt(sent[-1]['payload'])['number'], 3)
                await client._handle(json.dumps({'type': 'gateway_accepted', 'clientMessageId': 'id-3'}))
                self.assertEqual(client.pending_sends, {})
            finally:
                await client.stop()
        asyncio.run(exercise())

    def test_full_queue_does_not_evict_older_unconfirmed_frames(self) -> None:
        async def exercise() -> None:
            async def handle(_payload: dict[str, object], _source: str) -> None:
                return None
            client = GatewayBridgeClient('ws://127.0.0.1/ws', PAIRING_ID, 'pc-1', TOKEN,
                                         handle, lambda *_: None)
            client.pending_sends = {f'id-{number}': 'wire' for number in range(256)}
            with self.assertRaisesRegex(RuntimeError, '队列已满'):
                await client.send_payload({'type': 'synthetic'}, 'new-id')
            self.assertEqual(len(client.pending_sends), 256)
            self.assertIn('id-0', client.pending_sends)
            self.assertNotIn('new-id', client.pending_sends)
        asyncio.run(exercise())

    def test_byte_limit_does_not_evict_older_unconfirmed_frames(self) -> None:
        async def exercise() -> None:
            async def handle(_payload: dict[str, object], _source: str) -> None:
                return None
            client = GatewayBridgeClient('ws://127.0.0.1/ws', PAIRING_ID, 'pc-1', TOKEN,
                                         handle, lambda *_: None)
            try:
                await client.send_payload({'type': 'image', 'value': '文件' * 512}, 'older-image')
                size = len(client.pending_sends['older-image'].encode())
                with mock.patch('pc.gateway_client.MAX_PENDING_SEND_BYTES', size):
                    with self.assertRaisesRegex(RuntimeError, '队列已满'):
                        await client.send_payload({'type': 'synthetic'}, 'new-id')
                self.assertEqual(list(client.pending_sends), ['older-image'])
                self.assertEqual(client.pending_send_bytes, size)
            finally:
                await client.stop()
        asyncio.run(exercise())

    def test_image_chunks_wait_for_bounded_gateway_window(self) -> None:
        async def exercise() -> None:
            async def handle(_payload: dict[str, object], _source: str) -> None:
                return None
            client = GatewayBridgeClient('ws://127.0.0.1/ws', PAIRING_ID, 'pc-1', TOKEN,
                                         handle, lambda *_: None)
            client.pending_sends = {f'id-{i}': 'wire' for i in range(4)}
            client.send_payload = mock.AsyncMock()  # type: ignore[method-assign]
            relay = GatewayRelayConnection(client, 'phone-1')
            task = asyncio.create_task(relay.send(json.dumps({'type': 'codex_resource_chunk'})))
            await asyncio.sleep(.06)
            self.assertFalse(task.done())
            client.pending_sends.pop('id-0')
            await asyncio.wait_for(task, 1)
            client.send_payload.assert_awaited_once()
            client.pending_sends = {f'id-{i}': 'wire' for i in range(4)}
            with self.assertRaisesRegex(RuntimeError, '传输等待超时'):
                await client.wait_for_send_window(timeout=.01)
        asyncio.run(exercise())

    def test_chunk_window_keeps_control_slot_and_reconnects_in_original_order(self):
        async def exercise():
            client = GatewayBridgeClient("ws://127.0.0.1/ws", PAIRING_ID, "pc", TOKEN,
                                         mock.AsyncMock(), lambda *_: None)
            client.connection = mock.AsyncMock()
            client.send_window = 5
            try:
                for i in range(4):
                    await client.send_payload({"type": "codex_resource_chunk", "index": i}, f"p{i}", "a")
                await client.send_payload({"type": "codex_thread"}, "text", "b")
                await client.send_payload({"type": "codex_thread"}, "next", "b")
                await asyncio.sleep(0)
                self.assertEqual(list(client.inflight), ["p0", "p1", "p2", "p3", "text"])
                self.assertEqual(client.connection.send.await_count, 5)
                original = dict(client.pending_sends)
                for key in ("p1", "p0", "unknown", "p0"):
                    await client._handle(json.dumps({"type": "gateway_accepted", "clientMessageId": key}))
                self.assertEqual(list(client.inflight), ["p2", "p3", "text"])
                client.connection = mock.AsyncMock()
                await client._resend_pending()
                await asyncio.sleep(0)
                self.assertEqual([c.args[0] for c in client.connection.send.await_args_list],
                                 [original[k] for k in ("p2", "p3", "text")])
                await client._handle(json.dumps({"type": "gateway_accepted", "clientMessageId": "text"}))
                await asyncio.sleep(0)
                self.assertIn("next", client.inflight)
                client._mark_phone_revoked("a")
                self.assertFalse(client.bulk_ids)
                self.assertEqual(list(client.inflight), ["next"])
            finally:
                await client.stop()
        asyncio.run(exercise())

    def test_encrypted_burst_through_live_gateway_preserves_order(self) -> None:
        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as directory:
                store = GatewayStore(Path(directory) / 'gateway.sqlite3')
                pc_private, pc_public = generate_device_identity()
                phone_private, phone_public = generate_device_identity()
                store.register_device(PAIRING_ID, 'phone-1', 'phone', 0, phone_public)
                phone_credential = store.issue_device_credential(PAIRING_ID, 'phone-1', 'phone')
                gateway = StarlyGateway({PAIRING_ID: _token_hash(TOKEN)}, store)
                gateway.rate_limiter = GatewayRateLimiter(message_burst=2, messages_per_second=50,
                    byte_burst=100_000, bytes_per_second=100_000)
                server = await websockets.serve(gateway.handle, '127.0.0.1', 0)
                port = server.sockets[0].getsockname()[1]
                connected = asyncio.Event()
                timings: list[tuple[str, float]] = []

                async def handle(_payload: dict[str, object], _source: str) -> None:
                    return None

                client = GatewayBridgeClient(
                    f'ws://127.0.0.1:{port}/ws', PAIRING_ID, 'pc-1', TOKEN,
                    handle, lambda online, _: connected.set() if online else None,
                    crypto=GatewayCrypto(TOKEN, PAIRING_ID, 'pc-1', private_key=pc_private,
                                         peer_public_keys={'phone-1': phone_public}),
                    device_public_key=pc_public,
                    timing_handler=lambda name, duration, _: timings.append((name, duration)))
                task = asyncio.create_task(client.run())
                try:
                    await asyncio.wait_for(connected.wait(), timeout=3)
                    async with websockets.connect(f'ws://127.0.0.1:{port}/ws') as phone:
                        await phone.send(json.dumps({'type': 'gateway_auth', 'role': 'phone',
                            'pairingId': PAIRING_ID, 'deviceId': 'phone-1',
                            'deviceCredential': phone_credential, 'devicePublicKey': phone_public}))
                        self.assertEqual(json.loads(await phone.recv())['type'], 'gateway_ready')
                        receiver = GatewayCrypto(TOKEN, PAIRING_ID, 'phone-1', private_key=phone_private,
                                                 peer_public_keys={'pc-1': pc_public})
                        self.assertEqual(client.send_window, 5)
                        relay = GatewayRelayConnection(client, "phone-1")
                        for number in range(12):
                            frame_type = 'codex_thread' if number in (4, 9) else 'codex_resource_chunk'
                            await relay.send(json.dumps({'type': frame_type, 'number': number}))
                        received = []
                        while len(received) < 12:
                            message = json.loads(await asyncio.wait_for(phone.recv(), timeout=4))
                            if message.get('type') != 'gateway_message':
                                continue
                            received.append(receiver.decrypt(message['payload'])['number'])
                            await phone.send(json.dumps({'type': 'gateway_ack', 'seq': message['seq']}))
                        self.assertEqual(received, list(range(12)))
                        for _ in range(100):
                            if not client.pending_sends:
                                break
                            await asyncio.sleep(0.01)
                        self.assertEqual(client.pending_sends, {})
                        self.assertTrue(any(name == 'gateway/wait' and seconds > 0
                                            for name, seconds in timings))
                finally:
                    await client.stop()
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                    server.close()
                    await server.wait_closed()
                    store.close()
        asyncio.run(exercise())

    async def _round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory) / "gateway.sqlite3")
            pc_private, pc_public = generate_device_identity()
            phone_private, phone_public = generate_device_identity()
            store.register_device(
                PAIRING_ID, "phone-1", "phone", 0, phone_public)
            phone_credential = store.issue_device_credential(
                PAIRING_ID, "phone-1", "phone")
            gateway = StarlyGateway({PAIRING_ID: _token_hash(TOKEN)}, store)
            server = await websockets.serve(gateway.handle, "127.0.0.1", 0)
            port = server.sockets[0].getsockname()[1]
            received: list[dict[str, object]] = []
            connected = asyncio.Event()
            client: GatewayBridgeClient

            async def handle(payload: dict[str, object], source_device_id: str) -> None:
                received.append(payload)
                relay = GatewayRelayConnection(client, source_device_id)
                await relay.send(json.dumps({
                    "type": "ack", "id": payload.get("id", ""), "message": "pong",
                }))

            def state(is_connected: bool, _message: str) -> None:
                if is_connected:
                    connected.set()

            client = GatewayBridgeClient(
                f"ws://127.0.0.1:{port}/ws", PAIRING_ID, "pc-1", TOKEN,
                handle, state, crypto=GatewayCrypto(
                    TOKEN, PAIRING_ID, "pc-1", private_key=pc_private),
                device_public_key=pc_public,
            )
            task = asyncio.create_task(client.run())
            try:
                await asyncio.wait_for(connected.wait(), timeout=2)
                async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as phone:
                    phone_crypto = GatewayCrypto(
                        TOKEN, PAIRING_ID, "phone-1", private_key=phone_private,
                        peer_public_keys={"pc-1": pc_public})
                    await phone.send(json.dumps({
                        "type": "gateway_auth", "role": "phone", "pairingId": PAIRING_ID,
                        "deviceId": "phone-1", "deviceCredential": phone_credential,
                        "devicePublicKey": phone_public,
                    }))
                    self.assertEqual(json.loads(await phone.recv())["type"], "gateway_ready")
                    await phone.send(json.dumps({
                        "type": "gateway_send", "clientMessageId": "probe",
                        "targetDeviceId": "pc-1",
                        "payload": phone_crypto.encrypt(
                            {"type": "ping", "id": "probe"}, "pc-1"),
                    }))
                    while True:
                        message = json.loads(await asyncio.wait_for(phone.recv(), timeout=2))
                        if message.get("type") == "gateway_message":
                            clear = phone_crypto.decrypt(message["payload"])
                            self.assertEqual(clear["message"], "pong")
                            break
                self.assertEqual(received[0]["type"], "ping")
                for _ in range(20):
                    if not client.pending_sends:
                        break
                    await asyncio.sleep(0.05)
                self.assertEqual(client.pending_sends, {})
            finally:
                await client.stop()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                server.close()
                await server.wait_closed()
                store.close()


if __name__ == "__main__":
    unittest.main()
