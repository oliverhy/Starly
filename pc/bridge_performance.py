"""Process-local counters. Never collect thread IDs, commands, paths or chat data."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
import ctypes
from functools import wraps
import os
import threading
import time


# No arbitrary operation strings, thread IDs or peer identifiers in samples.
_STAGES = frozenset({
    "history/status", "history/page", "index/restore", "index/rebuild",
    "index/append", "index/checkpoint", "thread/native", "thread/merge",
    "thread/preview", "thread/project", "thread/diff", "thread/local",
    "thread/files", "thread/goal", "gateway/accept",
    "gateway/wait", "gateway/store", "gateway/encrypt", "gateway/decrypt",
    "codex_thread_request/queue", "codex_thread_request/read", "codex_thread/send",
    "codex_snapshot_request/queue", "codex_metrics_request/queue", "codex_resource_request/queue",
    "codex_thread_preview/send", "codex_resource_chunk/send",
})


class _ProcessMemory(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("faults", ctypes.c_uint32)] + [
        (name, ctypes.c_size_t) for name in (
            "peakWorkingSet", "workingSet", "peakPaged", "paged", "peakNonPaged",
            "nonPaged", "pagefile", "peakPagefile")]


def _working_set() -> int | None:
    if os.name != "nt":
        return None
    try:
        counters = _ProcessMemory()
        counters.size = ctypes.sizeof(counters)
        # -1 is GetCurrentProcess's pseudo-handle; no handle to close.
        if ctypes.windll.psapi.GetProcessMemoryInfo(
                ctypes.c_void_p(-1), ctypes.byref(counters), counters.size):
            return counters.workingSet
    except (AttributeError, OSError):
        pass
    return None


class BridgePerformance:
    def __init__(self, clock=time.monotonic, cpu=time.process_time, memory=_working_set, cores=None):
        self._lock = threading.Lock()
        self._wall, self._cpu, self._memory = clock, cpu, memory
        self._cores = cores or os.cpu_count() or 1
        self._start, self._base = clock(), cpu()
        self._metrics = dict(readCount=0, statusCount=0, historyBytes=0,
                             decodedRows=0, cacheHits=0, coalesced=0, offlineSkipped=0, readCancels=0)
        self._period_start = self._start
        self._period_max_ms = 0
        self._period_cpu = 0.0
        self._previous = self._metrics.copy()
        self._stages: dict[str, deque[float]] = {}

    def stage(self, name: str, seconds: float) -> None:
        if name not in _STAGES or not 0 <= seconds < float("inf"):
            return
        with self._lock:
            if name not in self._stages:
                self._stages[name] = deque(maxlen=256)
            self._stages[name].append(seconds * 1000)

    @contextmanager
    def measure(self, name: str):
        start = time.monotonic()
        try:
            yield
        finally:
            self.stage(name, time.monotonic() - start)

    def record(self, **counts: int) -> None:
        with self._lock:
            for key, value in counts.items():
                self._metrics[key] += value

    def read(self, elapsed: float, *, summary: bool = False) -> None:
        self.stage("history/status" if summary else "history/page", elapsed)
        with self._lock:
            ms = round(elapsed * 1000, 1)
            self._metrics["statusCount" if summary else "readCount"] += 1
            self._metrics["statusMs" if summary else "readMs"] = ms
            self._period_max_ms = max(self._period_max_ms, ms)

    def snapshot(self) -> dict:
        with self._lock:
            now = self._wall()
            elapsed = now - self._start
            if elapsed >= 1:
                cpu = self._cpu()
                percent = 100 * (cpu - self._base) / (elapsed * self._cores)
                self._metrics["cpuPercent"] = round(min(100, max(0, percent)), 2)
                self._period_cpu = max(self._period_cpu, self._metrics["cpuPercent"])
                memory = self._memory()
                if memory is not None:
                    self._metrics["workingSetMB"] = round(memory / (1024 * 1024), 1)
                self._start, self._base = now, cpu
            return self._metrics.copy()

    def report(self) -> str:
        with self._lock:
            now = self._wall()
            if now - self._period_start < 60:
                return ""
            self._period_start = now
            peak_ms, cpu = self._period_max_ms, self._period_cpu
            self._period_max_ms = self._period_cpu = 0
            diff = {k: self._metrics[k] - v for k, v in self._previous.items()}
            self._previous = {k: self._metrics[k] for k in self._previous}
            if not any(diff.values()) and cpu < 5 and not self._stages:
                return ""
            summaries = []
            for name, values in sorted(self._stages.items()):
                ordered = sorted(values)
                n = len(ordered)
                summaries.append(f"{name}={ordered[(n - 1) // 2]:.1f}/{ordered[(95*n - 1) // 100]:.1f}({n})")
            self._stages.clear()
            suffix = " · P50/P95 ms(样本) " + " ".join(summaries) if summaries else ""
            return (f"Bridge 性能 · 采样 CPU 峰值 {cpu:.2f}% · 内存 {self._metrics.get('workingSetMB', '--')} MB"
                    f" · 详情 {diff['readCount']} · 状态 {diff['statusCount']} · 最慢 {peak_ms:g} ms"
                    f" · 历史 {diff['historyBytes'] / 1048576:.2f} MiB · 命中 {diff['cacheHits']}"
                    f" · 合并 {diff['coalesced']} · 离线跳过 {diff['offlineSkipped']}"
                    f" · 取消读 {diff['readCancels']}{suffix}")


performance = BridgePerformance()


def measure_history(*, summary=False):
    def decorate(read):
        @wraps(read)
        def measured(*args, **kwargs):
            started = time.monotonic()
            try:
                return read(*args, **kwargs)
            finally:
                performance.read(time.monotonic() - started, summary=summary)
        return measured
    return decorate
