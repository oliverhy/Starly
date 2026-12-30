from __future__ import annotations

import asyncio
import base64
import json
import os
import queue
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pc.codex_client import _extract_inline_content, _utf16_length
from pc.starly_bridge import BridgeConfig, BridgeServer


def marker(path: Path) -> str:
    return 'visualize' + json.dumps({'path': str(path)}, ensure_ascii=False) + ''


class VisualizationParsingTests(unittest.TestCase):
    def test_fragment_becomes_scoped_opaque_resource_in_original_position(self) -> None:
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict('os.environ', {'CODEX_HOME': directory}):
            path = Path(directory) / 'visualizations' / '2026' / 'thread-a' / 'demo.html'
            path.parent.mkdir(parents=True)
            path.write_text('<button>demo</button>', encoding='utf-8')
            text, images, resources = _extract_inline_content('前🙂\n' + marker(path) + '\n后')
            self.assertEqual(text, '前🙂\n交互预览\n后')
            self.assertFalse(images)
            self.assertEqual(resources[0]['kind'], 'visualization')
            self.assertEqual(resources[0]['inlineRanges'][0]['start'], _utf16_length('前🙂\n'))
            server = BridgeServer(BridgeConfig(token='synthetic-test-token'), queue.Queue())
            detail = {'id': 'thread-a', 'messages': [{'id': 'm', 'role': 'assistant',
                      'text': text, 'images': [], 'resources': resources}]}
            with mock.patch('pc.starly_bridge.read_thread_goal', return_value={}):
                phone = server._phone_thread_detail(detail)
            resource = phone['messages'][0]['resources'][0]
            self.assertEqual(resource['kind'], 'visualization')
            self.assertTrue(resource['resourceId'])
            self.assertNotIn(str(path), json.dumps(phone, ensure_ascii=False))
            self.assertIsNone(server._phone_resource(resources[0], 'other-thread'))

    def test_invalid_missing_or_outside_fragment_never_exposes_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict('os.environ', {'CODEX_HOME': directory}):
            outside = Path(directory) / 'private.html'
            outside.write_text('private', encoding='utf-8')
            for source, reason in ((marker(outside), "outsideScope"),
                                   (marker(Path(directory) / 'missing.html'), "missing"),
                                   ('visualize{"path":"C:/private/incomplete', "")):
                text, _, resources = _extract_inline_content(source)
                if reason:
                    self.assertEqual(resources[0]["unavailableReason"], reason)
                    self.assertNotIn("localPath", resources[0])
                else:
                    self.assertFalse(resources)
                self.assertNotIn('private', text)

    def test_code_fences_remain_literal(self) -> None:
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict('os.environ', {'CODEX_HOME': directory}):
            path = Path(directory) / 'visualizations' / 'thread-a' / 'demo.html'
            path.parent.mkdir(parents=True)
            path.write_text('demo', encoding='utf-8')
            text, _, resources = _extract_inline_content('```text\n' + marker(path) + '\n```')
            self.assertIn('visualize', text)
            self.assertFalse(resources)

    def test_oversized_visualization_is_not_registered(self) -> None:
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict('os.environ', {'CODEX_HOME': directory}):
            path = Path(directory) / 'visualizations' / 'thread-a' / 'large.html'
            path.parent.mkdir(parents=True)
            path.write_bytes(b'x' * 1_000_001)
            _, _, resources = _extract_inline_content(marker(path))
            self.assertEqual(resources[0]["unavailableReason"], "visualizationTooLarge")
            self.assertNotIn("localPath", resources[0])


class VisualizationTransferTests(unittest.IsolatedAsyncioTestCase):
    async def test_old_card_never_serves_replacement_html_even_without_client_version(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, CODEX_HOME=root):
            path = Path(root) / 'visualizations' / 'thread-a' / 'demo.html'
            path.parent.mkdir(parents=True)
            path.write_text('<p>original</p>', encoding='utf-8')
            _, _, rows = _extract_inline_content(marker(path))
            server = BridgeServer(BridgeConfig(token='synthetic-test-token'), queue.Queue())
            server._send_json = mock.AsyncMock()
            server._send_error = mock.AsyncMock()
            old = server._phone_resource(rows[0], 'thread-a')
            path.write_text('<p>replacement</p>', encoding='utf-8')
            await server._send_codex_resource(object(), old['resourceId'], 'old', expected_version=old['version'])
            fresh = server._phone_resource(rows[0], 'thread-a')
            self.assertNotEqual(old['resourceId'], fresh['resourceId'])
            await server._send_codex_resource(object(), old['resourceId'], 'legacy')
            server._send_json.assert_not_awaited()
            self.assertEqual(server._send_error.await_count, 2)
            await server._send_codex_resource(object(), fresh['resourceId'], 'new', expected_version=fresh['version'])
            self.assertEqual(base64.b64decode(server._send_json.await_args.args[1]['data']), path.read_bytes())

    async def test_same_size_timestamp_preserving_edit_cannot_reuse_visualization_card(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, CODEX_HOME=root):
            path = Path(root) / "visualizations" / "thread-a" / "demo.html"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"<p>One</p>")
            original = path.stat()
            _, _, rows = _extract_inline_content(marker(path))
            server = BridgeServer(BridgeConfig(token="offline"), queue.Queue())
            server._send_json = mock.AsyncMock()
            server._send_error = mock.AsyncMock()
            old = server._phone_resource(rows[0], "thread-a")
            path.write_bytes(b"<p>Two</p>")
            os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
            await server._send_codex_resource(object(), old["resourceId"], "old")
            server._send_error.assert_awaited_once()
            server._send_json.assert_not_awaited()
            fresh = server._phone_resource(rows[0], "thread-a")
            self.assertNotEqual(old["version"], fresh["version"])
            self.assertNotEqual(old["resourceId"], fresh["resourceId"])
            await server._send_codex_resource(object(), fresh["resourceId"], "new")
            self.assertEqual(base64.b64decode(server._send_json.await_args.args[1]["data"]), b"<p>Two</p>")

    async def test_registered_fragment_is_transferred_but_changed_target_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict('os.environ', {'CODEX_HOME': directory}):
            path = Path(directory) / 'visualizations' / 'thread-a' / 'demo.html'
            path.parent.mkdir(parents=True)
            path.write_text('<button>demo</button>', encoding='utf-8')
            _, _, resources = _extract_inline_content(marker(path))
            server = BridgeServer(BridgeConfig(token='synthetic-test-token'), queue.Queue())
            resource = server._phone_resource(resources[0], 'thread-a')
            assert resource is not None
            server._send_json = mock.AsyncMock()
            await server._send_codex_resource(object(), resource['resourceId'], 'request')
            payload = server._send_json.await_args.args[1]
            self.assertEqual(base64.b64decode(payload['data']), b'<button>demo</button>')
            server.codex_resources[resource['resourceId']]['threadId'] = 'other-thread'
            server._send_error = mock.AsyncMock()
            await server._send_codex_resource(object(), resource['resourceId'], 'request')
            server._send_error.assert_awaited_once()

    @unittest.skipUnless(os.environ.get('STARLY_VISUALIZATION_SAMPLE'), 'no local sample supplied')
    async def test_optional_real_local_sample_transfer(self) -> None:
        path = Path(os.environ['STARLY_VISUALIZATION_SAMPLE']).resolve(strict=True)
        thread_id = path.parent.name
        text, images, resources = _extract_inline_content(marker(path))
        self.assertEqual(text, '交互预览')
        self.assertEqual(images, [])
        self.assertEqual(len(resources), 1)
        server = BridgeServer(BridgeConfig(token='synthetic-test-token'), queue.Queue())
        resource = server._phone_resource(resources[0], thread_id)
        self.assertIsNotNone(resource)
        self.assertNotIn(str(path), json.dumps(resource, ensure_ascii=False))
        server._send_json = mock.AsyncMock()
        await server._send_codex_resource(object(), resource['resourceId'], 'sample-request')
        payload = server._send_json.await_args.args[1]
        self.assertEqual(base64.b64decode(payload['data']), path.read_bytes())


if __name__ == '__main__':
    unittest.main()
