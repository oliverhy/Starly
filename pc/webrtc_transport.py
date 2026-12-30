"""Experimental read-only WebRTC channel; not yet attached to Bridge.

The caller must authenticate signaling using the existing verified device keys.
This module deliberately accepts no commands, approvals, or other mutations.
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
import secrets
from collections.abc import Awaitable, Callable
from typing import Any

MAX_REQUEST_BYTES = 16 * 1024
MAX_RESPONSE_BYTES = 9 * 1024 * 1024
FRAGMENT_BYTES = 8 * 1024
MAX_BUFFERED_BYTES = 256 * 1024
READ_ONLY_TYPES = frozenset({'codex_thread_request', 'codex_resource_request',
                             'codex_snapshot_request', 'codex_queue_snapshot_request'})
_SESSION = re.compile(r'^[0-9a-f]{32}$')


class ReadOnlyWebRtcPeer:
    """One verified peer, ordered reliable data, bounded read-only requests."""

    def __init__(self, session_id: str,
                 handler: Callable[[object, str], Awaitable[None]],
                 ice_servers: list[Any] | None = None,
                 closed_handler: Callable[[object], None] | None = None) -> None:
        if not _SESSION.fullmatch(session_id):
            raise ValueError('invalid WebRTC session ID')
        from aiortc import RTCConfiguration, RTCPeerConnection
        self.session_id = session_id
        self.handler = handler
        self.closed_handler = closed_handler
        self.peer = RTCPeerConnection(RTCConfiguration(iceServers=ice_servers or []))
        self.channel: Any = None
        self.remote_address = ('webrtc', 0)
        self.send_lock = asyncio.Lock()
        self.pending: set[asyncio.Task[None]] = set()
        self.closed = False
        self._close_task: asyncio.Task[None] | None = None
        self._registered = False
        self._handshake_timer = asyncio.get_running_loop().call_later(
            30, lambda: asyncio.create_task(self.close()))

        @self.peer.on('connectionstatechange')
        async def on_state_change() -> None:
            if self.peer.connectionState in ('failed', 'closed'):
                await self.close()

        @self.peer.on('datachannel')
        def on_channel(channel: Any) -> None:
            if (self.closed or self._registered or channel.label != 'starly-read-v1' or
                    not channel.ordered or channel.maxRetransmits is not None or
                    channel.maxPacketLifeTime is not None):
                channel.close()
                return
            self._registered = True
            self.channel = channel
            if channel.readyState == 'open':
                self._handshake_timer.cancel()

            @channel.on('open')
            def on_open() -> None:
                self._handshake_timer.cancel()

            @channel.on('close')
            def on_close() -> None:
                if not self.closed:
                    asyncio.create_task(self.close())

            @channel.on('message')
            def on_message(message: Any) -> None:
                if not isinstance(message, str) or len(message.encode('utf-8')) > MAX_REQUEST_BYTES:
                    channel.close()
                    return
                try:
                    value = json.loads(message)
                except (ValueError, TypeError):
                    channel.close()
                    return
                if not isinstance(value, dict) or value.get('type') not in READ_ONLY_TYPES:
                    channel.close()
                    return
                if len(self.pending) >= 4:
                    channel.close()
                    return
                task = asyncio.create_task(self.handler(self, message))
                self.pending.add(task)
                task.add_done_callback(self._finished)

    def _finished(self, task: asyncio.Task[None]) -> None:
        self.pending.discard(task)
        if not task.cancelled():
            task.exception()  # Do not leak task contents to logs.

    async def answer(self, offer: dict[str, object], *, verified: bool) -> dict[str, str]:
        if not verified:
            raise ValueError('WebRTC signaling peer is not verified')
        sdp = offer.get('sdp')
        if (offer.get('type') != 'offer' or not isinstance(sdp, str) or len(sdp) > 65536 or
                'm=application ' not in sdp or 'm=audio ' in sdp or 'm=video ' in sdp):
            raise ValueError('invalid WebRTC offer')
        from aiortc import RTCSessionDescription
        await self.peer.setRemoteDescription(RTCSessionDescription(sdp=sdp, type='offer'))
        await self.peer.setLocalDescription(await self.peer.createAnswer())
        return {'type': self.peer.localDescription.type, 'sdp': self.peer.localDescription.sdp}

    async def send(self, raw: str) -> None:
        encoded = raw.encode('utf-8')
        if not encoded or len(encoded) > MAX_RESPONSE_BYTES:
            raise ValueError('WebRTC response exceeds transfer limit')
        async with self.send_lock:
            channel = self.channel
            if self.closed or channel is None or channel.readyState != 'open':
                raise ConnectionError('WebRTC channel closed')
            transfer_id = secrets.token_hex(16)
            count = (len(encoded) + FRAGMENT_BYTES - 1) // FRAGMENT_BYTES
            for index in range(count):
                deadline = asyncio.get_running_loop().time() + 15.0
                while channel.bufferedAmount > MAX_BUFFERED_BYTES:
                    if self.closed or channel.readyState != 'open':
                        raise ConnectionError('WebRTC channel closed')
                    if asyncio.get_running_loop().time() >= deadline:
                        raise TimeoutError('WebRTC send buffer did not drain')
                    await asyncio.sleep(0.01)
                part = encoded[index * FRAGMENT_BYTES:(index + 1) * FRAGMENT_BYTES]
                channel.send(json.dumps({'type': 'rtc_fragment', 'sessionId': self.session_id,
                                         'transferId': transfer_id, 'index': index, 'count': count,
                                         'size': len(encoded),
                                         'data': base64.b64encode(part).decode('ascii')},
                                        separators=(',', ':')))

    async def close(self) -> None:
        # The channel's close callback and Bridge shutdown can race. All
        # callers must wait for the same cleanup, rather than returning while
        # the first caller still owns sockets and background tasks.
        if self._close_task is None:
            self.closed = True
            self._close_task = asyncio.create_task(self._close_resources())
        if asyncio.current_task() is not self._close_task:
            await asyncio.shield(self._close_task)

    async def _close_resources(self) -> None:
        self._handshake_timer.cancel()
        for task in tuple(self.pending):
            task.cancel()
        await asyncio.gather(*self.pending, return_exceptions=True)
        try:
            await self.peer.close()
        finally:
            if self.closed_handler is not None:
                self.closed_handler(self)
