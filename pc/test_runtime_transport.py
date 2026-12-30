"""Isolated interoperable endpoint. No Codex process, account, user or queue."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import websockets

from pc import bridge_runtime as runtime, native_transport
from pc.codex_native_queue import CodexNativeQueueClient, NativeQueueError, NativeQueueUnavailable
from pc.gateway_crypto import GatewayCrypto


class Pipes:
    returncode = None

    def __init__(self, reader, writer):
        self.stdout = reader
        self.stdin = writer

    async def wait(self):
        try:
            await self.stdin.wait_closed()
        except OSError:
            pass
        self.returncode = 0


@asynccontextmanager
async def proxy(handler):
    """Swap only process creation. The real upgrade, RPCs and close run unchanged."""
    async def handle_pipe(ws):
        try:
            await handler(ws)
        except websockets.ConnectionClosedError as error:
            if error.rcvd is not None:
                raise
            # Codex proxy pipes finish with EOF, not an HTTP close exchange.
    async with websockets.serve(handle_pipe, "127.0.0.1", 0, max_size=17*1024*1024,
                                compression=None, ping_interval=None) as server:
        port = server.sockets[0].getsockname()[1]
        async def start(program, *args, **kwargs):
            assert program == "fixture.exe" and args == ("app-server", "proxy")
            return Pipes(*await asyncio.open_connection("127.0.0.1", port))
        with patch("pc.codex_native_queue.asyncio.create_subprocess_exec", start):
            client = CodexNativeQueueClient(lambda: Path("fixture.exe"), track_settings=True)
            try:
                yield client
            finally:
                await client.close()


async def init(ws):
    msg = json.loads(await ws.recv())
    assert msg["method"] == "initialize"
    await ws.send(json.dumps({"id":msg["id"], "result":{}}))
    assert json.loads(await ws.recv())["method"] == "initialized"


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_queued_batch_edit_start_with_ping_utf8_and_interleaved_notification(self):
        events = []
        got_pong = asyncio.Event()
        async def app(ws):
            await init(ws)
            async for raw in ws:
                msg = json.loads(raw)
                op = msg["method"]
                params = msg["params"]
                events.append(op)
                if op == "thread/queue/add":
                    await ws.send(json.dumps({"method":"thread/settings/updated","params":{
                        "threadId":"thread", "threadSettings":{"model":"mock","secret":"ignored"}}}))
                    waiter = await ws.ping(b"ping")
                    result = {"queuedSubmission":{"clientUserMessageId":params["clientUserMessageId"],
                                                  "id":"slot","input":params["input"]}}
                elif op == "thread/queue/update":
                    result = {"queuedSubmission":{"clientUserMessageId":"same-id",
                                                  "id":params["queuedSubmissionId"],"input":params["input"]}}
                elif op == "thread/queue/start":
                    result = {"turn":{"id":"started","status":"inProgress"}}
                else:
                    raise AssertionError(op)
                data = json.dumps({"id":msg["id"],"result":result},ensure_ascii=False)
                await ws.send([data[:3], data[3:150], data[150:]])
                if op == "thread/queue/add":
                    await asyncio.wait_for(waiter, 3)
                    got_pong.set()
        images = ["data:image/png;base64," + ch * 660_000 for ch in "AB"]
        before = runtime.metrics["queue_transport"]
        async with proxy(app) as client:
            submitted = await client.add("thread","same-id","说明 ★",images)
            self.assertEqual(submitted["id"],"slot")
            self.assertEqual(client.observed_settings["thread"][1],{"model":"mock"})
            await client.update("thread","slot","same-id","改后",images)
            self.assertEqual(await client.start_queued("thread","slot"),"started")
            await asyncio.wait_for(got_pong.wait(), 1)
        self.assertEqual(events,["thread/queue/add","thread/queue/update","thread/queue/start"])
        if runtime.core:
            self.assertEqual(runtime.metrics["queue_transport"]-before,1)

    async def test_lost_receipt_is_not_unsent_or_replayed(self):
        seen = []
        async def app(ws):
            await init(ws)
            msg = json.loads(await ws.recv())
            seen.append(msg["method"])
            ws.transport.abort()
        async with proxy(app) as client:
            with self.assertRaises(NativeQueueError) as ctx:
                await client.add("thread","lost","not sent to a real session")
            self.assertNotIsInstance(ctx.exception, NativeQueueUnavailable)
            self.assertIsNone(client.process)
        self.assertEqual(seen, ["thread/queue/add"])

    async def test_prewrite_probe_loss_reopens_before_add_only(self):
        seen = []
        connections = []
        async def app(ws):
            connections.append(ws)
            await init(ws)
            async for raw in ws:
                req = json.loads(raw)
                seen.append(req["method"])
                if req["method"] == "thread/loaded/list":
                    ws.transport.abort()
                    return
                if req["method"] == "thread/read":
                    reply = {"thread":{"id":"thread","status":{"type":"idle"}}}
                else:
                    reply = {"queuedSubmission":{"clientUserMessageId":"once","id":"q"}}
                await ws.send(json.dumps({"id":req["id"],"result":reply}))
        async with proxy(app) as client:
            self.assertEqual(await client.thread_status("thread"), "idle")
            await client.add("thread","once","local only")
        self.assertEqual(seen, ["thread/read","thread/loaded/list","thread/queue/add"])
        self.assertEqual(len(connections), 2)

    async def test_cancel_during_receipt_discards_only_this_proxy(self):
        writes = []
        seen = asyncio.Event()
        async def app(ws):
            await init(ws)
            writes.append(json.loads(await ws.recv())["method"])
            seen.set()
            await ws.wait_closed()
        async with proxy(app) as client:
            pending = asyncio.create_task(client.add("thread","canceled","test"))
            await asyncio.wait_for(seen.wait(), 3)
            pending.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await pending
            self.assertIsNone(client.process)
            self.assertIsNone(client._wire)
        self.assertEqual(writes,["thread/queue/add"])


class NetworkTests(unittest.IsolatedAsyncioTestCase):
    async def test_buffered_ack_wins_over_pipe_close(self):
        if runtime.core is None:
            return
        # A proxy process can exit before Windows wakes the pipe reader.
        # Buffered messages must survive that race, but the next RPC must fail.
        client=CodexNativeQueueClient(lambda:None)
        client._wire=runtime.Wire(True,4096)
        sender=runtime.Wire(False,4096)
        try:
            reader=asyncio.StreamReader()
            reader.feed_data(sender.send(1,b'{"id":15,"result":{}}')+sender.send(8,b'\x03\xe8'))
            reader.feed_eof()
            pipe=Pipes(reader,type("Writer",(),{"is_closing":lambda _s:True})())
            self.assertEqual(await client._receive_native(pipe,client._wire),{"id":15,"result":{}})
            with self.assertRaises(NativeQueueError):
                await client._receive_native(pipe,client._wire)
        finally:
            client._retire_wire()
            sender.close()

    def test_gateway_identical_wire_after_single_seal(self):
        if not runtime.core:
            self.skipTest("requires native core")
        counters = []
        cipher = GatewayCrypto("a"*32, "id", "bridge-演示", send_counter_handler=counters.append)
        phone = GatewayCrypto("a"*32, "id", "phone")
        for size, target in [(0,""),(1,"phone"),(2,"phone"),(120000,"phone")]:
            payload = {"message":"对照", "image":"x"*size}
            head, body = cipher.seal(payload, target)
            packet = {"type":"gateway_send", "clientMessageId":str(size), "payload":cipher.envelope(head,body)}
            if target:
                packet["targetDeviceId"] = target
            encoded = runtime.relay_wire(head, body, str(size), target)
            self.assertEqual(encoded, runtime.pack(packet).decode())
            self.assertEqual(phone.decrypt(json.loads(encoded)["payload"]), payload)
        self.assertEqual(counters,[1,2,3,4])

    async def test_server_client_interop_close_heartbeat_and_fragmentation(self):
        for use_server, use_client, compression in [
            (True,False,None), (False,True,None), (True,True,None), (True,True,"deflate")
        ]:
            with self.subTest(server=use_server,client=use_client,compression=compression):
                received = []
                counts = runtime.metrics.copy()
                async def peer(ws):
                    received.append(await ws.recv())
                    await ws.send("连接成功")
                    await ws.send([b"1",b"2",b"3"])
                    waiter = await ws.ping(b"xyz")
                    await asyncio.wait_for(waiter,2)
                    received.append(await ws.recv())
                    await ws.close(4001,"expired")
                async with websockets.serve(peer,"127.0.0.1",0,compression=compression,
                                            **(native_transport.options() if use_server else {})) as server:
                    uri = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/ws"
                    async with websockets.connect(uri,proxy=None,compression=compression,
                                                 **(native_transport.options(True) if use_client else {})) as ws:
                        await ws.send(["碎片","1","2"])
                        self.assertEqual(await ws.recv(),"连接成功")
                        self.assertEqual(await ws.recv(),b"123")
                        waiter = await ws.ping(b"client")
                        await asyncio.wait_for(waiter,2)
                        await ws.send(b"a"*150000)
                        with self.assertRaises(websockets.ConnectionClosedError) as exc:
                            await asyncio.wait_for(ws.recv(), 3)
                        self.assertEqual(exc.exception.rcvd.code,4001)
                self.assertEqual(received, ["碎片12", b"a"*150000])
                if runtime.core and native_transport.options():
                    self.assertEqual(runtime.metrics["ws_fault"], counts["ws_fault"])
                    for key,enabled in [("ws_client",use_client),("ws_server",use_server)]:
                        self.assertEqual(runtime.metrics[key]-counts[key],int(enabled and not compression))
                    if compression:
                        self.assertEqual(runtime.metrics["ws_compatible"]-counts["ws_compatible"],2)

    async def test_oversized_client_message_does_not_reach_handler(self):
        observed = []
        async def peer(ws):
            try:
                observed.append(await ws.recv())
            except websockets.ConnectionClosed:
                pass
        async with websockets.serve(peer,"127.0.0.1",0,compression=None,max_size=512,
                                    **native_transport.options()) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/ws"
            async with websockets.connect(url, proxy=None,compression=None) as ws:
                await ws.send(["a"*420,"b"*420])
                with self.assertRaises(websockets.ConnectionClosedError) as exc:
                    await asyncio.wait_for(ws.recv(), 3)
                self.assertEqual(exc.exception.rcvd.code,1009)
        self.assertEqual(observed,[])
