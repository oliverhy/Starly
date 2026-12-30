"""Synthetic, isolated Bridge I/O comparison. Run from the repo: python -m pc.bench_bridge_io.

No daemon, network, existing configuration or personal history is used. Windows
process counters include OS cache hits. They are NOT physical SSD writes.
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
from pathlib import Path
import queue
import tempfile
import time
from unittest.mock import Mock, patch

from pc import codex_client as cc, codex_telemetry as telemetry, starly_bridge as bridge
from pc.codex_queue import CodexQueueItem, CodexQueueStore

THREAD = "00000000-0000-4000-8000-000000000001"


def _counters():
    if os.name != "nt":
        return {}
    fields = (ctypes.c_uint64 * 6)()
    if not ctypes.windll.kernel32.GetProcessIoCounters(ctypes.c_void_p(-1), ctypes.byref(fields)):
        raise ctypes.WinError()
    return {"readOps": fields[0], "writeOps": fields[1], "readBytes": fields[3], "writeBytes": fields[4]}


def _sample(stats, operation):
    before = _counters()
    start = time.perf_counter()
    answer = operation()
    elapsed = time.perf_counter() - start
    for k, v in _counters().items():
        stats[k] = stats.get(k, 0) + v - before[k]
    stats["ms"] = round(stats.get("ms", 0) + elapsed * 1000, 3)
    return answer


def _line(kind, **fields):
    return (json.dumps({"type": "event_msg", "payload": {"type": kind, **fields}}) + "\n").encode()


def _tail(root, report):
    path = root / "stream.jsonl"
    path.write_bytes(_line("task_started", turn_id="sample") +
                     _line("token_usage_record", thread_id=THREAD, thread_token_usage={"total_tokens": 123}) +
                     _line("exec_command_end", output="x" * 1500) * 960)
    status, tokens = {}, {}
    report["status"], report["telemetry"] = status, tokens
    for i in range(41):
        if i:
            with path.open("ab") as h:
                h.write(_line("task_complete", turn_id="sample") if i == 40 else
                        _line("exec_command_end", output=str(i) + "x" * 1500))
        meta = path.stat()
        version = meta.st_dev, meta.st_ino, meta.st_size, meta.st_mtime_ns
        state = _sample(status, lambda: cc.latest_lifecycle(path, version, False))
        assert state == ("task_complete" if i == 40 else "task_started", "sample")
        usage, _ = _sample(tokens, lambda: telemetry.read_task_telemetry(THREAD, path, root))
        assert usage["totalTokens"] == 123


def _pictures(root, report):
    # A generated picture can have both a local file and a large inline
    # backup in its rollout. Keep a local Markdown link on the same page.
    stats = report["pictureRefresh"] = {}
    folder = root / "sessions"
    folder.mkdir(exist_ok=True)
    path = folder / f"rollout-{THREAD}.jsonl"
    png = root / "synthetic.png"
    png.write_bytes(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="))
    path.write_bytes(_line("task_started", turn_id="image") +
                     _line("image_generation_end", saved_path=str(png), result="A" * 2097152, id="picture") +
                     _line("agent_message", message=f"[image]({png.as_posix()})") +
                     _line("task_complete", turn_id="image"))
    cc._reset_rollout_history_index_cache()
    def read():
        return cc.read_rollout_thread_detail(THREAD, {"id": THREAD, "title": "fixture"})

    first = read()
    assert any(m["images"] for m in first["messages"])
    for _ in range(12):
        page = _sample(stats, read)
        assert page["messages"] == first["messages"]
    path.unlink()
    cc._reset_rollout_history_index_cache()


def _index(root, report):
    stats = report["index"] = {}
    path = root / "index.jsonl"
    path.write_bytes(_line("task_started", turn_id="sample"))
    cc._reset_rollout_history_index_cache()
    with patch.object(cc.checkpoints, "save", wraps=cc.checkpoints.save) as save, \
            patch.object(cc.time, "monotonic", side_effect=lambda: 100 + i * 0.5):
        for i in range(41):
            with path.open("ab") as stream:
                stream.write(_line("agent_message", message=str(i)))
            offsets = _sample(stats, lambda: cc._ensure_rollout_offsets(THREAD, path))
        stats["transactions"] = save.call_count
    cc._reset_rollout_history_index_cache()
    assert offsets == cc._ensure_rollout_offsets(THREAD, path)
    cc._reset_rollout_history_index_cache()


def _logs(root, report):
    stats = report["logs"] = {}
    app = bridge.BridgeApp.__new__(bridge.BridgeApp)
    server = bridge.BridgeServer.__new__(bridge.BridgeServer)
    app.events = server.event_queue = queue.Queue()
    app.log_text = app.status_var = app.root = app.question_status_var = Mock()
    app._ensure_server_health = Mock()
    app.server = Mock()
    snapshot = {"type": "codex_snapshot", "threads": [
        {"id": f"task-{i}", "title": "synthetic", "cwd": "sample",
         "status": "idle", "updatedAt": 100, "preview": "synthetic"} for i in range(150)]}

    def burst():
        server._log_wire("out", None, snapshot)
        for i in range(7):
            server._log_wire("out", None, {"type": "codex_event", "event": "updated", "id": str(i)})
        app._poll_events()

    log = root / "bridge.log"
    with patch.object(bridge, "CONFIG_DIR", root), patch.object(bridge, "LOG_PATH", log):
        for _ in range(12):
            _sample(stats, burst)
    stats["fileBytes"] = log.stat().st_size
    assert len(log.read_bytes().splitlines()) == 96


def _queue(root, report):
    stats = report["queueDuplicate"] = {}
    store = CodexQueueStore(root / "queue.json", protect=str, unprotect=str)
    store.items = [CodexQueueItem(str(i), THREAD, "fixture" * 4096) for i in range(32)]
    store.save()
    store.transition("0", "running")
    for _ in range(8):
        _sample(stats, lambda: store.transition("0", "running"))
    _sample(report.setdefault("queueReceipt", {}), lambda: store.transition("0", "completed"))
    assert json.loads(store.path.read_text(encoding="utf-8"))["items"][0]["state"] == "completed"


def _config(root, report):
    if os.name != "nt":
        return
    # Actual DPAPI, but only disposable test values. Always sync milestones.
    stats = report["config"] = {}
    config = bridge.BridgeConfig(token="a" * 40, gateway_token="b" * 40,
                                 gateway_session_token="c" * 40, gateway_device_credential="d" * 40)
    target = root / "config.json"
    with patch.object(bridge, "CONFIG_PATH", target), \
            patch.object(bridge, "protect_secret", wraps=bridge.protect_secret) as protect:
        for i in range(1, 9):
            config.gateway_last_seq = i
            _sample(stats, config.save)
            _sample(stats, config.save)
            assert json.loads(target.read_text(encoding="utf-8"))["gateway_last_seq"] == i
        stats["protectionCalls"] = protect.call_count


def _scan(root, report):
    stats = report["directory"] = {}
    for i in range(400):
        folder = root / "sessions" / str(i // 50)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"rollout-{i:08d}-0000-4000-8000-000000000000.jsonl").touch()
    discovery = report["discover"] = {}
    for _ in range(5):
        result = _sample(stats, cc.scan_rollout_files)
        assert len(result) == 400
        with patch.object(cc, "_path_home", None):
            match = _sample(discovery, lambda: cc._find_rollout_file("00000001-0000-4000-8000-000000000000"))
            assert match and match.name.startswith("rollout-00000001")


def main():
    report = {}
    with tempfile.TemporaryDirectory(prefix="starly-io-bench-") as scratch, \
            patch.dict(os.environ, {"CODEX_HOME": scratch,
                                    "STARLY_ROLLOUT_INDEX_PATH": str(Path(scratch) / "bench.json")}):
        for run in (_tail, _index, _pictures, _logs, _queue, _config, _scan):
            run(Path(scratch), report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
