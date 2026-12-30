from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pc.codex_queue import CodexQueueItem, CodexQueueStore


def protect(value: str) -> str:
    return base64.b64encode(value.encode()).decode()


def unprotect(value: str) -> str:
    return base64.b64decode(value, validate=True).decode()


class QueueSafetyTests(unittest.TestCase):
    def test_prune_by_end_time_and_keep_latest_receipt_on_ties(self) -> None:
        for clock in ((10, 11), (10, 10)):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "queue.json"
                store = CodexQueueStore(path, protect, unprotect, terminal_limit=1)
                store.enqueue(CodexQueueItem("slow", "t", "first"))
                store.enqueue(CodexQueueItem("quick", "u", "second"))
                store.transition("slow", "running")
                with mock.patch("pc.codex_queue._now_seconds", return_value=clock[0]):
                    store.transition("quick", "completed")
                with mock.patch("pc.codex_queue._now_seconds", return_value=clock[1]):
                    store.transition("slow", "completed")
                    restored = CodexQueueStore(path, protect, unprotect, terminal_limit=1)
                    self.assertEqual([row["queueId"] for row in restored.snapshot()], ["slow"])
                    duplicate, created = restored.enqueue(CodexQueueItem("quick", "u", "second"))
                    self.assertFalse(created)
                    self.assertEqual(duplicate.state, "completed")

    def test_snapshot_matches_individual_fifo_and_native_positions_in_one_pass(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = CodexQueueStore(Path(directory) / "queue.json", protect, unprotect)
            store.items = [CodexQueueItem(str(i), str(i % 3), "fixture", state=state, native_position=7)
                           for i, state in enumerate(["queued", "queued", "native_queued", "running",
                                                      "waiting_user", "queued", "completed"] * 20)]
            expected = [store.public_item(item) for item in store.items]
            with mock.patch.object(store, "position", side_effect=AssertionError("rescanned queue")):
                self.assertEqual(store.snapshot(), expected)

    def test_native_receipt_atomicity_monotonicity_and_pruning(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.json"
            store = CodexQueueStore(path, protect, unprotect, terminal_limit=1)
            item = CodexQueueItem("send", "thread", "same", delivery_mode="native_queue")
            store.enqueue(item)
            store.transition("send", "native_submitting")
            store.transition("send", "native_queued", native_dispatch_pending=True)
            before = path.read_bytes()
            with mock.patch("pc.codex_queue.os.replace", side_effect=OSError("locked")):
                with self.assertRaises(OSError):
                    store.transition("send", "running", native_receipt_turn_id="t1")
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual((item.state, item.native_receipt_turn_id, item.native_dispatch_pending),
                             ("native_queued", "", True))
            store.transition("send", "running", native_receipt_turn_id="t1")
            self.assertEqual(store.public_item(item)["receiptTurnId"], "t1")
            for state in ("queued", "waiting_user", "native_queued", "native_submitting"):
                with self.assertRaises(ValueError):
                    store.transition("send", state)
            with self.assertRaises(ValueError):
                store.transition("send", "completed", native_receipt_turn_id="t2")
            store.transition("send", "delivered")
            self.assertEqual(json.loads(path.read_bytes())["items"][0]["state"], "unconfirmed")
            store.enqueue(CodexQueueItem("new", "thread", "new"))
            store.transition("new", "completed")
            reloaded = CodexQueueStore(path, protect, unprotect)
            self.assertIsNone(reloaded.get("send"))
            dup = CodexQueueItem("send", "thread", "same", delivery_mode="native_queue")
            restored, created = reloaded.enqueue(dup)
            self.assertFalse(created)
            self.assertEqual((restored.state, restored.native_receipt_turn_id), ("delivered", "t1"))
            self.assertNotIn("same", path.read_text(encoding="utf-8"))

    def test_settings_write_failure_preserves_payload_and_original_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            store = CodexQueueStore(Path(directory) / "queue.json", protect, unprotect)
            item, _ = store.enqueue(CodexQueueItem("id", "thread", "prompt", model="old"))
            before = item.protected_payload
            with mock.patch("pc.codex_queue.os.replace", side_effect=OSError("locked")):
                with self.assertRaises(OSError):
                    store.update_settings(item, ("new", "low", "default"))
            self.assertEqual(item.protected_payload, before)
            self.assertEqual(item.effective_settings(), ("old", "", ""))
            self.assertEqual(item.settings_revision, 0)

    def test_corrupt_queue_is_preserved_and_new_work_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'queue.json'
            original = b'{bad queue data'
            path.write_bytes(original)
            store = CodexQueueStore(path, protect, unprotect)
            self.assertTrue(store.load_error)
            with self.assertRaisesRegex(RuntimeError, '原文件已保留'):
                store.enqueue(CodexQueueItem('id', 'thread', 'message'))
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(store.items, [])

    def test_unreadable_entry_does_not_delete_other_queue_entries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'queue.json'
            original = json.dumps({'version': 1, 'items': [
                {'queueId': 'first', 'threadId': 'thread', 'state': 'queued',
                 'payloadProtected': protect('{"text":"first"}')},
                {'queueId': 'second', 'threadId': 'thread', 'state': 'queued',
                 'payloadProtected': 'not-base64'}]}).encode()
            path.write_bytes(original)
            store = CodexQueueStore(path, protect, unprotect)
            self.assertTrue(store.load_error)
            self.assertEqual(store.items, [])
            self.assertEqual(path.read_bytes(), original)

    def test_failed_persist_rolls_back_enqueue_and_transition(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'queue.json'
            store = CodexQueueStore(path, protect, unprotect)
            item = CodexQueueItem('id', 'thread', 'message')
            with mock.patch('pc.codex_queue.os.replace', side_effect=OSError('locked')):
                with self.assertRaises(OSError):
                    store.enqueue(item)
            self.assertIsNone(store.get('id'))
            store.enqueue(item)
            before = path.read_bytes()
            with mock.patch('pc.codex_queue.os.replace', side_effect=OSError('locked')):
                with self.assertRaises(OSError):
                    store.transition('id', 'running')
            self.assertEqual(store.get('id').state, 'queued')
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(list(path.parent.glob('*.tmp')), [])

    def test_pruned_completed_request_keeps_protected_dedup_record(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'queue.json'
            store = CodexQueueStore(path, protect, unprotect, terminal_limit=1)
            store.enqueue(CodexQueueItem('first', 'thread', 'sensitive first'))
            store.transition('first', 'completed')
            store.enqueue(CodexQueueItem('second', 'thread', 'sensitive second'))
            store.transition('second', 'completed')
            self.assertIsNone(store.get('first'))
            self.assertIn('first', store.tombstones)
            self.assertNotIn('sensitive first', path.read_text(encoding='utf-8'))
            reloaded = CodexQueueStore(path, protect, unprotect, terminal_limit=1)
            replay, created = reloaded.enqueue(CodexQueueItem('first', 'thread', 'sensitive first'))
            self.assertFalse(created)
            self.assertEqual(replay.state, 'completed')
            with self.assertRaisesRegex(ValueError, '编号冲突'):
                reloaded.enqueue(CodexQueueItem('first', 'thread', 'different content'))
            with self.assertRaisesRegex(ValueError, '编号冲突'):
                reloaded.enqueue(CodexQueueItem('second', 'other-thread', 'sensitive second'))


if __name__ == '__main__':
    unittest.main()
