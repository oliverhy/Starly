"""Compare production queue and receipt transitions without a wire or a persistent store."""
from dataclasses import asdict
from itertools import product
from pathlib import Path
import tempfile
from unittest import TestCase, mock

from pc import bridge_runtime as rt, codex_queue as q
from pc.codex_client import _timestamp_value
from pc.native_receipts import _ReceiptCursor


class ReducerTests(TestCase):
    def test_all_state_pairs_and_steer_phases(self):
        # Use the same mutation API; never reuse an item between comparisons.
        with tempfile.TemporaryDirectory() as folder:
            store = q.CodexQueueStore(Path(folder) / "never-written")
            store.save = lambda **kw: None
            native = rt.core
            count = rt.metrics["queue_state"]

            def transition(engine, old, to, mode, phase, receipt):
                rt.core = engine
                item = q.CodexQueueItem("one", "thread", "not sent", state=old, delivery_mode=mode,
                                        started_at=0 if old == "queued" else 4, enqueued_at=2,
                                        completed_at=9 if old in q.TERMINAL_STATES else 0,
                                        native_steer_phase=phase, native_steer_turn_id="turn" if phase else "",
                                        native_dispatch_pending=True)
                store.items = [item]
                try:
                    store.transition("one", to, native_receipt_turn_id=receipt, native_unsent=True)
                    return asdict(item)
                except ValueError:
                    return False

            with mock.patch.object(q, "_now_seconds", return_value=99), mock.patch.object(rt, "core", native):
                for args in product(sorted(q.QUEUE_STATES), sorted(q.QUEUE_STATES),
                                    ("background", "native_queue"), sorted(q.NATIVE_STEER_PHASES),
                                    ("", "turn")):
                    left = transition(None, *args)
                    right = transition(native, *args)
                    self.assertEqual(left, right, args)
                if native is not None:
                    self.assertGreater(rt.metrics["queue_state"] - count, 1000)
                self.assertFalse(store.path.exists())

    def test_receipt_aliases_other_threads_time_boundary_and_cancellation(self):
        native = rt.core
        client = "qid"
        start = _timestamp_value("2026-12-26T08:00:00Z")
        def read(engine, payload, date, known, seen):
            rt.core = engine
            cursor = _ReceiptCursor()
            cursor.turn, cursor.state = seen
            raw = rt.pack({"type": "event_msg", "timestamp": date, "payload": payload})
            cursor._observe(raw, client, start, known, _timestamp_value)
            return (cursor.turn, cursor.state)

        with mock.patch.object(rt, "core", native):
            for kind, field, stamp, known, seen, sender in product(
                    ("item_completed", "task_started", "turn_aborted", "task_complete"),
                    ("turn_id", "turnId"), ("2026-12-26T07:59:54Z", "2026-12-26T07:59:55Z",
                                            "2026-12-26T16:00:00+08:00", None),
                    ("", "first", "other"), (("", ""), ("first", "running"), ("other", "running"),
                                           ("first", "completed")), (client, "not-my-id")):
                body = {"type": kind, field: "first",
                        "item": {"type": "UserMessage", ("client_id" if field == "turn_id" else "clientId"): sender}}
                expected = read(None, body, stamp, known, seen)
                self.assertEqual(read(native, body, stamp, known, seen), expected)
