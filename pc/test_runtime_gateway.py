"""Mutual device credentials over local TLS, with the real gateway and disposable state."""
from __future__ import annotations

import asyncio
import datetime as dt
import ipaddress
import json
import secrets
import ssl
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import websockets
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from gateway.starly_gateway import GatewayStore, StarlyGateway, _token_hash
from pc import bridge_runtime as rust
from pc.gateway_client import GatewayBridgeClient
from pc.gateway_crypto import GatewayCrypto, generate_device_identity


def local_tls(root):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "offline.test")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().issuer_name(subject).subject_name(subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                           critical=False).sign(key, hashes.SHA256()))
    path = root / "local.pem"
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(path)
    path.unlink()
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client.load_verify_locations(cadata=cert.public_bytes(serialization.Encoding.PEM).decode())
    return server, client


class GatewayRoundtrip(unittest.IsolatedAsyncioTestCase):
    async def test_reconnect_private_delivery_and_response_with_tls(self):
        for compression in (None, "deflate"):
            with self.subTest(compression=compression), tempfile.TemporaryDirectory() as d:
                async with asyncio.timeout(24):
                    await self.run_pair(Path(d), compression)

    async def run_pair(self, root, compression):
        initial = rust.metrics.copy()
        token = secrets.token_urlsafe(42)
        pc_sk, pc_pub = generate_device_identity()
        mobile_sk, mobile_pub = generate_device_identity()
        store = GatewayStore(root / "local.sqlite3")
        server_ssl, client_ssl = local_tls(root)
        try:
            store.register_device("pair", "pc", "bridge", 0, pc_pub)
            store.register_device("pair", "phone", "phone", 0, mobile_pub)
            desktop_id = store.issue_device_credential("pair", "pc", "bridge")
            phone_id = store.issue_device_credential("pair", "phone", "phone")
            relay = StarlyGateway({"pair": _token_hash(token)}, store)
            sent = []
            desktop = GatewayCrypto(token, "pair", "pc", private_key=pc_sk,
                                    peer_public_keys={"phone": mobile_pub}, allow_new_peer_keys=False,
                                    send_counter_handler=sent.append)
            mobile = GatewayCrypto(token, "pair", "phone", private_key=mobile_sk,
                                   peer_public_keys={"pc": pc_pub}, allow_new_peer_keys=False)
            deliveries = []

            async def receive(packet, source):
                deliveries.append((packet, source))

            async with websockets.serve(relay.handle, "127.0.0.1", 0, ssl=server_ssl,
                                        compression=compression) as server:
                uri = f"wss://127.0.0.1:{server.sockets[0].getsockname()[1]}/ws"
                connect = websockets.connect

                def local(url, **kw):
                    self.assertEqual(uri, url)
                    return connect(uri, proxy=None, ssl=client_ssl, **kw)

                async with local(uri) as phone:
                    await phone.send(json.dumps({"type": "gateway_auth", "role": "phone",
                                                 "pairingId": "pair", "deviceId": "phone",
                                                 "deviceCredential": phone_id, "devicePublicKey": mobile_pub}))
                    self.assertEqual(json.loads(await phone.recv())["type"], "gateway_ready")

                    async def take(kind):
                        for _ in range(16):
                            wire = json.loads(await phone.recv())
                            if wire["type"] == kind:
                                return wire
                        self.fail("missing " + kind)

                    last_seq = 0
                    for i in range(2):
                        # Both requests arrive while the desktop link is down.
                        request = {"type": "codex_queue_snapshot_request", "id": f"read-{i}"}
                        await phone.send(json.dumps({"type": "gateway_send", "targetDeviceId": "pc",
                                                    "clientMessageId": f"req-{i}",
                                                    "payload": mobile.encrypt(request, "pc")}))
                        self.assertEqual((await take("gateway_accepted"))["clientMessageId"], f"req-{i}")
                        online = asyncio.Event()
                        bridge = GatewayBridgeClient(
                            uri, "pair", "pc", token, receive, lambda ok, _: online.set() if ok else None,
                            last_received_seq=last_seq, crypto=desktop,
                            device_public_key=pc_pub, device_credential=desktop_id)
                        with mock.patch.object(websockets, "connect", local):
                            task = asyncio.create_task(bridge.run())
                            try:
                                await online.wait()
                                while bridge.last_received_seq <= last_seq:
                                    await asyncio.sleep(.005)
                                last_seq = bridge.last_received_seq
                                self.assertEqual(deliveries[-1], (request, "phone"))
                                self.assertEqual(len(deliveries), i + 1)
                                reply = {"type":"codex_queue_snapshot", "id":request["id"], "text":"中文☀" * 25000}
                                await bridge.send_payload(reply, f"res-{i}", "phone")
                                message = await take("gateway_message")
                                self.assertEqual(mobile.decrypt(message["payload"], expected_sender="pc"), reply)
                                await phone.send(json.dumps({"type":"gateway_ack", "seq":message["seq"]}))
                                while bridge.pending_sends:
                                    await asyncio.sleep(.005)
                            finally:
                                await bridge.stop()
                                task.cancel()
                                await asyncio.gather(task, return_exceptions=True)
                    self.assertEqual(sent, [1, 2])
                    if rust.core is not None:
                        self.assertEqual(rust.metrics["relay_wire"] - initial["relay_wire"], 2)
                        key = "ws_compatible" if compression else "ws_client"
                        self.assertEqual(rust.metrics[key] - initial[key], 2)
        finally:
            store.close()
