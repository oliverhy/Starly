from __future__ import annotations

import asyncio
import base64
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import websockets

from gateway.starly_gateway import ClientSession, GatewayStore, StarlyGateway, _token_hash


TOKEN = "test-token-with-at-least-thirty-two-characters"
PAIRING_ID = "test-pair"
BRIDGE_KEY = base64.b64encode(b"b" * 32).decode("ascii")
BRIDGE_KEY_2 = base64.b64encode(b"c" * 32).decode("ascii")
PHONE_KEY = base64.b64encode(b"p" * 32).decode("ascii")


class GatewayTests(unittest.TestCase):
    def test_legacy_store_upgrade_and_ordered_private_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pre-target.sqlite3"
            db = sqlite3.connect(path)
            try:
                db.executescript("""
                    CREATE TABLE messages (
                      pairing_id TEXT, seq INTEGER, source_device_id TEXT, target_role TEXT,
                      payload TEXT, created_at INTEGER, expires_at INTEGER, PRIMARY KEY(pairing_id,seq));
                    INSERT INTO messages VALUES('test-pair',1,'pc','phone','{}',1,4102444800);
                    CREATE TABLE pair_sequences(pairing_id TEXT PRIMARY KEY,next_seq INTEGER NOT NULL);
                    INSERT INTO pair_sequences VALUES('test-pair',2);
                """)
            finally:
                db.close()
            store = GatewayStore(path)
            try:
                for i, recipient in enumerate(("p2", "p1", "", "p1", "p2", "", "p1"), start=2):
                    self.assertEqual(store.enqueue(PAIRING_ID, "pc", "phone", {"i": i},
                                                   str(i), recipient), (i, True))
                store.connection.execute("UPDATE messages SET expires_at=0 WHERE seq=5")
                store.connection.commit()
                with mock.patch("gateway.starly_gateway.REPLAY_PAGE_ROWS", 2):
                    for recipient, expected in [("p1", [1, 3, 4, 7, 8]), ("p2", [1, 2, 4, 6, 7]),
                                                ("", [1, 4, 7]), ("other", [1, 4, 7])]:
                        actual = store.replay(PAIRING_ID, "phone", recipient, 0)
                        self.assertEqual([r["seq"] for r in actual], expected)
                self.assertEqual(store.enqueue(PAIRING_ID, "pc", "phone", {}, "8", "p1"), (8, False))
                self.assertEqual(store.enqueue(PAIRING_ID, "pc2", "phone", {}, "8", "p1"), (9, True))
            finally:
                store.close()

    def test_unrelated_phone_backlog_is_not_scanned_for_each_message(self):
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory) / "backlog.sqlite3")
            try:
                db = store.connection
                db.executemany(
                    """INSERT INTO messages(pairing_id,seq,source_device_id,client_message_id,
                       target_role,target_device_id,payload,created_at,expires_at)
                       VALUES('p',?,'pc',?,'phone',?,'{}',1,4102444800)""",
                    ((i, str(i), "here" if i == 5000 else "other") for i in range(1, 5001)))
                db.commit()
                ticks = []
                # Count SQLite work instead of relying on wall time or query-plan wording.
                db.set_progress_handler(lambda: ticks.append(1) or 0, 100)
                try:
                    self.assertEqual(store.enqueue("p", "pc", "phone", {}, "5000", "here"), (5000, False))
                    self.assertEqual([r["seq"] for r in store.replay("p", "phone", "here", 0)], [5000])
                finally:
                    db.set_progress_handler(None, 0)
                self.assertLess(len(ticks), 50)
            finally:
                store.close()

    def test_device_public_key_is_bound_and_revocable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory) / "gateway.sqlite3")
            try:
                store.register_device(PAIRING_ID, "pc-1", "bridge", 0, "public-key-1")
                store.register_device(PAIRING_ID, "pc-1", "bridge", 0, "public-key-1")
                with self.assertRaisesRegex(ValueError, "public key changed"):
                    store.register_device(PAIRING_ID, "pc-1", "bridge", 0, "public-key-2")
                self.assertTrue(store.rename_device(PAIRING_ID, "pc-1", "Office PC"))
                self.assertEqual(store.devices(PAIRING_ID, "bridge")[0]["displayName"],
                                 "Office PC")
                self.assertTrue(store.revoke_device(PAIRING_ID, "pc-1"))
                self.assertEqual(store.devices(PAIRING_ID, "bridge"), [])
                with self.assertRaisesRegex(ValueError, "revoked"):
                    store.register_device(PAIRING_ID, "pc-1", "bridge", 0, "public-key-1")
            finally:
                store.close()

    def test_short_lived_session_token_is_identity_bound(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory) / "gateway.sqlite3")
            try:
                gateway = StarlyGateway({PAIRING_ID: _token_hash(TOKEN)}, store)
                token = gateway._issue_session_token(PAIRING_ID, "pc-1", "bridge")
                self.assertTrue(gateway._validate_session_token(
                    token, PAIRING_ID, "pc-1", "bridge"))
                self.assertFalse(gateway._validate_session_token(
                    token, PAIRING_ID, "pc-2", "bridge"))
                self.assertFalse(gateway._validate_session_token(
                    token, PAIRING_ID, "pc-1", "phone"))
            finally:
                store.close()

    def test_device_credentials_are_identity_bound_and_revoked(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory) / "gateway.sqlite3")
            try:
                store.register_device(PAIRING_ID, "phone-1", "phone", 0, "public-key")
                credential = store.issue_device_credential(PAIRING_ID, "phone-1", "phone")
                self.assertTrue(store.validate_device_credential(
                    PAIRING_ID, "phone-1", "phone", credential))
                self.assertFalse(store.validate_device_credential(
                    PAIRING_ID, "phone-2", "phone", credential))
                store.revoke_device(PAIRING_ID, "phone-1")
                self.assertFalse(store.validate_device_credential(
                    PAIRING_ID, "phone-1", "phone", credential))
            finally:
                store.close()

    def test_session_login_does_not_rotate_an_existing_device_credential(self) -> None:
        asyncio.run(self._session_credential_reconnect())

    async def _session_credential_reconnect(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory) / "gateway.sqlite3")
            try:
                gateway = StarlyGateway({PAIRING_ID: _token_hash(TOKEN)}, store)
                store.register_device(PAIRING_ID, "phone-1", "phone", 0, PHONE_KEY)
                credential = store.issue_device_credential(PAIRING_ID, "phone-1", "phone")
                store.register_device(PAIRING_ID, "phone-legacy", "phone", 0, PHONE_KEY)
                async with websockets.serve(gateway.handle, "127.0.0.1", 0) as listener:
                    port = listener.sockets[0].getsockname()[1]

                    async def login(device_id: str, **auth: str) -> dict:
                        async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as client:
                            await client.send(json.dumps({
                                "type": "gateway_auth", "role": "phone", "pairingId": PAIRING_ID,
                                "deviceId": device_id, "devicePublicKey": PHONE_KEY, **auth,
                            }))
                            ready = json.loads(await asyncio.wait_for(client.recv(), 2))
                            self.assertEqual(ready["type"], "gateway_ready")
                            return ready

                    session = gateway._issue_session_token(PAIRING_ID, "phone-1", "phone")
                    for _ in range(2):
                        ready = await login("phone-1", sessionToken=session)
                        self.assertEqual(ready["deviceCredential"], "")
                        self.assertTrue(store.validate_device_credential(
                            PAIRING_ID, "phone-1", "phone", credential))
                        session = ready["sessionToken"]
                    # The paired phone can still log in when a short-lived
                    # session was invalidated, e.g. by a server restart.
                    ready = await login("phone-1", sessionToken="invalid", deviceCredential=credential)
                    self.assertEqual(ready["deviceCredential"], "")

                    legacy_session = gateway._issue_session_token(PAIRING_ID, "phone-legacy", "phone")
                    migrated = await login("phone-legacy", sessionToken=legacy_session)
                    new_credential = migrated["deviceCredential"]
                    self.assertGreaterEqual(len(new_credential), 32)
                    self.assertEqual((await login("phone-legacy", sessionToken=migrated["sessionToken"]))[
                        "deviceCredential"], "")
                    self.assertTrue(store.validate_device_credential(
                        PAIRING_ID, "phone-legacy", "phone", new_credential))

                    store.revoke_device(PAIRING_ID, "phone-1")
                    with self.assertRaises(websockets.ConnectionClosed) as rejected:
                        await login("phone-1", sessionToken=ready["sessionToken"], deviceCredential=credential)
                    self.assertEqual(rejected.exception.rcvd.code, 4003)
            finally:
                store.close()

    def test_store_assigns_monotonic_sequence_and_replays(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory) / "gateway.sqlite3")
            try:
                first, _ = store.enqueue(PAIRING_ID, "phone-1", "bridge", {"type": "ping"})
                second, _ = store.enqueue(PAIRING_ID, "phone-1", "bridge", {"type": "input"})
                self.assertEqual((first, second), (1, 2))
                replay = store.replay(PAIRING_ID, "bridge", "pc-1", 1)
                self.assertEqual([item["seq"] for item in replay], [2])
                self.assertEqual(replay[0]["payload"]["type"], "input")
                duplicate, created = store.enqueue(
                    PAIRING_ID, "phone-1", "bridge", {"type": "e2ee"}, "same-id")
                repeated, repeated_created = store.enqueue(
                    PAIRING_ID, "phone-1", "bridge", {"type": "e2ee"}, "same-id")
                self.assertEqual(duplicate, repeated)
                self.assertTrue(created)
                self.assertFalse(repeated_created)
            finally:
                store.close()

    def test_replay_decodes_on_demand_and_stops_at_the_handshake_boundary(self) -> None:
        async def exercise(store):
            gateway = StarlyGateway({}, store)
            store.register_device(PAIRING_ID, "pc", "bridge", 0, BRIDGE_KEY)
            session = ClientSession(None, PAIRING_ID, "m", "phone", 2, PHONE_KEY)
            for i in range(1, 201):
                target = "elsewhere" if i % 7 == 0 else ("m" if i % 2 else "")
                data = "a" * (600_000 if i in (4, 5) else 32)
                store.enqueue(PAIRING_ID, "pc", "phone", {"i": i, "data": data}, target_device_id=target)
            seen = []
            decoded_at_first_send = []

            async def send(_connection, message):
                seq = message["seq"]
                self.assertEqual(seq, message["payload"]["i"])
                if not seen:
                    decoded_at_first_send.append(decode.call_count)
                    late, _ = store.enqueue(PAIRING_ID, "pc", "phone", {"i": 201}, target_device_id="m")
                    self.assertEqual(late, 201)
                    store.connection.execute("UPDATE messages SET expires_at=0 WHERE seq=150")
                    store.connection.commit()
                seen.append(seq)

            gateway._send_json = send
            with mock.patch("gateway.starly_gateway.json.loads", wraps=json.loads) as decode:
                await gateway._replay(session)
            self.assertEqual(decoded_at_first_send, [1], "first send must not decode the entire backlog")
            self.assertEqual(seen, [i for i in range(3, 201) if i % 7 and i != 150])
            self.assertEqual(session.delivered_seq, 200)
            # The new arrival belongs to the live path, which can run after
            # the handshake lock is released. The previous tail is suppressed.
            session.live = True
            for seq in (200, 201):
                await gateway._deliver(session, {"type": "gateway_message", "seq": seq, "payload": {"i": seq}})
            self.assertEqual(seen[-2:], [200, 201])

        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory) / "paged.sqlite3")
            try:
                asyncio.run(exercise(store))
            finally:
                store.close()

    def test_gateway_routes_and_replays_messages(self) -> None:
        asyncio.run(self._route_and_replay())

    def test_gateway_routes_to_selected_bridge_only(self) -> None:
        asyncio.run(self._route_to_selected_bridge_only())

    def test_slow_sender_receipt_does_not_reorder_delivery(self) -> None:
        asyncio.run(self._overlapping_senders())

    def test_slow_phone_spills_in_order_without_blocking_other_phone(self):
        async def run():
            store = GatewayStore(Path(":memory:"))
            gateway = StarlyGateway({}, store)
            gate, fast = asyncio.Event(), asyncio.Event()
            received = {"slow": [], "fast": []}
            async def send(peer, frame):
                if frame["type"] != "gateway_message":
                    return
                if peer == "slow":
                    await gate.wait()
                received[peer].append(frame["seq"])
                if peer == "fast":
                    fast.set()
            gateway._send_json = send
            sender = ClientSession("pc", PAIRING_ID, "pc", "bridge", 0, BRIDGE_KEY)
            store.register_device(PAIRING_ID, "pc", "bridge", 0, BRIDGE_KEY)
            for name in received:
                store.register_device(PAIRING_ID, name, "phone", 0, PHONE_KEY)
                gateway.sessions.add(ClientSession(name, PAIRING_ID, name, "phone", 0, PHONE_KEY, live=True))
            try:
                for i in range(9):
                    await asyncio.wait_for(gateway._handle_message(sender, json.dumps({
                        "type": "gateway_send", "clientMessageId": str(i),
                        "targetDeviceId": "fast" if i == 4 else "slow",
                        "payload": {"type": "e2ee", "id": i}})), 1)
                await asyncio.wait_for(fast.wait(), 1)
                self.assertEqual(received, {"slow": [], "fast": [5]})
                gate.set()
                await asyncio.wait_for(asyncio.gather(*(t.sender for t in gateway.sessions if t.sender)), 1)
                self.assertEqual(received["slow"], [1, 2, 3, 4, 6, 7, 8, 9])
            finally:
                gate.set()
                store.close()
        asyncio.run(run())

    async def _overlapping_senders(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory) / "senders.sqlite3")
            gateway = StarlyGateway({PAIRING_ID: _token_hash(TOKEN)}, store)
            slow, release = asyncio.Event(), asyncio.Event()
            received = []

            async def send(connection, frame):
                if frame["type"] == "gateway_accepted" and frame["seq"] == 1:
                    slow.set()
                    await asyncio.wait_for(release.wait(), 2)
                if frame["type"] == "gateway_message":
                    received.append(frame["seq"])

            gateway._send_json = send
            target = ClientSession(None, PAIRING_ID, "pc", "bridge", 0, BRIDGE_KEY)
            target.live = True
            gateway.sessions.add(target)
            store.register_device(PAIRING_ID, "pc", "bridge", 0, BRIDGE_KEY)

            async def forward(name):
                source = ClientSession(None, PAIRING_ID, name, "phone", 0, PHONE_KEY)
                store.register_device(PAIRING_ID, name, "phone", 0, PHONE_KEY)
                await gateway._handle_message(source, json.dumps({
                    "type": "gateway_send", "clientMessageId": name, "targetDeviceId": "pc",
                    "payload": {"type": "e2ee", "id": name},
                }))

            first = asyncio.create_task(forward("phone-1"))
            try:
                await asyncio.wait_for(slow.wait(), 1)
                await asyncio.wait_for(forward("phone-2"), 1)
                self.assertEqual(received, [1, 2])
            finally:
                release.set()
                await first
                store.close()

    def test_live_frames_wait_for_ready_and_replay(self) -> None:
        for stage in ("ready", "replay"):
            with self.subTest(stage=stage):
                asyncio.run(self._join_during_delivery(stage))

    async def _join_during_delivery(self, stage: str) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory) / "handover.sqlite3")
            gateway = StarlyGateway({PAIRING_ID: _token_hash(TOKEN)}, store)
            paused, resume, attempted = asyncio.Event(), asyncio.Event(), asyncio.Event()
            original = gateway._send_json

            async def slow_send(connection, frame):
                if (stage == "ready" and frame["type"] == "gateway_ready" and frame["deviceId"] == "phone") or (
                        stage == "replay" and frame.get("replayed") and frame["seq"] == 1):
                    paused.set()
                    await asyncio.wait_for(resume.wait(), 3)
                if frame["type"] == "gateway_message" and not frame.get("replayed"):
                    attempted.set()
                await original(connection, frame)

            gateway._send_json = slow_send

            def auth(role, key):
                store.register_device(PAIRING_ID, role, role, 0, key)
                return json.dumps({"type": "gateway_auth", "role": role, "deviceId": role,
                                   "pairingId": PAIRING_ID, "devicePublicKey": key,
                                   "deviceCredential": store.issue_device_credential(PAIRING_ID, role, role)})

            async def read(client):
                return json.loads(await asyncio.wait_for(client.recv(), 2))

            try:
                bridge_auth, phone_auth = auth("bridge", BRIDGE_KEY), auth("phone", PHONE_KEY)
                store.enqueue(PAIRING_ID, "bridge", "phone", {"type": "e2ee", "id": "history"}, "old", "phone")
                async with websockets.serve(gateway.handle, "127.0.0.1", 0) as server:
                    uri = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/ws"
                    async with websockets.connect(uri) as bridge, websockets.connect(uri) as phone:
                        await bridge.send(bridge_auth)
                        self.assertEqual((await read(bridge))["type"], "gateway_ready")
                        await phone.send(phone_auth)
                        await asyncio.wait_for(paused.wait(), 2)
                        try:
                            await bridge.send(json.dumps({"type": "gateway_send", "clientMessageId": "new",
                                                          "payload": {"type": "e2ee", "id": "live"}}))
                            receipt = await read(bridge)
                            if receipt["type"] == "gateway_presence":
                                receipt = await read(bridge)
                            self.assertEqual(receipt["seq"], 2)
                            try:
                                await asyncio.wait_for(attempted.wait(), 0.1)
                            except asyncio.TimeoutError:
                                pass
                        finally:
                            resume.set()
                        self.assertEqual((await read(phone))["type"], "gateway_ready")
                        delivered = [await read(phone), await read(phone)]
                        self.assertEqual([row["seq"] for row in delivered], [1, 2])
                        await phone.send('{"type":"gateway_ping"}')
                        self.assertEqual((await read(phone))["type"], "gateway_pong", "no replay/live duplicate")
            finally:
                store.close()

    def test_presence_survives_an_overlapping_reconnect_and_rejected_socket(self) -> None:
        for role in ("phone", "bridge"):
            with self.subTest(role=role):
                asyncio.run(self._overlapping_reconnect(role))

    async def _overlapping_reconnect(self, role: str) -> None:
        # A new websocket may be authenticated while the previous one is
        # still closing. Presence is about the device, not the socket.
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory) / "overlap.sqlite3")
            credentials = {}
            for kind, key in (("phone", PHONE_KEY), ("bridge", BRIDGE_KEY)):
                name = kind + "-1"
                store.register_device(PAIRING_ID, name, kind, 0, key)
                credentials[kind] = json.dumps({
                    "type": "gateway_auth", "protocol": 1, "role": kind, "pairingId": PAIRING_ID,
                    "deviceId": name, "devicePublicKey": key,
                    "deviceCredential": store.issue_device_credential(PAIRING_ID, name, kind),
                })
            gateway = StarlyGateway({PAIRING_ID: _token_hash(TOKEN)}, store)
            finished = asyncio.Queue()

            async def handle(connection):
                try:
                    await gateway.handle(connection)
                finally:
                    finished.put_nowait(True)

            async def read(socket):
                return json.loads(await asyncio.wait_for(socket.recv(), 2))

            async def login(socket, kind):
                await socket.send(credentials[kind])
                self.assertEqual((await read(socket))["type"], "gateway_ready")

            async def still_online(peer):
                await asyncio.wait_for(finished.get(), 2)
                await peer.send('{"type":"gateway_ping"}')
                message = await read(peer)
                self.assertEqual(message["type"], "gateway_pong", message)

            try:
                async with websockets.serve(handle, "127.0.0.1", 0) as server:
                    uri = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/ws"
                    async with websockets.connect(uri) as peer, websockets.connect(uri) as old, \
                            websockets.connect(uri) as current:
                        await login(peer, "phone" if role == "bridge" else "bridge")
                        for socket in (old, current):
                            await login(socket, role)
                            self.assertIs((await read(peer))["online"], True)
                        async with websockets.connect(uri) as extra:
                            await extra.send(credentials[role])
                            await asyncio.wait_for(extra.wait_closed(), 2)
                            self.assertEqual(extra.close_code, 4008)
                        await still_online(peer)
                        await old.close()
                        await still_online(peer)
                        await current.close()
                        closed = await read(peer)
                        self.assertEqual(closed["deviceId"], role + "-1")
                        self.assertIs(closed["online"], False)
            finally:
                store.close()

    def test_public_pairing_requires_bridge_approval_and_issues_device_credential(self) -> None:
        asyncio.run(self._public_pairing())

    def test_independent_pairing_requires_both_upgraded_clients(self) -> None:
        asyncio.run(self._independent_public_pairing())

    def test_lan_invitation_requires_secret_bound_key_and_bridge_approval(self) -> None:
        asyncio.run(self._independent_public_pairing(lan_invite=True))

    async def _independent_public_pairing(self, lan_invite: bool = False) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory) / "gateway.sqlite3")
            gateway = StarlyGateway({PAIRING_ID: _token_hash(TOKEN)}, store)
            server = await websockets.serve(gateway.handle, "127.0.0.1", 0)
            port = server.sockets[0].getsockname()[1]
            try:
                async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as bridge:
                    await bridge.send(json.dumps({"type": "gateway_auth", "role": "bridge",
                        "pairingId": PAIRING_ID, "deviceId": "pc-1", "token": TOKEN,
                        "devicePublicKey": BRIDGE_KEY}))
                    self.assertEqual(json.loads(await bridge.recv())["type"], "gateway_ready")
                    create = {"type": "gateway_pairing_create", "pairingProtocol": 2}
                    phone_key = PHONE_KEY
                    if lan_invite:
                        phone_key = base64.b64encode(b"p" * 44).decode("ascii")
                        create.update(lanRequestId="a" * 32, lanPublicKey=phone_key)
                    await bridge.send(json.dumps(create))
                    created = json.loads(await bridge.recv())
                    self.assertEqual(created["pairingProtocol"], 2)
                    if lan_invite:
                        self.assertEqual(created["lanRequestId"], "a" * 32)
                        for fields in (
                            {"code": created["code"], "devicePublicKey": phone_key},
                            {"sessionId": created["sessionId"], "secret": created["secret"],
                             "devicePublicKey": PHONE_KEY},
                        ):
                            async with websockets.connect(f"ws://127.0.0.1:{port}/ws?pair=1") as denied:
                                await denied.send(json.dumps({"type": "gateway_pairing_join",
                                    "pairingProtocol": 2, "deviceId": "other-device", **fields}))
                                self.assertEqual(json.loads(await denied.recv())["type"],
                                                 "gateway_pairing_error")
                    async with websockets.connect(f"ws://127.0.0.1:{port}/ws?pair=1") as old:
                        await old.send(json.dumps({"type": "gateway_pairing_join",
                            "sessionId": created["sessionId"], "secret": created["secret"],
                            "deviceId": "phone-old", "devicePublicKey": PHONE_KEY}))
                        self.assertEqual(json.loads(await old.recv())["type"], "gateway_pairing_error")
                    async with websockets.connect(f"ws://127.0.0.1:{port}/ws?pair=1") as phone:
                        await phone.send(json.dumps({"type": "gateway_pairing_join",
                            "pairingProtocol": 2, "sessionId": created["sessionId"],
                            "secret": created["secret"], "deviceId": "phone-new",
                            "devicePublicKey": phone_key}))
                        waiting = json.loads(await phone.recv())
                        request = json.loads(await bridge.recv())
                        self.assertEqual(waiting["pairingProtocol"], 2)
                        self.assertEqual(waiting["targetPublicKey"], BRIDGE_KEY)
                        self.assertEqual(waiting["pairingId"], PAIRING_ID)
                        self.assertEqual(request["phonePublicKey"], phone_key)
                        await bridge.send(json.dumps({"type": "gateway_pairing_decision",
                            "requestId": request["requestId"], "approved": True}))
                        self.assertEqual(json.loads(await bridge.recv())["type"], "gateway_error")
                        await bridge.send(json.dumps({"type": "gateway_pairing_decision",
                            "requestId": request["requestId"], "approved": True,
                            "verificationProtocol": 2}))
                        complete = json.loads(await phone.recv())
                        self.assertEqual(complete["pairingProtocol"], 2)
                        self.assertEqual(complete["targetPublicKey"], BRIDGE_KEY)
                        self.assertEqual(json.loads(await bridge.recv())["type"],
                                         "gateway_pairing_approved")
            finally:
                server.close()
                await server.wait_closed()
                store.close()

    def test_bootstrap_token_cannot_enroll_a_phone_or_be_reused(self) -> None:
        asyncio.run(self._bootstrap_token_is_one_time())

    async def _route_to_selected_bridge_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory) / "gateway.sqlite3")
            store.register_device(PAIRING_ID, "pc-1", "bridge", 0, BRIDGE_KEY)
            store.register_device(PAIRING_ID, "pc-2", "bridge", 0, BRIDGE_KEY_2)
            store.register_device(PAIRING_ID, "phone-1", "phone", 0, PHONE_KEY)
            pc1_credential = store.issue_device_credential(PAIRING_ID, "pc-1", "bridge")
            pc2_credential = store.issue_device_credential(PAIRING_ID, "pc-2", "bridge")
            phone_credential = store.issue_device_credential(PAIRING_ID, "phone-1", "phone")
            gateway = StarlyGateway({PAIRING_ID: _token_hash(TOKEN)}, store)
            server = await websockets.serve(gateway.handle, "127.0.0.1", 0)
            port = server.sockets[0].getsockname()[1]
            try:
                async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as pc1, \
                        websockets.connect(f"ws://127.0.0.1:{port}/ws") as pc2, \
                        websockets.connect(f"ws://127.0.0.1:{port}/ws") as phone:
                    for connection, device_id in ((pc1, "pc-1"), (pc2, "pc-2")):
                        credential = pc2_credential if device_id == "pc-2" else pc1_credential
                        await connection.send(json.dumps({
                            "type": "gateway_auth", "protocol": 1, "role": "bridge",
                            "pairingId": PAIRING_ID, "deviceId": device_id,
                            "deviceCredential": credential,
                            "devicePublicKey": (BRIDGE_KEY_2 if device_id == "pc-2"
                                                else BRIDGE_KEY),
                        }))
                        self.assertEqual(json.loads(await connection.recv())["type"],
                                         "gateway_ready")
                    await phone.send(json.dumps({
                        "type": "gateway_auth", "protocol": 1, "role": "phone",
                        "pairingId": PAIRING_ID, "deviceId": "phone-1",
                        "deviceCredential": phone_credential,
                        "devicePublicKey": PHONE_KEY,
                    }))
                    ready = json.loads(await phone.recv())
                    self.assertEqual({item["deviceId"] for item in ready["knownPeerDevices"]},
                                     {"pc-1", "pc-2"})
                    self.assertEqual(json.loads(await pc1.recv())["type"], "gateway_presence")
                    self.assertEqual(json.loads(await pc2.recv())["type"], "gateway_presence")

                    await phone.send(json.dumps({
                        "type": "gateway_send", "clientMessageId": "targeted-1",
                        "targetDeviceId": "pc-2",
                        "payload": {"type": "e2ee", "id": "only-pc-2"},
                    }))
                    self.assertEqual(json.loads(await phone.recv())["type"], "gateway_accepted")
                    delivered = json.loads(await asyncio.wait_for(pc2.recv(), timeout=1))
                    self.assertEqual(delivered["payload"]["id"], "only-pc-2")
                    with self.assertRaises(asyncio.TimeoutError):
                        await asyncio.wait_for(pc1.recv(), timeout=0.1)

                self.assertEqual(store.replay(PAIRING_ID, "bridge", "pc-1", 0), [])
                replayed = store.replay(PAIRING_ID, "bridge", "pc-2", 0)
                self.assertEqual([item["payload"]["id"] for item in replayed],
                                 ["only-pc-2"])
            finally:
                server.close()
                await server.wait_closed()
                store.close()

    async def _public_pairing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory) / "gateway.sqlite3")
            gateway = StarlyGateway({PAIRING_ID: _token_hash(TOKEN)}, store)
            server = await websockets.serve(gateway.handle, "127.0.0.1", 0)
            port = server.sockets[0].getsockname()[1]
            public_key = PHONE_KEY
            try:
                async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as bridge:
                    await bridge.send(json.dumps({
                        "type": "gateway_auth", "protocol": 1, "role": "bridge",
                        "pairingId": PAIRING_ID, "deviceId": "pc-1", "token": TOKEN,
                        "devicePublicKey": BRIDGE_KEY,
                    }))
                    self.assertEqual(json.loads(await bridge.recv())["type"], "gateway_ready")
                    await bridge.send(json.dumps({"type": "gateway_pairing_create"}))
                    created = json.loads(await bridge.recv())
                    self.assertEqual(created["type"], "gateway_pairing_created")
                    self.assertRegex(created["code"], r"^[0-9A-Z]{4}-[0-9A-Z]{4}$")

                    async with websockets.connect(
                            f"ws://127.0.0.1:{port}/ws?pair=1") as pairing_phone:
                        await pairing_phone.send(json.dumps({
                            "type": "gateway_pairing_join",
                            "sessionId": created["sessionId"], "secret": created["secret"],
                            "deviceId": "phone-public", "devicePublicKey": public_key,
                            "displayName": "Test Phone",
                        }))
                        waiting = json.loads(await pairing_phone.recv())
                        request = json.loads(await bridge.recv())
                        self.assertEqual(waiting["type"], "gateway_pairing_waiting")
                        self.assertEqual(request["type"], "gateway_pairing_request")
                        self.assertEqual(waiting["verificationCode"],
                                         request["verificationCode"])
                        await bridge.send(json.dumps({
                            "type": "gateway_pairing_decision",
                            "requestId": request["requestId"], "approved": True,
                        }))
                        complete = json.loads(await pairing_phone.recv())
                        self.assertEqual(complete["type"], "gateway_pairing_complete")
                        credential = complete["deviceCredential"]
                        self.assertGreaterEqual(len(credential), 32)
                        self.assertEqual(json.loads(await bridge.recv())["type"],
                                         "gateway_pairing_approved")

                    async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as phone:
                        await phone.send(json.dumps({
                            "type": "gateway_auth", "protocol": 1, "role": "phone",
                            "pairingId": PAIRING_ID, "deviceId": "phone-public",
                            "deviceCredential": credential, "devicePublicKey": public_key,
                        }))
                        ready = json.loads(await phone.recv())
                        self.assertEqual(ready["type"], "gateway_ready")
                        self.assertEqual(ready["deviceCredential"], "")
            finally:
                server.close()
                await server.wait_closed()
                store.close()

    async def _route_and_replay(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory) / "gateway.sqlite3")
            store.register_device(PAIRING_ID, "phone-1", "phone", 0, PHONE_KEY)
            phone_credential = store.issue_device_credential(
                PAIRING_ID, "phone-1", "phone")
            gateway = StarlyGateway({PAIRING_ID: _token_hash(TOKEN)}, store)
            server = await websockets.serve(gateway.handle, "127.0.0.1", 0)
            port = server.sockets[0].getsockname()[1]
            try:
                async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as bridge, \
                        websockets.connect(f"ws://127.0.0.1:{port}/ws") as phone:
                    await bridge.send(json.dumps({
                        "type": "gateway_auth", "protocol": 1, "role": "bridge",
                        "pairingId": PAIRING_ID, "deviceId": "pc-1", "token": TOKEN,
                        "devicePublicKey": BRIDGE_KEY,
                    }))
                    bridge_ready = json.loads(await bridge.recv())
                    self.assertEqual(bridge_ready["type"], "gateway_ready")
                    bridge_credential = bridge_ready["deviceCredential"]
                    await phone.send(json.dumps({
                        "type": "gateway_auth", "protocol": 1, "role": "phone",
                        "pairingId": PAIRING_ID, "deviceId": "phone-1",
                        "deviceCredential": phone_credential,
                        "devicePublicKey": PHONE_KEY,
                    }))
                    phone_ready = json.loads(await phone.recv())
                    self.assertEqual(phone_ready["type"], "gateway_ready")
                    self.assertTrue(phone_ready["peerOnline"])
                    presence = json.loads(await bridge.recv())
                    self.assertEqual(presence["type"], "gateway_presence")
                    await phone.send(json.dumps({
                        "type": "gateway_send", "clientMessageId": "m-1",
                        "payload": {"type": "e2ee", "id": "probe"},
                    }))
                    accepted = json.loads(await phone.recv())
                    self.assertEqual(accepted["type"], "gateway_accepted")
                    delivered = json.loads(await bridge.recv())
                    self.assertEqual(delivered["type"], "gateway_message")
                    self.assertEqual(delivered["payload"]["id"], "probe")
                    delivered_seq = delivered["seq"]
                    await phone.send(json.dumps({
                        "type": "gateway_send", "clientMessageId": "m-1",
                        "payload": {"type": "e2ee", "id": "probe"},
                    }))
                    duplicate = json.loads(await phone.recv())
                    self.assertEqual(duplicate["type"], "gateway_accepted")
                    self.assertTrue(duplicate["duplicate"])
                    self.assertEqual(duplicate["seq"], delivered_seq)
                    with self.assertRaises(asyncio.TimeoutError):
                        await asyncio.wait_for(bridge.recv(), timeout=0.1)
                async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as bridge_again:
                    await bridge_again.send(json.dumps({
                        "type": "gateway_auth", "protocol": 1, "role": "bridge",
                        "pairingId": PAIRING_ID, "deviceId": "pc-1",
                        "deviceCredential": bridge_credential,
                        "devicePublicKey": BRIDGE_KEY,
                        "lastReceivedSeq": 0,
                    }))
                    self.assertEqual(json.loads(await bridge_again.recv())["type"], "gateway_ready")
                    replayed = json.loads(await bridge_again.recv())
                    self.assertEqual(replayed["seq"], delivered_seq)
                    self.assertTrue(replayed["replayed"])
            finally:
                server.close()
                await server.wait_closed()
                store.close()

    async def _bootstrap_token_is_one_time(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory) / "gateway.sqlite3")
            gateway = StarlyGateway({PAIRING_ID: _token_hash(TOKEN)}, store)
            server = await websockets.serve(gateway.handle, "127.0.0.1", 0)
            port = server.sockets[0].getsockname()[1]
            try:
                async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as phone:
                    await phone.send(json.dumps({
                        "type": "gateway_auth", "protocol": 1, "role": "phone",
                        "pairingId": PAIRING_ID, "deviceId": "stolen-phone",
                        "token": TOKEN, "devicePublicKey": PHONE_KEY,
                    }))
                    with self.assertRaises(websockets.ConnectionClosed):
                        await phone.recv()

                async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as bridge:
                    await bridge.send(json.dumps({
                        "type": "gateway_auth", "protocol": 1, "role": "bridge",
                        "pairingId": PAIRING_ID, "deviceId": "pc-1",
                        "token": TOKEN, "devicePublicKey": BRIDGE_KEY,
                    }))
                    ready = json.loads(await bridge.recv())
                    self.assertGreaterEqual(len(ready["deviceCredential"]), 32)

                async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as attacker:
                    await attacker.send(json.dumps({
                        "type": "gateway_auth", "protocol": 1, "role": "bridge",
                        "pairingId": PAIRING_ID, "deviceId": "attacker-pc",
                        "token": TOKEN, "devicePublicKey": BRIDGE_KEY_2,
                    }))
                    with self.assertRaises(websockets.ConnectionClosed):
                        await attacker.recv()
                self.assertTrue(store.revoke_device(PAIRING_ID, "pc-1"))
                async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as attacker_again:
                    await attacker_again.send(json.dumps({
                        "type": "gateway_auth", "protocol": 1, "role": "bridge",
                        "pairingId": PAIRING_ID, "deviceId": "attacker-after-revoke",
                        "token": TOKEN, "devicePublicKey": BRIDGE_KEY_2,
                    }))
                    with self.assertRaises(websockets.ConnectionClosed):
                        await attacker_again.recv()
            finally:
                server.close()
                await server.wait_closed()
                store.close()


if __name__ == "__main__":
    unittest.main()
