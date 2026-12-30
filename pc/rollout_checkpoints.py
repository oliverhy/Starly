"""Rebuildable byte-offset checkpoints. The JSONL file is always authoritative."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
from uuid import uuid4


NAMES = ("detailOffsets", "activityOffsets", "settingsOffsets")
MAX_PARTS = 32
LARGE_INDEX = 2048


@dataclass(frozen=True)
class Head:
    generation: str
    part: int
    end: int
    counts: tuple[int, ...]


def _head(entry: dict, generation: str, part: int) -> Head:
    return Head(generation, part, entry["indexedUntil"], tuple(len(entry[k]) for k in NAMES))


def valid(entry: object, start: int = 0) -> bool:
    if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
        return False
    size, end = entry.get("sourceSize"), entry.get("indexedUntil")
    if (type(size) is not int or type(end) is not int or type(entry.get("mtimeNs")) is not int
            or not 0 <= start <= end <= size):
        return False
    for name in NAMES:
        offsets = entry.get(name)
        if not isinstance(offsets, list):
            return False
        last = start - 1
        for offset in offsets:
            if type(offset) is not int or not last < offset < end:
                return False
            last = offset
    return True


def load(database: Path, key: str, version: int) -> tuple[dict | None, Head | None]:
    """Load only the requested thread. An old Bridge can still use the base alone."""
    if not database.is_file():
        return None, None
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro",
                                     uri=True, timeout=0.05)) as db:
            db.execute("BEGIN")
            row = db.execute("SELECT entry FROM thread_offsets WHERE thread_id=? AND version=?",
                             (key, version)).fetchone()
            if not row:
                return None, None
            base = json.loads(row[0])
            if not valid(base):
                return None, None
            generation = base.pop("checkpointId", None)
            if not isinstance(generation, str) or not generation:
                return base, None
            part = 0
            for number, data in db.execute(
                    "SELECT part, delta FROM thread_offset_parts WHERE thread_id=? ORDER BY part LIMIT ?",
                    (key, MAX_PARTS + 1)):
                delta = json.loads(data)
                if (number != part + 1 or number > MAX_PARTS or
                        not valid(delta, base["indexedUntil"]) or
                        delta.get("checkpointId") != generation or
                        delta.get("start") != base["indexedUntil"] or
                        delta.get("fileId") != base.get("fileId") or delta["path"] != base["path"] or
                        delta["sourceSize"] < base["sourceSize"]):
                    return None, None
                for name in NAMES:
                    base[name].extend(delta[name])
                for name in ("sourceSize", "indexedUntil", "mtimeNs", "viewImageCallIds", "prefixGuard"):
                    if name in delta:
                        base[name] = delta[name]
                part = number
            return base, _head(base, generation, part)
    except (OSError, sqlite3.Error, TypeError, ValueError, RecursionError):
        return None, None


def save(database: Path, key: str, version: int, entry: dict, previous: Head | None) -> Head | None:
    """Write only appended positions until compaction. Never wait seconds on a busy cache."""
    try:
        database.parent.mkdir(parents=True, exist_ok=True)
        incremental = (previous is not None and previous.part < MAX_PARTS and
                       len(entry["detailOffsets"]) >= LARGE_INDEX and
                       previous.end <= entry["indexedUntil"] and
                       all(n <= len(entry[k]) for k, n in zip(NAMES, previous.counts)))
        if incremental:
            generation = previous.generation
            part = previous.part + 1
            data = {**entry, "checkpointId": generation, "start": previous.end}
            for name, n in zip(NAMES, previous.counts):
                data[name] = entry[name][n:]
        else:
            generation, part = uuid4().hex, 0
            data = {**entry, "checkpointId": generation}
        encoded = json.dumps(data, separators=(",", ":"))
        with closing(sqlite3.connect(database, timeout=0.05)) as db, db:
            if not part:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("""CREATE TABLE IF NOT EXISTS thread_offsets (
                    thread_id TEXT PRIMARY KEY, version INTEGER NOT NULL, entry TEXT NOT NULL)""")
                db.execute("""CREATE TABLE IF NOT EXISTS thread_offset_parts (
                    thread_id TEXT NOT NULL, part INTEGER NOT NULL, delta TEXT NOT NULL,
                    PRIMARY KEY(thread_id, part))""")
                db.execute("INSERT OR REPLACE INTO thread_offsets VALUES (?, ?, ?)",
                           (key, version, encoded))
                db.execute("DELETE FROM thread_offset_parts WHERE thread_id=?", (key,))
            else:
                # A competing writer must never overwrite an already committed part.
                db.execute("INSERT INTO thread_offset_parts VALUES (?, ?, ?)", (key, part, encoded))
        return _head(entry, generation, part)
    except (OSError, sqlite3.Error, UnicodeError):
        # Keep the live in-memory index. The next successful save writes a fresh base.
        return None
