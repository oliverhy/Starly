from __future__ import annotations

import asyncio
import base64
import hashlib
import unittest
from unittest import mock

from pc.starly_bridge import BridgeServer, RESOURCE_CHUNK_BASE64_CHARS


class ResourceChunkTests(unittest.TestCase):
    def test_chunked_image_reassembles_and_old_client_keeps_single_response(self) -> None:
        async def exercise() -> None:
            server = BridgeServer.__new__(BridgeServer)
            sent: list[dict[str, object]] = []
            server._send_json = mock.AsyncMock(side_effect=lambda _connection, item: sent.append(item))
            raw = bytes(range(256)) * 2400
            await server._send_resource_bytes(object(), 'resource', 'request', raw,
                                              'image.png', 'image/png', True)
            self.assertGreater(len(sent), 1)
            self.assertEqual([item['index'] for item in sent], list(range(len(sent))))
            self.assertTrue(all(item['type'] == 'codex_resource_chunk' for item in sent))
            self.assertTrue(all(item['sha256'] == hashlib.sha256(raw).hexdigest() for item in sent))
            self.assertTrue(all(len(str(item['data'])) <= RESOURCE_CHUNK_BASE64_CHARS for item in sent))
            self.assertEqual(base64.b64decode(''.join(str(item['data']) for item in sent)), raw)
            sent.clear()
            await server._send_resource_bytes(object(), 'resource', 'request', raw,
                                              'image.png', 'image/png', False)
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0]['type'], 'codex_resource')
            self.assertEqual(base64.b64decode(str(sent[0]['data'])), raw)
            sent.clear()
            await server._send_resource_bytes(object(), 'resource', 'request', b'small',
                                              'image.png', 'image/png', True)
            self.assertEqual(sent[0]['type'], 'codex_resource')
            sent.clear()
            await server._send_resource_bytes(object(), 'resource', 'request', raw,
                                              'file.bin', 'application/octet-stream', True)
            self.assertEqual(sent[0]['type'], 'codex_resource')
        asyncio.run(exercise())


if __name__ == '__main__':
    unittest.main()
