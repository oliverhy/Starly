"""Verified, read-only RTC data channel. Private child pipes, no TCP broker."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import re
import struct
import sys

if __package__:
    from . import bridge_runtime
    from .webrtc_transport import MAX_RESPONSE_BYTES, MAX_REQUEST_BYTES, READ_ONLY_TYPES
else:
    import bridge_runtime
    from webrtc_transport import MAX_RESPONSE_BYTES, MAX_REQUEST_BYTES, READ_ONLY_TYPES


def packaged_helper() -> Path | None:
    if not getattr(sys,"frozen",False) or not getattr(sys,"_MEIPASS",None):
        return None
    path = Path(sys._MEIPASS) / "starly_native" / "starly_channel.exe"
    return path if path.is_file() else None


class ChannelPeer:
    def __init__(self, session_id, handler, ice_servers, closed_handler, *, helper):
        if not re.fullmatch("[0-9a-f]{32}",session_id):
            raise ValueError("invalid WebRTC session ID")
        self.session_id = session_id
        self.remote_address = ("webrtc",0)
        self._helper = helper
        self._handler = handler
        self._closed_handler = closed_handler
        self._ice = ice_servers or []
        self._child = None
        self._starting = None
        self._reading = None
        self._pending = set()
        self._send = asyncio.Lock()
        self._ack = None
        self._closing = None
        self.closed = False

    async def _receive(self):
        reader = self._child.stdout
        tag, n = struct.unpack("<cI",await reader.readexactly(5))
        if n > (128*1024 if tag == b"A" else MAX_REQUEST_BYTES):
            raise ValueError("RTC event size")
        return tag, await reader.readexactly(n)

    async def _send_body(self, data):
        writer = self._child.stdin
        writer.write(struct.pack("<I",len(data)))
        writer.write(data)
        await writer.drain()

    async def answer(self,offer,*,verified):
        if verified is not True:
            raise ValueError("WebRTC signaling peer is not verified")
        sdp = offer.get("sdp")
        if (self.closed or self._starting is not None or self._child is not None or offer.get("type")!="offer" or
                not isinstance(sdp,str) or len(sdp.encode())>65536 or
                not re.fullmatch(r"m=application [^\r\n]*",
                                 "\n".join(s for s in sdp.splitlines() if s.startswith("m=")))):
            raise ValueError("invalid WebRTC offer")
        data = bridge_runtime.pack({"session":self.session_id,"verified":True,
                                     "sdp":sdp,"ice":self._ice})
        if len(data)>128*1024:
            raise ValueError("WebRTC handshake size")
        env={k:v for k,v in os.environ.items() if k.upper() in
             {"SYSTEMROOT","WINDIR","TEMP","TMP","LOCALAPPDATA"}}
        self._starting = asyncio.create_task(asyncio.create_subprocess_exec(
            str(self._helper),"--channel-v1", stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            env=env, creationflags=0x08000000 if os.name=="nt" else 0))
        try:
            self._child = await asyncio.shield(self._starting)
            if self.closed:
                raise ConnectionError("WebRTC negotiation interrupted")
            await self._send_body(data)
            tag, desc = await asyncio.wait_for(self._receive(), 15)
            if self.closed or tag!=b"A" or not desc:
                raise ValueError("No WebRTC answer")
            self._reading = asyncio.create_task(self._read_loop())
            bridge_runtime.metrics["rtc_answer"] += 1
            return {"type":"answer","sdp":desc.decode("utf-8")}
        except (OSError,ValueError,asyncio.IncompleteReadError) as err:
            await self.close()
            raise ValueError("WebRTC negotiation failed") from err
        except BaseException:
            await self.close()
            raise

    def _finished(self, task):
        self._pending.discard(task)
        if not task.cancelled():
            task.exception()

    async def _read_loop(self):
        try:
            while not self.closed:
                tag, data = await self._receive()
                if tag==b"D" and not data and self._ack is not None and not self._ack.done():
                    self._ack.set_result(None)
                    continue
                if tag!=b"R" or len(self._pending)>=4:
                    break
                raw = data.decode("utf-8")
                request = json.loads(raw)
                if not isinstance(request,dict) or request.get("type") not in READ_ONLY_TYPES:
                    break
                task=asyncio.create_task(self._handler(self,raw))
                self._pending.add(task)
                task.add_done_callback(self._finished)
        except (OSError,ValueError,TypeError,RecursionError,asyncio.IncompleteReadError):
            pass
        finally:
            if not self.closed:
                await self.close()

    async def send(self,raw):
        data=raw.encode("utf-8")
        if not 0<len(data)<=MAX_RESPONSE_BYTES:
            raise ValueError("WebRTC response exceeds transfer limit")
        async with self._send:
            if self.closed or self._child is None:
                raise ConnectionError("WebRTC channel closed")
            self._ack=asyncio.get_running_loop().create_future()
            try:
                async with asyncio.timeout(30):
                    await self._send_body(data)
                    await self._ack
            except BaseException:
                # A late response ACK must never finish a different transfer.
                self._begin_close()
                raise
            finally:
                self._ack=None

    def _begin_close(self):
        if not self.closed:
            self.closed = True
            self._closing=asyncio.create_task(self._cleanup(asyncio.current_task()))

    async def close(self):
        self._begin_close()
        if self._closing is not asyncio.current_task():
            await asyncio.shield(self._closing)

    async def _cleanup(self, owner):
        try:
            tasks=[t for t in (*self._pending,self._reading) if t and t is not owner]
            for task in tasks:
                task.cancel()
            if self._ack is not None and not self._ack.done():
                self._ack.set_exception(ConnectionError("WebRTC channel closed"))
            child=self._child
            if child is None and self._starting is not None:
                # The signal may be revoked while Windows is still creating
                # the child. Reap it even if the answer task was cancelled.
                await asyncio.gather(self._starting, return_exceptions=True)
                if not self._starting.cancelled() and self._starting.exception() is None:
                    child = self._child = self._starting.result()
            if child:
                child.stdin.close()
                try:
                    await asyncio.wait_for(child.wait(), 3)
                except TimeoutError:
                    if child.returncode is None:
                        child.kill()
                    await child.wait()
            await asyncio.gather(*tasks,return_exceptions=True)
        finally:
            if self._closed_handler:
                self._closed_handler(self)
