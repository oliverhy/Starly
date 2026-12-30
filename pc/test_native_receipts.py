from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pc.codex_client import native_submission_status
from pc.native_receipts import receipt_cursor


def event(kind: str, turn: str, **payload) -> bytes:
    row = {"type": "event_msg", "timestamp": "2026-12-20T10:59:20Z",
           "payload": {"type": kind, "turn_id": turn, **payload}}
    return json.dumps(row).encode() + b"\n"


def receipt(client: str = "request", turn: str = "mine") -> bytes:
    return event("item_completed", turn, item={
        "type": "UserMessage", "client_id": client, "content": [{"text": "same"}]})


class ReceiptHistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "rollout.jsonl"
        self.enterContext(mock.patch("pc.codex_client._find_rollout_file", return_value=self.path))
        self.enterContext(mock.patch("pc.codex_client.rollout_writer_active", return_value=True))
        self.addCleanup(receipt_cursor.cache_clear)

    def lookup(self, turn=""):
        return native_submission_status("thread", "request", 1797764351, turn)

    def append(self, data: bytes):
        with self.path.open("ab") as stream:
            stream.write(data)

    def test_cold_repair_past_old_32_mib_limit_and_incremental_terminal(self):
        with self.path.open("wb") as f:
            row = b'{"type":"response_item","data":"' + b"x" * (1024 * 1024) + b'"}\n'
            f.write(receipt())
            for _ in range(34):
                f.write(row)
            f.write(event("task_complete", "wrong"))
        self.assertEqual(self.lookup(), {"state": "running", "turnId": "mine"})
        with mock.patch("pc.native_receipts._start_offset", side_effect=AssertionError("rescanned")):
            self.append(event("task_complete", "mine")[:-5])
            self.assertEqual(self.lookup("mine")["state"], "running")
            self.append(event("task_complete", "mine")[-5:])
            self.assertEqual(self.lookup("mine"), {"state": "completed", "turnId": "mine"})
        receipt_cursor.cache_clear()
        self.assertEqual(self.lookup(), {"state": "completed", "turnId": "mine"})

    def test_later_turn_does_not_manufacture_success_or_cancellation(self):
        self.path.write_bytes(receipt() + event("task_started", "mine") +
                              event("task_started", "new") + event("task_complete", "new"))
        self.assertEqual(self.lookup(), {"state": "delivered", "turnId": "mine"})
        self.append(event("turn_aborted", "mine"))
        self.assertEqual(self.lookup("mine"), {"state": "canceled", "turnId": "mine"})

    def test_truncation_and_move_do_not_cross_turn_boundaries(self):
        self.path.write_bytes(receipt())
        self.assertEqual(self.lookup()["state"], "running")
        self.path.write_bytes(event("task_complete", "other"))
        self.assertIsNone(self.lookup("mine"))
        replaced = self.path.with_suffix(".new")
        replaced.write_bytes(receipt("request", "another") + event("task_complete", "another") +
                             event("turn_aborted", "mine"))
        replaced.replace(self.path)
        self.assertEqual(self.lookup("mine"), {"state": "canceled", "turnId": "mine"})

    def test_text_references_other_roles_and_expired_ids_are_not_receipts(self):
        self.path.write_bytes(receipt("different") + receipt().replace(b'"event_msg"', b'"response_item"') +
                              receipt().replace(b"UserMessage", b"AgentMessage") +
                              receipt().replace(b"12-20", b"12-10") +
                              event("task_complete", "mine") + b"null\n{invalid}\n")
        self.assertIsNone(self.lookup())
        self.append(event("item_completed", "actual", item={"type": "userMessage", "clientId": "request"}))
        self.assertEqual(self.lookup(), {"state": "running", "turnId": "actual"})

    def test_split_receipt_and_valid_final_event_without_newline(self):
        line = receipt()
        self.path.write_bytes(line[:24])
        self.assertIsNone(self.lookup())
        self.append(line[24:] + event("task_complete", "mine").rstrip())
        self.assertEqual(self.lookup(), {"state": "completed", "turnId": "mine"})

    def test_missing_rollout_is_inconclusive(self):
        self.assertIsNone(self.lookup("mine"))
        self.path.write_bytes(event("task_complete", "mine"))
        self.assertEqual(self.lookup("mine"), {"state": "completed", "turnId": "mine"})

    def test_in_place_rewrite_can_pass_previous_size(self):
        self.path.write_bytes(receipt())
        self.assertEqual(self.lookup()["state"], "running")
        self.path.write_bytes(event("task_complete", "mine") + receipt("different", "other"))
        self.assertEqual(self.lookup("mine"), {"state": "completed", "turnId": "mine"})
