from __future__ import annotations

import asyncio
import json
import unittest
from pathlib import Path

from gateway.starly_gateway import ClientSession, GatewayRateLimiter, GatewayStore, StarlyGateway


class _Connection:
    def __init__(self) -> None:
        self.sent: list[dict[str, object]] = []
        self.closed: tuple[int, str] | None = None

    async def send(self, raw: str) -> None:
        self.sent.append(json.loads(raw))

    async def close(self, *, code: int, reason: str) -> None:
        self.closed = (code, reason)


class GatewayRateLimiterTests(unittest.TestCase):
    def test_token_and_byte_limits_are_device_scoped_and_survive_new_session(self) -> None:
        limiter = GatewayRateLimiter(message_burst=2, messages_per_second=2,
                                     byte_burst=100, bytes_per_second=100)
        self.assertEqual(limiter.reserve('pair', 'phone', 20, now=1.0), 0)
        self.assertEqual(limiter.reserve('pair', 'phone', 20, now=1.0), 0)
        self.assertAlmostEqual(limiter.reserve('pair', 'phone', 20, now=1.0), 0.5)
        self.assertEqual(limiter.reserve('pair', 'other-phone', 20, now=1.0), 0)
        # Same identity means the same budget even after a socket reconnect.
        self.assertAlmostEqual(limiter.reserve('pair', 'phone', 20, now=1.0), 1.0)
        self.assertEqual(limiter.reserve('pair', 'phone', 20, now=3.0), 0)

    def test_oversized_burst_is_rejected_with_id_and_closed_before_overtake(self) -> None:
        async def run() -> None:
            store = GatewayStore(Path(':memory:'))
            connection = _Connection()
            gateway = StarlyGateway({}, store)
            gateway.rate_limiter = GatewayRateLimiter(
                message_burst=1, messages_per_second=0.5,
                byte_burst=100_000, bytes_per_second=100_000,
                max_queue_seconds=0.05)
            session = ClientSession(connection, 'pair', 'pc', 'bridge', 0)  # type: ignore[arg-type]
            try:
                for number in (1, 2):
                    await gateway._handle_message(session, json.dumps({
                        'type': 'gateway_send', 'clientMessageId': f'id-{number}',
                        'payload': {'type': 'e2ee', 'ciphertext': 'synthetic'},
                    }))
                self.assertEqual(connection.sent[0]['type'], 'gateway_accepted')
                self.assertEqual(connection.sent[1]['type'], 'gateway_error')
                self.assertEqual(connection.sent[1]['code'], 'rate_limited')
                self.assertEqual(connection.sent[1]['clientMessageId'], 'id-2')
                self.assertGreater(int(connection.sent[1]['retryAfterMs']), 0)
                self.assertEqual(connection.closed[0], 4008)  # type: ignore[index]
                # A buffered suffix must not overtake the missing second counter,
                # even if the limiter has capacity again after close().
                gateway.rate_limiter = GatewayRateLimiter()
                await gateway._handle_message(session, json.dumps({
                    'type': 'gateway_send', 'clientMessageId': 'id-3',
                    'payload': {'type': 'e2ee', 'ciphertext': 'synthetic'}}))
                self.assertEqual(len(connection.sent), 2)
                self.assertEqual(len(store.replay('pair', 'phone', 'phone', 0)), 1)
            finally:
                store.close()
        asyncio.run(run())

    def test_short_backpressure_keeps_frames_in_order(self) -> None:
        async def run() -> None:
            store = GatewayStore(Path(':memory:'))
            connection = _Connection()
            gateway = StarlyGateway({}, store)
            gateway.rate_limiter = GatewayRateLimiter(
                message_burst=1, messages_per_second=50,
                byte_burst=100_000, bytes_per_second=100_000)
            session = ClientSession(connection, 'pair', 'pc', 'bridge', 0)  # type: ignore[arg-type]
            try:
                for number in (1, 2, 3):
                    await gateway._handle_message(session, json.dumps({
                        'type': 'gateway_send', 'clientMessageId': f'id-{number}',
                        'payload': {'type': 'e2ee', 'ciphertext': 'synthetic'},
                    }))
                self.assertEqual([item['clientMessageId'] for item in connection.sent],
                                 ['id-1', 'id-2', 'id-3'])
                self.assertTrue(all(item['type'] == 'gateway_accepted' for item in connection.sent))
                self.assertGreaterEqual(int(connection.sent[1]['gatewayWaitMs']), 1)
            finally:
                store.close()
        asyncio.run(run())


if __name__ == '__main__':
    unittest.main()
