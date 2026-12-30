import asyncio
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from gateway import starly_gateway as relay


class ExpiryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name).resolve() / "gateway.sqlite3"

    def test_old_store_migrates_and_only_expired_rows_are_purged_in_batches(self):
        n = 2 * relay.EXPIRY_BATCH_ROWS + 1
        with closing(relay.GatewayStore(self.path)) as store:
            for i in range(n + 2):
                store.enqueue("p", "pc", "phone", {"n": i}, str(i), "phone-1")
            db = store.connection
            db.execute("UPDATE messages SET expires_at=0 WHERE seq<=?", (n,))
            db.execute("DROP INDEX messages_expiry")
            db.commit()
        with closing(relay.GatewayStore(self.path)) as store:
            self.assertEqual([r["seq"] for r in store.replay("p", "phone", "phone-1", 0)],
                             [n + 1, n + 2])
            self.assertEqual(store.enqueue("p", "pc", "phone", {}, str(n), "phone-1"), (n + 1, False))
            self.assertEqual(store.connection.execute("SELECT COUNT(*) FROM messages").fetchone()[0], n + 2)
            self.assertEqual([relay.expire_batch(self.path) for _ in range(4)],
                             [relay.EXPIRY_BATCH_ROWS, relay.EXPIRY_BATCH_ROWS, 1, 0])
            self.assertEqual([r[0] for r in store.connection.execute("SELECT seq FROM messages ORDER BY seq")],
                             [n + 1, n + 2])
            self.assertEqual(store.enqueue("p", "pc", "phone", {}, "fresh"), (n + 3, True))

    def test_no_sweep_in_handshake_or_admission_and_no_scan_of_live_payloads(self):
        with closing(relay.GatewayStore(self.path)) as store:
            db = store.connection
            db.executemany(
                """INSERT INTO messages(pairing_id,seq,source_device_id,target_role,payload,created_at,expires_at)
                   VALUES('other',?,'pc','phone','{}',1,4102444800)""", ((i,) for i in range(5000)))
            db.commit()
            sql = []
            db.set_trace_callback(sql.append)
            store.register_device("p", "m", "phone", 0)
            store.enqueue("p", "pc", "phone", {}, "new")
            self.assertEqual(len(store.replay("p", "phone", "m", 0)), 1)
            self.assertFalse(any("DELETE FROM MESSAGES" in q.upper() for q in sql))
            # Count VM work instead of making an assertion about CPU speed.
            connect = sqlite3.connect
            def limited_connection(*args, **kwargs):
                worker = connect(*args, **kwargs)
                worker.set_progress_handler(lambda: 1, 1000)
                return worker
            with mock.patch.object(relay.sqlite3, "connect", limited_connection):
                self.assertEqual(relay.expire_batch(self.path), 0)

    def test_busy_database_retries_and_slow_worker_does_not_hold_up_relay(self):
        with closing(relay.GatewayStore(self.path)) as store:
            asyncio.run(self.check_worker(store))

    async def check_worker(self, store):
        started = asyncio.Event()
        release = threading.Event()
        done = asyncio.Event()
        loop = asyncio.get_running_loop()
        worker = relay.expire_batch
        calls = []

        def slow_batch(path):
            calls.append(threading.get_ident())
            if len(calls) == 1:
                raise sqlite3.OperationalError("busy")
            loop.call_soon_threadsafe(started.set)
            if not release.wait(2):
                raise AssertionError("relay was blocked on maintenance")
            count = worker(path)
            loop.call_soon_threadsafe(done.set)
            return count

        with mock.patch.object(relay, "expire_batch", slow_batch), \
                mock.patch.object(relay, "EXPIRY_CHECK_SECONDS", 0.01), mock.patch("builtins.print"):
            task = asyncio.create_task(relay.maintain_expiry(self.path))
            try:
                await asyncio.wait_for(started.wait(), 2)
                self.assertNotIn(threading.get_ident(), calls)
                self.assertEqual(store.enqueue("p", "m", "bridge", {}, "read"), (1, True))
                self.assertEqual(len(store.replay("p", "bridge", "pc", 0)), 1)
                release.set()
                await asyncio.wait_for(done.wait(), 2)
            finally:
                release.set()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
