"""Regression and opt-in real Windows DLL parity tests for cold indexing."""
from __future__ import annotations

from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import json
import os
import sqlite3
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pc import codex_client as codex
from pc import rollout_native_index as native


FIRST = (b'{"type":"turn_context","role":"user"}\n'
         b'{"type":"function_call_output","kind":"agent_reasoning"}\r\n'
         b'{"type":"item_started","role": "assistant"}\n')
APPEND = b'{"type":"image_generation_end","kind":"turn_context"}\n'
COMPLETE_TAIL = b'{"type":"task_complete","value":NaN}'
PARTIAL_TAIL = b'{"type":"task_complete"'


class ColdRolloutTest(unittest.TestCase):
    def setUp(self) -> None:
        scratch = self.enterContext(tempfile.TemporaryDirectory(prefix="starly-cold-index-test-"))
        self.path = Path(scratch) / "历史.jsonl"
        self.path.write_bytes(FIRST)
        self.enterContext(patch.dict(os.environ, {"STARLY_ROLLOUT_INDEX_PATH": str(Path(scratch) / "index.json")}))
        self.scan = codex._scan_rollout_offsets
        codex._reset_rollout_history_index_cache()
        self.addCleanup(codex._reset_rollout_history_index_cache)

    def prefix(self, path: Path, size: int):
        self.assertEqual(path.stat().st_size, size)
        return self.scan(path, 0, set())

    def test_many_histories_evict_old_indexes_and_restore_without_scanning(self):
        for number in range(44):
            codex._ensure_rollout_offsets(str(number), self.path)
        self.assertLessEqual(len(codex._rollout_index_entries), 32)
        self.assertLessEqual(len(codex._checkpoint_heads), 32)
        self.assertLessEqual(len(codex._checkpoint_at), 32)
        self.assertFalse(codex._rollout_thread_locks)
        self.assertNotIn("0", codex._rollout_index_entries)
        with patch.object(codex, "_scan_rollout_offsets", side_effect=AssertionError("rescanned")):
            self.assertEqual(codex._ensure_rollout_offsets("0", self.path), self.scan(self.path, 0, set())[0])
        self.assertIn("0", codex._rollout_index_entries)

    def test_offset_budget_retains_hot_history_and_does_not_evict_an_active_reader(self):
        size = sum(map(len, self.scan(self.path, 0, set())[0].values()))
        with patch.object(codex, "ROLLOUT_CACHE_OFFSETS", size * 2):
            for key in ("one", "two", "one", "three"):
                codex._ensure_rollout_offsets(key, self.path)
            self.assertEqual(set(codex._rollout_index_entries), {"one", "three"})
            with codex._rollout_reader(codex._rollout_history_index_path(), "one"):
                with ThreadPoolExecutor(1) as pool:
                    pool.submit(codex._ensure_rollout_offsets, "four", self.path).result(timeout=5)
                self.assertEqual(set(codex._rollout_index_entries), {"one", "four"})
            self.assertFalse(codex._rollout_thread_locks)
        with patch.object(codex, "ROLLOUT_CACHE_OFFSETS", size - 1):
            codex._ensure_rollout_offsets("one", self.path)
            self.assertEqual(list(codex._rollout_index_entries), ["one"])

    def test_only_the_first_index_uses_rust(self):
        plain = self.scan(self.path, 0, set())[0]
        with patch.object(codex, "scan_cold_prefix", side_effect=self.prefix) as accelerator, \
                patch.object(codex, "_scan_rollout_offsets", wraps=self.scan) as python:
            self.assertEqual(codex._ensure_rollout_offsets("test", self.path), plain)
            self.assertEqual(codex._ensure_rollout_offsets("test", self.path), plain)
            self.assertEqual(accelerator.call_count, 1)
            python.assert_not_called()
            with self.path.open("ab") as stream:
                stream.write(APPEND)
            self.assertEqual(codex._ensure_rollout_offsets("test", self.path), self.scan(self.path, 0, set())[0])
            python.assert_called_once_with(self.path, len(FIRST), set())
            self.assertEqual(accelerator.call_count, 1)

    def large_checkpoint(self):
        self.path.write_bytes(FIRST * 2500)
        codex._ensure_rollout_offsets("test", self.path)
        database = codex._rollout_history_index_path().with_suffix(".sqlite3")
        return self.enterContext(closing(sqlite3.connect(database)))

    def append_checkpoint(self):
        with self.path.open("ab") as handle:
            handle.write(APPEND)
        codex._checkpoint_at.clear()
        codex._ensure_rollout_offsets("test", self.path)

    def test_large_index_only_saves_tail_then_compacts_and_reopens(self):
        db = self.large_checkpoint()
        query = "SELECT entry FROM thread_offsets WHERE thread_id='test'"
        before = db.execute(query).fetchone()[0]
        with patch.object(codex.checkpoints, "MAX_PARTS", 2):
            self.append_checkpoint()
            self.append_checkpoint()
            self.assertEqual(db.execute(query).fetchone()[0], before)
            parts = db.execute("SELECT delta FROM thread_offset_parts ORDER BY part").fetchall()
            self.assertEqual(len(parts), 2)
            self.assertLess(len(parts[0][0]), len(before) // 10)
            codex._reset_rollout_history_index_cache()
            with patch.object(codex, "_scan_rollout_offsets", side_effect=AssertionError("rescanned")):
                self.assertEqual(codex._ensure_rollout_offsets("test", self.path),
                                 self.scan(self.path, 0, set())[0])
            self.append_checkpoint()
            self.assertEqual(db.execute("SELECT COUNT(*) FROM thread_offset_parts").fetchone()[0], 0)
            self.assertEqual(json.loads(db.execute(query).fetchone()[0])["sourceSize"], self.path.stat().st_size)

    def test_failed_checkpoint_keeps_live_index_and_reopens_from_last_commit(self):
        db = self.large_checkpoint()
        db.execute("BEGIN IMMEDIATE")
        self.append_checkpoint()
        self.assertIsNone(codex._checkpoint_heads["test"])
        expected = self.scan(self.path, 0, set())[0]
        self.assertEqual(codex._ensure_rollout_offsets("test", self.path), expected)
        db.rollback()
        codex._reset_rollout_history_index_cache()
        with patch.object(codex, "_scan_rollout_offsets", wraps=self.scan) as scan:
            self.assertEqual(codex._ensure_rollout_offsets("test", self.path), expected)
            self.assertEqual(scan.call_args.args[1], len(FIRST) * 2500)

    def test_missing_or_corrupt_chunk_cannot_hide_turns(self):
        db = self.large_checkpoint()
        for fault in ("DELETE FROM thread_offset_parts WHERE part=1",
                      "UPDATE thread_offset_parts SET delta='[]'",
                      "UPDATE thread_offset_parts SET delta='not json'"):
            self.append_checkpoint()
            self.append_checkpoint()
            with db:
                db.execute(fault)
            codex._reset_rollout_history_index_cache()
            self.assertEqual(codex._ensure_rollout_offsets("test", self.path),
                             self.scan(self.path, 0, set())[0])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM thread_offset_parts").fetchone()[0], 0)

    def test_legacy_base_ignores_unrelated_deltas_and_rescans_only_the_tail(self):
        db = self.large_checkpoint()
        self.append_checkpoint()
        base = json.loads(db.execute("SELECT entry FROM thread_offsets").fetchone()[0])
        base.pop("checkpointId")
        with db:
            db.execute("UPDATE thread_offsets SET entry=?", (json.dumps(base),))
        codex._reset_rollout_history_index_cache()
        with patch.object(codex, "_scan_rollout_offsets", wraps=self.scan) as scan:
            self.assertEqual(codex._ensure_rollout_offsets("test", self.path),
                             self.scan(self.path, 0, set())[0])
            self.assertEqual(scan.call_args.args[1], base["indexedUntil"])

    def test_touch_reuses_offsets_but_same_size_rewrite_discards_parts(self):
        db = self.large_checkpoint()
        old = self.path.stat().st_mtime_ns
        os.utime(self.path, ns=(old, old + 10000000))
        codex._ensure_rollout_offsets("test", self.path)
        delta = json.loads(db.execute("SELECT delta FROM thread_offset_parts").fetchone()[0])
        self.assertEqual(delta["detailOffsets"], [])
        replacement = FIRST.replace(b"turn_context", b"uncategorize").replace(b"user", b"stub")
        self.assertEqual(len(FIRST), len(replacement))
        self.path.write_bytes(FIRST * 1250 + replacement + FIRST * 1249)
        os.utime(self.path, ns=(old, old + 20000000))
        codex._ensure_rollout_offsets("test", self.path)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM thread_offset_parts").fetchone()[0], 0)
        codex._reset_rollout_history_index_cache()
        self.assertEqual(codex._ensure_rollout_offsets("test", self.path), self.scan(self.path, 0, set())[0])

    def test_missing_or_failed_dll_keeps_python_fallback(self):
        expected = self.scan(self.path, 0, set())[0]
        with patch.object(codex, "scan_cold_prefix", return_value=None), \
                patch.object(codex, "_scan_rollout_offsets", wraps=self.scan) as python:
            self.assertEqual(codex._ensure_rollout_offsets("test", self.path), expected)
            python.assert_called_once_with(self.path, 0, set())
        with patch.object(native, "_bundled_scanner", return_value=lambda *_: (_ for _ in ()).throw(OSError())), \
                patch.object(native, "MIN_NATIVE_BYTES", 1):
            self.assertIsNone(native.scan_cold_prefix(self.path, len(FIRST)))

    def test_small_history_does_not_load_the_dll(self):
        with patch.object(native, "_bundled_scanner") as loaded:
            self.assertIsNone(native.scan_cold_prefix(self.path, len(FIRST)))
            loaded.assert_not_called()

    def test_rebuilding_an_existing_entry_uses_the_same_checked_accelerator(self):
        with patch.object(codex, "scan_cold_prefix", side_effect=self.prefix) as accelerator:
            codex._ensure_rollout_offsets("test", self.path)
            self.path.write_bytes(APPEND)
            expected = self.scan(self.path, 0, set())[0]
            self.assertEqual(codex._ensure_rollout_offsets("test", self.path), expected)
            self.assertEqual(accelerator.call_count, 2)
            stamp = self.path.stat().st_mtime_ns + 2_000_000_000
            os.utime(self.path, ns=(stamp, stamp))
            self.assertEqual(codex._ensure_rollout_offsets("test", self.path), expected)
            self.assertEqual(accelerator.call_count, 3)
            self.path.write_bytes(APPEND.replace(b"image_generation_end", b"_" * 20))
            stamp += 2_000_000_000
            os.utime(self.path, ns=(stamp, stamp))
            self.assertEqual(codex._ensure_rollout_offsets("test", self.path)["detailOffsets"], [])
            self.assertEqual(accelerator.call_count, 4)

    def test_concurrent_size_change_discards_native_offsets(self):
        def changed(path, _size):
            found = self.scan(path, 0, set())
            path.write_bytes(APPEND)
            return found

        with patch.object(codex, "scan_cold_prefix", side_effect=changed), \
                patch.object(codex, "_scan_rollout_offsets", wraps=self.scan) as python:
            result = codex._ensure_rollout_offsets("test", self.path)
            self.assertEqual(result, self.scan(self.path, 0, set())[0])
            python.assert_called_once_with(self.path, 0, set())

    def test_growth_before_native_open_retries_once_and_does_not_rescan(self):
        def racing_open(path, size):
            if size != len(FIRST):
                return self.prefix(path, size)
            with path.open("ab") as file:
                file.write(APPEND)
            return None

        with patch.object(codex, "MIN_NATIVE_BYTES", 1), \
                patch.object(codex, "scan_cold_prefix", side_effect=racing_open) as fast, \
                patch.object(codex, "_scan_rollout_offsets", wraps=self.scan) as python:
            first = codex._ensure_rollout_offsets("test", self.path)
            self.assertEqual(first, self.scan(self.path, 0, set())[0])
            self.assertEqual(codex._ensure_rollout_offsets("test", self.path), first)
            self.assertEqual([call.args[1] for call in fast.call_args_list], [len(FIRST), len(FIRST + APPEND)])
            python.assert_not_called()

    def test_repeated_open_races_and_rewrites_have_bounded_fallback(self):
        for rewrite in (False, True):
            def racing_open(path, size):
                if rewrite:
                    path.write_bytes(APPEND + FIRST)
                else:
                    with path.open("ab") as file:
                        file.write(APPEND)
                return None

            self.path.write_bytes(FIRST)
            with self.subTest(rewrite=rewrite), patch.object(codex, "MIN_NATIVE_BYTES", 1), \
                    patch.object(codex, "scan_cold_prefix", side_effect=racing_open) as fast, \
                    patch.object(codex, "_scan_rollout_offsets", wraps=self.scan) as python:
                actual = codex._ensure_rollout_offsets(str(rewrite), self.path)
                self.assertEqual(actual, self.scan(self.path, 0, set())[0])
                self.assertEqual(fast.call_count, 1 if rewrite else 2)
                python.assert_called_once_with(self.path, 0, set())

    def test_streaming_during_cold_scan_keeps_verified_prefix_and_new_mtime(self):
        def stream(path, _size):
            prefix = self.scan(path, 0, set())
            with path.open("ab") as file:
                file.write(APPEND)
            return prefix

        with patch.object(codex, "scan_cold_prefix", side_effect=stream) as fast, \
                patch.object(codex, "_scan_rollout_offsets", wraps=self.scan) as python:
            offsets = codex._ensure_rollout_offsets("test", self.path)
            self.assertEqual(offsets, self.scan(self.path, 0, set())[0])
            self.assertEqual(codex._ensure_rollout_offsets("test", self.path), offsets)
            self.assertEqual(fast.call_count, 1)
            python.assert_called_once_with(self.path, len(FIRST), set())

    def test_rewrite_and_grow_invalidates_old_offsets_after_restart(self):
        codex._ensure_rollout_offsets("test", self.path)
        codex._reset_rollout_history_index_cache()
        self.path.write_bytes(APPEND * 10)
        self.assertEqual(codex._ensure_rollout_offsets("test", self.path),
                         self.scan(self.path, 0, set())[0])

    def test_python_owns_non_newline_json_semantics(self):
        prefix = self.scan(self.path, 0, set())[0]
        for tail in (COMPLETE_TAIL, PARTIAL_TAIL):
            with self.subTest(tail=tail):
                self.path.write_bytes(FIRST + tail)
                maximum = self.path.stat()
                expected = self.scan(self.path, 0, set())
                with patch.object(codex, "scan_cold_prefix", return_value=(
                        {key: values.copy() for key, values in prefix.items()}, len(FIRST))):
                    self.assertEqual(codex._scan_first_rollout_index(self.path, maximum, set()), expected)

    @unittest.skipUnless(os.name == "nt" and os.environ.get("STARLY_TEST_ROLLOUT_DLL"), "real DLL not supplied")
    def test_real_dll_offsets_and_tails_match_python(self):
        scanner = native.load_scanner(Path(os.environ["STARLY_TEST_ROLLOUT_DLL"]))
        # Cover all predicates as well as overlapping tool markers, CRLF,
        # UTF-16 filenames, garbage in complete lines, and imperfect tails.
        categories = (b'task_started task_complete turn_aborted', b'custom_tool_call_output function_call',
                      b'agent_message', b'"item_completed" "item_started"', b'patch_apply_end', b'web_search_end',
                      b'mcp_tool_call_end', b'agent_reasoning', b'"role":"user"', b'"role": "user"',
                      b'"role":"assistant"', b'"role": "assistant"', b'image_generation_end', b'turn_context',
                      b'turn_context function_call', b'\xff\xfe turn_context', b'not indexed')
        data = FIRST + (b'\n'.join(categories) + b'\n') * 1300
        for tail in (b'', APPEND, COMPLETE_TAIL, PARTIAL_TAIL):
            self.path.write_bytes(data + tail)
            expected = self.scan(self.path, 0, set())
            with patch.object(native, "MIN_NATIVE_BYTES", 1), patch.object(native, "_bundled_scanner", return_value=scanner):
                self.assertIsNotNone(native.scan_cold_prefix(self.path, self.path.stat().st_size))
                self.assertEqual(codex._scan_first_rollout_index(self.path, self.path.stat(), set()), expected)
        # Native refuses a stale size rather than building offsets past it.
        self.assertIsNone(scanner(self.path, self.path.stat().st_size - 1))


if __name__ == "__main__":
    unittest.main()
