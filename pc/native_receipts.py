"""Read-only, incremental lookup of native queue receipts in Codex rollouts."""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from functools import lru_cache
from pathlib import Path
from typing import BinaryIO, Callable

if __package__:
    from . import bridge_runtime
else:
    import bridge_runtime


_STAMP = re.compile(rb'"timestamp"\s*:\s*"([^"]{1,64})"')
_BLOCK = 256 * 1024


def _start_offset(handle: BinaryIO, size: int, since: int, stamp: Callable[[object], int]) -> int:
    """Use the envelope time as a seek hint, not as identity or a receipt.

    Only advance over a sampled line which is well before this send. For
    nonstandard records or large binary payloads prefer a wider search.
    """
    lo, hi = 0, size
    while since and hi - lo > 2 * _BLOCK:
        mid = (lo + hi) // 2
        handle.seek(mid)
        # Seek past long image/tool lines in bounded chunks. A probe inside
        # a large attachment says nothing about which side contains the ID.
        while handle.tell() < hi:
            tail = handle.readline(min(_BLOCK, hi - handle.tell()))
            if not tail or tail.endswith(b"\n"):
                break
        if handle.tell() >= hi or not tail:
            hi = mid
            continue
        pos = handle.tell()
        prefix = handle.readline(200)
        match = _STAMP.search(prefix)
        ts = stamp(match[1].decode("ascii", "ignore")) if match else 0
        if ts and ts < since - 60:
            lo = pos
        else:
            hi = mid
    return lo


class _ReceiptCursor:
    """One cursor per send, retaining no message text, pictures or open handles."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.identity: tuple[int, int] | None = None
        self.offset = 0
        self.size = -1
        self.mtime = 0
        self.anchor = b""
        self.turn = ""
        self.state = ""

    def _anchor(self, handle: BinaryIO) -> bytes:
        # A compacted file can regrow past the old size under the same file ID.
        count = min(self.offset, 128)
        handle.seek(self.offset - count)
        return hashlib.blake2s(handle.read(count), digest_size=16).digest()

    def read(self, path: Path, client_id: str, since: int, known_turn: str,
             stamp: Callable[[object], int]) -> dict[str, str] | None:
        with self.lock, path.open("rb") as handle:
            stat = os.fstat(handle.fileno())
            size = stat.st_size
            identity = stat.st_dev, stat.st_ino
            if (self.identity != identity or size < self.size or
                    (size == self.size and stat.st_mtime_ns != self.mtime) or
                    (size > self.size and self._anchor(handle) != self.anchor)):
                self.offset = _start_offset(handle, size, since, stamp)
                self.identity = identity
                self.turn = ""
                self.state = ""
            if known_turn and self.turn and known_turn != self.turn:
                return None
            handle.seek(self.offset)
            while handle.tell() < size:
                start = handle.tell()
                raw = handle.readline(min(size - start, _BLOCK))
                if not raw:
                    break
                # Tool output and inline images may be megabytes on one line.
                # Skip them in chunks unless this is a potential receipt.
                keep = (b'"task_complete"' in raw or b'"turn_aborted"' in raw or
                        b'"task_started"' in raw or
                        (b'"item_completed"' in raw and b'"usermessage"' in raw[:1024].lower()))
                parts = [raw] if keep else []
                while raw and not raw.endswith(b"\n") and handle.tell() < size:
                    raw = handle.readline(min(size - handle.tell(), _BLOCK))
                    if keep:
                        parts.append(raw)
                if not raw.endswith(b"\n"):
                    # A refresh must reread a partial record once it is flushed.
                    if not keep:
                        break
                    try:
                        json.loads(b"".join(parts))
                    except (ValueError, UnicodeError, RecursionError):
                        break
                if keep:
                    self._observe(b"".join(parts), client_id, since, known_turn, stamp)
                self.offset = handle.tell()
            self.anchor = self._anchor(handle)
            self.size, self.mtime = size, stat.st_mtime_ns
            if not self.turn:
                return None
            return {"state": self.state, "turnId": self.turn}

    def _observe(self, raw: bytes, client_id: str, since: int, known_turn: str,
                 stamp: Callable[[object], int]) -> None:
        if raw and bridge_runtime.core is not None:
            handled, evidence = bridge_runtime.reduce_queue({
                "client":client_id, "since":since, "known":known_turn,
                "turn":self.turn, "state":self.state,
            }, raw)
            if handled:
                if evidence is not None:
                    self.turn, self.state = evidence
                return
        try:
            event = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            return
        if not isinstance(event, dict) or event.get("type") != "event_msg":
            return
        payload = event.get("payload")
        if not isinstance(payload, dict):
            return
        turn = payload.get("turn_id") or payload.get("turnId")
        if not isinstance(turn, str) or not turn.strip() or len(turn) > 256:
            return
        ts = stamp(event.get("timestamp"))
        if since and ts and ts + 5 < since:
            return
        kind = payload.get("type")
        if kind == "item_completed":
            item = payload.get("item")
            if (not isinstance(item, dict) or str(item.get("type", "")).lower() != "usermessage" or
                    item.get("client_id", item.get("clientId")) != client_id or
                    (known_turn and turn != known_turn) or self.turn):
                return
            self.turn, self.state = turn, "running"
        elif kind in ("task_complete", "turn_aborted") and turn == (self.turn or known_turn):
            # A persisted exact receipt still works after history rotation.
            self.turn = turn
            self.state = "completed" if kind == "task_complete" else "canceled"
        elif kind == "task_started" and self.turn and self.turn != turn and self.state == "running":
            # A subsequent turn is NOT a successful end of the original one.
            self.state = "delivered"


@lru_cache(maxsize=128)
def receipt_cursor(path: Path, thread_id: str, client_id: str, enqueued_at: int) -> _ReceiptCursor:
    return _ReceiptCursor()
