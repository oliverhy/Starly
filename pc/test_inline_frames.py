import asyncio
import base64
import io
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from PIL import Image

from pc.inline_frames import InlineFrames
from pc.starly_bridge import BridgeServer


def jpeg(width=240):
    data = io.BytesIO()
    Image.effect_noise((width, 160), 45).save(data, "JPEG")
    return InlineFrames.JPEG + base64.b64encode(data.getvalue()).decode()


def detail(image, thread="a"):
    return {"id": thread, "updateMode": "latest", "historyCursor": "rollout:old",
            "messages": [{"id": "input", "role": "user", "images": [image]},
                         {"id": "answer", "role": "assistant", "text": "reply", "images": [image]}]}


class InlineFrameTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.source = jpeg()
        self.detail = detail(self.source)
        self.server = BridgeServer.__new__(BridgeServer)
        self.server._ensure_sync_state()
        self.server.codex = mock.Mock(thread_detail=mock.AsyncMock(return_value=self.detail))
        self.server._log_wire = mock.Mock()
        self.server._send_json = mock.AsyncMock()
        self.server._send_error = mock.AsyncMock()
        self.server.config = SimpleNamespace(token="fixture")

    def test_bounded_frames_and_invalid_input_fall_back(self):
        frames = InlineFrames()
        frames.MAX_ENTRIES = 1
        for src in (jpeg(721), "file:///bad", InlineFrames.JPEG + "?" * 5000, "data:image/png;base64,xxx"):
            original = detail(src)
            self.assertIs(frames.project(original, "fixture"), original)
        projected = frames.project(self.detail, "fixture")
        first = projected["messages"][0]["images"][0]
        self.assertEqual(first, projected["messages"][1]["images"][0])
        self.assertTrue(first.endswith(":240:160"))
        self.assertEqual(frames.chars, len(self.source) - len(InlineFrames.JPEG))
        huge = detail(self.source)
        huge["messages"][0]["images"] = [jpeg()]
        limited = frames.project(huge, "fixture")
        self.assertEqual(first, limited["messages"][1]["images"][0])
        self.assertEqual(huge["messages"][0]["images"], limited["messages"][0]["images"])
        self.assertIn(first.split(":")[1], frames.frames)
        second = frames.project(detail(self.source, "b"), "fixture")["messages"][0]["images"][0]
        self.assertNotEqual(first, second)
        self.assertNotIn(first.split(":")[1], frames.frames)
        self.assertEqual(self.detail["messages"][0]["images"][0], self.source)

    async def test_full_page_read_and_scoped_preview(self):
        peer = object()
        server = self.server
        request = {"type": "codex_thread_request", "id": "open", "threadId": "a",
                   "historyMode": "text", "limit": 15}
        with mock.patch("pc.starly_bridge.read_thread_goal", return_value=None):
            await server._handle_message(peer, json.dumps(request))
            self.assertEqual(server._send_json.await_args.args[1]["thread"]["messages"][0]["images"][0],
                             self.source)
            await server._handle_message(peer, json.dumps({**request, "acceptInlineFrames": True}))
        response = server._send_json.await_args.args[1]["thread"]
        self.assertEqual(response["historyCursor"], "rollout:old")
        self.assertEqual(response["messages"][-1]["text"], "reply")
        self.assertLess(len(json.dumps(response)), len(self.source) // 5)
        rid = response["messages"][-1]["images"][0].split(":")[1]
        preview = {"type": "codex_resource_request", "id": "read", "threadId": "a",
                   "version": rid, "resourceId": rid, "previewMode": "inlineFrame"}
        await server._handle_message(peer, json.dumps(preview))
        server._send_error.assert_not_awaited()
        packet = server._send_json.await_args.args[1]
        self.assertEqual(packet["resourceId"], rid)
        self.assertEqual(InlineFrames.JPEG + packet["data"], self.source)
        for mismatch in ({"threadId": "other"}, {"version": "wrong"}, {"resourceId": "expired"}):
            await server._handle_message(peer, json.dumps({**preview, **mismatch}))
        self.assertEqual(server._send_error.await_count, 3)

    async def test_restart_restores_only_the_exact_historical_preview(self):
        server = self.server
        peer = object()
        server.connection_watches[peer] = "a"
        rid = server.inline_frames.project(self.detail, server.config.token)["messages"][0]["images"][0].split(":")[1]
        server.inline_frames = InlineFrames()
        server.inline_frames.project(detail(jpeg()), server.config.token)
        preview = dict(threadId="a", frameMessageId="answer", previewMode="inlineFrame", version=rid)
        with mock.patch("pc.starly_bridge.read_rollout_thread_detail", return_value=self.detail) as read:
            for change in ({"threadId": "other"}, {"version": "missing"}, {"frameMessageId": ""}):
                await server._send_codex_resource(peer, rid, "bad", preview={**preview, **change})
            read.assert_not_called()
            server._send_json.assert_not_awaited()
            await asyncio.gather(*(server._send_codex_resource(peer, rid, str(i), preview=preview) for i in range(2)))
            read.assert_called_once_with("a", before_message_id="answer", limit=1, include_anchor=True)
            self.assertEqual(server._send_json.await_count, 2)
            self.assertEqual(InlineFrames.JPEG + server._send_json.await_args.args[1]["data"], self.source)
            self.assertFalse(server.page_reads)
            server.inline_frames = InlineFrames()
            read.return_value = detail(jpeg())
            await server._send_codex_resource(peer, rid, "changed", preview=preview)
            self.assertEqual(server._send_json.await_count, 2)
            self.assertEqual(server._send_error.await_count, 4)

    async def test_delta_and_replay_are_per_reader(self):
        server = self.server
        new, old = mock.AsyncMock(), mock.AsyncMock()
        server.connections = {new, old}
        base = server.thread_replay.snapshot_cursor("a")
        for peer in (new, old):
            await server._handle_message(peer, json.dumps({"type": "codex_watch", "threadId": "a",
                                                         "acceptInlineFrames": peer is new}))
        await server._broadcast({"type": "codex_thread", "thread": {**self.detail, "updateMode": "delta"}})
        for peer in (new, old):
            live = json.loads(peer.send.await_args.args[0])["thread"]["messages"]
            await server._handle_message(peer, json.dumps({"type": "codex_thread_request", "threadId": "a",
                                         "afterContentSequence": base, "contentSession": server.sync_session,
                                         "acceptInlineFrames": peer is new}))
            replay = server._send_json.await_args.args[1]["contentReplay"][0]["messages"]
            self.assertEqual(live, replay)
            self.assertEqual(live[0]["images"][0].startswith("starly-frame:"), peer is new)
        await server._handle_message(new, json.dumps({"type": "codex_watch", "threadId": ""}))
        self.assertNotIn(new, server.inline_frame_connections)
