import asyncio
import base64
import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock

from pc.codex_queue import CodexQueueStore
from pc.file_stages import FileStages, LAN_LIMIT, WAN_LIMIT, CHUNK
from pc.starly_bridge import BridgeServer

TOKEN = "file-v1-123456789abcdef"
PHOTO = "data:image/jpeg;base64,YQ=="


class UploadTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = FileStages(self.root)

    def block(self, action, n=7, owner="phone", wan=False, **fields):
        packet = dict(transferId=TOKEN, action=action, size=n)
        packet.update(fields)
        return self.store.handle(owner, packet, wan, set())

    def upload(self, name, data):
        self.block("begin", len(data), name=name)
        for start in range(0, len(data), CHUNK):
            self.block("append", len(data), offset=start,
                       data=base64.b64encode(data[start:start + CHUNK]).decode())
        self.block("finish", len(data), sha256=hashlib.sha256(data).hexdigest())
        return self.store.resolve("phone", [TOKEN], False)

    def test_durable_offsets_and_integrity(self):
        self.assertEqual(self.block("begin", name="报告.pdf"), 0)
        self.assertEqual(self.block("append", offset=0, data="YWJj"), 3)
        self.store = FileStages(self.root)
        self.assertEqual(self.block("begin", name="报告.pdf"), 3)
        self.assertEqual(self.block("append", offset=0, data="YWJj"), 3)
        for offset in (0, 1, 4):
            with self.assertRaises(ValueError):
                self.block("append", offset=offset, data="ZGVm")
        with self.assertRaises(ValueError):
            self.store.resolve("phone", [TOKEN], False)
        self.assertEqual(self.block("append", offset=3, data="ZGVmZw=="), 7)
        with self.assertRaises(ValueError):
            self.block("finish", sha256="0" * 64)
        self.assertEqual(self.block("begin", name="报告.pdf"), 0)
        result = self.upload("报告.pdf", b"abcdefg")
        self.assertEqual(self.block("finish", sha256=hashlib.sha256(b"abcdefg").hexdigest()), 7)
        self.assertEqual(Path(result.splitlines()[1]).read_bytes(), b"abcdefg")
        with self.assertRaises(ValueError):
            self.store.resolve("different", [TOKEN], False)
        Path(result.splitlines()[1]).write_bytes(b"changed-size")
        with self.assertRaises(ValueError):
            self.store.resolve("phone", [TOKEN], False)

    def test_size_and_names(self):
        for name in ("../a.zip", "x.exe", "c:\\escape.pdf", "/tmp/test.txt", "a.zip:stream.txt"):
            with self.assertRaises(ValueError):
                self.block("begin", name=name)
        for n, wan in ((LAN_LIMIT+1, False), (WAN_LIMIT+1, True), (0, False), (-1, True), (True, False)):
            with self.assertRaises(ValueError):
                self.block("begin", n, wan=wan, name="v.mp4")
        for n, wan in ((LAN_LIMIT, False), (WAN_LIMIT, True)):
            self.assertEqual(self.block("begin", n, wan=wan, owner=str(n), name="v.mp4"), 0)
        with self.assertRaises(ValueError):
            self.block("begin", name="a.mp4", transferId="../a")
        self.assertNotIn("frames.jpg", self.upload("broken.mp4", b"invalid"))

    def test_sample_real_mp4(self):
        try:
            import av
            from PIL import Image
        except ImportError:
            self.skipTest("optional media packages")
        raw = io.BytesIO()
        with av.open(raw, mode="w", format="mp4") as out:
            stream = out.add_stream("mpeg4", rate=10)
            stream.width, stream.height = 96, 64
            stream.pix_fmt = "yuv420p"
            for i in range(24):
                frame = av.VideoFrame.from_image(Image.new("RGB", (96,64), (10*i, 0, 0)))
                for packet in stream.encode(frame):
                    out.mux(packet)
            for packet in stream.encode():
                out.mux(packet)
        text = self.upload("录屏.mp4", raw.getvalue())
        self.assertIn("视频抽帧预览：", text)
        with Image.open(next(self.root.glob("*/frames.jpg"))) as image:
            self.assertEqual(image.size, (192, 128))
            self.assertGreater(image.getpixel((140, 100))[0], image.getpixel((40, 32))[0] + 80)


class MixedCommitTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.peer = object()
        s = self.s = BridgeServer.__new__(BridgeServer)
        s.event_queue = Mock()
        s.file_stages = FileStages(self.root / "files")
        s.codex_queue = CodexQueueStore(self.root / "queue.json", lambda v: v, lambda v: v)
        s._ensure_codex_queue_runtime()
        s.connections = {self.peer}
        s.lan_phone_connections = {self.peer: "phone"}
        s.config = Mock(revoked_phone_ids=set())
        s._log_wire = Mock()
        s._send_json = AsyncMock()
        s._send_error = AsyncMock()
        s._broadcast_codex_queue_thread = AsyncMock()
        s._start_codex_queue_worker = Mock()
        from pc.image_chunks import ImageStagingCache
        s.image_staging = ImageStagingCache()
        s.image_staging.add(self.peer, dict(transferId="photo", originalRequestId="photo",
                            imageMimeType="image/jpeg", chunkIndex=0, chunkCount=1, data="YQ==",
                            imageBytes=1, sha256=hashlib.sha256(b"a").hexdigest()))
        self.command = dict(type="codex_image_send", threadId="thread-1", text="分析录屏",
                            id="request", deliveryMode="native_queue",
                            imageStageIds=["photo", TOKEN], imageBatchCount=2)

    async def stage(self, action, **fields):
        await self.s._handle_message(self.peer, dict(type="codex_file_stage", id="op-"+action,
                                     action=action, transferId=TOKEN, size=3, **fields))
        return self.s._send_json.await_args.args[1]

    async def test_verified_batch_enters_queue_only_once(self):
        self.assertEqual((await self.stage("begin", name="test.csv"))["offset"], 0)
        self.assertEqual((await self.stage("append", offset=0, data="YWJj"))["offset"], 3)
        await self.s._handle_message(self.peer, self.command)
        self.assertFalse(self.s.codex_queue.items)
        self.s._send_error.assert_awaited_once()
        self.s._send_error.reset_mock()
        self.assertTrue((await self.stage("finish", sha256=hashlib.sha256(b"abc").hexdigest()))["ok"])
        for retry in (False, True):
            await self.s._handle_message(self.peer, self.command)
            self.s._send_error.assert_not_awaited()
            self.assertEqual(self.s._send_json.await_args.args[1]["duplicate"], retry)
        self.assertEqual(len(self.s.codex_queue.items), 1)
        item = self.s.codex_queue.items[0]
        self.assertEqual(item.image_data, PHOTO)
        self.assertEqual(item.queue_id, "request")
        self.assertIn("file-test.csv", item.text)
        self.assertEqual(item.delivery_mode, "native_queue")
        self.s._broadcast_codex_queue_thread.assert_awaited_once()

    async def test_files_only_and_bad_manifest(self):
        await self.stage("begin", name="A.xlsx")
        await self.stage("append", offset=0, data="YWJj")
        await self.stage("finish", sha256=hashlib.sha256(b"abc").hexdigest())
        for refs in ([TOKEN], [TOKEN,TOKEN], [TOKEN,"missing"], [TOKEN,{}]):
            await self.s._handle_message(self.peer, dict(self.command, imageStageIds=refs))
        self.assertFalse(self.s.codex_queue.items)
        await self.s._handle_message(self.peer, dict(self.command, imageStageIds=[TOKEN], imageBatchCount=1))
        self.assertEqual(len(self.s.codex_queue.items), 1)
        self.assertFalse(self.s.codex_queue.items[0].image_data)
        self.assertIn("file-A.xlsx", self.s.codex_queue.items[0].text)

    async def test_revoked_before_upload(self):
        self.s.config.revoked_phone_ids.add("phone")
        self.assertFalse((await self.stage("begin", name="test.pdf"))["ok"])
        self.assertFalse((self.root / "files").exists())

    async def test_slow_finish_leaves_socket_available(self):
        blocked = asyncio.Event()
        release = asyncio.Event()

        async def slow(*args):
            blocked.set()
            await release.wait()

        self.s._stage_phone_file = slow
        self.s._handle_message = AsyncMock()
        packet = dict(type="codex_file_stage", id="finish", action="finish", transferId=TOKEN, size=3)
        await asyncio.wait_for(self.s._dispatch_message(self.peer, packet), timeout=1)
        try:
            await asyncio.wait_for(blocked.wait(), timeout=1)
            await self.s._dispatch_message(self.peer, {"type": "ping"})
            self.s._handle_message.assert_awaited_once_with(self.peer, {"type": "ping"})
        finally:
            release.set()
            await self.s.file_dispatcher.close()
