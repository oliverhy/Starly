"""Isolated replay/stream witness for the signed HarmonyOS app.

Run with the exact test session ID and a prior committed test marker.
Uses the production DeepSeekBridge protocol, but no Starly config, discovery,
Codex client, or Gateway. Only the earlier user-approved session can be read.
"""
from __future__ import annotations

import argparse
import asyncio
import hmac
import json
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import websockets
from websockets.asyncio.server import serve

from .deepseek_harness import DeepSeekBridge, HarnessError, PROTOCOL, REQUESTS, SESSION_ID, transcript


def announce(event: str, **fields) -> None:
    print(json.dumps({"event": event, **fields}, ensure_ascii=True), flush=True)


class Lab:
    def __init__(self, session_id: str, prior_marker: str) -> None:
        self.service = DeepSeekBridge(lab=True)
        self.prior_marker = prior_marker
        self.candidate = session_id
        self.path = "/deepseek/" + secrets.token_hex(24)
        self.operator = "/" + secrets.token_hex(18)
        self.marker = "STARLY_DSH_LAB_" + secrets.token_hex(4).upper()
        self.client = None
        self.stop = asyncio.Event()
        self.loop = asyncio.get_running_loop()
        self.auth_in_progress = False
        self.duplicate_accepted = False
        self.accepted = False
        self.snapshots = 0
        self.live_batches = 0
        self.first_reply_seq = 0
        self.user_seq = 0
        self.error = ""
        self.verified = False
        self.receipt_checks = 0

    async def authorize(self, value: str) -> None:
        if self.auth_in_progress or self.service.lab_session:
            raise HarnessError("already-authorized")
        self.auth_in_progress = True
        stage = "api-peer"
        try:
            await self.service.authorize(value)
            stage = "exact-session"
            page = await self.service.wire.rpc("session/events", {"request": {
                "address": {"kind": "session", "sessionId": self.candidate}, "maxMessages": 14}})
            matching = [transcript(row.get("event")) for row in page.get("records", []) if isinstance(row, dict)]
            if sum(1 for row in matching if row and row["role"] == "user" and self.prior_marker in row["text"]) != 1:
                raise HarnessError("previous-test-session-not-matched")
            self.service.lab_session = self.candidate
            self.error = ""
            announce("authorized", priorSessionMatched=True)
        except Exception as exc:
            self.error = exc.code if isinstance(exc, HarnessError) else "harness-authorization-failed"
            announce("authorization-rejected", stage=stage, code=self.error)
            await self.service.close()
            raise
        finally:
            self.auth_in_progress = False

    async def app(self, socket) -> None:
        if (socket.remote_address[0] != "127.0.0.1" or not hmac.compare_digest(socket.request.path, self.path)
                or self.client is not None):
            await socket.close(code=4003, reason="isolated test authorization required")
            return
        self.client = socket
        announce("app-connected")
        try:
            await socket.send(json.dumps({"type": "dsh_ready", "dshProtocol": PROTOCOL}))
            async for raw in socket:
                if not isinstance(raw, str):
                    continue
                try:
                    request = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(request, dict) or not isinstance(request.get("type"), str) or request.get("type") not in REQUESTS:
                    continue
                if not self.service.lab_session:
                    await socket.send(json.dumps({"type": "dsh_error", "id": str(request.get("id", ""))[:120],
                                                  "operation": request.get("type"), "code": "authorization-required"}))
                    continue
                if request.get("type") == "dsh_send" and request.get("text") != self.marker:
                    await socket.send(json.dumps({"type": "dsh_error", "id": str(request.get("id", ""))[:120],
                                                  "sessionId": self.service.lab_session,
                                                  "operation": "dsh_send", "code": "lab-send-restricted"}))
                    continue

                async def emit(payload: dict) -> None:
                    await socket.send(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
                    kind = payload.get("type")
                    if kind == "dsh_snapshot":
                        self.snapshots += 1
                        announce("snapshot-forwarded", messages=len(payload.get("messages", [])))
                    elif kind == "dsh_receipt" and payload.get("status") == "accepted":
                        self.accepted = True
                    elif kind == "dsh_delta" and self.user_seq and not self.first_reply_seq:
                        self.live_batches += 1
                    elif kind == "dsh_message":
                        row = payload["message"]
                        if row["role"] == "user" and self.marker in row["text"]:
                            self.user_seq = row["seq"]
                        if row["role"] == "assistant" and self.user_seq and row["seq"] > self.user_seq and not self.first_reply_seq:
                            self.first_reply_seq = row["seq"]
                            asyncio.create_task(self.verify())

                await self.service.handle(socket, request, emit)
                if (request.get("type") == "dsh_send" and self.accepted and not self.duplicate_accepted
                        and self.service.prompt_calls == 1):
                    # Replay the exact app envelope into the same Bridge handler.
                    # An already-acknowledged upstream identity must not issue another prompt.
                    async def replay_receipt(payload: dict) -> None:
                        self.duplicate_accepted = payload.get("type") == "dsh_receipt" and payload.get("status") == "accepted"
                    await self.service.handle(socket, request, replay_receipt)
                    announce("duplicate-envelope-checked", accepted=self.duplicate_accepted, promptCalls=self.service.prompt_calls)
        except websockets.ConnectionClosed:
            pass
        finally:
            self.service.detach(socket)
            if self.client is socket:
                self.client = None

    async def verify(self) -> None:
        self.receipt_checks += 1
        if self.receipt_checks != 1:
            return
        await asyncio.sleep(.5)
        try:
            history = await self.service.wire.rpc("session/events", {"request": {
                "address": {"kind": "session", "sessionId": self.service.lab_session}, "maxMessages": 15}})
            messages = [transcript(row.get("event")) for row in history.get("records", []) if isinstance(row, dict)]
            count = sum(1 for row in messages if row and row["role"] == "user" and self.marker in row["text"])
            found_reply = any(row and row["seq"] == self.first_reply_seq and row["role"] == "assistant" for row in messages)
            self.verified = (count == 1 and found_reply and self.duplicate_accepted and self.service.prompt_calls == 1
                             and self.live_batches >= 2 and self.snapshots > 0)
            announce("same-session-verified" if self.verified else "verification-incomplete", promptCalls=self.service.prompt_calls,
                     userMessages=count, assistantRecorded=found_reply, liveBatchesBeforeCommit=self.live_batches,
                     snapshotCount=self.snapshots, duplicateAcknowledged=self.duplicate_accepted,
                     userSeq=self.user_seq, assistantSeq=self.first_reply_seq, marker=self.marker)
        except Exception as exc:
            self.error = exc.code if isinstance(exc, HarnessError) else "cannot-verify-journal"
            announce("verification-incomplete", reason=self.error)

    def status(self) -> dict:
        return {"authorized": bool(self.service.lab_session), "appConnected": self.client is not None,
                "snapshots": self.snapshots, "accepted": self.accepted, "duplicateAccepted": self.duplicate_accepted,
                "promptCalls": self.service.prompt_calls, "streamBatches": self.live_batches,
                "verified": self.verified, "error": self.error}

    def start_operator(self) -> ThreadingHTTPServer:
        lab = self

        class Operator(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass  # never log the tokenized local login link

            def response(self, status, value, mime="application/json; charset=utf-8", nonce=""):
                wire = (json.dumps(value) if mime.startswith("application/json") else value).encode()
                self.send_response(status)
                self.send_header("Content-Type", mime)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Length", str(len(wire)))
                if nonce:
                    self.send_header("Content-Security-Policy", "default-src 'none'; connect-src 'self'; "
                                     f"script-src 'nonce-{nonce}'; frame-ancestors 'none'; form-action 'none'")
                self.end_headers()
                self.wfile.write(wire)

            def do_GET(self):
                if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                    return self.response(404, {})
                if self.path == lab.operator + "/state":
                    return self.response(200, lab.status())
                if self.path != lab.operator:
                    return self.response(404, {})
                nonce = secrets.token_hex(16)
                self.response(200, f'''<!doctype html><meta charset="utf-8"><title>Starly DeepSeek 独立测试</title>
<h1>Starly · DeepSeek 独立测试</h1><p>仅允许使用上次已选定的测试会话，不改正式 Bridge 或 Codex。</p>
<label>贴入本机 dsh web 启动终端的完整链接 <input id="url" type="password" size="62" autocomplete="off"></label>
<button id="allow">本机授权</button><pre id="state">等待授权</pre>
<script nonce="{nonce}">
const u=document.querySelector('#url'),s=document.querySelector('#state'),b=document.querySelector('#allow');
async function status() {{const r=await fetch(location.pathname+'/state');const j=await r.json();
 s.textContent=j.verified?'同一会话验证通过':j.error?j.error:j.authorized?'已授权上次测试会话，等待 .70 客户端验证':'等待本机授权';}}
b.onclick=async() => {{const t=u.value;u.value='';b.disabled=true;try {{const r=await fetch(location.pathname,
 {{method:'POST',headers:{{'Content-Type':'text/plain'}},body:t}});if(!r.ok){{s.textContent=(await r.json()).error;b.disabled=false;}}
 else await status();}}catch(_e){{s.textContent='未能连接测试 Bridge';b.disabled=false;}}}};
setInterval(()=>status().catch(()=>{{}}),1300);
</script>''', "text/html; charset=utf-8", nonce)

            def do_POST(self):
                expected = f"127.0.0.1:{self.server.server_port}"
                if self.headers.get("Host") != expected or self.headers.get("Origin") != "http://" + expected:
                    return self.response(404, {})
                if self.path == lab.operator + "/stop":
                    self.response(200, {"ok": True})
                    lab.loop.call_soon_threadsafe(lab.stop.set)
                    return
                if self.path != lab.operator or self.headers.get("Content-Type") != "text/plain":
                    return self.response(404, {})
                size = self.headers.get("Content-Length", "")
                if not size.isdigit() or not 1 <= int(size) <= 2048:
                    return self.response(400, {"error": "invalid-local-link"})
                try:
                    link = self.rfile.read(int(size)).decode("utf-8")
                    future = asyncio.run_coroutine_threadsafe(lab.authorize(link), lab.loop)
                    future.result(timeout=30)
                    self.response(200, {"ok": True})
                except Exception as exc:
                    self.response(409, {"error": exc.code if isinstance(exc, HarnessError) else "authorization-failed"})

        server = ThreadingHTTPServer(("127.0.0.1", 0), Operator)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server


async def run(session_id: str, prior_marker: str) -> None:
    lab = Lab(session_id, prior_marker)
    operator = lab.start_operator()
    try:
        async with serve(lab.app, "127.0.0.1", 0, max_size=65536, close_timeout=2) as server:
            port = server.sockets[0].getsockname()[1]
            announce("isolated-bridge-ready", port=port, appKey=lab.path.rsplit("/", 1)[-1],
                     authUrl=f"http://127.0.0.1:{operator.server_port}{lab.operator}", testMarker=lab.marker)
            try:
                await asyncio.wait_for(lab.stop.wait(), 15 * 60)
            except TimeoutError:
                announce("expired", **lab.status())
    finally:
        operator.shutdown()
        operator.server_close()
        await lab.service.close()
        announce("stopped", **lab.status())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--prior-marker", required=True)
    p.add_argument("--session-id", required=True)
    args = p.parse_args()
    if not re.fullmatch(r"STARLY_DSH_TEST_[A-F0-9]{10}", args.prior_marker) or not SESSION_ID.fullmatch(args.session_id):
        p.error("explicit prior test session and marker required")
    asyncio.run(run(args.session_id, args.prior_marker))
