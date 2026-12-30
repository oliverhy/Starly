from __future__ import annotations

import asyncio
import base64
from collections import deque
import hashlib
import json
import os
import re
import secrets
import struct
import time
from pathlib import Path
from typing import Any, Callable

from websockets.utils import apply_mask

if __package__:
    from . import bridge_runtime as runtime
else:
    import bridge_runtime as runtime


def native_input(text: str, image_data: str | list[str] = "") -> list[dict[str, str]]:
    """One ordered input array for one submission. Never add a caption to image-only prompts."""
    images = image_data if isinstance(image_data, list) else ([image_data] if image_data else [])
    parts = [{"type": "text", "text": text}] if text else []
    parts.extend({"type": "image", "url": url} for url in images)
    return parts


def native_input_matches(content: object, text: str, image_data: str | list[str] = "") -> bool:
    """Allow server annotations, but never a changed, missing, or reordered attachment."""
    expected = native_input(text, image_data)
    if not expected or not isinstance(content, list) or len(content) != len(expected):
        return False
    return all(isinstance(actual, dict) and
               all(actual.get(key) == value for key, value in part.items())
               for actual, part in zip(content, expected))


class NativeQueueError(RuntimeError):
    """The local Codex queue is unavailable or its result is uncertain."""


class NativeQueueRejected(NativeQueueError):
    """Codex returned an RPC error; a mutating call may have reached the runtime."""


class NativeQueueUnavailable(NativeQueueError):
    """The request was not sent because the local connection was unavailable."""


class _OversizedReply(NativeQueueError):
    """Only read-only list requests may recover by requesting smaller pages."""


def find_native_queue_executable() -> Path | None:
    """Only the installed managed CLI, never a shell or a PATH fallback."""
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).expanduser()
    executable = "codex.exe" if os.name == "nt" else "codex"
    candidate = home / "packages" / "app-server-daemon" / "current" / "bin" / executable
    return candidate if candidate.is_file() else None


class NativeDaemonGuard:
    """On-demand recovery only for an unsent phone submission, not passive readers."""

    COOLDOWN_SECONDS = 60.0
    PROBE_TIMEOUT = 3.0
    START_TIMEOUT = 10.0

    def __init__(self, resolver: Callable[[], Path | None] = find_native_queue_executable) -> None:
        self.resolver = resolver
        self.lock = asyncio.Lock()
        self.next_start = 0.0

    @staticmethod
    async def _run(executable: Path, action: str, timeout: float) -> tuple[int, bytes]:
        process = await asyncio.create_subprocess_exec(
            str(executable), "app-server", "daemon", action,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE if action == "version" else asyncio.subprocess.DEVNULL,
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
        try:
            _, error = await asyncio.wait_for(process.communicate(), timeout)
            return process.returncode, (error or b"")[:4096]
        finally:
            # Only reap our short-lived CLI invocation. Never stop a shared writer.
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.wait()

    async def recover(self, pending: Callable[[], bool]) -> str:
        # All threads use the same managed control socket. Re-probe inside the
        # lock: another thread (or the user) may have started it meanwhile.
        async with self.lock:
            if not pending():
                return "canceled"
            executable = self.resolver()
            if executable is None:
                return "missing"
            try:
                code, error = await self._run(executable, "version", self.PROBE_TIMEOUT)
                if code == 0:
                    return "online"
                # Refused / missing local socket only. Do not interpret a timeout,
                # permissions failure or incompatible CLI as a stopped daemon.
                if b"app-server-control" not in error.lower() or not re.search(
                        rb"\bos error (?:2|3|61|111|10061)\b", error, re.I):
                    return "unknown"
                if not pending():
                    return "canceled"
                if time.monotonic() < self.next_start:
                    return "cooldown"
                self.next_start = time.monotonic() + self.COOLDOWN_SECONDS
                await self._run(executable, "start", self.START_TIMEOUT)
                if not pending():
                    return "canceled"
                code, _ = await self._run(executable, "version", self.PROBE_TIMEOUT)
                return "started" if code == 0 else "failed"
            except (OSError, asyncio.TimeoutError, NotImplementedError):
                return "unknown"


class CodexNativeQueueClient:
    """JSON-RPC over Codex's local stdio proxy to its existing control socket.

    The proxy transports a WebSocket byte stream; no TCP port, command-line
    message text, desktop UI, or additional app-server writer is involved.
    An interrupted request is never automatically resent.
    """

    # 12 MiB of photos expands to 16 MiB plus caption, padding and RPC metadata.
    MAX_FRAME_BYTES = 17 * 1024 * 1024
    RPC_TIMEOUT = 12.0
    PREFLIGHT_TIMEOUT = 2.0

    def __init__(self, resolver: Callable[[], Path | None] = find_native_queue_executable,
                 *, track_settings: bool = False) -> None:
        self.resolver = resolver
        self.process: asyncio.subprocess.Process | None = None
        self.lock = asyncio.Lock()
        self.next_id = 1
        self._large_queue_thread = ""
        self.track_settings = track_settings
        self.observed_settings: dict[str, tuple[float, dict[str, Any]]] = {}
        self._wire: runtime.Wire | None = None
        self._inbox: deque[tuple[int, bytes]] = deque()

    async def close(self) -> None:
        async with self.lock:
            await self._close_unlocked()

    async def _close_unlocked(self) -> None:
        self._retire_wire()
        process, self.process = self.process, None
        self.observed_settings.clear()
        if process is None:
            return
        if process.stdin:
            process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), timeout=2)
        except asyncio.TimeoutError:
            # Only the child proxy we created is stopped, never the daemon.
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=2)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()

    async def _connect(self) -> None:
        if self.process and self.process.returncode is None:
            if (self.process.stdin and not self.process.stdin.is_closing() and
                    self.process.stdout and not self.process.stdout.at_eof()):
                return
            await self._close_unlocked()
        executable = self.resolver()
        if executable is None:
            raise NativeQueueError("未找到 Codex 共享后台服务，请先在电脑启动 Codex CLI 后台服务")
        flags = 0x08000000 if os.name == "nt" else 0
        try:
            process = await asyncio.create_subprocess_exec(
                str(executable), "app-server", "proxy",
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, creationflags=flags,
                limit=self.MAX_FRAME_BYTES + 4096,
            )
        except OSError as error:
            raise NativeQueueError("无法连接 Codex 本机后台服务") from error
        self._retire_wire()
        self.process = process
        assert process.stdin is not None and process.stdout is not None
        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        handshake = (
            "GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\n"
            "Connection: Upgrade\r\nSec-WebSocket-Key: " + key +
            "\r\nSec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        try:
            process.stdin.write(handshake)
            await process.stdin.drain()
            raw = await process.stdout.readuntil(b"\r\n\r\n")
            if len(raw) > 16384:
                raise NativeQueueError("Codex 本机通道握手无效")
            lines = raw.decode("iso-8859-1").split("\r\n")
            headers = {line.split(":", 1)[0].strip().lower(): line.split(":", 1)[1].strip()
                       for line in lines[1:] if ":" in line}
            expected = base64.b64encode(hashlib.sha1(
                (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")
            ).digest()).decode("ascii")
            if not lines[0].startswith("HTTP/1.1 101 ") or \
                    headers.get("sec-websocket-accept") != expected:
                raise NativeQueueError("Codex 本机通道握手无效")
            if runtime.core is not None:
                self._wire = runtime.Wire(True, self.MAX_FRAME_BYTES)
                runtime.metrics["queue_transport"] += 1
            await self._request_unlocked("initialize", {
                "clientInfo": {"name": "starly_native_queue", "version": "1.0"},
                "capabilities": {"experimentalApi": True},
            })
            await self._send_json({"method": "initialized", "params": {}})
        except (Exception, asyncio.CancelledError):
            await self._close_unlocked()
            raise

    def _retire_wire(self) -> None:
        if self._wire is not None:
            self._wire.close()
            self._wire = None
        self._inbox.clear()

    async def _send_frame(self, opcode: int, data: bytes, *, final: bool = True) -> None:
        process = self.process
        if process is None or process.stdin is None:
            raise NativeQueueError("Codex 本机通道已断开")
        length = len(data)
        if length > self.MAX_FRAME_BYTES:
            raise NativeQueueError("Codex 队列消息过大")
        if self._wire is not None:
            try:
                frame = self._wire.send(opcode, data, final)
            except runtime.NativeUnavailable as error:
                raise NativeQueueError("Codex 本机通道已中断") from error
            process.stdin.write(frame)
            await process.stdin.drain()
            return
        first = (0x80 if final else 0) | opcode
        if length < 126:
            header = bytes((first, 0x80 | length))
        elif length < 65536:
            header = bytes((first, 0xFE)) + struct.pack("!H", length)
        else:
            header = bytes((first, 0xFF)) + struct.pack("!Q", length)
        mask = secrets.token_bytes(4)
        masked = apply_mask(data, mask)
        process.stdin.write(header + mask + masked)
        await process.stdin.drain()

    async def _send_json(self, value: dict[str, Any]) -> None:
        data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(data) > self.MAX_FRAME_BYTES:
            raise NativeQueueError("Codex 队列消息过大")
        # One WebSocket message / RPC, even when the base64 batch exceeds the
        # peer's single-frame limit. Drain between frames to bound write buffers.
        step = 1024 * 1024
        for offset in range(0, len(data), step):
            await self._send_frame(1 if not offset else 0, data[offset:offset + step],
                                   final=offset + step >= len(data))

    async def _receive_native(self, process, wire) -> dict[str, Any]:
        # Feed one bounded chunk at a time. A single read can contain the
        # matching RPC, an unsolicited notification and a close frame.
        while not self._inbox:
            data = await process.stdout.read(64 * 1024)
            if not data or self._wire is not wire:
                raise NativeQueueError("Codex 本机通道已断开")
            reply_pending = False
            try:
                for kind, payload in wire.feed(data):
                    if kind == 255:
                        if not process.stdin.is_closing():
                            try:
                                process.stdin.write(payload)
                                reply_pending = True
                            except (ConnectionError, OSError):
                                # An ACK followed immediately by CLOSE is valid.
                                # Consume buffered results before reporting EOF.
                                reply_pending = False
                    elif kind != 10:
                        self._inbox.append((kind, payload))
            except runtime.NativeUnavailable as error:
                raise NativeQueueError("Codex 本机通道帧格式无效") from error
            if not wire.close.alive:
                raise NativeQueueError("Codex 本机通道已断开")
            if reply_pending:
                try:
                    await process.stdin.drain()
                except OSError as error:
                    if not self._inbox:
                        raise NativeQueueError("Codex 本机通道已断开") from error
        kind, raw = self._inbox.popleft()
        if kind == 254:
            raise _OversizedReply("Codex 队列响应过大")
        if kind != 1:
            raise NativeQueueError("Codex 本机通道传输异常")
        value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise NativeQueueError("Codex 队列响应格式无效")
        return value

    async def _receive_json(self) -> dict[str, Any]:
        process = self.process
        if process is None or process.stdout is None:
            raise NativeQueueError("Codex 本机通道已断开")
        if self._wire is not None:
            return await self._receive_native(process, self._wire)
        parts: list[bytes] = []
        total = 0
        started = False
        while True:
            first, second = await process.stdout.readexactly(2)
            opcode, final = first & 0x0F, bool(first & 0x80)
            if first & 0x70 or second & 0x80:
                raise NativeQueueError("Codex 本机通道帧格式无效")
            length = second & 0x7F
            if length == 126:
                length = struct.unpack("!H", await process.stdout.readexactly(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", await process.stdout.readexactly(8))[0]
            if length > self.MAX_FRAME_BYTES or total + length > self.MAX_FRAME_BYTES:
                raise _OversizedReply("Codex 队列响应过大")
            payload = await process.stdout.readexactly(length)
            if opcode == 8:
                raise NativeQueueError("Codex 本机通道已关闭")
            if opcode == 9:
                await self._send_frame(10, payload)
                continue
            if opcode == 10:
                continue
            if opcode == 1 and not started:
                started = True
            elif opcode != 0 or not started:
                raise NativeQueueError("Codex 本机通道帧格式无效")
            parts.append(payload)
            total += length
            if final:
                value = json.loads(b"".join(parts).decode("utf-8"))
                if not isinstance(value, dict):
                    raise NativeQueueError("Codex 队列响应格式无效")
                return value

    async def _request_unlocked(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        request_id = self.next_id
        self.next_id += 1
        await self._send_json({"id": request_id, "method": method, "params": params})
        while True:
            response = await self._receive_json()
            if response.get("id") != request_id:
                if self.track_settings and response.get("method") == "thread/settings/updated":
                    params_value = response.get("params")
                    if isinstance(params_value, dict):
                        thread = params_value.get("threadId")
                        settings = params_value.get("threadSettings")
                        if isinstance(thread, str) and len(thread) <= 64 and isinstance(settings, dict):
                            if len(self.observed_settings) >= 32 and thread not in self.observed_settings:
                                self.observed_settings.pop(next(iter(self.observed_settings)))
                            self.observed_settings[thread] = (time.monotonic(), {
                                key: settings[key] for key in ("model", "effort", "serviceTier")
                                if key in settings})
                continue
            if "error" in response:
                # Avoid exposing server-supplied text, which can contain prompts.
                raise NativeQueueRejected("Codex 拒绝原生队列请求，可能不支持当前协议")
            result = response.get("result")
            if not isinstance(result, dict):
                raise NativeQueueError("Codex 队列响应格式无效")
            return result

    async def _prepare_unlocked(self, method: str) -> None:
        previous = self.process
        await self._connect()
        if method != "thread/queue/add" or previous is None or self.process is not previous:
            return  # New proxies already made a successful initialize round trip.
        # The proxy pipes can still look open after the shared daemon restarts.
        # Probe inside the same lock, without loading a thread or echoing images.
        try:
            page = await asyncio.wait_for(
                self._request_unlocked("thread/loaded/list", {"limit": 1}),
                timeout=self.PREFLIGHT_TIMEOUT)
            if isinstance(page.get("data"), list):
                return
        except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.TimeoutError, NativeQueueError):
            pass
        # Only the read failed. Recreate our own proxy once, never replay add.
        await self._close_unlocked()
        await self._connect()

    async def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        async with self.lock:
            try:
                await asyncio.wait_for(self._prepare_unlocked(method), timeout=self.RPC_TIMEOUT)
            except asyncio.CancelledError:
                await self._close_unlocked()
                raise
            except (OSError, ValueError, UnicodeError, asyncio.IncompleteReadError,
                    asyncio.TimeoutError, NativeQueueError, runtime.NativeUnavailable) as error:
                await self._close_unlocked()
                raise NativeQueueUnavailable("Codex 本机后台服务未连接，尚未提交请求") from error
            try:
                return await asyncio.wait_for(
                    self._request_unlocked(method, params), timeout=self.RPC_TIMEOUT)
            except asyncio.CancelledError:
                # An interrupted fragmented write or reply leaves no usable
                # framing boundary. Retire our proxy, never replay the RPC.
                await self._close_unlocked()
                raise
            except NativeQueueRejected:
                raise
            except _OversizedReply:
                await self._close_unlocked()
                raise
            except (OSError, ValueError, UnicodeError, asyncio.IncompleteReadError,
                    asyncio.TimeoutError, NativeQueueError) as error:
                await self._close_unlocked()
                raise NativeQueueError("Codex 原生队列连接中断，结果需要核对") from error

    async def read_settings(self, thread_id: str, *, inspect_unloaded: bool = False) -> dict[str, Any]:
        """Read without subscribing. Only the explicit editor may inspect saved defaults."""
        response = await self.request("thread/read", {"threadId": thread_id, "includeTurns": False})
        thread = response.get("thread")
        if not isinstance(thread, dict) or thread.get("id") != thread_id:
            return {}
        status = thread.get("status")
        status = status.get("type") if isinstance(status, dict) else status
        if status not in ("idle", "active") and not (inspect_unloaded and status == "notLoaded"):
            return {}
        result = {"model": thread.get("model"), "effort": thread.get("reasoningEffort")}
        if inspect_unloaded:
            if thread.get("canAcceptDirectInput") is False or thread.get("attachedToThreadId"):
                return {}
            result["status"] = status
        if "serviceTier" in thread:
            result["serviceTier"] = thread["serviceTier"]
        observation = self.observed_settings.get(thread_id) if status != "notLoaded" else None
        if observation is not None:
            seen_at, settings = observation
            if time.monotonic() - seen_at <= 30 and all(
                    not result.get(key) or result[key] == settings.get(key)
                    for key in ("model", "effort")):
                result = {**settings, **{key: value for key, value in result.items() if value is not None}}
                if "serviceTier" in thread:
                    result["serviceTier"] = thread["serviceTier"]
        return result

    async def list(self, thread_id: str, *, ids_only: bool = False) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        cursor: str | None = None
        seen: set[str] = set()
        limit = 1 if self._large_queue_thread == thread_id else 100
        for _ in range(100):
            params: dict[str, Any] = {"threadId": thread_id, "limit": limit}
            if cursor:
                params["cursor"] = cursor
            try:
                result = await self.request("thread/queue/list", params)
            except _OversizedReply:
                if limit == 1:
                    raise
                # A list can echo several entire image batches. Never replay
                # queue/add, start or delete on an oversized or lost receipt.
                self._large_queue_thread = thread_id
                limit = 1
                params = {**params, "limit": limit}
                result = await self.request("thread/queue/list", params)
            page = result.get("data")
            if not isinstance(page, list) or any(not isinstance(item, dict) for item in page):
                raise NativeQueueError("Codex 队列列表格式无效")
            if ids_only:
                # A settings snapshot only needs order and identity, not the queued images.
                items.extend({"id": item.get("id")} for item in page)
            else:
                items.extend(page)
            next_cursor = result.get("nextCursor")
            if not next_cursor:
                if not items and self._large_queue_thread == thread_id:
                    self._large_queue_thread = ""
                return items
            cursor = str(next_cursor)
            if cursor in seen:
                raise NativeQueueError("Codex 队列分页异常")
            seen.add(cursor)
        raise NativeQueueError("Codex 队列过大，请在电脑处理后重试")

    async def reorder(self, thread_id: str, ordered_ids: list[str]) -> None:
        # A single native operation; never reconstruct a queue by delete/add.
        if len(ordered_ids) < 2 or not all(ordered_ids) or len(set(ordered_ids)) != len(ordered_ids):
            raise ValueError("队列顺序无效")
        await self.request("thread/queue/reorder", {
            "threadId": thread_id, "queuedSubmissionIds": ordered_ids,
        })

    async def add(self, thread_id: str, client_id: str, text: str,
                  image_data: str | list[str] = "") -> dict[str, Any]:
        result = await self.request("thread/queue/add", {
            "threadId": thread_id, "clientUserMessageId": client_id,
            "input": native_input(text, image_data),
        })
        item = result.get("queuedSubmission")
        if (not isinstance(item, dict) or not item.get("id") or
                item.get("clientUserMessageId") != client_id or
                (image_data and not native_input_matches(item.get("input"), text, image_data))):
            raise NativeQueueError("Codex 队列回执不完整，结果需要核对")
        return item

    async def update(self, thread_id: str, native_id: str, client_id: str, text: str,
                     image_data: str | list[str] = "") -> None:
        if not thread_id or not native_id or not client_id or not text.strip():
            raise ValueError("缺少原排队指令或修改内容")
        # An omitted metadata map preserves the queued submission's metadata.
        # Never emulate an edit with delete/add, even on older servers.
        result = await self.request("thread/queue/update", {
            "threadId": thread_id, "queuedSubmissionId": native_id,
            "input": native_input(text, image_data),
        })
        item = result.get("queuedSubmission")
        if (not isinstance(item, dict) or item.get("id") != native_id or
                item.get("clientUserMessageId") != client_id or
                not native_input_matches(item.get("input"), text, image_data)):
            raise NativeQueueError("修改回执不完整，正在核对原队列")

    async def thread_status(self, thread_id: str) -> str:
        result = await self.request("thread/read", {"threadId": thread_id, "includeTurns": False})
        thread = result.get("thread")
        status = thread.get("status") if isinstance(thread, dict) else None
        kind = status.get("type") if isinstance(status, dict) else None
        if not isinstance(thread, dict) or thread.get("id") != thread_id or \
                kind not in ("notLoaded", "idle", "active", "systemError"):
            raise NativeQueueError("Codex 未返回可核验的任务状态")
        return str(kind)

    async def latest_turn(self, thread_id: str) -> dict[str, str] | None:
        result = await self.request("thread/turns/list", {
            "threadId": thread_id, "limit": 1, "sortDirection": "desc", "itemsView": "notLoaded",
        })
        turns = result.get("data")
        if not isinstance(turns, list) or len(turns) > 1:
            raise NativeQueueError("Codex 未返回可核验的最近一轮状态")
        if not turns:
            return None
        turn = turns[0]
        if not isinstance(turn, dict) or not isinstance(turn.get("id"), str) or \
                not turn["id"] or not isinstance(turn.get("status"), str):
            raise NativeQueueError("Codex 未返回可核验的最近一轮状态")
        return {"turnId": turn["id"], "state": turn["status"]}

    async def goal_status(self, thread_id: str) -> str | None:
        result = await self.request("thread/goal/get", {"threadId": thread_id})
        if "goal" not in result:
            raise NativeQueueError("Codex 未返回可核验的目标状态")
        goal = result["goal"]
        if goal is None:
            return None
        if not isinstance(goal, dict) or not isinstance(goal.get("status"), str):
            raise NativeQueueError("Codex 未返回可核验的目标状态")
        return str(goal["status"])

    async def start_queued(self, thread_id: str, native_id: str) -> str:
        # Never omit the ID: the API otherwise picks whichever item is now
        # first, which may have been queued by someone at the desktop.
        if not thread_id or not native_id:
            raise ValueError("必须指定要启动的原生队列项")
        result = await self.request("thread/queue/start", {
            "threadId": thread_id, "queuedSubmissionId": native_id,
        })
        turn = result.get("turn")
        if not isinstance(turn, dict) or not isinstance(turn.get("id"), str) or not turn["id"] or \
                turn.get("status") != "inProgress":
            raise NativeQueueError("Codex 启动回执不完整，结果需要核对")
        return turn["id"]

    async def steer(self, thread_id: str, expected_turn_id: str, client_id: str, text: str) -> None:
        if not thread_id or not expected_turn_id or not client_id or not text.strip():
            raise ValueError("引导必须指定当前轮次和原指令")
        result = await self.request("turn/steer", {
            "threadId": thread_id, "expectedTurnId": expected_turn_id,
            "clientUserMessageId": client_id, "input": [{"type": "text", "text": text}],
        })
        if result.get("turnId") != expected_turn_id:
            raise NativeQueueError("Codex 引导回执不完整，结果需要核对")

    async def resume_thread(self, thread_id: str) -> None:
        """Attach to this existing thread without overriding its saved settings."""
        if not thread_id:
            raise ValueError("必须指定要恢复的原有会话")
        result = await self.request("thread/resume", {"threadId": thread_id, "excludeTurns": True})
        thread = result.get("thread")
        if not isinstance(thread, dict) or thread.get("id") != thread_id:
            raise NativeQueueError("Codex 恢复回执不完整，结果需要核对")

    async def delete(self, thread_id: str, native_id: str) -> None:
        result = await self.request("thread/queue/delete", {
            "threadId": thread_id, "queuedSubmissionId": native_id,
        })
        if result.get("deleted") is not True:
            raise NativeQueueError("Codex 未确认删除排队项，任务可能已经开始")
