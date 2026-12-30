"""Small, read-only telemetry for the paired Starly client.

Timing follows the Kindle dashboard's observed generation window. Neither
tool waiting time nor transport/delivery speed is a model speed sample.
"""
from __future__ import annotations

import asyncio
from contextlib import closing
import ctypes
from ctypes import wintypes
from datetime import datetime
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import NamedTuple

try:
    from pc.rollout_tail import AppendHints, file_version
except ImportError:
    from rollout_tail import AppendHints, file_version

TAIL_BYTES = 4 * 1024 * 1024
MAX_SAFE_COUNTER = 2**53 - 1
RELEVANT = (b'"token_usage_record"', b'"token_count"', b'"turn_context"',
            b'"task_started"', b'"task_complete"', b'"turn_aborted"',
            b'"item_completed"', b'"response_item"', b'"thread_settings_applied"')


class _MemoryStatus(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("memory_load", wintypes.DWORD)] + [
        (name, ctypes.c_ulonglong) for name in (
            "total_physical", "available_physical", "total_pagefile",
            "available_pagefile", "total_virtual", "available_virtual", "available_extended",
        )]


def _windows_counters() -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
    if os.name != "nt":
        return None, None
    kernel = ctypes.windll.kernel32
    idle, kernel_time, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
    cpu = None
    memory = None
    if kernel.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel_time), ctypes.byref(user)):
        def ticks(value):
            return (value.dwHighDateTime << 32) + value.dwLowDateTime
        cpu = (ticks(idle), ticks(kernel_time) + ticks(user))
    status = _MemoryStatus()
    status.length = ctypes.sizeof(status)
    if kernel.GlobalMemoryStatusEx(ctypes.byref(status)):
        memory = (int(status.total_physical), int(status.available_physical))
    return cpu, memory


class HostResourceSampler:
    def __init__(self, read=_windows_counters, clock=time.monotonic):
        self._read = read
        self._clock = clock
        self._last = float("-inf")
        self._cpu = None
        self._snapshot = {}

    def sample(self) -> dict:
        """Use total system busy time between observations, not Bridge CPU."""
        now = self._clock()
        if now - self._last < 1.0:
            return self._snapshot
        self._last = now
        try:
            cpu, memory = self._read()
        except (OSError, AttributeError, ValueError):
            return {}
        sample = {"sampledAt": int(time.time() * 1000)}
        if cpu is not None and self._cpu is not None:
            idle = cpu[0] - self._cpu[0]
            elapsed = cpu[1] - self._cpu[1]
            if 0 <= idle <= elapsed and elapsed > 0:
                sample["cpuPercent"] = round((elapsed - idle) * 100 / elapsed, 1)
        self._cpu = cpu
        if memory is not None:
            total, available = memory
            if 0 <= available <= total and total > 0:
                sample["memoryPercent"] = round((total - available) * 100 / total, 1)
        self._snapshot = sample
        return sample


def counter(value):
    return value if type(value) is int and 0 <= value <= MAX_SAFE_COUNTER else None


def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _number(value):
    return value if type(value) in (float, int) and 0 < value < 1e14 else 0


def _stamp_ms(value):
    try:
        return int(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp() * 1000)
    except (ValueError, OverflowError, OSError):
        return 0


def queue_settings(model, effort, tier, source, *, tier_known=True):
    def label(value):
        if not isinstance(value, str):
            return ""
        return " ".join(value.split())[:96]
    tier_label = re.sub(r"[^a-z]", "", label(tier).lower())
    speed = {"default": "standard", "standard": "standard", "normal": "standard",
             "fast": "fast", "priority": "fast", "ultrafast": "ultrafast",
             "auto": "auto", "flex": "flex"}.get(tier_label, "")
    if tier_known and tier is None:
        speed = "standard"
    result = {"model": label(model), "effort": label(effort), "speedTier": speed}
    return {**result, "source": source} if any(result.values()) else {}


def _usage_breakdown(value):
    value = _as_dict(value)
    incoming = counter(value.get("input_tokens", value.get("inputTokens")))
    outgoing = counter(value.get("output_tokens", value.get("outputTokens")))
    total = counter(value.get("total_tokens", value.get("totalTokens")))
    if total is None and incoming is not None and outgoing is not None:
        total = counter(incoming + outgoing)
    return {key: number for key, number in (
        ("inputTokens", incoming), ("outputTokens", outgoing), ("totalTokens", total),
    ) if number is not None}


class _OutputWindow:
    def __init__(self, complete):
        self.turn = ""
        self.reset(complete)

    def reset(self, complete=True):
        self.first = 0
        self.last = 0
        self.incomplete = not complete
        self.tool_seen = False
        self.has_output = False

    def set_turn(self, turn):
        if turn and turn != self.turn:
            self.reset(not self.incomplete or bool(self.turn))
            self.turn = turn

    def output(self, stamp):
        if self.tool_seen:
            self.incomplete = True
        self.has_output = True
        self.last = max(self.last, stamp)

    def item(self, item_type, start, end, stamp):
        valid = start > 0 and end >= start
        if item_type in ("AgentMessage", "Reasoning"):
            if not valid or (not self.first and self.last and self.last < start):
                self.incomplete = True
            if valid:
                self.first = min(self.first, start) if self.first else start
                self.last = max(self.last, end)
            self.output(stamp)
        elif item_type in ("CommandExecution", "McpToolCall", "WebSearch", "DynamicToolCall"):
            if self.has_output and not (valid and self.first and start < self.first):
                self.tool_seen = True

    def finish(self):
        duration = self.last - self.first
        valid = self.first > 0 and self.has_output and not self.incomplete and duration >= 50
        self.reset()
        return duration if valid else 0


# Reapply the existing sliding-window rules to compact facts, not raw JSON.
# A response_item can contain megabytes of user/tool content.
class _Fact(NamedTuple):
    offset: int
    kind: str
    turn: object
    stamp: int
    data: object


_metric_hints = AppendHints[tuple[_Fact, ...]](6)
_MAX_CACHED_FACTS = 3072


def _metric_fact(line: bytes, offset: int, thread_id: str) -> _Fact | None:
    if not any(marker in line[:4096] for marker in RELEVANT):
        return None
    try:
        record = _as_dict(json.loads(line))
    except (ValueError, UnicodeError, RecursionError):
        return None
    payload = _as_dict(record.get("payload"))
    kind = record.get("type")
    data = None
    if kind == "event_msg":
        kind = payload.get("type")
        if kind == "thread_settings_applied":
            if payload.get("thread_id") != thread_id:
                return None
            fields = _as_dict(payload.get("thread_settings"))
            applied = {k: fields[k] for k in ("model", "reasoning_effort", "service_tier")
                       if isinstance(fields.get(k), str) and 0 < len(fields[k]) <= 96}
            return _Fact(offset, kind, "", 0, applied)
    if kind == "turn_context":
        nested = _as_dict(_as_dict(payload.get("collaboration_mode")).get("settings"))
        tier = payload.get("service_tier", payload.get("serviceTier"))
        data = queue_settings(payload.get("model") or nested.get("model"),
                              payload.get("effort") or nested.get("reasoning_effort"),
                              tier, "lastTurn",
                              tier_known="service_tier" in payload or "serviceTier" in payload)
    elif kind == "item_completed":
        item = _as_dict(payload.get("item")).get("type")
        data = (item if isinstance(item, str) and len(item) <= 64 else "",
                _number(payload.get("started_at_ms")), _number(payload.get("completed_at_ms")))
    elif kind == "response_item":
        data = payload.get("type") in ("reasoning", "function_call", "custom_tool_call", "web_search_call") or (
            payload.get("type") == "message" and payload.get("role") == "assistant")
    elif kind in ("token_usage_record", "token_count"):
        modern = kind == "token_usage_record"
        owner = payload.get("thread_id") or payload.get("session_id")
        if modern and owner and owner != thread_id:
            return None
        info = _as_dict(payload.get("info"))
        usage = _usage_breakdown(payload.get("usage") if modern else info.get("last_token_usage"))
        total = _usage_breakdown(payload.get("thread_token_usage") if modern else info.get("total_token_usage"))
        rid = payload.get("response_id")
        data = (usage, total, rid if isinstance(rid, str) and len(rid) <= 256 else "")
    elif kind not in ("task_started", "task_complete", "turn_aborted"):
        return None
    turn = payload.get("turn_id")
    turn = turn if isinstance(turn, str) and len(turn) <= 256 else ""
    return _Fact(offset, kind, turn, _stamp_ms(record.get("timestamp")), data)


def _metric_facts(stream, key, version, start, thread_id):
    hint = _metric_hints.previous(key, stream, version, start)
    begin = hint.version[2] if hint else start
    records = [row for row in hint.value if not start or row.offset > start] if hint else []
    stream.seek(begin)
    data = stream.read(version[2] - begin)
    if len(data) != version[2] - begin:
        raise OSError("rollout truncated during metrics read")
    # The first line in a bounded read could be partial. A validated
    # append starts directly *after* a newline; retain that first record.
    pos = 0
    while (end := data.find(b"\n", pos)) >= 0:
        if (pos or not start or hint) and end - pos <= 512 * 1024:
            row = _metric_fact(data[pos:end], begin + pos, thread_id)
            if row is not None:
                records.append(row)
        pos = end + 1
    # Partial last records are deliberately left out. An earlier good hint
    # can still serve as the start point once the producer finishes the line.
    if len(records) <= _MAX_CACHED_FACTS:
        anchor = next((row.offset for row in reversed(records)
                       if row.kind in ("token_usage_record", "token_count", "thread_settings_applied")), -1)
        _metric_hints.remember(key, stream, version, tuple(records), anchor, previous=hint, suffix=data)
    return records


@lru_cache(maxsize=48)
def _scan_rollout_tail(path, version, thread_id):
    start = max(0, version[2] - TAIL_BYTES)
    with path.open("rb", buffering=0) as stream:
        records = _metric_facts(stream, (path, thread_id), version, start, thread_id)
    modern = any(row.kind == "token_usage_record" for row in records)
    window = _OutputWindow(start == 0)
    totals, settings, latest_response, applied = {}, {}, {}, {}
    timings = {}
    for _, kind, turn, stamp, data in records:
        if kind == "thread_settings_applied":
            applied = data
            continue
        window.set_turn(turn)
        if kind == "turn_context":
            settings = {**data, "turnId": turn} if turn and data else data
        elif kind in ("task_started", "task_complete", "turn_aborted"):
            window.reset()
        elif kind == "item_completed":
            window.item(*data, stamp)
        elif kind == "response_item":
            if data:
                window.output(stamp)
        elif kind == "token_usage_record" or (kind == "token_count" and not modern):
            is_modern = kind == "token_usage_record"
            usage, total, rid = data
            if "totalTokens" in total:
                totals = {**total, "usageSource": "rollout" if is_modern else "legacy"}
            if not usage:
                continue
            duration = window.finish()
            if rid:
                if duration:
                    timings[rid] = duration
                else:
                    duration = timings.get(rid, 0)
                if len(timings) > 48:
                    timings.pop(next(iter(timings)))
            latest_response = {"latestResponseAt": stamp} if stamp else {}
            if duration and (output := usage.get("outputTokens", 0)) > 0:
                speed = round(output * 1000 / duration, 1)
                if speed < 1e6:
                    latest_response["outputTokensPerSecond"] = speed
    return {**totals, **latest_response}, settings, applied


def with_applied_tier(settings, thread_id, resolve):
    """Read the same bounded, stat-keyed tail as telemetry. Never attach a writer."""
    if "serviceTier" in settings or not settings.get("model") or not settings.get("effort"):
        return settings
    try:
        path = resolve(thread_id)
        if not path:
            return settings
        stat = path.stat()
        _, _, applied = _scan_rollout_tail(path, file_version(stat), thread_id)
    except (OSError, ValueError):
        return settings
    if (applied.get("model") == settings["model"] and
            applied.get("reasoning_effort") == settings["effort"] and applied.get("service_tier")):
        return {**settings, "serviceTier": applied["service_tier"]}
    return settings


def _state_usage(home: Path, thread_id: str) -> dict:
    try:
        uri = (home / "state_5.sqlite").resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=.2)) as db:
            row = db.execute("SELECT tokens_used FROM threads WHERE id=?", (thread_id,)).fetchone()
    except (OSError, sqlite3.Error, ValueError):
        return {}
    total = counter(row[0]) if row is not None else None
    return {"totalTokens": total, "usageSource": "local-db"} if total else {}


def read_task_telemetry(thread_id: str, path: Path | None, home: Path) -> tuple[dict, dict]:
    usage, settings = {}, {}
    if path is not None:
        try:
            stat = path.stat()
            usage, settings, _ = _scan_rollout_tail(path, file_version(stat), thread_id)
        except (OSError, ValueError):
            pass
    db = _state_usage(home, thread_id) if usage.get("usageSource") != "rollout" else {}
    if db.get("totalTokens", 0) > usage.get("totalTokens", 0):
        # Do not pair the database total with a partial legacy breakdown.
        usage = {key: value for key, value in usage.items()
                 if key not in ("inputTokens", "outputTokens", "totalTokens", "usageSource")}
        usage.update(db)
    return usage, settings


class BridgeTelemetry:
    """Bound the work and keep probes off the queue's send connection."""

    def __init__(self, resolve_rollout, native_reader, desktop_reader, sampler=None):
        self._resolve = resolve_rollout
        self._native = native_reader
        self._desktop = desktop_reader
        self._sampler = sampler or HostResourceSampler()
        self._home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
        self._paths = lru_cache(maxsize=64)(self._resolve_for_slot)
        self._local = {}
        self._live = {}
        self._jobs = {}
        self._need_settings = set()
        self._sampler.sample()

    def _resolve_for_slot(self, thread_id, _slot):
        return self._resolve(thread_id)

    def _read_local(self, thread_id):
        path = self._paths(thread_id, int(time.monotonic() // 12))
        return read_task_telemetry(thread_id, path, self._home)

    @staticmethod
    def _put(cache, key, value):
        cache.pop(key, None)
        cache[key] = value
        if len(cache) > 48:
            cache.pop(next(iter(cache)))

    async def _probe_native(self, thread_id):
        # Never use the writer/queue's proxy: timeout cleanup only closes this
        # dedicated read proxy and cannot interrupt another device's send.
        try:
            return await asyncio.wait_for(self._native.read_settings(thread_id, inspect_unloaded=True), 1.6)
        except asyncio.TimeoutError:
            try:
                await self._native.close()
            except Exception:
                pass
        except Exception:
            pass
        return {}

    async def _probe_desktop(self, thread_id):
        try:
            return await asyncio.wait_for(self._desktop.read_settings(thread_id), 1.1)
        except Exception:
            return {}

    def settings_applied(self, thread_id, result):
        """Use the verified readback, not a probe started before the edit."""
        live = queue_settings(result.get("model"), result.get("effort"), result.get("serviceTier"),
                              "saved" if result.get("temporary") else "daemon",
                              tier_known=result.get("serviceTier") is not None)
        self._put(self._live, thread_id, (time.monotonic(), live))

    async def _refresh_usage(self, thread_id):
        try:
            usage, persisted = await asyncio.to_thread(self._read_local, thread_id)
            old_usage, old_settings = self._local.get(thread_id, ({}, {}))
            if "latestResponseAt" not in usage:
                # Large in-flight tool output can temporarily move the last
                # response beyond the bounded tail. Reuse only the same task's
                # previous observation until a new response is actually seen.
                usage = {**{key: old_usage[key] for key in ("latestResponseAt", "outputTokensPerSecond")
                            if key in old_usage}, **usage}
            if not persisted:
                persisted = old_settings
            self._put(self._local, thread_id, (usage, persisted))
        except (OSError, ValueError):
            pass

    async def _refresh_settings(self, thread_id, previous):
        try:
            native, desktop = await asyncio.gather(self._probe_native(thread_id),
                                                    self._probe_desktop(thread_id))
            native = _as_dict(native)
            desktop = _as_dict(desktop)
            # Do not borrow a tier from another model if CDP and the
            # shared service are briefly out of sync during a switch.
            if any(desktop.get(k) and desktop[k] != native.get(k) for k in ("model", "effort")):
                native = {}
            if (native and "serviceTier" not in native and native.get("model") and
                    native.get("effort") and not desktop.get("serviceTier")):
                native = await asyncio.to_thread(with_applied_tier, native, thread_id, self._resolve)
            source = "saved" if native.get("status") == "notLoaded" else "daemon"
            fields = {**native, **{key: value for key, value in desktop.items() if value}}
            live = queue_settings(fields.get("model"), fields.get("effort"),
                                  fields.get("serviceTier"), "desktop" if desktop else source,
                                  tier_known=fields.get("serviceTier") is not None)
            if self._live.get(thread_id) is previous:
                self._put(self._live, thread_id, (time.monotonic(), live))
        except (OSError, ValueError):
            pass

    async def _refresh(self, thread_id, previous):
        try:
            # Queue preferences and local usage are independent. A slow
            # SQLite fallback must not serialize or delay the live probe.
            async with asyncio.TaskGroup() as tasks:
                probing = thread_id in self._need_settings
                if probing:
                    tasks.create_task(self._refresh_settings(thread_id, previous))
                await self._refresh_usage(thread_id)
                # A reader may have requested settings during a shared
                # usage-only read. Upgrade it without a second history read.
                if not probing and thread_id in self._need_settings:
                    tasks.create_task(self._refresh_settings(thread_id, previous))
        finally:
            self._need_settings.discard(thread_id)
            self._jobs.pop(thread_id, None)

    async def snapshot(self, thread_id="", include_settings=False):
        snapshot = {"host": self._sampler.sample(), "threadId": thread_id}
        if not thread_id:
            return snapshot
        job = self._jobs.get(thread_id)
        if job is None and len(self._jobs) < 2:
            job = asyncio.create_task(self._refresh(thread_id, self._live.get(thread_id)))
            self._jobs[thread_id] = job
        if job is not None:
            if include_settings:
                self._need_settings.add(thread_id)
            # Give quick settings changes a chance to land. With recent data
            # for this exact thread, don't tie up a foreground worker for a
            # slow desktop probe. A second cold reader shares the same job.
            seen, _ = self._live.get(thread_id, (0, {}))
            warm = bool(include_settings and thread_id in self._local and
                        seen and time.monotonic() - seen < 11.9)
            await asyncio.wait({job}, timeout=.025 if warm else .22)
        local = self._local.get(thread_id)
        if local is not None:
            usage, persisted = local
            snapshot["usage"] = usage
        else:
            persisted = {}
        if include_settings:
            seen, live = self._live.get(thread_id, (0, {}))
            snapshot["queueSettings"] = (live if live and time.monotonic() - seen < 12 else persisted)
            # A thread setting can change during execution. Only the turn
            # context, never a preference, identifies what that turn used.
            if persisted.get("turnId"):
                snapshot["turnSettings"] = persisted
        return snapshot

    async def close(self):
        pending = list(self._jobs.values())
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        await self._native.close()
