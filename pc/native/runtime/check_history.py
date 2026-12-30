"""Production reader differential. Local synthetic log only. No Bridge, Codex or phone."""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
from statistics import median
import sys
import tempfile
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "offline_core"))
from adapter import Reference, activity_sidecar, check_same, isolated, signature, THREAD
from bench import appended


def run(root: Path, dll: Path, rounds: int):
    code = isolated(root)
    from pc import bridge_runtime as rt, rollout_native_index as scanner
    candidate = dll.with_name(scanner.DLL_NAME)
    if candidate.exists():
        scanner.development_dll = lambda: candidate
        scanner._bundled_scanner.cache_clear()
    from pc.bridge_performance import performance
    core = rt.Library(dll)
    path = root / ("rollout-" + THREAD + ".jsonl")
    with path.open("xb") as writer:
        for index in range(5500):
            writer.write(appended(index, 8192))
    samples = {"compat": defaultdict(list), "rust": defaultdict(list)}
    baseline = {}
    width = 120
    size = path.stat().st_size

    def lane(engine, attempt):
        rt.core = core if engine == "rust" else None
        os.environ["STARLY_ROLLOUT_INDEX_PATH"] = str(root / f"{engine}-{attempt}.json")
        reader = Reference(path, code)
        def page(kind, i, before="", **kw):
            old = performance.snapshot()
            wall = time.perf_counter_ns()
            cpu = time.process_time_ns()
            actual = reader.page(before=before, **kw)
            elapsed = (time.perf_counter_ns() - wall) / 1_000_000
            used = (time.process_time_ns() - cpu) / 1_000_000
            new = performance.snapshot()
            for metric, value in (("ms", elapsed), ("cpu_ms", used),
                                  ("decoded", new["decodedRows"] - old["decodedRows"]),
                                  ("page_bytes", new["historyBytes"] - old["historyBytes"])):
                samples[engine][kind + "_" + metric].append(value)
            key = (kind, i)
            payload = [actual, activity_sidecar(code, actual)]
            digest = signature(payload)
            if attempt == 0 and engine == "compat":
                baseline[key] = digest
            else:
                check_same(baseline[key], digest, f"{engine}.{kind}.{i}")
            return actual

        result = page("open", 0)
        if not result["messages"] or result["messages"][-1]["id"] != "a5499":
            raise AssertionError("missing latest message")
        for i in range(16):
            page("warm", i)
        ids = set()
        for i in range(width):
            cursor = result["historyCursor"]
            if not cursor.startswith("rollout:") or cursor in ids:
                raise AssertionError("cursor reuse")
            ids.add(cursor)
            result = page("older", i, cursor.removeprefix("rollout:"))
        page("anchor", 0, cursor.removeprefix("rollout:"), include=True)
        page("all_rows", 0, text=False, limit=40)
        for i in range(24):
            chunk = appended(5500+i, 1024)
            cut = chunk.index("测试".encode()) + 1
            with path.open("ab") as writer:
                writer.write(chunk[:cut])
            stamp = 1791111111 + 2*i + 1
            os.utime(path, (stamp, stamp))
            page("partial", i)
            with path.open("ab") as writer:
                writer.write(chunk[cut:])
            os.utime(path, (stamp + 1, stamp + 1))
            if page("append", i)["messages"][-1]["id"] != f"a{5500+i}":
                raise AssertionError("lost append")
        reader.close()
        code._reset_rollout_history_index_cache()
        with path.open("r+b") as writer:
            writer.truncate(size)
        os.utime(path, (1791111111, 1791111111))

    for attempt in range(rounds):
        for engine in (("rust", "compat") if attempt % 2 else ("compat", "rust")):
            # Same on-disk path and even the same mtime on both sides.
            os.utime(path, (1791111111, 1791111111))
            lane(engine, attempt)
    if rt.metrics["page_fallback"] or rt.metrics["page"] != len(baseline)*rounds:
        raise AssertionError("not a pure comparison: " + str(rt.metrics))
    result = {"fixture": size, "rounds": rounds, "comparisons": len(baseline)*rounds}
    for key, group in samples.items():
        result[key] = {name: round(median(values), 4) for name, values in group.items()}
        result[key]["older_cpu_total_per_round_ms"] = round(sum(group["older_cpu_ms"]) / rounds, 3)
        result[key]["older_p95_ms"] = round(sorted(group["older_ms"])[int(.95*rounds*width)-1], 4)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("runtime", type=Path)
    parser.add_argument("--rounds", type=int, default=3, choices=range(1, 21))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="starly-reader-test-") as root:
        print(json.dumps(run(Path(root), (args.runtime / "starly_bridge_core.dll").resolve(strict=True),
                             args.rounds), sort_keys=True))
