"""python -m pc.bench_sync: synthetic, offline sync checks; no sessions or sockets."""
from __future__ import annotations

import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from statistics import median
import tempfile
from time import perf_counter
from unittest.mock import patch

from gateway.starly_gateway import GatewayStore
from pc import codex_client
from pc import rollout_checkpoints as checkpoints
from pc.gateway_client import GatewayBridgeClient, GatewayRelayConnection
from pc.starly_bridge import BridgeServer
from pc.sync_runtime import send_packet


def compare_title_batch(root: Path):
    path = root / "session_index.jsonl"
    ids = [f"sample-{i}" for i in range(2000)]
    path.write_text("".join(json.dumps({"id": key, "thread_name": key}) + "\n" for key in ids),
                    encoding="utf-8")
    targets = ids[-20:]
    elapsed = []
    with patch.dict(os.environ, {"CODEX_HOME": str(root)}):
        for mode in ("scan", "cold", "warm"):
            times = []
            for _ in range(3):
                if mode == "cold":
                    codex_client._cached_titles.cache_clear()
                start = perf_counter()
                if mode == "scan":
                    names = [codex_client._read_titles(path, key)[key] for key in targets]
                else:
                    names = [codex_client._indexed_thread_title(key) for key in targets]
                assert names == targets
                times.append((perf_counter() - start) * 1000)
            elapsed.append(round(median(times), 3))
    codex_client._cached_titles.cache_clear()
    return {"catalog_rows": len(ids), "lookups": len(targets), "scan_cold_warm_ms": elapsed}


def compare_gateway_queries(root: Path):
    """Replay the SELECTs on the same synthetic database, not a deployed Gateway."""
    with closing(GatewayStore(root / "queue.sqlite3")) as store:
        db = store.connection
        db.executemany(
            """INSERT INTO messages(pairing_id,seq,source_device_id,client_message_id,target_role,
               target_device_id,payload,created_at,expires_at) VALUES('p',?,'pc',?,'phone',?,'{}',1,4102444800)""",
            ((i, str(i), "me" if i == 10000 else "other") for i in range(1, 10001)))
        db.commit()
        traced = []
        db.set_trace_callback(traced.append)
        duplicate = store.enqueue("p", "pc", "phone", {}, "10000", "me")
        received = store.replay("p", "phone", "me", 0)
        assert duplicate == (10000, False) and [r["seq"] for r in received] == [10000]
        db.set_trace_callback(None)
        dedup, replay = [sql for sql in traced if sql.lstrip().startswith("SELECT seq")]

        def pair(before: str, after: str):
            times = []
            for sql in (before, after):
                assert [r[0] for r in db.execute(sql)] == [10000]
                samples = []
                for _ in range(7):
                    start = perf_counter()
                    for _ in range(8):
                        db.execute(sql).fetchall()
                    samples.append((perf_counter() - start) * 1000 / 8)
                times.append(round(median(samples), 4))
            return times

        return {"backlog": 10000, "dedup_query_ms": pair(
            "SELECT seq FROM messages WHERE pairing_id='p' AND source_device_id='pc' AND client_message_id='10000'",
            dedup), "recipient_query_ms": pair(
            """SELECT seq,source_device_id,payload,created_at,expires_at FROM messages
               WHERE pairing_id='p' AND target_role='phone' AND (target_device_id='' OR target_device_id='me')
               AND seq>0 AND seq<=10000 AND expires_at>1 ORDER BY seq LIMIT 64""", replay)}


async def compare_relay_adapter():
    """Measure only JSON adapter overhead, not encryption, I/O, or ACK delay."""
    packet = {"type": "codex_resource_chunk", "index": 0, "name": "sample", "data": "x" * (256 * 1024)}

    class Sink:
        async def wait_for_send_window(self):
            pass

        async def send_payload(self, value, mid, device):
            assert value == packet and device == "sample" and mid
            return len(value["data"])

    relay = GatewayRelayConnection(Sink(), "sample")
    times = []
    for direct in (False, True):
        samples = []
        for _ in range(7):
            start = perf_counter()
            for _ in range(8):
                if direct:
                    await send_packet(relay, packet, measure=True)
                else:
                    await relay.send(json.dumps(packet, ensure_ascii=False, separators=(",", ":")))
            samples.append((perf_counter() - start) * 1000 / 8)
        times.append(round(median(samples), 4))
    return times


def compare_rows(count: int):
    detail = {"messages": [{"id": str(i), "text": "同步性能测试" * 80, "role": "assistant",
                            "turnId": "turn"} for i in range(count)],
              "activities": [{"id": str(i), "title": "test", "text": "sample" * 8,
                              "status": "completed"} for i in range(25)]}
    messages = BridgeServer._message_signatures(detail)
    activities = BridgeServer._activity_signatures(detail)
    detail["messages"][-1]["text"] += "finish"
    detail["activities"][0]["status"] = "active"

    def twice():
        current = BridgeServer._message_signatures(detail)
        actions = BridgeServer._activity_signatures(detail)
        changes = [r for r in detail["messages"] if
                   messages.get(BridgeServer._message_id(r)) != BridgeServer._message_signature(r)]
        updated = [r for r in detail["activities"] if
                   activities.get(r["id"]) != BridgeServer._activity_signature(r)]
        return (current, changes), (actions, updated)

    def once():
        return (BridgeServer._diff_rows(detail, messages),
                BridgeServer._diff_rows(detail, activities, activities=True))

    assert twice() == once()
    times = {twice: [], once: []}
    for i in range(36):
        for run in ((once, twice) if i % 2 else (twice, once)):
            start = perf_counter()
            for _ in range(8):
                run()
            if i >= 4:
                times[run].append((perf_counter() - start) * 1000 / 8)
    return [round(median(times[run]), 3) for run in (twice, once)]


def timeline_merge_us(count: int):
    """Compare the same native page against different durable coverage."""
    rows = [{"role": "activity", "text": "cmd", "id": str(i), "timestamp": 100 + i, "turnId": "t"}
            for i in range(count)]
    native = {"messages": rows}
    merge = codex_client.CodexAppServerClient._merge_native_timeline
    samples = {}
    for label, saved in (("aligned", rows), ("half", rows[:count // 2]),
                         ("tail", rows[:1]), ("gap", [rows[0], rows[-1]])):
        local = {"messages": saved}
        assert merge(native, local)["messages"] == rows
        times = []
        for _ in range(11):
            start = perf_counter()
            for _ in range(16):
                merge(native, local)
            times.append((perf_counter() - start) * 1_000_000 / 16)
        samples[label] = round(median(times), 2)
    return samples


def compare_verified_rebuild(root: Path):
    """Isolate index work on a synthetic 32 MiB file, never on the user's history."""
    path = root / "fixture.jsonl"
    row = b'{"type":"response_item","payload":{"type":"function_call_output","output":"' + b'x' * 8112 + b'"}}\n'
    with path.open("wb") as file:
        for _ in range(64):
            file.write(row * 64)
        file.write(b'{"type":"event_msg","payload":{"type":"task_complete","turn_id":"sample"}}\n')
    legacy, current = [], []
    with patch.dict(os.environ, {"STARLY_ROLLOUT_INDEX_PATH": str(root / "test-index.json")}):
        codex_client._reset_rollout_history_index_cache()
        try:
            codex_client._ensure_rollout_offsets("fixture", path)
            with patch.object(codex_client, "_scan_rollout_offsets", wraps=codex_client._scan_rollout_offsets) as scan:
                for i in range(4):
                    stamp = path.stat().st_mtime_ns + 2000000000
                    os.utime(path, ns=(stamp, stamp))
                    start = perf_counter()
                    expected, end = codex_client._scan_rollout_offsets(path, 0, set())
                    legacy.append((perf_counter() - start) * 1000)
                    start = perf_counter()
                    checked = codex_client._ensure_rollout_offsets("fixture", path)
                    current.append((perf_counter() - start) * 1000)
                    assert expected == checked and end == path.stat().st_size
                fallbacks = scan.call_count - len(current)
        finally:
            codex_client._reset_rollout_history_index_cache()
    return {"bytes": path.stat().st_size, "fallbacks": fallbacks,
            "python_scan_ms": round(median(legacy), 2), "verified_rebuild_ms": round(median(current), 2)}


def compare_checkpoints(root: Path):
    timings = [[], []]
    lengths = []
    for index, mode in enumerate(("full", "tail")):
        db = root / (mode + ".sqlite3")
        entry = dict(path="synthetic", fileId=[1, 2], mtimeNs=1, indexedUntil=44000 * 8192,
                     sourceSize=44000 * 8192, detailOffsets=[i * 8192 for i in range(44000)],
                     activityOffsets=[i * 8192 for i in range(0, 44000, 2)], settingsOffsets=[])
        head = checkpoints.save(db, "sample", 6, entry, None)
        for _ in range(12):
            entry["detailOffsets"].append(entry["sourceSize"])
            entry["indexedUntil"] += 1024
            entry["sourceSize"] += 1024
            entry["mtimeNs"] += 1
            start = perf_counter()
            head = checkpoints.save(db, "sample", 6, entry, head if index else None)
            assert head
            timings[index].append((perf_counter() - start) * 1000)
        assert checkpoints.load(db, "sample", 6)[0] == entry
        with closing(sqlite3.connect(db)) as connection:
            lengths.append(connection.execute(
                "SELECT length(delta) FROM thread_offset_parts ORDER BY part DESC LIMIT 1" if index
                else "SELECT length(entry) FROM thread_offsets").fetchone()[0])
    return {"median_ms": [round(median(v), 3) for v in timings], "last_json_bytes": lengths}


async def simulate_transfer(root: Path, window: int):
    """Emulate gateway acceptance delay only; this is not a WAN throughput test."""
    client = GatewayBridgeClient("offline", "local", "mock", "", None, None,
                                 quarantine_path=root / "unused.json")
    relay = GatewayRelayConnection(client, "fixture")
    seen, acknowledgements = [], []
    done = asyncio.Event()

    async def ack(mid):
        await asyncio.sleep(0.030)
        await client._handle(json.dumps({"type": "gateway_accepted", "clientMessageId": mid}))
        if len(seen) == 17 and not client.pending_sends:
            done.set()

    class Sink:
        async def send(self, wire):
            envelope = json.loads(wire)
            seen.append((envelope["payload"]["index"], perf_counter()))
            acknowledgements.append(asyncio.create_task(ack(envelope["clientMessageId"])))

        async def close(self):
            pass

    client.connection = Sink()
    client.send_window = window
    try:
        start = perf_counter()
        for index in range(16):
            if index == 4:
                requested = perf_counter()
                await relay.send(json.dumps({"type": "codex_thread", "index": -1}))
            await relay.send(json.dumps({"type": "codex_resource_chunk", "index": index, "data": "a" * 8192}))
        await asyncio.wait_for(done.wait(), timeout=5)
        elapsed = perf_counter() - start
        assert [i for i, _ in seen] == list(range(4)) + [-1] + list(range(4, 16))
        return elapsed * 1000, (seen[4][1] - requested) * 1000
    finally:
        await client.stop()
        await asyncio.gather(*acknowledgements)


async def main():
    with tempfile.TemporaryDirectory(prefix="starly-offline-") as tmp:
        root = Path(tmp)
        result = {"title_batch": compare_title_batch(root),
                  "gateway_queries": compare_gateway_queries(root),
                  "relay_adapter_ms": await compare_relay_adapter(),
                  "old_new_diff_ms": {n: compare_rows(n) for n in (15, 79)},
                  "timeline_merge_us": {n: timeline_merge_us(n) for n in (15, 79, 192)},
                  "metadata_only": compare_verified_rebuild(root),
                  "full_vs_incremental": compare_checkpoints(root)}
        for window in (1, 5):
            trials = [await simulate_transfer(root, window) for _ in range(3)]
            result[f"simulated_window_{window}_ms"] = {
                "through_ack": round(median(t[0] for t in trials), 2),
                "control_wait": round(median(t[1] for t in trials), 2)}
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
