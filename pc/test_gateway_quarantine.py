import asyncio
import base64
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import websockets

from gateway.starly_gateway import GatewayStore, StarlyGateway, _token_hash
from pc.gateway_client import GatewayBridgeClient, GatewayRelayConnection
from pc.gateway_crypto import GatewayCrypto, generate_device_identity
from pc.gateway_quarantine import GatewayQuarantine

TOKEN = 'quarantine-test-token-at-least-32-characters'
PAIR = 'quarantine-test-pair'


def corrupt(envelope):
    value = dict(envelope)
    tag = bytearray(base64.b64decode(value['tag']))
    tag[0] ^= 1
    value['tag'] = base64.b64encode(tag).decode()
    return value


class QuarantineTests(unittest.IsolatedAsyncioTestCase):
    async def test_durable_queue_request_retries_if_handler_fails_before_receipt(self):
        phone = GatewayCrypto(TOKEN, PAIR, 'phone')
        crypto = GatewayCrypto(TOKEN, PAIR, 'pc')
        good = phone.encrypt({'type': 'codex_send', 'id': 'queue-id', 'threadId': 'thread'})
        attempts = []

        async def handle(payload, source):
            attempts.append(payload['id'])
            if len(attempts) == 1:
                raise OSError('queue temporarily unavailable')

        client = GatewayBridgeClient('ws://localhost/ws', PAIR, 'pc', TOKEN,
            handle, lambda *_: None, crypto=crypto)
        client.connection = mock.Mock(send=mock.AsyncMock())
        raw = json.dumps({'type': 'gateway_message', 'seq': 1,
                          'fromDeviceId': 'phone', 'payload': good})
        with self.assertRaises(OSError):
            await client._handle(raw)
        self.assertEqual(crypto.received_counters, {})
        self.assertEqual(client.last_received_seq, 0)
        await client._handle(raw)
        self.assertEqual(attempts, ['queue-id', 'queue-id'])
        self.assertEqual(crypto.received_counters['phone'], 1)
        self.assertEqual(client.last_received_seq, 1)

    async def test_non_idempotent_request_does_not_auto_replay_after_handler_failure(self):
        phone = GatewayCrypto(TOKEN, PAIR, 'phone')
        crypto = GatewayCrypto(TOKEN, PAIR, 'pc')
        envelope = phone.encrypt({'type': 'input', 'id': 'input-id', 'text': 'hello'})
        handle = mock.AsyncMock(side_effect=OSError('result uncertain'))
        client = GatewayBridgeClient('ws://localhost/ws', PAIR, 'pc', TOKEN,
            handle, lambda *_: None, crypto=crypto)
        client.connection = mock.Mock(send=mock.AsyncMock())
        raw = json.dumps({'type': 'gateway_message', 'seq': 1,
                          'fromDeviceId': 'phone', 'payload': envelope})
        with self.assertRaises(OSError):
            await client._handle(raw)
        await client._handle(raw)
        self.assertEqual(handle.await_count, 1)

    async def test_relay_key_substitution_is_quarantined_without_changing_the_pin(self):
        with tempfile.TemporaryDirectory() as directory:
            pc_private, pc_public = generate_device_identity()
            phone_private, phone_public = generate_device_identity()
            _, attacker_public = generate_device_identity()
            phone = GatewayCrypto(TOKEN, PAIR, 'phone', private_key=phone_private,
                                  peer_public_keys={'pc': pc_public})
            bridge = GatewayCrypto(TOKEN, PAIR, 'pc', private_key=pc_private,
                                   peer_public_keys={'phone': phone_public},
                                   allow_new_peer_keys=False)
            envelope = phone.encrypt({'type': 'ping', 'id': 'legitimate'}, 'pc')
            handled, sent, warnings = [], [], []
            async def handle(payload, source):
                handled.append((payload, source))
            class Connection:
                async def send(self, raw):
                    sent.append(json.loads(raw))
            client = GatewayBridgeClient('ws://localhost/ws', PAIR, 'pc', TOKEN, handle,
                lambda *_: None, crypto=bridge, warning_handler=warnings.append,
                quarantine_path=Path(directory) / 'rejects.sqlite3')
            client.connection = Connection()
            await client._handle(json.dumps({'type': 'gateway_message', 'seq': 1,
                'fromDeviceId': 'phone', 'fromDevicePublicKey': attacker_public,
                'payload': envelope}))
            self.assertEqual(handled, [])
            self.assertEqual(bridge.peer_public_keys['phone'], phone_public)
            self.assertEqual(bridge.received_counters, {})
            self.assertIn('PeerKeyChangedError', warnings[0])
            await client._handle(json.dumps({'type': 'gateway_message', 'seq': 2,
                'fromDeviceId': 'phone', 'fromDevicePublicKey': phone_public,
                'payload': envelope}))
            self.assertEqual(handled[0][0]['id'], 'legitimate')
            self.assertEqual(sent, [{'type': 'gateway_ack', 'seq': 1},
                                    {'type': 'gateway_ack', 'seq': 2}])

    async def test_bad_message_is_durable_not_executed_and_next_same_counter_works(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'rejects.sqlite3'
            phone = GatewayCrypto(TOKEN, PAIR, 'phone')
            crypto = GatewayCrypto(TOKEN, PAIR, 'pc')
            good = phone.encrypt({'type': 'ping', 'text': 'NEVER LOG THIS'})
            bad = corrupt(good)
            bad['extra'] = 'NEVER STORE THIS EXTRA'
            handled, sent, warnings, sequences = [], [], [], []
            async def handle(payload, source):
                handled.append(payload)
            class Connection:
                async def send(self, raw):
                    sent.append(json.loads(raw))
            def sequence(value):
                # Evidence must already be committed before delivery progress.
                with closing(sqlite3.connect(path)) as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM rejected_messages').fetchone()[0], 1)
                sequences.append(value)
            client = GatewayBridgeClient('ws://localhost/ws', PAIR, 'pc', TOKEN, handle,
                lambda *_: None, crypto=crypto, sequence_handler=sequence,
                warning_handler=warnings.append, quarantine_path=path)
            client.connection = Connection()
            await client._handle(json.dumps({'type':'gateway_message','seq':1,
                                            'fromDeviceId':'phone','payload':bad}))
            self.assertEqual(handled, [])
            self.assertEqual(crypto.received_counters, {})
            self.assertEqual(sent, [{'type':'gateway_ack','seq':1}])
            self.assertIn('InvalidTag', warnings[0])
            self.assertNotIn('NEVER', warnings[0])
            await client._handle(json.dumps({'type':'gateway_message','seq':2,
                                            'fromDeviceId':'phone','payload':good}))
            self.assertEqual(len(handled), 1)
            self.assertEqual(client.last_received_seq, 2)
            self.assertEqual(crypto.received_counters['phone'], 1)
            with closing(sqlite3.connect(path)) as db:
                stored = db.execute('SELECT payload,reason FROM rejected_messages').fetchone()
                self.assertNotIn('NEVER', stored[0])
                self.assertEqual(stored[1], 'InvalidTag')
            self.assertEqual(sequences, [1,2])

    async def test_failed_evidence_write_does_not_ack_or_advance(self):
        phone = GatewayCrypto(TOKEN, PAIR, 'phone')
        handled = mock.AsyncMock()
        client = GatewayBridgeClient('ws://localhost/ws', PAIR, 'pc', TOKEN,
            handled, lambda *_: None, crypto=GatewayCrypto(TOKEN,PAIR,'pc'))
        client.connection = mock.Mock(send=mock.AsyncMock())
        client.quarantine.record = mock.Mock(side_effect=OSError('disk unavailable'))
        with self.assertRaises(OSError):
            await client._handle(json.dumps({'type':'gateway_message','seq':10,
                'fromDeviceId':'phone','payload':corrupt(phone.encrypt({'type':'ping'}))}))
        self.assertEqual(client.last_received_seq, 0)
        handled.assert_not_awaited()
        client.connection.send.assert_not_awaited()

    def test_evidence_is_bounded_and_duplicate_safe(self):
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayQuarantine(Path(directory)/'quarantine.sqlite3')
            store.MAX_RECORDS = 2
            for seq in (1,1,2,3):
                store.record(PAIR,'pc',seq,'phone',{'type':'e2ee','ciphertext':str(seq)},'InvalidTag')
            with closing(sqlite3.connect(store.path)) as db:
                self.assertEqual(db.execute('SELECT seq FROM rejected_messages ORDER BY id').fetchall(),[(2,),(3,)])

    async def test_poisoned_replay_then_encrypted_round_trip_on_same_connection(self):
        with tempfile.TemporaryDirectory() as directory:
            store = GatewayStore(Path(directory)/'gateway.sqlite3')
            pc_private, pc_public = generate_device_identity()
            ph_private, ph_public = generate_device_identity()
            phone_crypto = GatewayCrypto(TOKEN,PAIR,'phone',private_key=ph_private,
                                         peer_public_keys={'pc':pc_public})
            store.register_device(PAIR,'phone','phone',0,ph_public)
            credential = store.issue_device_credential(PAIR,'phone','phone')
            message = phone_crypto.encrypt({'type':'ping','id':'after-poison'},'pc')
            store.enqueue(PAIR,'phone','bridge',corrupt(message),'bad','pc')
            store.enqueue(PAIR,'phone','bridge',message,'good','pc')
            gateway = StarlyGateway({PAIR:_token_hash(TOKEN)},store)
            server = await websockets.serve(gateway.handle,'127.0.0.1',0)
            port = server.sockets[0].getsockname()[1]
            states, handled, warnings = [], [], []
            async def handle(payload, source):
                handled.append(payload)
                await GatewayRelayConnection(client,source).send(json.dumps({
                    'type':'ack','id':payload['id'],'message':'pong'}))
            client = GatewayBridgeClient(f'ws://127.0.0.1:{port}/ws',PAIR,'pc',TOKEN,
                handle,lambda connected,_:states.append(connected),
                crypto=GatewayCrypto(TOKEN,PAIR,'pc',private_key=pc_private),
                device_public_key=pc_public,warning_handler=warnings.append,
                quarantine_path=Path(directory)/'rejects.sqlite3')
            task = None
            try:
                async with websockets.connect(f'ws://127.0.0.1:{port}/ws') as phone:
                    await phone.send(json.dumps({'type':'gateway_auth','role':'phone','pairingId':PAIR,
                        'deviceId':'phone','deviceCredential':credential,'devicePublicKey':ph_public}))
                    self.assertEqual(json.loads(await phone.recv())['type'],'gateway_ready')
                    task = asyncio.create_task(client.run())
                    while True:
                        value = json.loads(await asyncio.wait_for(phone.recv(),3))
                        if value.get('type') == 'gateway_message':
                            result = phone_crypto.decrypt(value['payload'])
                            self.assertEqual(result['message'],'pong')
                            break
                    await asyncio.sleep(.1)
                    self.assertEqual(states,[True])
                    self.assertEqual(len(handled),1)
                    self.assertEqual(len(warnings),1)
                    self.assertEqual(client.last_received_seq,2)
            finally:
                await client.stop()
                if task:
                    task.cancel()
                    await asyncio.gather(task,return_exceptions=True)
                server.close()
                await server.wait_closed()
                store.close()
