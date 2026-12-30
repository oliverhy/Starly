"""Select a completed rollout by digest. Never print or store a task name, id or body."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import time

MIB = 1024 ** 2
OLD_SIZE = 62_173_880
OLD_PREFIX = "0a6fa7247e62"


def stamp(path):
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def ended(path, size):
    with path.open("rb") as reader:
        start = max(0, size - 8 * MIB)
        reader.seek(start)
        lines = reader.read(size - start).split(b"\n")
    for line in reversed(lines[1 if start else 0:]):
        if not any(x in line for x in (b"task_complete", b"turn_aborted", b"task_started")):
            continue
        try:
            row = json.loads(line)
            if row.get("type") == "event_msg":
                name = row["payload"].get("type")
                if name in ("task_started", "task_complete", "turn_aborted"):
                    return name == "task_complete"
        except (ValueError, KeyError, AttributeError):
            pass
    return False


def digest(path, length, target=None):
    sha = hashlib.sha256()
    with path.open("rb") as reader:
        while length:
            part = reader.read(min(length, MIB))
            if not part:
                raise RuntimeError("history truncated while reading")
            sha.update(part)
            if target:
                target.write(part)
            length -= len(part)
    return sha.hexdigest()


def candidates(size_hint=None):
    base = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    for folder in ("archived_sessions", "sessions"):
        for file in (base / folder).glob("**/rollout-*.jsonl"):
            if file.is_symlink() or not file.is_file():
                continue
            st = stamp(file)
            size = st[2]
            if size_hint and size_hint != OLD_SIZE and size != size_hint:
                continue
            if (not 12*MIB <= size <= 800*MIB or time.time() - st[3]/1e9 < 7200
                    or not ended(file, size)):
                continue
            # An old benchmark may be an unchanged closed prefix of a longer rollout.
            if size > OLD_SIZE and ended(file, OLD_SIZE):
                sha = digest(file, OLD_SIZE)
                if sha.startswith(OLD_PREFIX) and stamp(file) == st:
                    yield file, OLD_SIZE, sha
            if stamp(file) == st:
                yield file, size, digest(file, size)


def snapshot(prefix, target, size_hint=None):
    if len(prefix) < 12:
        raise ValueError("use at least 12 digest characters")
    for file, size, sha in candidates(size_hint):
        if not sha.startswith(prefix):
            continue
        before = stamp(file)
        with target.open("xb") as dest:
            actual = digest(file, size, dest)
        if (actual != sha or before != stamp(file) or not ended(target, size)
                or not ended(file, before[2])):
            raise RuntimeError("source changed or not completed; refusing test")
        return file, before, sha
    raise RuntimeError("no stable, completed fixture with this digest")


if __name__ == "__main__":
    for _, n, hash_value in candidates():
        print(n, hash_value[:12], flush=True)
