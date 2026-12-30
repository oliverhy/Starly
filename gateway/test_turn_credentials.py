from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gateway.starly_gateway import ClientSession, GatewayStore, StarlyGateway, TurnCredentialIssuer


class TurnCredentialTests(unittest.TestCase):
    def test_coturn_rest_hmac_is_short_lived_and_identity_bound(self) -> None:
        secret = b'synthetic-secret-with-at-least-32-bytes'
        issuer = TurnCredentialIssuer(secret, ['turn:turn.example.com:3478?transport=udp'])
        result = issuer.issue('pair', 'phone', 'phone', now=1000)
        server = result['iceServers'][0]
        self.assertEqual(result['expiresAt'], 1600)
        self.assertTrue(server['username'].startswith('1600:'))
        expected = base64.b64encode(hmac.new(secret, server['username'].encode(), hashlib.sha1).digest()).decode()
        self.assertEqual(server['credential'], expected)
        self.assertNotEqual(server['username'], issuer.issue('pair', 'other', 'phone', now=1000)
                            ['iceServers'][0]['username'])
        self.assertNotIn('synthetic-secret', json.dumps(result))
        with self.assertRaises(ValueError):
            TurnCredentialIssuer(secret, ['http://turn.example.com'])
        with self.assertRaises(ValueError):
            TurnCredentialIssuer(b'short', ['turn:turn.example.com:3478'])

    def test_only_active_public_key_device_can_request(self) -> None:
        async def exercise() -> None:
            with tempfile.TemporaryDirectory() as directory:
                store = GatewayStore(Path(directory) / 'gateway.sqlite3')
                try:
                    store.register_device('pair', 'phone', 'phone', 0, 'public-key')
                    issuer = TurnCredentialIssuer(b'synthetic-secret-with-at-least-32-bytes',
                                                  ['turn:turn.example.com:3478'])
                    gateway = StarlyGateway({}, store, turn_issuer=issuer)
                    socket = mock.AsyncMock()
                    session = ClientSession(socket, 'pair', 'phone', 'phone', 0, 'public-key')
                    await gateway._handle_message(session, json.dumps({'type': 'gateway_turn_request'}))
                    response = json.loads(socket.send.await_args.args[0])
                    self.assertEqual(response['type'], 'gateway_turn_credentials')
                    store.revoke_device('pair', 'phone')
                    await gateway._handle_message(session, json.dumps({'type': 'gateway_turn_request'}))
                    response = json.loads(socket.send.await_args.args[0])
                    self.assertEqual(response['type'], 'gateway_turn_unavailable')
                    self.assertNotIn('iceServers', response)
                finally:
                    store.close()
        asyncio.run(exercise())


if __name__ == '__main__':
    unittest.main()
