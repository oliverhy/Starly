"""Bounded, read-only append hints shared by rollout status and metrics.

Only keep derived facts and small digests, never raw rollout lines. Rollouts
are append-only in ordinary operation. A rewrite, rotation or ambiguous tail
falls back to the caller's regular scan. No cache lock is held during I/O.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import os
import threading
from typing import Generic, TypeVar

T = TypeVar("T")
Version = tuple[int, int, int, int]  # device, inode, length, mtime_ns
Stamp = tuple[tuple[int, bytes], ...]


def file_version(stat: os.stat_result) -> Version:
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _stamp(stream, size: int, anchor: int, verified: Stamp = (), suffix: bytes = b"") -> Stamp | None:
    # Inspect the previous record boundary, plus dispersed prefix samples
    # and (for task status) the previously observed lifecycle envelope.
    # previous() always validates from disk. Only *within* that same read
    # can unchanged samples and the just-scanned suffix avoid repeat seeks.
    known = dict(verified)
    samples = []
    offsets = {0, size // 2 - 128, size - 256}
    if 0 <= anchor < size:
        offsets.add(min(anchor, size - 256))
    for start in sorted(offsets):
        if start in known and start != size - 256:
            samples.append((start, known[start]))
            continue
        relative = start - (size - len(suffix))
        if relative >= 0:
            sample = suffix[relative:relative + 256]
        else:
            stream.seek(start)
            sample = stream.read(256)
        if len(sample) != 256 or (start == size - 256 and not sample.endswith(b"\n")):
            return None
        samples.append((start, hashlib.blake2s(sample, digest_size=16).digest()))
    return tuple(samples)


@dataclass(frozen=True)
class Hint(Generic[T]):
    version: Version
    stamp: Stamp
    anchor: int
    value: T


class AppendHints(Generic[T]):
    def __init__(self, capacity: int):
        self._lock = threading.Lock()
        self._entries: OrderedDict[object, Hint[T]] = OrderedDict()
        self._capacity = capacity

    def clear(self):
        with self._lock:
            self._entries.clear()

    def previous(self, key, stream, version: Version, floor: int) -> Hint[T] | None:
        with self._lock:
            hint = self._entries.get(key)
        if (hint is not None and hint.version[:2] == version[:2] and
                floor < hint.version[2] < version[2] and
                _stamp(stream, hint.version[2], hint.anchor) == hint.stamp):
            return hint
        return None

    def remember(self, key, stream, version: Version, value: T, anchor: int = -1,
                 *, previous: Hint[T] | None = None, suffix: bytes = b""):
        size = version[2]
        current = file_version(os.fstat(stream.fileno()))
        if current[:2] != version[:2] or current[2] < size or (current[2] == size and current != version):
            raise OSError("rollout changed during tail read")
        if size < 16 * 1024 or not version[1]:
            return  # A single small read is cheaper than scattered probes.
        stamp = _stamp(stream, size, anchor, previous.stamp if previous else (), suffix)
        if stamp is None:
            return
        with self._lock:
            self._entries[key] = Hint(version, stamp, anchor, value)
            self._entries.move_to_end(key)
            while len(self._entries) > self._capacity:
                self._entries.popitem(last=False)
