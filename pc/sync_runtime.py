from __future__ import annotations

import asyncio
import json
import secrets
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable

try:
    from pc import bridge_runtime
    from pc.gateway_client import GatewayRelayConnection, wire_bytes
except ImportError:
    import bridge_runtime
    from gateway_client import GatewayRelayConnection, wire_bytes


async def send_packet(connection: object, payload: dict, *, encoded: str | None = None,
                      measure: bool = False) -> int:
    """Serialize only at the actual wire boundary. Never bypass the relay FIFO."""
    if isinstance(connection, GatewayRelayConnection):
        return await connection.send_object(payload)
    wire = encoded if encoded is not None else json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    await connection.send(wire)
    if not measure:
        return 0
    return wire_bytes(wire)


class BroadcastStream:
    """Ordered, connection-scoped sequence for actually sent sync pushes."""

    def __init__(self) -> None:
        self.stream_id = secrets.token_hex(16)
        self.sequence = 0
        self.lock = asyncio.Lock()

    async def send(self, connection: object, message: dict[str, object]) -> None:
        async with self.lock:
            self.sequence += 1
            payload = {**message, "syncStreamId": self.stream_id,
                       "syncStreamSeq": self.sequence}
            await asyncio.wait_for(send_packet(connection, payload), timeout=2)


class ThreadReplay:
    """Short, bridge-local windows of canonical (not per-socket) changes."""

    def __init__(self, threads: int = 64, events: int = 64,
                 max_bytes: int = 512 * 1024, global_bytes: int = 8 * 1024 * 1024) -> None:
        self.thread_limit, self.event_limit = threads, events
        self.max_bytes, self.global_bytes = max_bytes, global_bytes
        self.windows: OrderedDict[str, deque[tuple[int, bytes]] | bridge_runtime.ReplayWindow] = OrderedDict()
        self._core = bridge_runtime.core if 0 < events <= 1024 and 2048 <= max_bytes <= 8*1024*1024 else None
        self.window_bytes: dict[str, int] = {}
        self.total_bytes = 0
        # Global high-water generates unique cursors even after a window is
        # evicted. Adjacent updates to one thread are linked by contentBase.
        self.sequence = 0

    def cursor(self, thread_id: str) -> int:
        window = self.windows.get(thread_id)
        if isinstance(window,bridge_runtime.ReplayWindow):
            return window.latest
        return window[-1][0] if window else 0

    def snapshot_cursor(self, thread_id: str) -> int:
        current = self.cursor(thread_id)
        return current or self.append(thread_id, {})["contentSequence"]

    def invalidate(self, thread_id: str) -> None:
        """Unobserved changes require a fresh snapshot, not an empty replay."""
        self.windows.pop(thread_id, None)
        self.total_bytes -= self.window_bytes.pop(thread_id, 0)

    def append(self, thread_id: str, detail: dict) -> dict:
        base = self.cursor(thread_id)
        self.sequence += 1
        result = {**detail, "contentBase": base, "contentSequence": self.sequence}
        encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()
        # A barrier keeps the high-water without keeping a huge record. It
        # cannot be replayed, so a client before it must use a fresh snapshot.
        record = encoded if len(encoded) <= min(self.max_bytes, self.global_bytes) else b""
        window = self.windows.get(thread_id)
        prior = self.window_bytes.get(thread_id, 0)
        if window is None or not record:
            window = deque()
        try:
            # No FFI for short chat packets. Promote at most once per generation.
            if self._core and len(record)>=2048 and isinstance(window,deque):
                native = bridge_runtime.ReplayWindow(self._core,self.event_limit,self.max_bytes)
                for seq, raw in window:
                    native.push(seq,raw)
                window = native
            if isinstance(window,bridge_runtime.ReplayWindow):
                size = window.push(self.sequence,record)
            else:
                size = (prior if record else 0) + len(record)
                window.append((self.sequence, record))
                while len(window)>self.event_limit or size>self.max_bytes:
                    size -= len(window.popleft()[1])
        except bridge_runtime.NativeUnavailable:
            # Drop only this window, never renumber or manufacture a delta.
            # A missing base forces the normal fresh-snapshot path.
            bridge_runtime.metrics["replay_fallback"] += 1
            self._core = None
            window = deque([(self.sequence,record)])
            size = len(record)
        self.windows[thread_id] = window
        self.windows.move_to_end(thread_id)
        self.total_bytes += size - prior
        self.window_bytes[thread_id] = size
        while len(self.windows) > self.thread_limit or self.total_bytes > self.global_bytes:
            key, _ = self.windows.popitem(last=False)
            self.total_bytes -= self.window_bytes.pop(key)
        return result

    def after(self, thread_id: str, cursor: int) -> list[dict] | None:
        high = self.cursor(thread_id)
        if cursor == high:
            return [] if high > 0 else None
        if cursor <= 0 or cursor > high:
            return None
        updates = []
        rows = self.windows.get(thread_id, ())
        if isinstance(rows,bridge_runtime.ReplayWindow):
            try:
                rows = rows.since(cursor)
            except bridge_runtime.NativeUnavailable:
                bridge_runtime.metrics["replay_fallback"] += 1
                self.invalidate(thread_id)
                return None
        for sequence, record in rows:
            if sequence <= cursor:
                continue
            if not record:
                return None
            item = json.loads(record)
            if item["contentBase"] != cursor or item["contentSequence"] != sequence:
                return None
            cursor = sequence
            updates.append(item)
        return updates if cursor == high else None


class ReadDispatcher:
    """Bound read work without delaying command admission or socket heartbeats."""

    def __init__(self, workers: int = 3, capacity: int = 32) -> None:
        self.queue: asyncio.PriorityQueue = asyncio.PriorityQueue(maxsize=capacity)
        self.worker_count = workers
        self.workers: list[asyncio.Task] = []
        self.keys: set[str] = set()
        self.active: dict[str, asyncio.Task] = {}
        self.sequence = 0

    def submit(self, key: str, work: Callable[[], Awaitable[None]], priority: int = 1,
               *, cancellable: bool = True) -> bool:
        if key in self.keys:
            return True
        if self.queue.full():
            return False
        self.sequence += 1
        self.keys.add(key)
        self.queue.put_nowait((priority, self.sequence, key, work, cancellable))
        if not self.workers:
            self.workers = [asyncio.create_task(self._run()) for _ in range(self.worker_count)]
        return True

    def cancel(self, key: str) -> bool:
        """Detach one subscriber, never cancel a shared page read or a writer."""
        if key not in self.keys:
            return False
        task = self.active.get(key)
        if task is not None:
            return not task.cancelling() and task.cancel()
        return bool(self._remove_queued(lambda candidate: candidate == key))

    def cancel_prefix(self, prefix: str) -> int:
        """Detach one closed peer's reads in a single pass, retaining non-read jobs."""
        if not prefix or not any(key.startswith(prefix) for key in self.keys):
            return 0
        cancelled = self._remove_queued(lambda key: key.startswith(prefix))
        for key, task in self.active.items():
            if key.startswith(prefix) and not task.cancelling() and task.cancel():
                cancelled += 1
        return cancelled

    def _remove_queued(self, matches: Callable[[str], bool]) -> int:
        # Reclaim the slot now, even if every worker is busy. Preserve
        # priority, arrival order and join() accounting for the rest.
        held = []
        count = self.queue.qsize()
        while not self.queue.empty():
            item = self.queue.get_nowait()
            if not item[4] or not matches(item[2]):
                held.append(item)
            else:
                self.keys.discard(item[2])
        for item in held:
            self.queue.put_nowait(item)
        for _ in range(count):
            self.queue.task_done()
        return count - len(held)

    async def _run(self) -> None:
        while True:
            _, _, key, work, cancellable = await self.queue.get()
            try:
                if cancellable:
                    self.active[key] = asyncio.ensure_future(work())
                    await self.active[key]
                else:
                    await work()
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():
                    raise
            except Exception:
                # The submitted operation owns its correlated error response.
                pass
            finally:
                self.active.pop(key, None)
                self.keys.discard(key)
                self.queue.task_done()

    async def close(self) -> None:
        for task in self.workers:
            task.cancel()
        await asyncio.gather(*self.workers, return_exceptions=True)
        self.workers.clear()
        self.keys.clear()
        while not self.queue.empty():
            self.queue.get_nowait()
            self.queue.task_done()
