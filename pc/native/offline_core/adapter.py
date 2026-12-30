"""In-process comparison shim; never imported by Starly. Windows benchmark."""
from __future__ import annotations
import ctypes as c
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from urllib.request import url2pathname

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
THREAD = "offline-benchmark-fixture"
META = {"title": "Offline comparison", "cwd": "offline"}
POLICY = c.CFUNCTYPE(c.c_void_p, c.c_void_p, c.c_size_t, c.c_uint64, c.POINTER(c.c_size_t))


def packed(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def signature(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def isolated(folder):
    root = folder.resolve(strict=True)
    # Test hosts cannot write the real index, connect to a service, open a
    # desktop, run a command, or read a path from a markdown attachment.
    os.environ.update(STARLY_ROLLOUT_INDEX_PATH=str(root / "offsets.json"),
                      CODEX_HOME=str(root), APPDATA=str(root))

    def local(path):
        if not isinstance(path, (str, bytes, os.PathLike)) or not Path(
                os.fsdecode(path)).resolve().is_relative_to(root):
            raise RuntimeError("offline sandbox: outside write")

    def guard(event, args):
        if event.startswith("socket.") or event in {
                "subprocess.Popen", "os.system", "os.startfile", "os.startfile/2", "os.spawn"}:
            raise RuntimeError("offline sandbox: external operation")
        if event == "open" and isinstance(args[2], int) and args[2] & (
                os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_TRUNC | os.O_CREAT):
            local(args[0])
        elif event == "sqlite3.connect" and isinstance(args[0], str) and args[0].startswith("file:"):
            # Checkpoint reads use Path.as_uri() + "?mode=ro". Accept only
            # that exact local representation, under the same scratch root.
            address = args[0]
            if not address.startswith(root.as_uri() + "/"):
                raise RuntimeError("offline sandbox: outside database")
            database = Path(url2pathname(address[5:].removesuffix("?mode=ro")))
            if not database.is_absolute() or database.as_uri() + "?mode=ro" != address:
                raise RuntimeError("offline sandbox: unsupported database URI")
            local(database)
        elif event in {"sqlite3.connect", "os.mkdir", "os.remove", "os.rmdir", "os.utime"}:
            local(args[0])
        elif event == "os.rename":
            local(args[0])
            local(args[1])

    sys.addaudithook(guard)
    sys.path.insert(0, str(REPO))
    from pc import codex_client as code
    code._local_path = lambda *args: None
    code.find_codex_executable = lambda: None
    code.rollout_writer_active = lambda thread: None
    return code


class Core:
    def __init__(self, dll, path, code):
        self.code = code
        self.path = path
        self.lib = c.CDLL(str(dll.resolve(strict=True)))
        self.lib.offline_open.restype = c.c_void_p
        self.lib.offline_open.argtypes = []
        self.lib.offline_call.argtypes = [c.c_void_p, c.c_char_p, c.c_size_t, POLICY, c.POINTER(c.c_size_t)]
        self.lib.offline_call.restype = c.c_void_p
        self.lib.offline_close.argtypes = [c.c_void_p]
        self.lib.offline_close.restype = None
        self.handle = self.lib.offline_open()
        self.policy = POLICY(self.prepare)
        self.callbacks = 0
        self.callback_error = False
        self.checkpoint = -100
        if self.run("init", path=str(path)) != {"abi": 1}:
            raise RuntimeError("unexpected ABI")

    def close(self):
        if self.handle:
            self.lib.offline_close(self.handle)
            self.handle = None
        self.policy = self.buffer = None

    def prepare(self, ptr, length, offset, size):
        try:
            self.callbacks += 1
            line = c.string_at(ptr, length)
            row = self.code._prepare_rollout_row(self.path, json.loads(line), line, offset)
            data = packed(row)
            self.buffer = c.create_string_buffer(data)
            size[0] = len(data)
            return c.addressof(self.buffer)
        except BaseException:
            self.callback_error = True
            return None

    def run(self, op, **kw):
        data = packed({"op": op, **kw})
        size = c.c_size_t()
        ptr = self.lib.offline_call(self.handle, data, len(data), self.policy, c.byref(size))
        if not ptr or self.callback_error:
            raise RuntimeError("native operation rejected")
        value = json.loads(c.string_at(ptr, size.value))
        if isinstance(value, dict) and "offlineError" in value:
            raise RuntimeError(value["offlineError"])
        return value

    def checkpoint_if_due(self, data):
        # Keep the same Python/SQLite persistence boundary and 10 s policy.
        # The Rust engine retains offsets across polls; no warm array transfer.
        if not data["scanned"] and not data["rebuild"]:
            return
        now = time.monotonic()
        if not (data["rebuild"] or data["count"] < 2048 or now - self.checkpoint >= 10):
            return
        st = self.path.stat()
        if st.st_size != data["size"]:
            raise RuntimeError("test snapshot changed")
        entry = self.run("index")
        code = self.code
        code._rollout_index_entries[THREAD] = {
            "path": str(self.path.resolve()), "fileId": [st.st_dev, st.st_ino],
            "sourceSize": st.st_size, "indexedUntil": entry["end"], "mtimeNs": st.st_mtime_ns,
            **entry["offsets"], "viewImageCallIds": []}
        code._save_rollout_history_index(code._rollout_history_index_path(), THREAD)
        self.checkpoint = now

    def refresh(self):
        data = self.run("refresh")
        self.checkpoint_if_due(data)
        return data["end"]

    def page(self, before="", limit=15, text=True, include=False, *, merge=False, live=None):
        stat = self.path.stat()
        data = self.run("page", before=before, limit=limit, textHistory=text, includeAnchor=include,
                        mergeLive=merge,native=live)
        self.checkpoint_if_due(data)
        code = self.code
        state = data["page"]
        if merge:
            for msg in state["messages"]:
                code.activity_details.remember(THREAD, msg, data["details"].get(msg["id"]))
            return state
        status, event = code._rollout_status(self.path, THREAD, state["rolloutEvent"])
        state["rolloutEvent"] = event
        if status != "active":
            state["activeTurnId"] = ""
        detail = code.normalize_thread({"id": THREAD, "name": META["title"], "cwd": META["cwd"],
                                        "updatedAt": int(stat.st_mtime), "status": status})
        for message in state["messages"]:
            code.activity_details.remember(THREAD, message, data["details"].get(message["id"]))
        detail.update(state)
        return detail


class Reference:
    def __init__(self, path, code, python_only=False):
        from pc import rollout_native_index as current
        code._reset_rollout_history_index_cache()
        self.code = code
        self.path = path
        code._find_rollout_file = lambda t: path if t == THREAD else None
        code.scan_cold_prefix = current.scan_cold_prefix
        if python_only:
            code.scan_cold_prefix = lambda *args: None
        elif current._bundled_scanner() is None:
            raise RuntimeError("current native scanner is required for comparison")

    def refresh(self):
        self.code._ensure_rollout_offsets(THREAD, self.path)
        return self.code._rollout_index_entries[THREAD]["indexedUntil"]

    def page(self, before="", limit=15, text=True, include=False):
        return self.code.read_rollout_thread_detail(THREAD, META, before, limit,
                                                    text_history=text, include_anchor=include)

    def close(self):
        pass

    def index(self):
        idx = self.code._rollout_index_entries[THREAD]
        return {"offsets": {k: idx[k] for k in self.code._OFFSET_NAMES}, "end": idx["indexedUntil"]}


def activity_sidecar(code, detail):
    return [code.activity_details.get(THREAD, m.get("turnId"), m.get("id"))
            for m in detail["messages"] if "activityDetailVersion" in m]


def check_same(left, right, tag="result"):
    """No assertion should ever print a transcript, tool output or host path."""
    if type(left) is not type(right):
        raise AssertionError(tag + ": type differs")
    if isinstance(left, dict):
        if left.keys() != right.keys():
            raise AssertionError(tag + ": differing fields " + ",".join(
                k if k.isidentifier() and len(k) < 30 else "?" for k in left.keys() ^ right.keys()))
        for k, x in left.items():
            check_same(x, right[k], tag + "." + (k if k.isidentifier() and len(k) < 30 else "?"))
    elif isinstance(left, list):
        if len(left) != len(right):
            raise AssertionError(f"{tag}: count {len(left)} vs {len(right)}")
        for i, (x, y) in enumerate(zip(left, right)):
            check_same(x, y, f"{tag}[{i}]")
    elif left != right:
        raise AssertionError(tag + ": value differs")
