"""Narrow client for an already running local DeepSeek Harness Web Host.

The versioned wire contract is the one shipped by dsh 0.2.2-rc.5. The API Peer
is passive (interactions=none): this adapter never starts a Host, answers an
approval, changes a session setting, or accesses a provider credential.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from http.cookies import SimpleCookie
from typing import Any

import websockets
from websockets.asyncio.client import connect


PROTOCOL = 1
REQUESTS = frozenset({"dsh_list", "dsh_follow", "dsh_unfollow", "dsh_page", "dsh_send", "dsh_check"})
SESSION_ID = re.compile(r"[A-Za-z0-9._:-]{1,180}\Z")
REQUEST_ID = re.compile(r"[A-Za-z0-9._:-]{1,120}\Z")
# Unicode code points, not bytes. Keep one extra character while extracting
# public text so that a reply exactly at the bound is not marked truncated.
MAX_TEXT = 128 * 1024
HISTORY_BYTES = 768 * 1024
HISTORY_TEXT_COUNT = 15
FRAME_LIMIT = 16 * 1024 * 1024
Send = Callable[[dict[str, Any]], Awaitable[None]]


class HarnessError(Exception):
    def __init__(self, code: str, *, uncertain: bool = False) -> None:
        self.code = code if re.fullmatch(r"[a-zA-Z0-9/_-]{1,80}", code) else "unsupported-response"
        self.uncertain = uncertain
        super().__init__(self.code)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def parse_launch_link(value: str) -> tuple[str, str]:
    """Accept only the current process's explicit, tokenized loopback URL."""
    try:
        if not isinstance(value, str) or len(value) > 2048:
            raise ValueError
        url = urllib.parse.urlsplit(re.sub(r"^dsh web:\s*", "", value.strip(), flags=re.I))
        params = urllib.parse.parse_qs(url.query, strict_parsing=True)
        token, = params["token"]
        if (url.scheme != "http" or url.hostname not in ("127.0.0.1", "localhost") or
                not url.port or not 1024 <= url.port <= 65535 or url.username is not None or
                url.path not in ("", "/") or url.fragment or set(params) != {"token"} or
                not re.fullmatch(r"[A-Za-z0-9_-]{18,256}", token)):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        raise HarnessError("invalid-local-link") from None
    return f"http://127.0.0.1:{url.port}", token


def _http(url: str, cookie: str = "", payload: dict | None = None) -> tuple[int, Any, bytes]:
    # Explicitly ignore system proxy configuration and do not follow redirects.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    headers = {"Cookie": cookie} if cookie else {}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=None if payload is None else json.dumps(payload).encode(),
                                 headers=headers)
    try:
        with opener.open(req, timeout=8) as response:
            body = response.read(FRAME_LIMIT + 1)
            if len(body) > FRAME_LIMIT:
                raise HarnessError("response-too-large", uncertain=payload is not None)
            return response.status, response.headers, body
    except urllib.error.HTTPError as e:
        with e:
            return e.code, e.headers, b""
    except (OSError, ValueError):
        raise HarnessError("harness-offline", uncertain=payload is not None) from None


class HarnessWire:
    """One ephemeral API Peer and its one multiplexed stream socket."""

    def __init__(self) -> None:
        self.origin = ""
        self.cookie = ""
        self.socket: Any = None
        self.reader: asyncio.Task | None = None
        self.streams: dict[str, asyncio.Queue] = {}

    @property
    def ready(self) -> bool:
        return bool(self.socket is not None and self.reader is not None and not self.reader.done())

    async def connect(self, launch_link: str) -> None:
        await self.close()
        origin, token = parse_launch_link(launch_link)
        query = urllib.parse.urlencode({"token": token, "interactions": "none"})
        code, headers, _ = await asyncio.to_thread(_http, f"{origin}/connect?{query}")
        if code != 302:
            raise HarnessError("authorization-required" if code in (400, 401, 403) else "unsupported-version")
        location = urllib.parse.urljoin(origin + "/", headers.get("Location", ""))
        cookies = SimpleCookie()
        try:
            cookies.load(headers.get("Set-Cookie", ""))
        except Exception:
            raise HarnessError("unsupported-version") from None
        if location != f"{origin}/api/remote.mux" or len(cookies) != 1:
            raise HarnessError("unsupported-version")
        cookie = "; ".join(f"{key}={item.coded_value}" for key, item in cookies.items())
        try:
            # 16.x follows redirects by default. Reject all WebSocket redirects,
            # ensuring the loopback credential can never be forwarded elsewhere.
            class LocalConnect(connect):
                def process_redirect(self, exc: Exception) -> Exception:
                    return exc

            self.socket = await LocalConnect("ws" + location[4:], additional_headers={"Cookie": cookie},
                                             proxy=None, open_timeout=6, close_timeout=2, max_size=FRAME_LIMIT)
        except Exception:
            raise HarnessError("harness-offline") from None
        self.origin, self.cookie = origin, cookie
        self.reader = asyncio.create_task(self._receive(self.socket))
        # Validate the shipped RPC envelope before exposing this peer to Starly.
        try:
            value = await self.rpc("session/list", {"_request": {}})
            if not isinstance(value, dict) or not isinstance(value.get("items"), list):
                raise HarnessError("unsupported-version")
        except Exception:
            await self.close()
            raise

    async def _receive(self, socket: Any) -> None:
        try:
            async for frame in socket:
                message = json.loads(frame)
                if not isinstance(message, dict):
                    continue
                queue = self.streams.get(message.get("streamId"))
                if queue is None:
                    continue
                if queue.full():
                    # Dropping a delta silently would create a corrupt reply.
                    self._fail_queue(queue, "stream-overflow")
                    self.streams.pop(message["streamId"], None)
                    await socket.send(json.dumps({"type": "cancel", "streamId": message["streamId"]}))
                else:
                    queue.put_nowait(message)
        except (ValueError, TypeError, OSError, websockets.ConnectionClosed):
            pass
        finally:
            self.cookie = ""
            for queue in self.streams.values():
                self._fail_queue(queue, "harness-offline")

    @staticmethod
    def _fail_queue(queue: asyncio.Queue, code: str) -> None:
        while not queue.empty():
            queue.get_nowait()
        queue.put_nowait({"type": "error", "error": {"code": code}})

    async def rpc(self, method: str, args: dict[str, Any]) -> Any:
        writing = method == "session/prompt"
        if not self.ready:
            raise HarnessError("authorization-required")
        request_id = str(uuid.uuid4())
        code, _, raw = await asyncio.to_thread(_http, f"{self.origin}/api/{method}", self.cookie, {
            "type": "client-request", "rpcId": request_id, "method": method, "payload": {"args": args},
        })
        if code != 200:
            raise HarnessError("authorization-required" if code in (401, 403) else "harness-offline",
                               uncertain=writing and code not in (401, 403))
        try:
            reply = json.loads(raw)
            if reply["type"] != "server-response" or reply["rpcId"] != request_id:
                raise ValueError
            result = reply["result"]
            if result.get("ok") is True:
                return result.get("value")
            if result.get("ok") is False:
                code = str(result.get("error", {}).get("code", "harness-rejected"))
                raise HarnessError(code, uncertain=writing and code in ("gateway/internal", "gateway/cancelled"))
            raise ValueError
        except (ValueError, AttributeError, KeyError, TypeError):
            raise HarnessError("unsupported-response", uncertain=writing) from None

    async def follow(self, session_id: str) -> AsyncIterator[dict]:
        if not self.ready:
            raise HarnessError("authorization-required")
        socket = self.socket
        stream_id = str(uuid.uuid4())
        pending: asyncio.Queue = asyncio.Queue(512)
        self.streams[stream_id] = pending
        try:
            await socket.send(json.dumps({"type": "open", "streamId": stream_id, "endpoint": "session/follow",
                                          "payload": {"args": {"request": _history_request(session_id) |
                                                      {"assistantStream": True}}}}))
            while True:
                packet = await pending.get()
                if packet.get("type") != "item":
                    raise HarnessError(str(packet.get("error", {}).get("code", "stream-ended")))
                if isinstance(packet.get("value"), dict):
                    yield packet["value"]
        finally:
            self.streams.pop(stream_id, None)
            if self.socket is socket:
                try:
                    await socket.send(json.dumps({"type": "cancel", "streamId": stream_id}))
                except websockets.ConnectionClosed:
                    pass

    async def close(self) -> None:
        socket, task = self.socket, self.reader
        self.cookie, self.socket, self.reader = "", None, None
        if socket is not None:
            await socket.close()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        self.streams.clear()


def _history_request(session_id: str, before: int = 0) -> dict:
    result: dict[str, Any] = {"address": {"kind": "session", "sessionId": session_id}, "maxMessages": 28}
    if before:
        result["beforeSeq"] = before
    return result


def _as_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _text_blocks(value: Any) -> str:
    if isinstance(value, str):
        return value[:MAX_TEXT + 1]
    if not isinstance(value, list):
        return ""
    parts = []
    size = 0
    for block in value:
        item = _as_dict(block)
        if item.get("type") == "text" and isinstance(item.get("text"), str):
            part = item["text"][:MAX_TEXT + 1 - size]
            if parts:
                size += 1  # newline between blocks
            parts.append(part)
            size += len(part)
            if size > MAX_TEXT:
                break
    return "\n".join(parts)[:MAX_TEXT + 1]


def _compact_text(stream: Any) -> str:
    safe = []
    length = 0
    for value in stream if isinstance(stream, list) else []:
        record = _as_dict(value)
        if record.get("type") == "text-chunks" and isinstance(record.get("texts"), list):
            for part in record["texts"]:
                if isinstance(part, str):
                    part = part[:MAX_TEXT + 1 - length]
                    safe.append(part)
                    length += len(part)
                if length > MAX_TEXT:
                    return "".join(safe)
    return "".join(safe)


def transcript(event: Any) -> dict | None:
    event = _as_dict(event)
    kind, seq = event.get("type"), event.get("seq")
    if kind not in ("user/message", "assistant/message") or type(seq) is not int or not 1 <= seq < 2**53:
        return None
    data = _as_dict(event.get("data"))
    msg = _as_dict(data.get("message")) if kind == "assistant/message" else data
    source = _as_dict(msg.get("source"))
    if kind == "user/message" and source.get("kind") not in (None, "user", "user-rpc"):
        return None  # not system, synthetic input or tool output
    text = _text_blocks(msg.get("content"))
    if not text and kind == "assistant/message":
        text = _compact_text(data.get("stream"))
    if not text.strip():
        return None
    stamp = event.get("time")
    result = {"seq": seq, "role": "user" if kind == "user/message" else "assistant",
              "text": text[:MAX_TEXT], "time": stamp if type(stamp) is int else 0}
    if len(text) > MAX_TEXT:
        result["truncated"] = True
    return result


def history_view(frame: dict) -> dict:
    rows = {}
    earliest = 0
    for item in frame.get("records", []) if isinstance(frame.get("records"), list) else []:
        event = _as_dict(_as_dict(item).get("event"))
        seq = event.get("seq")
        if type(seq) is int and 1 <= seq < 2**53 and (not earliest or seq < earliest):
            earliest = seq
        message = transcript(event)
        if message is not None:
            rows[message["seq"]] = message
    # Keep a contiguous tail of whole messages. Older replies must remain
    # reachable, even across a page containing only non-public tool events.
    messages = []
    remaining = HISTORY_BYTES
    for key in sorted(rows, reverse=True)[:HISTORY_TEXT_COUNT]:
        size = len(json.dumps(rows[key], ensure_ascii=False, separators=(",", ":")).encode("utf-8")) + 1
        if messages and size > remaining:
            break
        messages.append(rows[key])
        remaining -= size
    messages.reverse()
    before = messages[0]["seq"] if messages else earliest
    return {"messages": messages, "hasMore": len(messages) < len(rows) or
            (frame.get("hasMore") is True and before > 1), "before": before}


def model_selection_view(value: Any) -> dict:
    """Only expose model routes from the selected Session's sequenced projection."""
    baseline = _as_dict(value)
    seq = baseline.get("asOfSeq")
    if type(seq) is not int or not -1 <= seq < 2**53:
        return {"asOfSeq": -1, "next": None, "lastUsed": None}
    selection = _as_dict(_as_dict(baseline.get("values")).get("modelSelection"))

    def route(candidate: Any) -> dict | None:
        fields = _as_dict(candidate)
        provider, model = fields.get("provider"), fields.get("model")
        if not all(isinstance(label, str) and 0 < len(label) <= 180 and
                   label == label.strip() and label.isprintable() for label in (provider, model)):
            return None
        return {"provider": provider, "model": model}

    return {"asOfSeq": seq, "next": route(selection.get("next")), "lastUsed": route(selection.get("lastUsed"))}


@dataclass
class Submission:
    digest: str
    status: str = "sending"
    code: str = ""


class DeepSeekBridge:
    """Per-Bridge DSH service. One watch per connected device, no shared chat broadcasts."""

    def __init__(self, wire: HarnessWire | None = None, *, lab: bool = False) -> None:
        self.wire = wire or HarnessWire()
        self.lab = lab
        self.watches: dict[object, tuple[str, str, asyncio.Task]] = {}
        self.receipts: OrderedDict[tuple[str, str], Submission] = OrderedDict()
        self.known: set[str] = set()
        self.auth_lock = asyncio.Lock()
        self.lab_prompt_sent = False
        self.lab_session = ""
        self.prompt_calls = 0

    async def authorize(self, launch_link: str) -> None:
        parse_launch_link(launch_link)
        async with self.auth_lock:
            await self._cancel_watches()
            await self.wire.connect(launch_link)
            self.known.clear()

    def detach(self, peer: object) -> None:
        watch = self.watches.pop(peer, None)
        if watch is not None:
            watch[2].cancel()

    async def _cancel_watches(self) -> None:
        tasks = [watch[2] for watch in self.watches.values()]
        for peer in list(self.watches):
            self.detach(peer)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def close(self) -> None:
        async with self.auth_lock:
            await self._cancel_watches()
            await self.wire.close()
            self.known.clear()

    async def _list(self) -> list[dict]:
        value = _as_dict(await self.wire.rpc("session/list", {"_request": {}}))
        rows = value.get("items")
        if not isinstance(rows, list):
            raise HarnessError("unsupported-version")
        result = []
        for raw in sorted((_as_dict(row) for row in rows),
                          key=lambda row: row["updatedAt"] if type(row.get("updatedAt")) is int else 0,
                          reverse=True):
            sid = raw.get("sessionId", "")
            if (not isinstance(sid, str) or not SESSION_ID.fullmatch(sid) or raw.get("origin") == "subagent" or
                    raw.get("formatStatus") == "migration-required" or (self.lab and sid != self.lab_session)):
                continue
            values = _as_dict(_as_dict(raw.get("projections")).get("values"))
            title = values.get("title", values.get("sessionTitle", values.get("session/title", raw.get("title"))))
            if isinstance(title, dict):
                title = title.get("title", title.get("text"))
            cwd = raw.get("cwd")
            project = re.split(r"[/\\]", cwd.rstrip("/\\"))[-1][:100] if isinstance(cwd, str) else ""
            result.append({"id": sid, "title": (title if isinstance(title, str) and title.strip() else
                                               "未命名会话" if raw.get("blank") else f"会话 · {sid[-8:]}")[:160],
                           "project": project, "running": raw.get("running") is True,
                           "updatedAt": raw["updatedAt"] if type(raw.get("updatedAt")) is int else 0})
            if len(result) == 160:
                break
        self.known = {row["id"] for row in result}
        return result

    async def handle(self, peer: object, message: dict, send: Send) -> None:
        op, rid, sid = message.get("type"), message.get("id", ""), message.get("sessionId", "")
        if not isinstance(op, str) or op not in REQUESTS or not isinstance(rid, str) or not REQUEST_ID.fullmatch(rid):
            return
        async def reply(kind: str, **fields: Any) -> None:
            await send({"type": kind, "id": rid, "sessionId": sid if isinstance(sid, str) else "", **fields})

        try:
            if op == "dsh_unfollow":
                watch = self.watches.get(peer)
                if watch and message.get("watchId") == watch[1]:
                    self.detach(peer)
                return
            if op == "dsh_list":
                await reply("dsh_sessions", sessions=await self._list())
                return
            if not isinstance(sid, str) or not SESSION_ID.fullmatch(sid):
                raise HarnessError("unknown-session")
            watch = self.watches.get(peer)
            if op == "dsh_follow":
                if sid not in self.known:
                    raise HarnessError("unknown-session")
                self.detach(peer)
                task = asyncio.create_task(self._stream(peer, sid, rid, send))
                self.watches[peer] = (sid, rid, task)
                return
            if op == "dsh_check":
                if sid not in self.known:
                    raise HarnessError("unknown-session")
                nonce = message.get("requestId")
                if not isinstance(nonce, str) or not REQUEST_ID.fullmatch(nonce):
                    raise HarnessError("invalid-request")
                state = await self._check(sid, nonce)
                await reply("dsh_receipt", requestId=nonce, status=state.status, code=state.code)
                return
            if not watch or watch[:2] != (sid, message.get("watchId")):
                raise HarnessError("watch-required")
            if op == "dsh_page":
                before = message.get("before")
                if type(before) is not int or not 1 <= before < 2**53:
                    raise HarnessError("invalid-cursor")
                frame = await self.wire.rpc("session/events", {"request": _history_request(sid, before)})
                await reply("dsh_history", watchId=watch[1], **history_view(_as_dict(frame)))
            elif op == "dsh_send":
                result = await self._submit(sid, rid, message)
                await reply("dsh_receipt", requestId=rid, status=result.status, code=result.code)
        except HarnessError as exc:
            await reply("dsh_error", code=exc.code, operation=op)

    async def _stream(self, peer: object, sid: str, watch_id: str, send: Send) -> None:
        current, last_index, revision = "", -1, 0
        last_message_seq = 0
        live_length, truncated = 0, False
        staged: list[str] = []
        loop = asyncio.get_running_loop()
        flush: asyncio.TimerHandle | None = None
        pump: asyncio.Task | None = None
        model_view = model_selection_view(None)
        model_after = -1
        model_read: asyncio.Task | None = None
        lock = asyncio.Lock()

        async def push(kind: str, **fields: Any) -> None:
            nonlocal revision
            async with lock:
                if self.watches.get(peer, (None, None))[:2] != (sid, watch_id):
                    return
                revision += 1
                await send({"type": kind, "sessionId": sid, "watchId": watch_id, "revision": revision, **fields})

        async def refresh_model() -> None:
            nonlocal model_view
            while model_view["asOfSeq"] < model_after:
                after = model_after
                # Use the official fold for "next" and "last used"; a pending
                # desktop choice may coexist with an already prepared request.
                # Never hold up conversation deltas for this passive metadata read.
                try:
                    value = _as_dict(await self.wire.rpc("session/projections", {"request": {"sessionId": sid}}))
                except (HarnessError, OSError, TimeoutError, websockets.ConnectionClosed):
                    value = {}
                updated = model_selection_view(value if value.get("kind") == "sequenced" else None)
                if updated["asOfSeq"] < after:
                    updated = {"asOfSeq": after, "next": None, "lastUsed": None}
                if updated["asOfSeq"] < model_after:
                    continue  # a newer desktop choice arrived during this read
                changed = any(updated[key] != model_view[key] for key in ("next", "lastUsed"))
                model_view = updated
                if changed:
                    async with lock:
                        if self.watches.get(peer, (None, None))[:2] != (sid, watch_id):
                            return
                        # Old clients ignore this metadata-only frame. It does
                        # not consume the conversation revision or scroll it.
                        await send({"type": "dsh_model", "sessionId": sid,
                                    "watchId": watch_id, "modelSelection": updated})

        async def publish_delta() -> None:
            # A slow link may receive more chunks while the send awaits I/O.
            # Keep one writer and coalesce that backlog instead of launching
            # an unbounded chain of overlapping sends for the same watch.
            while staged:
                value = "".join(staged)
                staged.clear()
                await push("dsh_delta", attempt=current, text=value, truncated=truncated)

        def tick() -> None:
            nonlocal pump, flush
            flush = None
            pump = asyncio.create_task(publish_delta())
            pump.add_done_callback(lambda task: task.exception() if not task.cancelled() else None)

        async def flush_now(*, discard: bool = False) -> None:
            nonlocal flush, pump
            if flush is not None:
                flush.cancel()
                flush = None
            if discard:
                staged.clear()
            if pump is not None:
                await pump
                pump = None
            await publish_delta()

        try:
            async with asyncio.timeout(10) as timeout:
                async for value in self.wire.follow(sid):
                    if value.get("type") == "snapshot":
                        timeout.reschedule(None)
                        base = _as_dict(_as_dict(value.get("assistantStream")).get("activeAttempt"))
                        attempt = str(base.get("attemptId") or "")
                        index = int(base.get("nextIndex", 0)) - 1
                        if attempt and attempt == current and index < last_index:
                            continue  # late snapshot must not rewind the same attempt
                        # The snapshot includes every chunk before nextIndex.
                        # Pending chunks must never cross this barrier or be
                        # tagged with the replacement attempt's identity.
                        await flush_now(discard=True)
                        current, last_index = attempt, index
                        live = _compact_text(base.get("stream")) if current else ""
                        live_length, truncated = min(MAX_TEXT, len(live)), len(live) > MAX_TEXT
                        model_view = model_selection_view(value.get("projections"))
                        history = history_view(value)
                        if history["messages"]:
                            last_message_seq = max(last_message_seq, history["messages"][-1]["seq"])
                        await push("dsh_snapshot", **history, attempt=current,
                                   live=live[:MAX_TEXT], truncated=truncated,
                                   modelSelection=model_view)
                    elif value.get("type") == "assistant-stream":
                        frame = _as_dict(value.get("frame"))
                        attempt = str(frame.get("attemptId") or "")
                        event = frame.get("type")
                        if not attempt:
                            continue
                        if event == "start":
                            if current == attempt:
                                continue
                            await flush_now()
                            current, live_length, truncated, last_index = attempt, 0, False, -1
                            await push("dsh_live_start", attempt=current)
                        elif event == "chunk" and attempt == current:
                            index = frame.get("index")
                            if type(index) is not int or index <= last_index:
                                continue
                            if index != last_index + 1:
                                raise HarnessError("stream-gap")
                            last_index = index
                            chunk = _as_dict(frame.get("chunk"))
                            text = chunk.get("text")
                            if chunk.get("type") == "text-delta" and isinstance(text, str) and text and not truncated:
                                delta = text[:MAX_TEXT - live_length]
                                truncated = len(delta) < len(text)
                                live_length += len(delta)
                                staged.append(delta)
                                if flush is None and (pump is None or pump.done()):
                                    flush = loop.call_later(.05, tick)
                        elif event == "end" and attempt == current:
                            await flush_now()
                            result = _as_dict(frame.get("outcome"))
                            # If the durable assistant event hasn't arrived yet, leave
                            # its visible text in place until that event replaces it.
                            if result.get("eventType") != "assistant/message":
                                await push("dsh_live_end", attempt=current)
                                current = ""
                    elif value.get("type") == "event":
                        raw = _as_dict(value.get("event"))
                        seq, kind = raw.get("seq"), raw.get("type")
                        if (kind in ("model/selection", "request/header") and
                                type(seq) is int and model_view["asOfSeq"] < seq < 2**53):
                            model_after = max(model_after, seq)
                            if model_read is None or model_read.done():
                                model_read = asyncio.create_task(refresh_model())
                                model_read.add_done_callback(lambda task: task.exception() if not task.cancelled() else None)
                        record = transcript(raw)
                        # Replayed history can correct a previous message. It must
                        # not consume the attempt that is still streaming now.
                        completed = (kind == "assistant/message" and type(seq) is int and
                                     last_message_seq < seq < 2**53)
                        if record is not None:
                            await flush_now()
                            last_message_seq = max(last_message_seq, record["seq"])
                            await push("dsh_message", message=record, settles=current if completed else "")
                        elif completed and current:
                            # A tool-only assistant event has no shareable text.
                            await flush_now()
                            await push("dsh_live_end", attempt=current)
                        if completed:
                            last_message_seq = seq
                            current = ""
        except (HarnessError, TimeoutError, OSError, ValueError, TypeError, websockets.ConnectionClosed) as exc:
            try:
                await push("dsh_stream_closed", code=exc.code if isinstance(exc, HarnessError) else "stream-ended")
            except (OSError, websockets.ConnectionClosed):
                pass
        finally:
            if flush is not None:
                flush.cancel()
            if pump is not None and not pump.done():
                pump.cancel()
                await asyncio.gather(pump, return_exceptions=True)
            if model_read is not None and not model_read.done():
                model_read.cancel()
                await asyncio.gather(model_read, return_exceptions=True)
            if self.watches.get(peer, (None, None))[:2] == (sid, watch_id):
                self.watches.pop(peer, None)

    @staticmethod
    def upstream_id(sid: str, nonce: str) -> str:
        # Same identity after transport switch, Bridge restart, or a lost reply.
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"starly:deepseek:{sid}:{nonce}"))

    async def _check(self, sid: str, nonce: str) -> Submission:
        previous = self.receipts.get((sid, nonce))
        if previous is not None and previous.status != "uncertain":
            return previous
        upstream = self.upstream_id(sid, nonce)
        state = _as_dict(await self.wire.rpc("session/state", {"request": {"sessionId": sid}}))
        if any(_as_dict(row).get("rpcId") == upstream for row in (state.get("queue") or [])):
            return Submission("", "accepted")
        page = _as_dict(await self.wire.rpc("session/events", {"request": _history_request(sid)}))
        for row in page.get("records", []):
            event = _as_dict(_as_dict(row).get("event"))
            if (event.get("type") == "user/message" and
                    _as_dict(_as_dict(event.get("data")).get("source")).get("rpcId") == upstream):
                return Submission("", "accepted")
        return previous or Submission("", "uncertain", "no-receipt")

    async def _submit(self, sid: str, nonce: str, message: dict) -> Submission:
        text = message.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            raise HarnessError("invalid-text")
        try:
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        except UnicodeError:
            raise HarnessError("invalid-text") from None
        key = (sid, nonce)
        existing = self.receipts.get(key)
        if existing is not None:
            if existing.digest != digest:
                raise HarnessError("request-conflict")
            return existing
        expiry = message.get("expiresAt")
        if type(expiry) is not int or not 0 < expiry - time.time() * 1000 <= 90_000:
            raise HarnessError("request-expired")
        if not self.wire.ready:
            raise HarnessError("authorization-required")
        if self.lab:
            # Only one harmless test prompt may reach the real Harness from a lab.
            if self.lab_prompt_sent or not re.fullmatch(r"STARLY_DSH_LAB_[A-F0-9]{8}", text):
                raise HarnessError("lab-send-restricted")
            self.lab_prompt_sent = True
            state = _as_dict(await self.wire.rpc("session/state", {"request": {"sessionId": sid}}))
            if state.get("active") is not True or state.get("running") is not False or state.get("queue") != [] or state.get("pendingInput") != []:
                raise HarnessError("lab-session-not-idle")
            text += "。这是显示测试，不调用任何工具，不读取文件，不执行操作。请直接输出分五段的约 400 字四季短文，末尾写‘收到测试’。"
        if len(self.receipts) >= 1024:
            oldest = next((k for k, receipt in self.receipts.items() if receipt.status != "sending"), None)
            if oldest is None:
                raise HarnessError("busy")
            self.receipts.pop(oldest)
        receipt = self.receipts[key] = Submission(digest)
        self.prompt_calls += 1
        try:
            value = await self.wire.rpc("session/prompt", {"request": {
                "requestId": self.upstream_id(sid, nonce), "sessionId": sid, "mode": "queue",
                "content": [{"type": "text", "text": text}],
            }})
            if _as_dict(value).get("accepted") is not True:
                raise HarnessError("no-receipt", uncertain=True)
            receipt.status = "accepted"
        except HarnessError as error:
            receipt.status, receipt.code = ("uncertain" if error.uncertain else "rejected"), error.code
        except asyncio.CancelledError:
            receipt.status, receipt.code = "uncertain", "no-receipt"
            raise
        except Exception:
            # No unexpected transport failure may release a possibly consumed
            # identity or close the shared Starly connection.
            receipt.status, receipt.code = "uncertain", "no-receipt"
        return receipt
