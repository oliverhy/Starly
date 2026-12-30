"""Isolated regression checks for the Bridge's low-I/O paths."""
from __future__ import annotations

import asyncio
import io
import json
import os
from pathlib import Path
import queue
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from PIL import Image

from pc import codex_client as cc, codex_telemetry as metrics, starly_bridge as bridge
from pc import rollout_window
from pc.codex_queue import CodexQueueItem, CodexQueueStore
from pc.gateway_client import GatewayBridgeClient
from pc.gateway_crypto import GatewayCrypto
from pc.rollout_tail import file_version

TID = "00000000-0000-4000-8000-000000000001"
OTHER = "00000000-0000-4000-8000-000000000002"


def line(kind, **fields):
    return (json.dumps({"type": "event_msg", "payload": {"type": kind, **fields}}) + "\n").encode()


def usage(total, thread=TID):
    return line("token_usage_record", thread_id=thread, thread_token_usage={"total_tokens": total})


def applied(tier):
    return line("thread_settings_applied", thread_id=TID,
                thread_settings={"model": "demo", "reasoning_effort": "low", "service_tier": tier})


def image_bytes(color):
    output = io.BytesIO()
    with Image.new("RGB", (8, 8), color) as picture:
        picture.save(output, format="BMP")
    return output.getvalue()


class LowIOTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="starly-low-io-")))
        self.path = self.root / "sessions" / "test" / f"rollout-{TID}.jsonl"
        self.path.parent.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root),
                                    STARLY_ROLLOUT_INDEX_PATH=str(self.root / "index.json")))
        self.clear()
        self.addCleanup(self.clear)

    @staticmethod
    def clear():
        cc._reset_rollout_history_index_cache()
        metrics._scan_rollout_tail.cache_clear()
        metrics._metric_hints.clear()
        cc._cached_local_thumbnail.cache_clear()

    def append(self, raw):
        with self.path.open("ab") as file:
            file.write(raw)

    def status(self, exact=False):
        return cc.latest_lifecycle(self.path, file_version(self.path.stat()), exact)

    def stats(self, thread=TID):
        return metrics._scan_rollout_tail(self.path, file_version(self.path.stat()), thread)

    def test_checkpoint_coalesces_and_recovers_during_live_stream(self):
        self.append(line("task_started", turn_id="live"))
        first_size = self.path.stat().st_size
        with patch.object(cc.checkpoints, "save", wraps=cc.checkpoints.save) as commit, \
                patch.object(cc.time, "monotonic", return_value=100) as now:
            cc._ensure_rollout_offsets(TID, self.path)
            for i in range(12):
                self.append(line("agent_message", message=str(i)))
                latest = cc._ensure_rollout_offsets(TID, self.path)
            self.assertEqual(commit.call_count, 1)
            self.assertEqual(len(latest["detailOffsets"]), 13)
            cc._reset_rollout_history_index_cache()
            with patch.object(cc, "_scan_rollout_offsets", wraps=cc._scan_rollout_offsets) as scan:
                self.assertEqual(cc._ensure_rollout_offsets(TID, self.path), latest)
                self.assertEqual(scan.call_args.args[1], first_size)
            self.assertEqual(commit.call_count, 2)
            now.return_value += cc.ROLLOUT_CHECKPOINT_SECONDS
            self.append(line("agent_message", message="more"))
            cc._ensure_rollout_offsets(TID, self.path)
            with patch.object(cc, "ROLLOUT_CHECKPOINT_GROWTH", 100):
                self.append(line("function_call_output", output="x" * 150))
                cc._ensure_rollout_offsets(TID, self.path)
            self.assertEqual(commit.call_count, 4)
            self.append(line("turn_aborted", turn_id="live"))
            cc._ensure_rollout_offsets(TID, self.path)
            self.assertEqual(commit.call_count, 5)

    def test_tail_append_partial_and_invalid_turns_never_shadow_top_level_events(self):
        block = line("exec_command_end", output="private-" + "x" * 20000)
        self.append(line("task_started", turn_id="t") + usage(7) + block)
        self.assertEqual(self.status(), ("task_started", "t"))
        self.assertEqual(self.stats()[0]["totalTokens"], 7)
        fake = line("function_call_output", output={"type": "task_complete", "turn_id": "fake"})
        complete = line("task_complete", turn_id="t")
        self.append(fake + b"not-json\n" + complete[:25])
        self.assertEqual(self.status(), ("task_started", "t"))
        self.append(complete[25:] + usage(9)[:-4])
        self.assertEqual(self.status(), ("task_complete", "t"))
        self.assertEqual(self.stats()[0]["totalTokens"], 7)
        self.append(usage(9)[-4:] + usage(777, OTHER))
        self.assertEqual(self.stats()[0]["totalTokens"], 9)
        self.assertEqual(self.stats(OTHER)[0]["totalTokens"], 777)
        self.assertNotIn("private-", repr(metrics._metric_hints._entries))
        self.assertNotIn("private-", repr(rollout_window._status_hints._entries))

    def test_tail_replacement_and_truncation_reset_both_caches(self):
        def build(key, count):
            return line("task_started", turn_id=key) + usage(count) + line("note", output="x" * 24000)
        self.append(build("old", 4))
        self.assertEqual(self.status()[1], "old")
        self.assertEqual(self.stats()[0]["totalTokens"], 4)
        self.path.write_bytes(build("new", 5) + line("note"))
        self.assertEqual(self.status()[1], "new")
        self.assertEqual(self.stats()[0]["totalTokens"], 5)
        prior = self.path.stat()
        new = self.root / "new.jsonl"
        new.write_bytes(build("alt", 6) + line("note"))
        os.utime(new, ns=(prior.st_atime_ns, prior.st_mtime_ns))
        new.replace(self.path)
        self.assertEqual(self.status()[1], "alt")
        self.assertEqual(self.stats()[0]["totalTokens"], 6)
        self.path.write_bytes(line("note"))
        self.assertIsNone(self.status())
        self.assertEqual(self.stats(), ({}, {}, {}))

    def test_generation_cache_revalidates_same_size_same_time_replacement(self):
        image = self.root / "picture.bmp"
        image.write_bytes(image_bytes("red"))
        self.append(line("image_generation_end", saved_path=str(image), id="image", result="!" * 524288))
        meta = {"title": "fixture"}

        def read():
            rows = cc.read_rollout_thread_detail(TID, meta)["messages"]
            if not rows:
                return None
            self.assertNotIn("imageVersion", rows[0])
            return rows[0]["images"][0]

        with patch.object(cc, "_prepare_rollout_row", wraps=cc._prepare_rollout_row) as decode:
            first = read()
            self.assertTrue(first)
            self.assertEqual(read(), first)
            self.assertEqual(decode.call_count, 1)
            old = image.stat()
            replacement = self.root / "other.bmp"
            replacement.write_bytes(image_bytes("blue"))
            self.assertEqual(replacement.stat().st_size, old.st_size)
            os.utime(replacement, ns=(old.st_atime_ns, old.st_mtime_ns))
            replacement.replace(image)
            second = read()
            self.assertTrue(second)
            self.assertNotEqual(first, second)
            self.assertEqual(decode.call_count, 2)
            image.unlink()
            self.assertIsNone(read())
            image.write_bytes(image_bytes("green"))
            self.assertTrue(read())

    def test_lifecycle_budget_and_rewrites_at_previous_event(self):
        left = line("note", text="x" * 18000)
        right = line("note", text="z" * 90000)
        self.append(left + line("task_started", turn_id="first") + right)
        self.assertEqual(self.status()[1], "first")
        self.path.write_bytes(left + line("task_started", turn_id="other") + right + b"\n")
        self.assertEqual(self.status()[1], "other")
        self.assertEqual(self.status(True)[1], "other")
        self.append(line("note", text="z" * (2 * 1024 * 1024 - len(right))))
        self.assertIsNone(self.status())
        self.assertEqual(self.status(True)[1], "other")
        self.append(line("turn_aborted", turn_id="other"))
        self.assertEqual(self.status(), ("turn_aborted", "other"))
        self.assertEqual(self.status(True), self.status())

    def test_token_window_moves_exactly_like_a_fresh_read(self):
        self.append(applied("priority") + usage(55) + line("note", text="x" * 21500))
        legacy = line("token_count", info={"total_token_usage": {"total_tokens": 19}})
        with patch.object(metrics, "TAIL_BYTES", 24576):
            self.assertEqual(self.stats()[2]["service_tier"], "priority")
            for event in (legacy, line("note", text="x" * 4096), applied("fast"),
                          usage(56), line("note", text="x" * 24576)):
                self.append(event)
                incremental = self.stats()
                metrics._metric_hints.clear()
                metrics._scan_rollout_tail.cache_clear()
                self.assertEqual(self.stats(), incremental)
                if event == legacy:
                    self.assertEqual(incremental[0]["totalTokens"], 55)
                if len(event) in range(4096, 4400):
                    self.assertEqual(incremental[0]["totalTokens"], 19)
                    self.assertEqual(incremental[2], {})
            self.assertEqual(self.stats(), ({}, {}, {}))

    def test_log_batch_preserves_counts_and_rotation_without_bodies(self):
        app = bridge.BridgeApp.__new__(bridge.BridgeApp)
        server = bridge.BridgeServer.__new__(bridge.BridgeServer)
        app.events = server.event_queue = queue.Queue()
        app.log_text = Mock()
        app.root = app.question_status_var = app.status_var = app.server = Mock()
        app._ensure_server_health = Mock()
        target = self.root / "new" / "bridge.log"
        with patch.object(bridge, "LOG_PATH", target), patch.object(bridge, "MAX_LOG_BYTES", 1024):
            server._log_wire("out", None, {"type": "codex_snapshot",
                                          "threads": [{"title": "private"}] * 500})
            server._log_wire("out", None, {"type": "codex_thread", "thread": {
                "id": TID, "messages": [{"text": "private"}] * 33, "updateMode": "delta"}})
            server._log_wire("out", None, {"type": "codex_queue_snapshot",
                                          "items": [{"error": "private"}], "approvals": [1]})
            app._poll_events()
            self.assertEqual(app.log_text.insert.call_count, 1)
            ui = app.log_text.insert.call_args.args[1]
            self.assertIn("任务 500 个", ui)
            self.assertIn("对话 33 条", ui)
            logged = target.read_text(encoding="utf-8")
            self.assertEqual(len(logged.splitlines()), 3)
            self.assertIn('"itemsCount":1', logged)
            self.assertIn('"updateMode":"delta"', logged)
            self.assertNotIn("private", logged)
            app._append_log("x" * 800)
            self.assertEqual(Path(str(target) + ".1").read_text(encoding="utf-8"), logged)
            with patch.object(Path, "open", side_effect=PermissionError):
                app._append_log("visible even if disk is unavailable")
            self.assertIn("visible even if", app.log_text.insert.call_args.args[1])

    def test_gateway_receive_and_sequence_sync_before_ack_even_on_retry(self):
        token, pair = "a" * 44, "b" * 32
        server = bridge.BridgeServer.__new__(bridge.BridgeServer)
        server.config = bridge.BridgeConfig()
        sender = GatewayCrypto(token, pair, "phone")
        receiver = GatewayCrypto(token, pair, "pc", receive_counter_handler=server._handle_gateway_receive_counter)
        incoming = json.dumps({"type": "gateway_message", "seq": 8, "fromDeviceId": "phone",
                               "payload": sender.encrypt({"type": "ping", "id": "test"})})
        dispatch = AsyncMock()
        client = GatewayBridgeClient("ws://127.0.0.1/ws", pair, "pc", token, dispatch, Mock(),
                                     crypto=receiver, sequence_handler=server._handle_gateway_sequence,
                                     quarantine_path=self.root / "quarantine")
        client._ack = AsyncMock()
        server.config.save = Mock(side_effect=[OSError("no counter"), None,
                                               OSError("no seq"), OSError("no seq on replay"), None])
        with self.assertRaisesRegex(OSError, "no counter"):
            asyncio.run(client._handle(incoming))
        self.assertNotIn("phone", server.config.gateway_received_counters)
        dispatch.assert_not_awaited()
        for _ in range(2):
            with self.assertRaisesRegex(OSError, "no seq"):
                asyncio.run(client._handle(incoming))
            dispatch.assert_awaited_once()
            client._ack.assert_not_awaited()
            self.assertEqual(server.config.gateway_received_counters["phone"], 1)
            self.assertEqual(server.config.gateway_last_seq, 0)
            self.assertEqual(client.last_received_seq, 0)
        asyncio.run(client._handle(incoming))
        client._ack.assert_awaited_once_with(8)
        dispatch.assert_awaited_once()
        self.assertEqual(server.config.gateway_last_seq, 8)
        self.assertEqual(client.last_received_seq, 8)

    def test_config_duplicate_checks_file_and_refreshes_changed_protection(self):
        config = bridge.BridgeConfig(gateway_session_token="initial")
        target = self.root / "config.json"
        with patch.object(bridge, "CONFIG_PATH", target), \
                patch.object(bridge, "protect_secret", side_effect=lambda value: "test-" + value) as protect, \
                patch.object(os, "fsync", wraps=os.fsync) as fsync:
            config.save()
            count = protect.call_count
            config.save()
            self.assertEqual(fsync.call_count, 1)
            config.gateway_last_seq += 1
            config.save()
            self.assertEqual(fsync.call_count, 2)
            self.assertEqual(protect.call_count, count)
            config.gateway_session_token = "new"
            config.save()
            self.assertEqual(protect.call_count, count + 1)
            expected = target.read_bytes()
            self.assertEqual(json.loads(expected)["gateway_session_token_protected"], "test-new")
            target.write_bytes(expected.replace(b"test-new", b"test-old"))
            config.save()
            self.assertEqual(target.read_bytes(), expected)
            target.unlink()
            config.save()
            self.assertEqual(target.read_bytes(), expected)
            self.assertEqual(fsync.call_count, 5)

    def test_queue_skips_duplicates_but_not_receipts_failures_or_lost_files(self):
        store = CodexQueueStore(self.root / "queue.json", protect=str, unprotect=str)
        item = CodexQueueItem("send", TID, "test", delivery_mode="native_queue")
        store.enqueue(item)
        store.transition("send", "running")
        with patch.object(os, "fsync", wraps=os.fsync) as sync:
            store.transition("send", "running")
            sync.assert_not_called()
            with patch.object(os, "replace", side_effect=PermissionError):
                with self.assertRaises(PermissionError):
                    store.transition("send", "running", native_receipt_turn_id="receipt")
            self.assertFalse(item.native_receipt_turn_id)
            store.transition("send", "running", native_receipt_turn_id="receipt")
            self.assertEqual(sync.call_count, 2)
            store.transition("send", "completed")
            when = item.completed_at
            with patch("pc.codex_queue._now_seconds", return_value=when + 100):
                store.transition("send", "completed")
                self.assertEqual(item.completed_at, when)
                self.assertEqual(sync.call_count, 3)
            store.path.unlink()
            store.transition("send", "completed")
            self.assertEqual(sync.call_count, 4)
            loaded = CodexQueueStore(store.path, protect=str, unprotect=str)
            self.assertEqual(loaded.get("send").native_receipt_turn_id, "receipt")

    def test_live_safety_scan_sees_open_writer_and_discovery_checks_ownership(self):
        archive = self.root / "archived_sessions"
        archive.mkdir()
        impostor = archive / f"rollout-{TID}_copy.jsonl"
        impostor.write_bytes(json.dumps({"type": "session_meta", "payload": {"id": OTHER}}).encode())
        self.path.touch()
        with self.path.open("ab", buffering=0) as writer:
            for size in (40, 2048, 131072):
                writer.write(b"z" * size)
                inventory = cc.scan_rollout_files()
                self.assertEqual(inventory[str(self.path)][2], writer.tell())
                self.assertIn(str(impostor), inventory)
        cc._reset_rollout_history_index_cache()
        self.assertEqual(cc._find_rollout_file(TID), self.path)
        self.path.unlink()
        self.assertIsNone(cc._find_rollout_file(TID))

    def test_catalog_and_history_diagnostics_do_not_walk_or_modify_bodies(self):
        class CountOnly(list):
            def __iter__(self):
                raise AssertionError("log must not traverse the body")
        rows = CountOnly([{"title": "not a log field"}] * 500)
        payload = {"type": "codex_catalog", "models": rows, "quotaUpdated": True, "catalogSequence": 4}
        self.assertEqual(bridge.BridgeServer._wire_log_summary(payload), {
            "type": "codex_catalog", "modelsCount": 500, "quotaUpdated": True, "catalogSequence": 4})
        self.assertIs(payload["models"], rows)
        request = {"type": "codex_thread_request", "threadId": TID, "id": "a", "limit": 15,
                   "beforeMessageId": "opaque-cursor", "token": "secret", "preview": "not public"}
        self.assertEqual(bridge.BridgeServer._wire_log_summary(request), {
            "type": "codex_thread_request", "threadId": TID, "id": "a", "limit": 15, "historyPage": True})

    def test_small_append_skips_old_telemetry_records_and_resets_on_same_size_rewrite(self):
        padding = line("note", text="x" * 20000)
        self.append(usage(1) + padding)
        self.assertEqual(self.stats()[0]["totalTokens"], 1)
        with patch.object(metrics, "_metric_fact", wraps=metrics._metric_fact) as parse:
            self.append(usage(2))
            self.assertEqual(self.stats()[0]["totalTokens"], 2)
            self.assertEqual(parse.call_count, 1)
        old = self.path.stat()
        self.path.write_bytes(usage(1) + padding + usage(3))
        os.utime(self.path, ns=(old.st_atime_ns, old.st_mtime_ns + 2000000000))
        self.assertEqual(self.stats()[0]["totalTokens"], 3)
