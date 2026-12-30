"""Data-plane ABI shared by the normal Windows bridge and its isolated tests.

A native reader is tied to a *generation* of RolloutWindow. The host is still
the only owner of paths, SQLite, connection lifetimes and queue commits.
Never load executable code from a user's profile, the CWD, PATH or the wire.
"""
from __future__ import annotations

from array import array
from collections import Counter
import ctypes as c
import json
import os
from pathlib import Path
import struct
import sys
import weakref

DLL = "starly_bridge_core.dll"
ABI = 2
LIMIT = 64 * 1024 * 1024
S = c.c_size_t
P = c.c_void_p
B = c.c_char_p
OUT = c.POINTER(S)
ROW = c.CFUNCTYPE(P, P, S, c.c_uint64, OUT)
metrics: Counter[str] = Counter()


def pack(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def bind(lib, name, output, *args):
    f = getattr(lib, "starly_" + name)
    f.argtypes, f.restype = list(args), output
    return f


class NativeUnavailable(RuntimeError):
    pass


class Library:
    def __init__(self, path: Path):
        if not path.is_absolute() or path.name != DLL:
            raise ValueError("invalid runtime location")
        self.lib = lib = c.CDLL(str(path.resolve(strict=True)))
        if bind(lib, "abi", c.c_uint32)() != ABI:
            raise NativeUnavailable("bridge core ABI mismatch")
        self.release = bind(lib, "release", None, P, S)
        self.new_page = bind(lib, "page_new", P)
        self.page = bind(lib, "page", P, P, c.c_ssize_t, B, S, P, S, ROW, OUT)
        self.close_page = bind(lib, "page_close", None, P)
        self.new_wire = bind(lib, "wire_new", P, c.c_uint8, S)
        self.wire = bind(lib, "wire", P, P, c.c_uint8, c.c_uint8, B, S, OUT)
        self.close_wire = bind(lib, "wire_close", None, P)
        self.relay = bind(lib, "relay", P, B, S, B, S, OUT)
        self.queue = bind(lib, "queue", P, B, S, B, S, OUT)
        self.new_replay = bind(lib, "replay_new", P)
        self.replay_push = bind(lib, "replay_push", S, P, c.c_uint64, B, S, S, S)
        self.replay_read = bind(lib, "replay_read", P, P, c.c_uint64, OUT)
        self.replay_stored = bind(lib, "replay_stored", S, P)
        self.close_replay = bind(lib, "replay_close", None, P)

    def result(self, fn, *args) -> bytes:
        n = S()
        ptr = fn(*args, c.byref(n))
        if not ptr:
            raise NativeUnavailable("bridge core rejected operation")
        try:
            if n.value > LIMIT:
                raise NativeUnavailable("invalid response")
            return c.string_at(ptr, n.value)
        finally:
            self.release(ptr, n.value)


def _bundled() -> Library | None:
    if not getattr(sys, "frozen", False) or not getattr(sys, "_MEIPASS", None):
        return None
    try:
        return Library(Path(sys._MEIPASS) / "starly_native" / DLL)
    except (OSError, AttributeError, NativeUnavailable, ValueError):
        metrics["not_loaded"] += 1
        return None


core = _bundled()


def reduce_queue(fields, raw=b""):
    """Return (handled, value); None is valid evidence of *no* match."""
    if core is None:
        return False, None
    try:
        data = pack(fields)
        result = json.loads(core.result(core.queue, data, len(data), raw, len(raw)))
        metrics["queue_receipt" if raw else "queue_state"] += 1
        return True, result
    except (NativeUnavailable, ValueError, TypeError, OverflowError):
        metrics["queue_fallback"] += 1
        return False, None



def relay_wire(header, sealed, message_id, target):
    if core is None:
        return None
    data = pack({"version":header["version"],"sender":header["senderDeviceId"],
                 "counter":header["counter"],"timestamp":header["timestamp"],
                 "nonce":header["nonce"],"id":message_id,"target":target})
    try:
        wire = core.result(core.relay, data, len(data), sealed, len(sealed)).decode("utf-8")
        metrics["relay_wire"] += 1
        return wire
    except (NativeUnavailable, ValueError):
        metrics["relay_fallback"] += 1
        return None


class ReplayWindow:
    """ThreadReplay owns the sequence and LRU. This holds immutable bytes only."""
    def __init__(self, lib, events, budget):
        self.lib = lib
        self.events, self.budget = events, budget
        self.handle = lib.new_replay()
        if not self.handle:
            raise NativeUnavailable("no replay")
        self.close = weakref.finalize(self,lib.close_replay,self.handle)
        self.latest = 0

    def push(self, seq, record):
        if not self.close.alive or not 0 < seq < 1<<64:
            raise NativeUnavailable("invalid replay cursor")
        size = self.lib.replay_push(self.handle,seq,record,len(record),self.events,self.budget)
        if not len(record) <= size <= self.budget:
            raise NativeUnavailable("invalid replay size")
        self.latest = seq
        metrics["replay_push"] += 1
        return size

    def stored(self):
        return self.lib.replay_stored(self.handle) if self.close.alive else 0

    def since(self, cursor):
        if not self.close.alive:
            raise NativeUnavailable("retired replay")
        raw = self.lib.result(self.lib.replay_read,self.handle,cursor)
        rows = []
        pos = 0
        while pos < len(raw):
            if pos+12>len(raw) or len(rows)>=self.events:
                raise NativeUnavailable("invalid replay")
            seq, length = struct.unpack_from("<QI",raw,pos)
            pos += 12
            if pos+length>len(raw) or not cursor<seq<=self.latest:
                raise NativeUnavailable("invalid replay entry")
            rows.append((seq,raw[pos:pos+length]))
            pos += length
        metrics["replay_read"] += 1
        return reversed(rows)

    def __iter__(self):
        return self.since(0)


class Wire:
    """One ordered, post-handshake, RFC6455 stream on the host event loop."""
    def __init__(self, client: bool, limit: int):
        self.lib = core
        self.handle = self.lib.new_wire(client, limit)
        if not self.handle:
            raise NativeUnavailable("invalid transport")
        self.close = weakref.finalize(self, self.lib.close_wire, self.handle)

    def _call(self, kind, final, data):
        if not self.close.alive:
            raise NativeUnavailable("closed transport")
        try:
            return self.lib.result(self.lib.wire, self.handle, kind, final, data, len(data))
        except Exception:
            self.close()
            raise

    def send(self, opcode: int, data: bytes, final=True) -> bytes:
        wire = self._call(opcode, final, data)
        metrics["wire_encode"] += 1
        return wire

    def feed(self, data: bytes):
        out = self._call(255, True, data)
        pos = 0
        while pos < len(out):
            if len(out) - pos < 5:
                raise NativeUnavailable("invalid transport record")
            kind, size = struct.unpack_from("<BI", out, pos)
            pos += 5
            if pos + size > len(out):
                raise NativeUnavailable("truncated transport record")
            metrics["wire_decode"] += 1
            yield kind, out[pos:pos+size]
            pos += size


class _Reader:
    def __init__(self, library):
        self.lib = library
        self.handle = library.new_page()
        if not self.handle:
            raise NativeUnavailable("no timeline")
        self.close = weakref.finalize(self, library.close_page, self.handle)
        self.base = 0

    def page(self, cursor, path, before, limit, text, anchor):
        # Local callback state never escapes a single synchronous invocation.
        cache = None

        @ROW
        def prepare(ptr, length, offset, size):
            nonlocal cache
            try:
                raw = c.string_at(ptr, length)
                if offset == 0xffff_ffff_ffff_ffff:
                    name, version = json.loads(raw)
                    try:
                        stat = os.stat(name)
                        valid = [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns] == version
                    except OSError:
                        valid = False
                    encoded = pack(valid)
                else:
                    encoded = pack(cursor.decode(json.loads(raw), raw, offset))
                cache = c.create_string_buffer(encoded)
                size[0] = len(encoded)
                return c.addressof(cache)
            except BaseException:
                return None

        fd = cursor.handle.fileno()
        if os.name == "nt":
            import msvcrt
            fd = msvcrt.get_osfhandle(fd)
        count = cursor.end
        if count < self.base or count > 2_000_000:
            raise NativeUnavailable("timeline limit")
        offsets = array("Q", cursor.offsets[self.base:count])
        if offsets.itemsize != 8 or len(offsets) != count - self.base:
            raise NativeUnavailable("offset mismatch")
        data = pack({"path": str(path), "end": cursor.indexed_until, "base": self.base,
                     "before": before, "limit": limit, "textHistory": text, "includeAnchor": anchor})
        address, n = offsets.buffer_info()
        result = json.loads(self.lib.result(self.lib.page, self.handle, fd, data, len(data),
                                            address, n, prepare))
        self.base = count
        return result


def read_page(cursor, path, before, limit, text, anchor):
    if core is None:
        return None
    owner = cursor.window
    if owner.native_reader is False:
        return None
    try:
        if owner.native_reader is None or owner.native_reader.lib is not core:
            owner.native_reader = _Reader(core)
        result = owner.native_reader.page(cursor, path, before, limit, text, anchor)
        state = result["page"]
        if (state.get("timelineVersion") != 4 or not isinstance(result.get("details"), dict)
                or not isinstance(state.get("messages"), list)
                or any(not isinstance(m, dict) or not isinstance(m.get("id"), str)
                       for m in state["messages"])):
            raise NativeUnavailable("incompatible page")
        metrics["page"] += 1
        return result
    except (OSError, RuntimeError, TypeError, AttributeError, KeyError, ValueError, OverflowError):
        # No retry with a half-updated native view. A fresh generation may try
        # again. Python must see a clean buffer even after DuplicateHandle.
        owner.native_reader = False
        cursor.handle.seek(0)
        metrics["page_fallback"] += 1
        return None
