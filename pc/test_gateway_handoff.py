import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from pc.gateway_crypto import GatewayCrypto, generate_device_identity
from pc.starly_bridge import BridgeConfig, BridgeServer


class GatewayMoveTests(unittest.TestCase):
    def setUp(self):
        self.phone = 'phone-0123456789'
        self.nonce = 'ac' * 16
        self.private, self.public = generate_device_identity()
        self.cfg = c = BridgeConfig(
            gateway_url='wss://new.example.org:8443/ws',
            gateway_migration_from='wss://old.example.org/ws',
            gateway_peer_public_keys={self.phone: self.public},
            gateway_verified_peer_keys={self.phone: self.public},
            gateway_send_counter=231, gateway_received_counters={self.phone: 89},
            gateway_device_credential='z' * 43)
        self.server = s = BridgeServer.__new__(BridgeServer)
        s.config = c
        s.gateway_client = SimpleNamespace(connection=object(), url=c.gateway_url,
            pairing_id=c.gateway_pairing_id, device_id=c.gateway_device_id)

    def test_one_use_peer_context_does_not_advance_live_counters(self):
        c = self.cfg
        reply = self.server._lan_gateway_move(self.phone, self.nonce)
        self.assertEqual(set(reply), {'type', 'sealed'})
        self.assertNotIn('example.org', json.dumps(reply))
        peer = GatewayCrypto('x' * 32, 'starly-lan-endpoint-v1:' + self.nonce, self.phone,
            private_key=self.private, peer_public_keys={c.gateway_device_id: c.gateway_public_key},
            allow_new_peer_keys=False, allow_legacy=False)
        opened = peer.decrypt(reply['sealed'], expected_sender=c.gateway_device_id)
        self.assertEqual(opened, dict(type='gateway_move', challenge=self.nonce,
            pairingId=c.gateway_pairing_id, phoneId=self.phone,
            fromUrl=c.gateway_migration_from, url=c.gateway_url))
        self.assertEqual(c.gateway_send_counter, 231)
        self.assertEqual(c.gateway_received_counters, {self.phone: 89})

    def test_not_an_arbitrary_redirect_or_pairing_invitation(self):
        s = self.server
        c = self.cfg
        for change in ({'gateway_migration_from': ''}, {'gateway_migration_from': c.gateway_url},
                       {'gateway_migration_from': 'ws://example.org/ws'},
                       {'gateway_migration_from': 'wss://user@old.example.org/ws'},
                       {'gateway_peer_public_keys': {}}, {'gateway_verified_peer_keys': {}},
                       {'gateway_verified_peer_keys': {self.phone: 'unknown'}},
                       {'revoked_phone_ids': {self.phone}}, {'gateway_device_credential': ''}):
            with mock.patch.multiple(c, **change):
                self.assertIsNone(s._lan_gateway_move(self.phone, self.nonce))
        with mock.patch.object(s.gateway_client, 'connection', None):
            self.assertIsNone(s._lan_gateway_move(self.phone, self.nonce))
        self.assertIsNone(s._lan_gateway_move(self.phone, 'not-a-challenge'))
        self.assertIsNone(s._lan_gateway_move('phone-unregistered', self.nonce))

    def test_persist_only_intentional_migration(self):
        with tempfile.TemporaryDirectory() as td, mock.patch('pc.starly_bridge.CONFIG_PATH', Path(td)/'cfg.json'):
            self.cfg.save()
            self.assertEqual(BridgeConfig.load().gateway_migration_from, self.cfg.gateway_migration_from)
            with mock.patch.dict(os.environ, STARLY_GATEWAY_URL='wss://unrelated.example.org/ws'):
                self.assertEqual(BridgeConfig.load().gateway_migration_from, '')

    def test_offer_over_authenticated_lan_only_and_once(self):
        async def run():
            c, s = self.cfg, self.server
            s.event_queue = mock.Mock()
            s.connections = set()
            s._queue_read = mock.Mock()
            s._send_json = mock.AsyncMock()
            s._dispatch_message = mock.AsyncMock()
            s._forget_phone_connection = mock.Mock()
            frame = json.dumps({'type': 'gateway_move_request', 'id': self.nonce})
            conn = mock.MagicMock(remote_address=('192.168.2.11', 8888))
            conn.close = mock.AsyncMock()
            conn.request.path = '/?token=wrong&deviceId=' + self.phone
            await s._handle_client(conn)
            s._send_json.assert_not_awaited()
            conn.request.path = f'/?token={c.token}&deviceId={self.phone}'
            conn.__aiter__.return_value = [frame, frame]
            await s._handle_client(conn)
            sent = [call.args[1] for call in s._send_json.await_args_list]
            self.assertEqual([x['type'] for x in sent], ['hello', 'gateway_move'])
            self.assertIs(sent[0]['gatewayMove'], True)
            s._dispatch_message.assert_not_awaited()
        asyncio.run(run())
