from __future__ import annotations

import asyncio
import base64
import importlib.util
import json
import os
import queue
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from pc.gateway_client import GatewayBridgeClient
from pc.gateway_crypto import GatewayCrypto, generate_device_identity
from pc.starly_bridge import BridgeServer
from pc.sync_runtime import ReadDispatcher
from gateway.starly_gateway import GatewayStore, StarlyGateway, _token_hash


@unittest.skipUnless(importlib.util.find_spec('aiortc'), 'aiortc is not installed')
class WebRtcBridgeIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_verified_signaling_and_chunked_read_without_mutation(self) -> None:
        import websockets
        from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

        token = 'synthetic-pairing-token-with-at-least-32-chars'
        pc_private, pc_public = generate_device_identity()
        phone_private, phone_public = generate_device_identity()
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            store = GatewayStore(folder / 'gateway.sqlite3')
            store.register_device('pair', 'pc', 'bridge', 0, pc_public)
            store.register_device('pair', 'phone', 'phone', 0, phone_public)
            pc_credential = store.issue_device_credential('pair', 'pc', 'bridge')
            phone_credential = store.issue_device_credential('pair', 'phone', 'phone')
            gateway = StarlyGateway({'pair': _token_hash(token)}, store)
            listener = await websockets.serve(gateway.handle, '127.0.0.1', 0)
            port = listener.sockets[0].getsockname()[1]
            bridge = BridgeServer.__new__(BridgeServer)
            bridge.config = SimpleNamespace(gateway_peer_public_keys={'phone': phone_public},
                                            gateway_verified_peer_keys={'phone': phone_public},
                                            revoked_phone_ids=set())
            bridge.gateway_connections = {}
            bridge.connections = set()
            bridge.rtc_peers = {}
            bridge.rtc_start_tasks = {}
            bridge.rtc_ice_servers = []
            bridge.rtc_ice_expires_at = 0
            bridge.read_dispatcher = ReadDispatcher()
            bridge.event_queue = queue.Queue()
            bridge._send_codex_queue_snapshot = mock.AsyncMock()
            content = bytes(range(256)) * 1200
            image = folder / 'synthetic.png'
            image.write_bytes(content)
            bridge.codex_resources = {'resource': {'path': image, 'name': 'synthetic.png',
                                                   'mimeType': 'image/png'}}
            online = asyncio.Event()
            pc_crypto = GatewayCrypto(token, 'pair', 'pc', private_key=pc_private,
                                      peer_public_keys={'phone': phone_public}, allow_new_peer_keys=False)
            client = GatewayBridgeClient(
                f'ws://127.0.0.1:{port}/ws', 'pair', 'pc', token, bridge._handle_gateway_payload,
                lambda connected, _message: online.set() if connected else None,
                crypto=pc_crypto, device_public_key=pc_public, device_credential=pc_credential)
            bridge.gateway_client = client
            phone_crypto = GatewayCrypto(token, 'pair', 'phone', private_key=phone_private,
                                         peer_public_keys={'pc': pc_public}, allow_new_peer_keys=False)
            browser = RTCPeerConnection(RTCConfiguration(iceServers=[]))
            opened = asyncio.Event()
            complete = asyncio.Event()
            fragments: dict[str, list[bytes]] = {}
            response_chunks: list[dict] = []
            channel = browser.createDataChannel('starly-read-v1', ordered=True)
            channel.on('open', lambda: opened.set())

            @channel.on('message')
            def on_message(raw: str) -> None:
                frame = json.loads(raw)
                self.assertEqual(frame['sessionId'], 'a' * 32)
                parts = fragments.setdefault(frame['transferId'], [])
                self.assertEqual(frame['index'], len(parts))
                parts.append(base64.b64decode(frame['data']))
                if len(parts) == frame['count']:
                    response = json.loads(b''.join(parts))
                    response_chunks.append(response)
                    if response.get('type') == 'codex_resource_chunk' and len(response_chunks) == response['count']:
                        complete.set()

            task = asyncio.create_task(client.run())
            try:
                await asyncio.wait_for(online.wait(), 10)
                async with websockets.connect(f'ws://127.0.0.1:{port}/ws', proxy=None) as phone:
                    await phone.send(json.dumps({'type': 'gateway_auth', 'role': 'phone',
                                                 'pairingId': 'pair', 'deviceId': 'phone',
                                                 'deviceCredential': phone_credential,
                                                 'devicePublicKey': phone_public}))
                    self.assertEqual(json.loads(await phone.recv())['type'], 'gateway_ready')
                    await browser.setLocalDescription(await browser.createOffer())
                    offer = {'type': 'codex_webrtc_offer', 'id': 'rtc-offer', 'sessionId': 'a' * 32,
                             'offer': {'type': 'offer', 'sdp': browser.localDescription.sdp}}
                    with mock.patch.dict(os.environ, {'STARLY_EXPERIMENTAL_WEBRTC': '1'}):
                        await phone.send(json.dumps({'type': 'gateway_send', 'clientMessageId': 'rtc-offer',
                                                     'targetDeviceId': 'pc',
                                                     'payload': phone_crypto.encrypt(offer, 'pc')}))
                        answer = None
                        for _ in range(12):
                            wire = json.loads(await asyncio.wait_for(phone.recv(), 15))
                            if wire.get('type') == 'gateway_message':
                                decoded = phone_crypto.decrypt(wire['payload'], expected_sender='pc')
                                await phone.send(json.dumps({'type': 'gateway_ack', 'seq': wire['seq']}))
                                if decoded.get('type') == 'codex_webrtc_answer':
                                    answer = decoded['answer']
                                    break
                        self.assertIsNotNone(answer)
                        await browser.setRemoteDescription(RTCSessionDescription(**answer))
                        await asyncio.wait_for(opened.wait(), 15)
                        channel.send(json.dumps({'type': 'codex_resource_request', 'id': 'read',
                                                 'resourceId': 'resource', 'acceptResourceChunks': True}))
                        await asyncio.wait_for(complete.wait(), 15)
                        self.assertEqual(base64.b64decode(''.join(part['data'] for part in response_chunks)), content)
                        channel.send(json.dumps({'type': 'codex_send', 'id': 'forbidden'}))
                        for _ in range(100):
                            if channel.readyState == 'closed':
                                break
                            await asyncio.sleep(0.05)
                        self.assertEqual(channel.readyState, 'closed')
            finally:
                await browser.close()
                for peer in list(bridge.rtc_peers.values()):
                    await peer.close()
                await bridge.read_dispatcher.close()
                await client.stop()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                listener.close()
                await listener.wait_closed()
                store.close()


if __name__ == '__main__':
    unittest.main()
