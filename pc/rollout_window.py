"""Read a small live view of an append-only rollout, never a whole active turn.

The durable index owns byte offsets. This bounded, in-process layer knows which
offsets are turn boundaries / possible text bodies and caches *public* rows, not
tool output, raw JSON or full images. One thread's readers share its RLock.
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
import copy
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import threading
from typing import Callable

try:
    from pc.bridge_performance import performance
    from pc.rollout_tail import AppendHints, file_version
except ImportError:
    from bridge_performance import performance
    from rollout_tail import AppendHints, file_version

TURN_EVENTS = ("task_started", "task_complete", "turn_aborted")
# Only optimize known top-level envelopes. A match in tool output is NOT a
# status event. Unknown key ordering falls back to decoding the actual JSON.
_HEADER = re.compile(
    rb'^\s*\{\s*(?:"timestamp"\s*:\s*"[^"\\]*"\s*,\s*)?'
    rb'(?:"ordinal"\s*:\s*(?:\d+|"\d+"|null)\s*,\s*)?'
    rb'"type"\s*:\s*(?:"(compacted)"|"(?:response_item|event_msg)"\s*,\s*'
    rb'"payload"\s*:\s*\{\s*"type"\s*:\s*"([a-z_]+)")')
_TURN = 1
_TEXT = 2
_OTHER = 3
_status_hints = AppendHints[tuple[str, str] | None](128)


def _confirmed_lifecycle(raw: bytes, handle, identity: tuple[int, int, int, int]) -> tuple[str, str] | None:
    if not any(marker in raw for marker in (b"task_started", b"task_complete", b"turn_aborted")):
        return None
    try:
        record = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        return None
    body = record.get("payload") if isinstance(record, dict) else None
    if not isinstance(body, dict) or body.get("type") not in TURN_EVENTS:
        return None
    stat = os.fstat(handle.fileno())
    if ((stat.st_dev, stat.st_ino) != identity[:2] or stat.st_size < identity[2] or
            (stat.st_size == identity[2] and stat.st_mtime_ns != identity[3])):
        raise OSError("rollout replaced during status read")
    return body["type"], str(body.get("turn_id") or "")


@lru_cache(maxsize=256)
def latest_lifecycle(path: Path, identity: tuple[int, int, int, int],
                     exact: bool, recent: tuple[int, ...] = ()) -> tuple[str, str] | None:
    """Read only lifecycle envelopes. Never contend with a page/index writer.

    The caller checks the live writer separately on *every* observation. Only
    immutable facts from this specific byte layout may be cached here.
    """
    _, _, size, _ = identity
    floor = 0 if exact else max(0, size - 2 * 1024 * 1024)
    end = cursor = size
    # Only indexed hints call readline. Avoid a full buffered read-ahead
    # for each small validation sample on the unindexed path.
    with path.open("rb", buffering=-1 if recent else 0) as handle:
        # Immutable hints from an already up-to-date in-memory index. Never
        # build, restore or wait on an index for the task list. One screenshot
        # can dwarf the entire list budget, so skip it by its envelope.
        for offset in reversed(recent):
            handle.seek(offset)
            header = handle.readline(min(256, size - offset))
            performance.record(historyBytes=len(header))
            match = _HEADER.match(header)
            if match and (not match[2] or match[2].decode("ascii") not in TURN_EVENTS):
                continue
            if not header.endswith(b"\n") and offset + len(header) < size:
                if not match:
                    break  # uncommon envelope: let the bounded reader verify it
                rest = handle.readline(size - offset - len(header))
                performance.record(historyBytes=len(rest))
                header += rest
            found = _confirmed_lifecycle(header, handle, identity)
            if found:
                return found
        key = (path, exact)
        hint = _status_hints.previous(key, handle, identity, floor)
        resume = hint.version[2] if hint else 0
        scan_from = max(floor, resume)
        suffix = b""
        while cursor > scan_from:
            start = max(scan_from, cursor - 128 * 1024)
            handle.seek(start)
            block = handle.read(cursor - start)
            performance.record(historyBytes=len(block))
            if len(block) != cursor - start:
                raise OSError("rollout changed during status read")
            if cursor == size:
                suffix = block
            pos = len(block)
            while True:
                delim = block.rfind(b"\n", 0, pos)
                if delim < 0 and start and start != resume:
                    break  # first line starts in a previous block
                offset = start + delim + 1
                length = end - offset
                end = offset - 1
                pos = delim
                if length > 0:
                    # Even a very large screenshot occupies only one record.
                    # Do not concatenate chunks or decode its base64.
                    prefix = block[delim + 1:delim + 1 + min(length, 256)]
                    if len(prefix) < min(length, 256):
                        handle.seek(offset)
                        prefix = handle.read(min(length, 256))
                    match = _HEADER.match(prefix)
                    if not match or (match[2] and match[2].decode("ascii") in TURN_EVENTS):
                        if offset + length <= cursor:
                            raw = block[delim + 1:delim + 1 + length]
                        else:
                            handle.seek(offset)
                            raw = handle.read(length)
                            performance.record(historyBytes=len(raw))
                        found = _confirmed_lifecycle(raw, handle, identity)
                        if found:
                            _status_hints.remember(key, handle, identity, found, offset,
                                                   previous=hint, suffix=suffix)
                            return found
                if delim < 0:
                    break
            cursor = start
        # Preserve the non-exact 2 MiB budget when the window slides: the
        # original scanner ignores the first (possibly truncated) line.
        if hint and hint.value and (not floor or hint.anchor > floor):
            _status_hints.remember(key, handle, identity, hint.value, hint.anchor,
                                   previous=hint, suffix=suffix)
            return hint.value
        _status_hints.remember(key, handle, identity, None, previous=hint, suffix=suffix)
        return None


def _category(name: str) -> int:
    if name in TURN_EVENTS:
        return _TURN
    if name in ("agent_message", "message"):
        return _TEXT
    return _OTHER


class RolloutWindow:
    """Metadata-only sparse search and a bounded working set for one file."""

    def __init__(self):
        self.lock = threading.RLock()
        self.kinds = bytearray()
        self.rows = OrderedDict()
        self.anchors = OrderedDict()
        self.settings_key = None
        self.settings = {}
        self.weight = 0
        self.size = -1
        self.mtime = 0
        self.identity = None
        self.last_offset = -1
        self.source_offsets: list[int] | None = None
        self.native_reader = None

    def prepare(self, stat, offsets: list[int]) -> None:
        identity = (stat.st_dev, stat.st_ino)
        count = len(self.kinds)
        # Other readers may extend this list in place. Freeze one boundary
        # for both the classifier and the cursor; never copy a long index.
        available = len(offsets)
        if (self.source_offsets is not offsets or identity != self.identity or stat.st_size < self.size or
                (stat.st_size == self.size and stat.st_mtime_ns != self.mtime) or
                available < count or (count and offsets[count - 1] != self.last_offset)):
            self.native_reader = None
            self.kinds.clear()
            self.rows.clear()
            self.anchors.clear()
            self.settings_key = None
            self.settings.clear()
            self.weight = 0
        self.identity = identity
        self.source_offsets = offsets
        self.size, self.mtime = stat.st_size, stat.st_mtime_ns
        self.kinds.extend(bytes(available - len(self.kinds)))
        self.last_offset = offsets[available - 1] if available else -1

    def remember(self, offset: int, row: dict) -> None:
        # Bound both Python object overhead and thumbnail/string storage.
        cost = len(json.dumps(row, ensure_ascii=False, default=str).encode("utf-8", "replace"))
        if cost > 512 * 1024:
            return
        self.rows[offset] = (copy.deepcopy(row), cost)
        self.weight += cost
        # Two adjacent tool-heavy pages can exceed 768 small rows. Keep the
        # byte budget unchanged so this doesn't retain more large images.
        while len(self.rows) > 1536 or self.weight > 2 * 1024 * 1024:
            _, (_, removed) = self.rows.popitem(last=False)
            self.weight -= removed


class RolloutCursor:
    def __init__(self, window: RolloutWindow, handle, offsets: list[int], decode: Callable):
        self.window = window
        self.handle = handle
        self.offsets = offsets
        self.decode = decode
        self.end = len(window.kinds)
        self.bytes_read = self.decoded = self.hits = 0

    def remember_anchor(self, identity: str, position: int) -> None:
        anchors = self.window.anchors
        anchors[identity] = position
        anchors.move_to_end(identity)
        if len(anchors) > 512:
            anchors.popitem(last=False)

    def previous(self, *, turn_only=False, bodies_only=False, stop=0) -> dict | None:
        kinds = self.window.kinds
        while self.end > stop:
            if turn_only or bodies_only:
                # Once classified, jump over any number of old tool rows in C.
                at = self.end - 1
                if kinds[at] == _OTHER or (turn_only and kinds[at] == _TEXT):
                    at = max(kinds.rfind(0, stop, self.end), kinds.rfind(_TURN, stop, self.end))
                    if bodies_only and not turn_only:
                        at = max(at, kinds.rfind(_TEXT, stop, self.end))
                if at < 0:
                    self.end = stop
                    return None
            else:
                at = self.end - 1
            self.end = at
            offset = self.offsets[at]
            if not kinds[at] and (turn_only or bodies_only):
                self.handle.seek(offset)
                prefix = self.handle.readline(256)
                self.bytes_read += len(prefix)
                match = _HEADER.match(prefix)
                if match:
                    kinds[at] = _category((match[1] or match[2]).decode("ascii"))
                    if kinds[at] == _OTHER or (turn_only and kinds[at] != _TURN):
                        continue
            cached = self.window.rows.get(offset)
            if cached is not None and "imageVersion" in cached[0]:
                # Only a display hint; opening the original still requires
                # the regular per-request path and attachment checks.
                name, version = cached[0]["imageVersion"]
                try:
                    valid = file_version(os.stat(name)) == version
                except OSError:
                    valid = False
                if not valid:
                    self.window.weight -= self.window.rows.pop(offset)[1]
                    cached = None
            if cached is not None:
                self.window.rows.move_to_end(offset)
                self.hits += 1
                return copy.deepcopy(cached[0])
            self.handle.seek(offset)
            raw = self.handle.readline()
            self.bytes_read += len(raw)
            try:
                record = json.loads(raw)
            except (ValueError, UnicodeError, RecursionError):
                kinds[at] = _OTHER
                continue
            payload = record.get("payload") if isinstance(record, dict) else None
            if not isinstance(payload, dict):
                kinds[at] = _OTHER
                continue
            kinds[at] = _category(payload.get("type"))
            # After the context quota, a commentary response cannot contribute
            # a body. Don't materialize Markdown images we'll throw away. An
            # agent_message event can still reclassify its preceding response.
            if (payload.get("type") == "message" and payload.get("role") == "assistant"
                    and payload.get("phase") == "commentary"):
                kinds[at] = _OTHER
            if ((turn_only and kinds[at] != _TURN) or
                    (bodies_only and kinds[at] == _OTHER)):
                continue
            self.decoded += 1
            row = self.decode(record, raw.rstrip(b"\r\n"), offset)
            if row.get("cacheable", True):
                self.window.remember(offset, row)
            return row
        return None


_windows = OrderedDict()
_guard = threading.Lock()


def discard_window(path: Path, offsets: list[int]) -> None:
    """Release the matching offsets but never evict a newer or unrelated window."""
    with _guard:
        window = _windows.get(path)
        if window is not None and window.source_offsets is offsets:
            del _windows[path]


def clear_windows() -> None:
    _status_hints.clear()
    with _guard:
        _windows.clear()


@contextmanager
def open_window(path: Path, index: Callable, decode: Callable, validate: Callable):
    with _guard:
        window = _windows.pop(path, None) or RolloutWindow()
        _windows[path] = window
        if len(_windows) > 12:
            _windows.popitem(last=False)
    with window.lock, path.open("rb") as handle:
        indexed = index()
        stat = os.fstat(handle.fileno())
        validate(path, indexed, stat)
        offsets = indexed["detailOffsets"]
        window.prepare(stat, offsets)
        cursor = RolloutCursor(window, handle, offsets, decode)
        cursor.indexed_until = indexed.get("indexedUntil", stat.st_size)
        settings = indexed.get("settingsOffsets", ())
        settings_count = len(settings)
        cursor.settings_key = (settings_count, settings[settings_count - 1] if settings_count else -1)
        try:
            yield cursor
            # Compare the live path as well as the original open file. A
            # rotated file must not label rows read from the old descriptor.
            validate(path, indexed, path.stat())
        except OSError:
            discard_window(path, offsets)
            raise
        finally:
            performance.record(historyBytes=cursor.bytes_read, decodedRows=cursor.decoded,
                               cacheHits=cursor.hits)
