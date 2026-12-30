"""Compare both DeepSeek adapters against the same in-process, loopback-only fake Harness.

No application profile, real launch token, user session, browser or real model is used.
"""
import argparse
import asyncio
import contextlib
import json
import os
from pathlib import Path
import secrets
import tempfile
import time
from urllib.parse import parse_qs, urlsplit
import uuid

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed
from pc.deepseek_harness import DeepSeekBridge
from pc.test_deepseek_harness import FakeWire, event, live, projection

HOST = "127.0.0.1"
NEXT = {"provider": "deepseek", "model": "deepseek-v4-pro"}
LAST = {"provider": "deepseek", "model": "deepseek-v4-flash"}


class LocalHarness:
    def __init__(self):
        self.fake = FakeWire()
        self.fake.snapshot_projections = projection(
            1, next_model=NEXT | {"apiKey": "never-show-credentials"}, last_model=LAST)
        self.fake.next_projection = projection(2, next_model=NEXT, last_model=NEXT)
        self.token = secrets.token_urlsafe(24)
        self.cookie = "test=" + secrets.token_hex(12)
        self.errors = []
        self.stream = None
        self.upgrades = 0
        self.logins = 0
        self.handler_tasks = set()

    async def __aenter__(self):
        self.ws = await serve(self.on_ws, HOST, 0, compression=None, close_timeout=0.5)
        self.inner = self.ws.sockets[0].getsockname()[1]
        self.http = await asyncio.start_server(self.on_http, HOST, 0)
        self.port = self.http.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *args):
        self.http.close()
        await self.http.wait_closed()
        self.ws.close()
        await self.ws.wait_closed()
        tasks = list(self.handler_tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        assert not self.errors, self.errors

    async def push(self, packet):
        ws, stream = self.stream
        await ws.send(json.dumps({"streamId": stream, "type": "item", "value": packet},
                                 ensure_ascii=False))

    async def on_ws(self, ws):
        self.upgrades += 1
        try:
            async for raw in ws:
                msg = json.loads(raw)
                if msg["type"] == "open":
                    assert msg["endpoint"] == "session/follow"
                    request = msg["payload"]["args"]["request"]
                    assert request["address"] == {"kind": "session", "sessionId": "selected"}
                    assert request["assistantStream"] is True and request["maxMessages"] == 28
                    self.stream = (ws, msg["streamId"])
                    snapshot = await anext(self.fake.follow("selected"))
                    await self.push(snapshot)
                elif msg["type"] in ("cancel", "close"):
                    self.stream = None
                else:
                    raise AssertionError("unknown operation")
        except ConnectionClosed:
            pass
        except Exception as e:
            self.errors.append(("websocket", type(e).__name__, str(e)[:60]))

    @staticmethod
    async def relay(reader, writer):
        while data := await reader.read(16384):
            writer.write(data)
            await writer.drain()

    async def tunnel(self, header, reader, writer):
        src, dest = await asyncio.open_connection(HOST, self.inner)
        dest.write(header)
        io = [asyncio.create_task(self.relay(reader, dest)),
              asyncio.create_task(self.relay(src, writer))]
        try:
            await asyncio.wait(io, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in io:
                task.cancel()
            await asyncio.gather(*io, return_exceptions=True)
            dest.close()

    async def on_http(self, reader, writer):
        task = asyncio.current_task()
        self.handler_tasks.add(task)
        try:
            raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 4)
            first, *lines = raw.decode("ascii").split("\r\n")
            method, target, _ = first.split(" ")
            headers = {s.partition(":")[0].lower(): s.partition(":")[2].strip() for s in lines if s}
            url = urlsplit(target)
            assert headers["host"] == f"{HOST}:{self.port}"
            if url.path == "/connect":
                assert method == "GET" and parse_qs(url.query) == {
                    "token": [self.token], "interactions": ["none"]}
                self.logins += 1
                writer.write(("HTTP/1.1 302 Found\r\nLocation: /api/remote.mux\r\n"
                              f"Set-Cookie: {self.cookie}; HttpOnly; Path=/\r\n"
                              "Content-Length: 0\r\nConnection: close\r\n\r\n").encode())
            else:
                assert headers["cookie"] == self.cookie and not url.query
                if url.path == "/api/remote.mux" and method == "GET":
                    await self.tunnel(raw, reader, writer)
                    return
                assert method == "POST"
                length = int(headers["content-length"])
                assert 0 < length < 65536
                req = json.loads(await reader.readexactly(length))
                assert url.path == "/api/" + req["method"] and req["type"] == "client-request"
                result = await self.fake.rpc(req["method"], req["payload"]["args"])
                data = json.dumps({"type": "server-response", "rpcId": req["rpcId"],
                                   "result": {"ok": True, "value": result}}).encode()
                writer.write(("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                              f"Content-Length: {len(data)}\r\nConnection: close\r\n\r\n").encode() + data)
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionResetError):
            pass
        except Exception as e:
            self.errors.append(("http", type(e).__name__, str(e)[:60]))
        finally:
            writer.close()
            self.handler_tasks.discard(task)


@contextlib.asynccontextmanager
async def adapter(service, exe):
    if exe is None:
        queue = asyncio.Queue()
        old = DeepSeekBridge()
        try:
            await old.authorize(f"http://{HOST}:{service.port}/?token={service.token}")
            async def send(packet):
                await old.handle("p", packet, queue.put)
            yield send, queue.get
        finally:
            await old.close()
        return
    with tempfile.TemporaryDirectory(prefix="starly-qa-") as temp:
        (Path(temp) / ".qa-only").touch()
        env = dict(os.environ, APPDATA=temp, LOCALAPPDATA=temp, CODEX_HOME=temp, HOME=temp,
                   NO_PROXY="127.0.0.1,localhost")
        proc = await asyncio.create_subprocess_exec(
            str(exe), "dsh", cwd=temp, env=env, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        async def send(packet):
            proc.stdin.write(json.dumps(packet, ensure_ascii=False).encode() + b"\n")
            await proc.stdin.drain()

        async def get():
            data = await proc.stdout.readline()
            assert data, "probe exited before response"
            return json.loads(data)
        try:
            await send({"port": service.port, "token": service.token})
            assert await asyncio.wait_for(get(), 7) == {"ready": True}
            yield send, get
        finally:
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                raise
            errors = await proc.stderr.read()
            assert service.token.encode() not in errors and service.cookie.encode() not in errors
            assert proc.returncode == 0, ("probe", proc.returncode, errors[:380])


async def scenario(exe):
    results = {}
    sid = "selected"
    async with LocalHarness() as server, adapter(server, exe) as (transport, get):
        async def send(pkt):
            # Defaults from entry/src/main/ets/model/DeepSeekModels.ets::DeepSeekRequest.
            await transport({"type":"","id":"","sessionId":"","watchId":"","requestId":"",
                             "text":"","before":0,"expiresAt":0}|pkt)
        async def receive(kind):
            for _ in range(8):
                pkt = await asyncio.wait_for(get(), 6)
                encoded = json.dumps(pkt)
                for private in ("never-show-credentials", "never-show-thought", "duplicate-index",
                                "private", server.token, server.cookie):
                    assert private not in encoded, "client received private or duplicate data"
                if pkt["type"] != kind and pkt["type"] == "dsh_model":
                    continue
                assert pkt["type"] == kind, (kind, pkt["type"], pkt.get("code"))
                results.setdefault(kind, []).append(pkt)
                return pkt
            raise AssertionError("excess events")

        await send({"type": "dsh_list", "id": "list"})
        sessions = (await receive("dsh_sessions"))["sessions"]
        assert [s["id"] for s in sessions] == [sid] and sessions[0]["project"] == "Example"
        await send({"type": "dsh_follow", "id": "denied", "sessionId": "internal"})
        assert (await receive("dsh_error"))["code"] == "unknown-session"
        await send({"type": "dsh_follow", "id": "watch", "sessionId": sid})
        snapshot = await receive("dsh_snapshot")
        assert snapshot["messages"][0]["text"] == "history" and snapshot["modelSelection"]["next"] == NEXT
        active = {"watchId": "watch", "sessionId": sid}
        await send(active | {"type": "dsh_page", "id": "past", "before": 1})
        assert (await receive("dsh_history"))["messages"] == []
        await server.push(live("start"))
        assert (await receive("dsh_live_start"))["attempt"] == "a"
        for i, kind, value in ((0, "reasoning-delta", "never-show-thought"),
                               (1, "text-delta", "公开"), (1, "text-delta", "duplicate-index")):
            await server.push(live("chunk", index=i, chunk={"type": kind, "text": value}))
        assert (await receive("dsh_delta"))["text"] == "公开"
        await server.push({"type": "event", "event": event("assistant", 2, "公开")})
        assert (await receive("dsh_message"))["message"]["text"] == "公开"
        message = active | {"type": "dsh_send", "id": "stable-id", "text": "offline-mock",
                            "expiresAt": int(time.time() * 1000) + 15000}
        for _ in range(2):
            await send(message)
            assert (await receive("dsh_receipt"))["status"] == "accepted"
        await send(message | {"text": "altered"})
        assert (await receive("dsh_error"))["code"] == "request-conflict"
        await send({"type": "dsh_check", "sessionId": sid, "requestId": "stable-id", "id": "check"})
        assert (await receive("dsh_receipt"))["status"] == "accepted"
        await send(active | {"type": "dsh_unfollow", "id": "detach"})
        await send(message | {"id": "no-watch"})
        assert (await receive("dsh_error"))["code"] == "watch-required"
        assert server.logins == server.upgrades == 1
        prompts = [value["request"] for method, value in server.fake.calls if method == "session/prompt"]
        assert prompts == [{"sessionId": sid, "mode": "queue",
                            "requestId": str(uuid.uuid5(uuid.NAMESPACE_URL, "starly:deepseek:selected:stable-id")),
                            "content": [{"type": "text", "text": "offline-mock"}]}]
    return results


async def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--reference-only", action="store_true")
    group.add_argument("--probe", type=Path)
    args = parser.parse_args()
    reference = await scenario(None)
    if args.probe:
        current = await scenario(args.probe.resolve(strict=True))
        for kind in sorted(set(current) | set(reference)):
            assert current.get(kind) == reference.get(kind), (kind, current.get(kind), reference.get(kind))
    print(json.dumps({"dsh": "legacy+native" if args.probe else "legacy", "loopbackOnly": True,
                      "eventsCompared": sum(map(len, reference.values())), "promptsPerRun": 1}))


if __name__ == "__main__":
    asyncio.run(main())
