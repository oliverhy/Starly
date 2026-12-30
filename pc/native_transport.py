"""Select the codec once per upgraded connection; never swap mid-stream.

Websockets continues to own TLS, proxy and HTTP upgrade, flow control, closing
and keepalive. Compression stays negotiated in both directions. An extension,
a partial data frame coalesced with the upgrade, or a different host API keeps
the original codec for the whole connection.
"""
from __future__ import annotations

import websockets
from websockets.frames import Frame, Opcode
from websockets.protocol import OPEN

if __package__:
    from . import bridge_runtime as runtime
else:
    import bridge_runtime as runtime


class _Codec:
    _codec = None
    _http_tail = b""
    _at_boundary = False
    _mixed = False
    _upgraded = False

    async def handshake(self, *args, **kwargs):
        await super().handshake(*args, **kwargs)
        self._upgraded = True
        self._http_tail = b""
        limit = self.protocol.max_message_size
        if (self._mixed or not self._at_boundary or self.protocol.extensions or
                self.protocol.state is not OPEN or type(limit) is not int or
                not 125 <= limit <= 17 * 1024 * 1024):
            runtime.metrics["ws_compatible"] += 1
            return
        self._codec = runtime.Wire(self._client, limit)
        runtime.metrics["ws_client" if self._client else "ws_server"] += 1

    async def send(self, message, text=None):
        if (self._codec is None or not isinstance(message, (bytes, str)) or text is not None
                or self.send_in_progress is not None):
            return await super().send(message, text=text)
        data = message.encode() if isinstance(message, str) else message
        if len(data) > self.protocol.max_message_size:
            # This is a receive limit; the host may still send larger messages.
            return await super().send(message)
        async with self.send_context():
            self.transport.write(self._codec.send(1 if isinstance(message, str) else 2, data))

    def data_received(self, data):
        if self._codec is None:
            if not self._upgraded:
                # Only observe the framing boundary. Never log or keep the URI.
                block = self._http_tail + data
                at = block.find(b"\r\n\r\n")
                if self._at_boundary or (at >= 0 and at + 4 != len(block)):
                    self._mixed = True
                self._at_boundary = at >= 0
                self._http_tail = block[-3:]
            return super().data_received(data)
        if self.protocol.close_rcvd is not None:
            return
        try:
            for offset in range(0, len(data), 65536):
                for code, payload in self._codec.feed(data[offset:offset+65536]):
                    if code == 255:
                        # Rust replies to ping. Python handles close so that
                        # close code 4001 still reaches credential renewal.
                        self.transport.write(payload)
                        continue
                    if code in (253, 254):
                        self.protocol.fail(1009 if code == 254 else 1002)
                        self.send_data()
                        self.transport.close()
                        return
                    self.protocol.recv_frame(Frame(Opcode(code), payload))
                    for event in self.protocol.events_received():
                        self.process_event(event)
                    if code == 8:
                        self.send_data()
                        if self.close_deadline is None and self.close_timeout is not None:
                            self.close_deadline = self.loop.time() + self.close_timeout
                        return
        except Exception as exc:
            runtime.metrics["ws_fault"] += 1
            self.set_recv_exc(exc)
            self.transport.abort()

    def connection_lost(self, exc):
        if self._codec is not None:
            self._codec.close()
        super().connection_lost(exc)


class Local(_Codec, websockets.ServerConnection):
    _client = False


class Relay(_Codec, websockets.ClientConnection):
    _client = True


def options(client=False):
    if runtime.core is None or websockets.__version__.split(".")[0] != "16":
        return {}
    return {"create_connection": Relay if client else Local}
