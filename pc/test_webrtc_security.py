from __future__ import annotations

import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from pc.gateway_client import GatewayRelayConnection
from pc.starly_bridge import BridgeServer


class WebRtcBridgeSecurityTests(unittest.IsolatedAsyncioTestCase):
    def make_server(self):
        server = BridgeServer.__new__(BridgeServer)
        server.config = SimpleNamespace(gateway_peer_public_keys={'phone': 'verified-key'},
                                        gateway_verified_peer_keys={'phone': 'verified-key'})
        server.gateway_client = SimpleNamespace(crypto=SimpleNamespace(
            private_key=object(), peer_public_keys={'phone': 'verified-key'}))
        connection = GatewayRelayConnection(mock.Mock(), 'phone')
        server.gateway_connections = {'phone': connection}
        server.rtc_peers = {}
        server.rtc_start_tasks = {}
        server._send_json = mock.AsyncMock()
        server._dispatch_message = mock.AsyncMock()
        return server, connection

    async def test_default_off_and_unverified_peer_cannot_negotiate(self):
        server, connection = self.make_server()
        offer = {'sessionId': 'a' * 32, 'offer': {'type': 'offer', 'sdp': 'private'}}
        with mock.patch.dict(os.environ, {'STARLY_EXPERIMENTAL_WEBRTC': '0'}):
            await server._queue_webrtc_offer(connection, offer)
        self.assertFalse(server.rtc_start_tasks)
        server.config.gateway_verified_peer_keys = {}
        with mock.patch.dict(os.environ, {'STARLY_EXPERIMENTAL_WEBRTC': '1'}):
            await server._queue_webrtc_offer(connection, offer)
        self.assertFalse(server.rtc_start_tasks)
        server._send_json.assert_not_awaited()

    async def test_verified_gateway_offer_and_disconnect_close(self):
        server, connection = self.make_server()
        offer = {'sessionId': 'a' * 32, 'offer': {'type': 'offer', 'sdp': 'private'}}

        class FakePeer:
            def __init__(self, session_id, handler, ice_servers, closed_handler):
                self.session_id = session_id
                self.handler = handler
                self.close = mock.AsyncMock()

            async def answer(self, value, *, verified):
                self.assert_verified = verified
                return {'type': 'answer', 'sdp': 'private-answer'}

        with mock.patch('pc.webrtc_transport.ReadOnlyWebRtcPeer', FakePeer), \
             mock.patch.dict(os.environ, {'STARLY_EXPERIMENTAL_WEBRTC': '1'}):
            await server._queue_webrtc_offer(connection, offer)
            await server.rtc_start_tasks['phone']
        peer = server.rtc_peers['phone']
        self.assertTrue(peer.assert_verified)
        self.assertEqual(server._send_json.await_args.args[1]['type'], 'codex_webrtc_answer')
        await server._drop_webrtc_peer('phone')
        peer.close.assert_awaited_once()
        self.assertFalse(server.rtc_peers)
        self.assertEqual(BridgeServer._safe_log_value({'sdp': 'private'}), {'sdp': '[已隐藏]'})


if __name__ == '__main__':
    unittest.main()
