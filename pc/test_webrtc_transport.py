from __future__ import annotations

import asyncio
import base64
import importlib.util
import json
import unittest
from unittest import mock

from pc.webrtc_transport import ReadOnlyWebRtcPeer


@unittest.skipUnless(importlib.util.find_spec('aiortc'), 'aiortc is not installed')
class WebRtcTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_close_waits_for_resource_cleanup(self) -> None:
        async def handler(_connection, _message: str) -> None:
            pass

        peer = ReadOnlyWebRtcPeer('b' * 32, handler)
        started = asyncio.Event()
        release = asyncio.Event()
        original_close = peer.peer.close

        async def delayed_close() -> None:
            started.set()
            await release.wait()
            await original_close()

        with mock.patch.object(peer.peer, 'close', side_effect=delayed_close) as close:
            first = asyncio.create_task(peer.close())
            try:
                await asyncio.wait_for(started.wait(), 5)
                second = asyncio.create_task(peer.close())
                await asyncio.sleep(0.01)
                self.assertFalse(second.done())
                release.set()
                await asyncio.wait_for(asyncio.gather(first, second), 5)
                close.assert_awaited_once()
            finally:
                release.set()
                await first

    async def test_verified_ordered_read_and_write_rejection(self) -> None:
        from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
        handled: list[str] = []
        payload = json.dumps({'type': 'codex_resource', 'data': 'x' * 300000})

        async def handler(connection, message: str) -> None:
            handled.append(json.loads(message)['type'])
            await connection.send(payload)

        server = ReadOnlyWebRtcPeer('a' * 32, handler)
        browser = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        opened = asyncio.Event()
        received = asyncio.Event()
        closed = asyncio.Event()
        parts: list[bytes] = []
        channel = browser.createDataChannel('starly-read-v1', ordered=True)
        channel.on('open', lambda: opened.set())
        channel.on('close', lambda: closed.set())

        @channel.on('message')
        def on_message(message: str) -> None:
            frame = json.loads(message)
            self.assertEqual(frame['sessionId'], 'a' * 32)
            self.assertEqual(frame['index'], len(parts))
            parts.append(base64.b64decode(frame['data']))
            if len(parts) == frame['count']:
                received.set()

        try:
            await browser.setLocalDescription(await browser.createOffer())
            offer = {'type': browser.localDescription.type, 'sdp': browser.localDescription.sdp}
            with self.assertRaisesRegex(ValueError, 'not verified'):
                await server.answer(offer, verified=False)
            answer = await server.answer(offer, verified=True)
            await browser.setRemoteDescription(RTCSessionDescription(**answer))
            await asyncio.wait_for(opened.wait(), 15)
            channel.send(json.dumps({'type': 'codex_resource_request', 'id': 'read'}))
            await asyncio.wait_for(received.wait(), 15)
            self.assertEqual(b''.join(parts).decode(), payload)
            self.assertEqual(handled, ['codex_resource_request'])
            channel.send(json.dumps({'type': 'codex_send', 'id': 'must-not-execute'}))
            await asyncio.wait_for(closed.wait(), 15)
            self.assertEqual(handled, ['codex_resource_request'])
        finally:
            await server.close()
            await browser.close()


if __name__ == '__main__':
    unittest.main()
