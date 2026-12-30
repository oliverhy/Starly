from __future__ import annotations

import base64
import asyncio
import hashlib
import json
import tempfile
from pathlib import Path
import unittest
from unittest import mock

from pc.image_chunks import CHUNK_CHARS, ImageChunkReceiver, ImageStagingCache, MAX_BYTES
from pc.codex_queue import CodexQueueItem, CodexQueueStore
from pc.codex_client import CodexAppServerClient
from pc.starly_bridge import BridgeServer, WindowsInput


class ImageChunkReceiverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.owner = object()
        self.receiver = ImageChunkReceiver()
        self.raw = bytes(range(256)) * 2400
        self.encoded = base64.b64encode(self.raw).decode('ascii')
        self.count = (len(self.encoded) + CHUNK_CHARS - 1) // CHUNK_CHARS
        self.digest = hashlib.sha256(self.raw).hexdigest()

    def frame(self, index: int, **changes: object) -> dict[str, object]:
        return {'transferId': 'request', 'originalRequestId': 'request', 'imageMimeType': 'image/png',
                'imageBytes': len(self.raw), 'chunkIndex': index, 'chunkCount': self.count,
                'sha256': self.digest, 'data': self.encoded[index * CHUNK_CHARS:(index + 1) * CHUNK_CHARS],
                **changes}

    def tiny(self, position: int, total: int = 3) -> dict[str, object]:
        raw = bytes([position])
        return self.frame(0, imageBatchCount=total, imageBatchIndex=position, imageBytes=1,
                          chunkCount=1, sha256=hashlib.sha256(raw).hexdigest(),
                          data=base64.b64encode(raw).decode())

    def staged(self, name, position):
        frame = self.tiny(position)
        del frame['imageBatchIndex'], frame['imageBatchCount']
        return dict(frame, transferId=name, originalRequestId=name, originalOperation='codex_image_stage')

    def test_staging_is_isolated_ordered_atomic_and_expiring(self):
        cache = ImageStagingCache()
        owner = self.owner
        cache.add(owner, self.staged('a', 0))
        cache.add(owner, self.staged('b', 1))
        with self.assertRaises(ValueError):
            cache.add(owner, self.staged('b', 2))
        for ids, count in [(['a', 'missing'], 2), (['a', 'a'], 2), (['a'], True), (['a'], 2)]:
            with self.assertRaises(ValueError):
                cache.resolve(owner, ids, count, consume=True)
        with self.assertRaises(ValueError):
            cache.resolve(object(), ['a'], 1)
        self.assertEqual(cache.resolve(owner, ['b','a'], 2), ['data:image/png;base64,AQ==','data:image/png;base64,AA=='])
        self.assertTrue(cache.resolve(owner, ['a'], 1, consume=True))
        with self.assertRaises(ValueError):
            cache.resolve(owner, ['a'], 1)
        with mock.patch('pc.image_chunks.time.monotonic', return_value=cache.ready[owner, 'b'].expires), self.assertRaises(ValueError):
            cache.resolve(owner, ['b'], 1)
        self.assertFalse(cache.ready)

    def test_bridge_independent_stages_never_submit_without_explicit_commit(self):
        async def exercise():
            server = BridgeServer.__new__(BridgeServer)
            server._log_wire = mock.Mock()
            server._send_json = mock.AsyncMock()
            server._send_error = mock.AsyncMock()
            server._codex_image_send = mock.AsyncMock()
            async def deliver(frame, kind='codex_image_stage'):
                await server._handle_message(self.owner, json.dumps(dict(frame, type=kind, id='wire')))
            await deliver(self.frame(0))
            progress = server._send_json.await_args.args[1]
            self.assertEqual((progress['type'], progress['chunkIndex']), ('codex_image_progress', 0))
            await deliver(self.staged('small', 1))
            self.assertEqual(server._send_json.await_args.args[1]['type'], 'codex_image_ready')
            commit = dict(imageStageIds=['small', 'request'], imageBatchCount=2, threadId='fixture')
            await deliver(commit, 'codex_image_send')
            server._send_error.assert_awaited_once()
            for i in range(1, self.count):
                await deliver(self.frame(i))
            server._codex_image_send.assert_not_awaited()
            await deliver(commit, 'codex_image_send')
            server._codex_image_send.assert_awaited_once()
            self.assertEqual(server._codex_image_send.await_args.args[4],
                             ['data:image/png;base64,AQ==', 'data:image/png;base64,' + self.encoded])
            await deliver(dict(transferId='small'), 'codex_image_release')
            self.assertNotIn((self.owner, 'small'), server.image_staging.ready)
            server.image_staging.clear_owner(self.owner)
            self.assertFalse(server.image_staging.ready)
            server._stage_expiry.cancel()
        asyncio.run(exercise())

    def test_batch_is_atomic_and_count_bound(self) -> None:
        for pos in range(9):
            frame = self.tiny(pos, 9)
            self.assertEqual(self.receiver.add(self.owner, frame), pos == 8)
            if pos < 8:
                with self.assertRaisesRegex(ValueError, '尚未完成'):
                    self.receiver.get(self.owner, 'request', 'request', image_count=9)
        self.assertFalse(self.receiver.add(self.owner, self.tiny(0, 9)))
        self.assertTrue(self.receiver.add(self.owner, self.tiny(8, 9)))
        with self.assertRaisesRegex(ValueError, '数量'):
            self.receiver.get(self.owner, 'request', 'request')
        self.assertEqual(self.receiver.get(self.owner, 'request', 'request', image_count=9),
                         ['data:image/png;base64,' + self.tiny(i, 9)['data'] for i in range(9)])
        self.receiver.clear_owner(self.owner)
        with self.assertRaisesRegex(ValueError, '尚未完成'):
            self.receiver.get(self.owner, 'request', 'request', image_count=9)

    def test_batch_rejects_gap_change_and_total_overflow(self) -> None:
        for bad in (0, 10, True, '3'):
            with self.assertRaises(ValueError):
                self.receiver.add(self.owner, self.tiny(0, bad))
        self.receiver.add(self.owner, self.tiny(0))
        with self.assertRaisesRegex(ValueError, '缺失'):
            self.receiver.add(self.owner, self.tiny(2))
        with self.assertRaisesRegex(ValueError, '不一致'):
            self.receiver.add(self.owner, self.tiny(1, 2))
        with mock.patch('pc.image_chunks.MAX_BATCH_BYTES', 1):
            with self.assertRaisesRegex(ValueError, '合计'):
                self.receiver.add(self.owner, self.tiny(1))
        self.assertFalse(self.receiver.transfers)

    def test_multi_image_commit_once_and_queue_restart(self) -> None:
        async def exercise() -> None:
            server = BridgeServer.__new__(BridgeServer)
            server.image_chunks = self.receiver
            server._log_wire = mock.Mock()
            server._send_json = mock.AsyncMock()
            server._send_error = mock.AsyncMock()
            server._codex_image_send = mock.AsyncMock()
            commit = dict(type='codex_image_send', threadId='thread', id='request',
                          imageTransferId='request', imageBatchCount=3, deliveryMode='desktop')
            for position in range(3):
                frame = dict(self.tiny(position), type='codex_image_chunk', id=f'part-{position}')
                await server._handle_message(self.owner, json.dumps(frame))
                if position < 2:
                    server._send_json.assert_not_awaited()
                    await server._handle_message(self.owner, json.dumps(commit))
                    server._codex_image_send.assert_not_awaited()
            server._send_json.assert_awaited_once()
            await server._handle_message(self.owner, json.dumps(commit))
            server._codex_image_send.assert_awaited_once()
            urls = server._codex_image_send.await_args.args[4]
            self.assertEqual([server._decode_image_data(u) for u in urls], [bytes([i]) for i in range(3)])
            with tempfile.TemporaryDirectory() as directory:
                def store():
                    return CodexQueueStore(Path(directory) / 'q.json', lambda v: base64.b64encode(v.encode()).decode(),
                                           lambda v: base64.b64decode(v).decode())
                def item(data):
                    return CodexQueueItem('request', 'thread', 'caption', image_data=data, delivery_mode='desktop')
                self.assertTrue(store().enqueue(item(urls))[1])
                restored = store()
                self.assertEqual(restored.get('request').image_data, urls)
                self.assertEqual(restored.get('request').public()['imageCount'], 3)
                self.assertNotIn('data:image/', restored.path.read_text())
                self.assertNotIn('data:image/', str(restored.get('request').public()))
                self.assertFalse(restored.enqueue(item(urls))[1])
                with self.assertRaisesRegex(ValueError, '冲突'):
                    restored.enqueue(item(urls[::-1]))
        asyncio.run(exercise())

    def test_successive_batches_do_not_exhaust_the_inflight_quota(self) -> None:
        for number in range(6):
            request = f'item-{number}'
            for pos in range(3):
                self.receiver.add(self.owner, dict(self.tiny(pos), transferId=request, originalRequestId=request))
            self.assertEqual(len(self.receiver.get(self.owner, request, request, image_count=3)), 3)
            self.receiver.mark_queued(self.owner, request)

    def test_ready_only_after_integrity_check_and_owner_bound(self) -> None:
        self.assertFalse(self.receiver.add(self.owner, self.frame(0)))
        self.assertFalse(self.receiver.add(self.owner, self.frame(0)))
        for index in range(1, self.count - 1):
            self.assertFalse(self.receiver.add(self.owner, self.frame(index)))
        self.assertTrue(self.receiver.add(self.owner, self.frame(self.count - 1)))
        expected = 'data:image/png;base64,' + self.encoded
        self.assertEqual(self.receiver.get(self.owner, 'request', 'request'), expected)
        self.assertEqual(self.receiver.get(self.owner, 'request', 'request'), expected)
        with self.assertRaisesRegex(ValueError, '编号不匹配'):
            self.receiver.get(self.owner, 'request', 'other')
        with self.assertRaisesRegex(ValueError, '尚未完成'):
            self.receiver.get(object(), 'request', 'request')

    def test_bad_order_size_digest_and_expiry_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, '缺失'):
            self.receiver.add(self.owner, self.frame(1))
        with self.assertRaisesRegex(ValueError, '无效'):
            self.receiver.add(self.owner, self.frame(0, imageBytes=MAX_BYTES + 1))
        for index in range(self.count - 1):
            self.receiver.add(self.owner, self.frame(index, sha256='0' * 64))
        with self.assertRaisesRegex(ValueError, '完整性'):
            self.receiver.add(self.owner, self.frame(self.count - 1, sha256='0' * 64))
        with mock.patch('pc.image_chunks.time.monotonic', return_value=1.0):
            self.receiver.add(self.owner, self.frame(0))
        with mock.patch('pc.image_chunks.time.monotonic', return_value=62.0):
            with self.assertRaisesRegex(ValueError, '尚未完成'):
                self.receiver.get(self.owner, 'request', 'request')

    def test_changed_duplicate_does_not_complete(self) -> None:
        self.receiver.add(self.owner, self.frame(0))
        with self.assertRaisesRegex(ValueError, '重复'):
            self.receiver.add(self.owner, self.frame(0, data='A' * CHUNK_CHARS))
        with self.assertRaisesRegex(ValueError, '尚未完成'):
            self.receiver.get(self.owner, 'request', 'request')

    def test_create_transfer_is_operation_bound_and_can_only_be_claimed_once(self) -> None:
        for index in range(self.count):
            self.receiver.add(self.owner, self.frame(index, originalOperation='codex_create'))
        with self.assertRaisesRegex(ValueError, '用途不匹配'):
            self.receiver.get(self.owner, 'request', 'request')
        self.receiver.get(self.owner, 'request', 'request', 'codex_create', claim_create=True)
        with self.assertRaisesRegex(ValueError, '状态待确认'):
            self.receiver.get(self.owner, 'request', 'request', 'codex_create', claim_create=True)

    def test_bridge_requires_ready_chunks_before_enqueuing_image(self) -> None:
        async def exercise() -> None:
            server = BridgeServer.__new__(BridgeServer)
            server.image_chunks = ImageChunkReceiver()
            server._log_wire = mock.Mock()
            server._send_json = mock.AsyncMock()
            server._send_error = mock.AsyncMock()
            server._codex_image_send = mock.AsyncMock()
            for index in range(self.count):
                message = {'type': 'codex_image_chunk', 'id': f'chunk-{index}',
                           'originalOperation': 'codex_image_send', **self.frame(index)}
                await server._handle_message(self.owner, json.dumps(message))
            ready = server._send_json.await_args_list[-1].args[1]
            self.assertEqual(ready['type'], 'codex_image_ready')
            self.assertEqual(ready['id'], 'request')
            await server._handle_message(self.owner, json.dumps({
                'type': 'codex_image_send', 'id': 'request', 'threadId': 'thread',
                'text': 'synthetic', 'submitMode': 'enter', 'imageTransferId': 'request'}))
            server._codex_image_send.assert_awaited_once()
            self.assertEqual(server._codex_image_send.await_args.args[4],
                             'data:image/png;base64,' + self.encoded)
            server._codex_image_send.reset_mock()
            await server._handle_message(object(), json.dumps({
                'type': 'codex_image_send', 'id': 'request', 'threadId': 'thread',
                'text': 'synthetic', 'submitMode': 'enter', 'imageTransferId': 'request'}))
            server._codex_image_send.assert_not_awaited()
            server._send_error.assert_awaited()
        asyncio.run(exercise())


class DesktopQueueGuardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        server = self.server = BridgeServer.__new__(BridgeServer)
        server.codex_queue = CodexQueueStore(Path(directory.name)/"q.json", lambda x:x, lambda x:x)
        server.codex = mock.Mock()
        server.connections = set()
        server._ensure_codex_queue_runtime()
        self.item, _ = server.codex_queue.enqueue(CodexQueueItem(
            'batch', 't', 'compare', ['first','second'], delivery_mode="desktop"))

    async def test_cancellation_waiting_for_editor_prevents_late_paste(self):
        s = self.server
        s.desktop_send_lock = asyncio.Lock()
        s._send_codex_queue_item_to_desktop_locked = mock.AsyncMock()
        async with s.desktop_send_lock:
            task = asyncio.create_task(s._send_codex_queue_item_to_desktop(self.item, {}))
            await asyncio.sleep(0)
            self.assertTrue(s.codex_queue.cancel('batch')[1])
        self.assertFalse((await task)[0])
        s._send_codex_queue_item_to_desktop_locked.assert_not_awaited()
        self.assertEqual(self.item.state, 'canceled')

    async def test_staging_cannot_be_reported_as_canceled(self):
        s = self.server
        s._send_error = mock.AsyncMock()
        async def during_input(*_args):
            await s._cancel_codex_queue_item(object(), 'batch', 'cancel')
            s._send_error.assert_awaited_once()
            self.assertNotEqual(self.item.state, 'canceled')
            return False, 'stopped'
        s._send_codex_queue_item_to_desktop_locked = during_input
        await s._send_codex_queue_item_to_desktop(self.item, {})
        self.assertFalse(s.desktop_staging_id)

    async def test_no_desktop_activity_times_out_without_resubmission(self):
        s = self.server
        self.item.state = 'running'
        s.codex.thread_detail = mock.AsyncMock(return_value={'status':'idle'})
        with mock.patch('pc.starly_bridge.DESKTOP_SUBMISSION_TIMEOUT', 0):
            result = await s._await_codex_queue_terminal(self.item, {'status':'idle'})
        await s._finish_queue_submission(self.item, result)
        self.assertEqual(self.item.state, 'waiting_user')

    async def test_incomplete_image_receipt_is_not_success(self):
        s = self.server
        self.item.state = 'running'
        record = dict(role='user', text='compare', images=['one'])
        s.codex.thread_detail = mock.AsyncMock(return_value={'messages':[record]})
        with mock.patch('pc.starly_bridge.asyncio.sleep', new=mock.AsyncMock()):
            await s._finish_queue_submission(self.item, 'completed')
        self.assertEqual(self.item.state, 'waiting_user')
        record['images'].append('two')
        self.item.state = 'running'
        await s._finish_queue_submission(self.item, 'completed')
        self.assertEqual(self.item.state, 'completed')


class DesktopBatchTests(unittest.TestCase):
    def setUp(self):
        self.input = WindowsInput.__new__(WindowsInput)
        self.input.user32 = mock.Mock()
        self.input.user32.GetClipboardSequenceNumber.return_value = 12
        self.input.foreground_window = mock.Mock(return_value=(101, "Codex", 42))
        self.input._set_clipboard_image = mock.Mock()
        self.input._send = mock.Mock(return_value=True)
        self.input.press_submit = mock.Mock(return_value=(True, "ok"))
        self.target = "FOCUSED|101|42"
        self.photos = [base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="),
                       base64.b64decode("R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==")]

    @mock.patch("pc.starly_bridge.time.sleep")
    def test_two_pastes_one_caption_one_enter(self, _sleep):
        ok, reason = self.input.paste_image(self.photos, "compare", "ctrl_enter", self.target)
        self.assertTrue(ok, reason)
        self.assertEqual(self.input._set_clipboard_image.call_args_list, [mock.call(p) for p in self.photos])
        self.assertEqual(self.input._send.call_count, 3)
        self.input.press_submit.assert_called_once_with("ctrl_enter")

    @mock.patch("pc.starly_bridge.time.sleep")
    def test_invalid_last_photo_and_changed_focus_never_submit(self, sleep):
        self.assertFalse(self.input.paste_image([self.photos[0], b"bad"], "a", "enter", self.target)[0])
        self.input._set_clipboard_image.assert_not_called()
        sleep.side_effect = lambda _: setattr(self.input.foreground_window, 'return_value', (102, "other", 42))
        self.assertFalse(self.input.paste_image(self.photos, "a", "enter", self.target)[0])
        self.input._set_clipboard_image.assert_called_once_with(self.photos[0])
        self.input.press_submit.assert_not_called()

    @mock.patch("pc.starly_bridge.time.sleep")
    def test_clipboard_interference_and_focus_change_after_typing(self, sleep):
        self.input.user32.GetClipboardSequenceNumber.side_effect = [12, 13, 14]
        self.assertFalse(self.input.paste_image(self.photos, "", "enter", self.target)[0])
        sleep.side_effect = lambda _: setattr(self.input.foreground_window, 'return_value', (101, "other", 43))
        self.assertFalse(self.input.type_text("text", "enter", self.target)[0])
        self.input.press_submit.assert_not_called()

    def test_one_turn_per_batch_for_existing_and_new_threads(self):
        urls = ['data:image/png;base64,AA==', 'data:image/png;base64,AQ==']
        async def exercise():
            client = CodexAppServerClient()
            client.request = mock.AsyncMock(return_value={"thread": {"id": "t", "turns": []}})
            await client.send_message('t', 'test', image_data_url=urls)
            await client.create_thread('work', 'test', image_data_url=urls)
            calls = [c.args[1]['input'] for c in client.request.await_args_list if c.args[0] == 'turn/start']
            expected = [{"type":"text","text":"test"}] + [{"type":"image","url":u} for u in urls]
            self.assertEqual(calls, [expected, expected])
        asyncio.run(exercise())


if __name__ == '__main__':
    unittest.main()
