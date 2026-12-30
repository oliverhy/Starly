"""Migration gate: real local DPAPI, synthetic identities, no live service."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import socket
import sys
from types import SimpleNamespace
from pathlib import Path
import tempfile
from unittest import TestCase, mock

from pc import bridge_migration as move, bridge_runtime as runtime, starly_bridge as host
from pc.codex_queue import CodexQueueStore, CodexQueueItem
from pc.gateway_crypto import generate_device_identity


def sample():
    return CodexQueueItem("id-unique", "thread-unique", "样例--绝不提交", delivery_mode="native_queue")


class MigrationTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.queue = self.root / move.QUEUE
        self.config = self.root / move.CONFIG
        self.enterContext(mock.patch.object(host, "CONFIG_DIR", self.root))
        self.enterContext(mock.patch.object(host, "CONFIG_PATH", self.config))
        self.enterContext(mock.patch.dict(os.environ, {
            "STARLY_GATEWAY_TOKEN": "", "STARLY_GATEWAY_URL": "", "STARLY_GATEWAY_PAIRING_ID": ""}))
        _, public = generate_device_identity()
        self.cfg = host.BridgeConfig(
            token="private-test-token"*3, gateway_token="different-test-token"*3,
            gateway_url="wss://example.invalid:8443", port=19021,
            gateway_peer_public_keys={"p1":public}, gateway_verified_peer_keys={"p1":public},
            revoked_phone_ids={"p2"}, gateway_received_counters={"p1":234},
            gateway_last_seq=125, gateway_send_counter=691, native_questions_enabled=False)
        self.cfg.save()
        self.store = CodexQueueStore(self.queue)
        self.store.enqueue(sample())

    def inspect(self, occupied=False):
        return move.inspect(self.root, occupied=occupied, require_core=False)

    def contents(self):
        return {p.name:(p.read_bytes(),p.stat().st_mtime_ns) for p in self.root.iterdir() if p.is_file()}

    def replace(self, path, **updates):
        doc = json.loads(path.read_bytes())
        doc.update(updates)
        path.write_text(json.dumps(doc), encoding="utf-8")

    def test_preflight_read_only_redacted_even_when_busy(self):
        before = self.contents()
        result = self.inspect(True)
        self.assertTrue(result["profileValid"])
        self.assertEqual(result["issues"], ["occupied","pending"])
        self.assertFalse(result["ready"])
        self.assertEqual(result["verifiedPins"], 1)
        self.assertEqual(result["revoked"], 1)
        self.assertFalse(result["questions"])
        for private in (self.cfg.token,self.cfg.gateway_url,self.cfg.gateway_public_key,
                        self.cfg.gateway_pairing_id, sample().thread_id,sample().text,sample().queue_id):
            self.assertNotIn(private,json.dumps(result,ensure_ascii=False))
        with self.assertRaises(RuntimeError):
            move.save_point(self.root,require_core=False)
        with self.assertRaises(RuntimeError):
            CodexQueueStore(self.queue, read_only=True).save()
        self.assertEqual(before,self.contents())
        self.assertFalse((self.root / move.BACKUPS).exists())

    def test_undecided_send_and_edit_never_migrate(self):
        q=self.store
        item=q.transition("id-unique","native_queued")
        item.native_position=1
        q.update_text(item,"编辑，等待确认",stage=True)
        self.assertEqual(self.inspect()["issues"],["pending"])
        q.update_text(item,item.pending_text)
        q.transition("id-unique","running")
        self.assertEqual(self.inspect()["issues"],["pending"])
        q.transition("id-unique","unconfirmed")
        self.assertEqual(self.inspect()["unconfirmed"],1)
        self.assertFalse(self.inspect()["ready"])

    def test_corrupt_secrets_counters_keys_fail_closed(self):
        original=self.config.read_bytes()
        for edit in [{"token_protected":"invalid"}, {"gateway_last_seq":-1},
                     {"gateway_verified_peer_keys":{"p1":generate_device_identity()[1]}},
                     {"gateway_public_key":generate_device_identity()[1]},
                     {"gateway_received_counters":{"p1":False}},{"port":0},
                     {"gateway_url":"ws://example.invalid"},{"token":"plaintext"}]:
            self.config.write_bytes(original)
            self.replace(self.config,**edit)
            prior=self.contents()
            self.assertEqual(self.inspect()["issues"],["config"])
            self.assertEqual(self.contents(),prior)

    def test_backup_and_format_roundtrip_both_engines_without_replay(self):
        self.store.update_text(self.store.get("id-unique"),"修改后的样例")
        self.store.transition("id-unique","running",native_receipt_turn_id="turn")
        self.store.transition("id-unique","completed")
        self.assertTrue(self.inspect()["ready"])
        blob=self.contents()
        backup=move.save_point(self.root, require_core=False)
        self.assertEqual(self.contents(),blob)
        hashes=json.loads((backup/"manifest.json").read_bytes())["sha256"]
        for key,(data,_) in blob.items():
            self.assertEqual(data,(backup/key).read_bytes())
            self.assertEqual(hashes[key],hashlib.sha256(data).hexdigest())
        with mock.patch.object(runtime,"core",None):
            prev=CodexQueueStore(self.queue)
            item,created=prev.enqueue(sample())
            self.assertFalse(created)
            self.assertEqual(item.native_receipt_turn_id,"turn")
            self.assertEqual(item.text,"修改后的样例")
        self.assertEqual(self.contents(),blob)

    def test_ambiguous_state_cannot_hide_an_unfinished_request(self):
        content = self.queue.read_text("utf-8")
        self.assertIn('"state":"queued"',content)
        self.queue.write_text(content.replace('"state":"queued"','"state":"queued","state":"completed"'),
                              encoding="utf-8")
        before = self.contents()
        self.assertIn("queue",self.inspect()["issues"])
        with self.assertRaises(RuntimeError):
            CodexQueueStore(self.queue).save()
        self.assertEqual(before,self.contents())

    def test_corrupt_queue_and_dedup_block_without_prune(self):
        self.store.terminal_limit=0
        self.store.transition("id-unique","completed")
        self.assertEqual(self.inspect()["dedup"],1)
        doc=json.loads(self.queue.read_bytes())
        doc["tombstones"][0]["signatureProtected"]="corrupt"
        self.replace(self.queue,**doc)
        self.assertEqual(self.inspect()["issues"],["queue"])
        for data in [b"{",b"[]",b'{"version":88,"items":[]}']:
            self.queue.write_bytes(data)
            self.assertEqual(self.inspect()["issues"],["queue"])
            self.assertEqual(self.queue.read_bytes(),data)

    def test_change_during_copy_discards_partial_backup_only(self):
        self.store.transition("id-unique","canceled")
        copy=move.shutil.copyfileobj
        def interrupt(*args):
            copy(*args)
            # Simulate another writer between the two file copies. Replacing
            # an *open* source file is forbidden on Windows.
            if Path(args[0].name) == self.queue:
                self.cfg.gateway_send_counter+=1
                self.cfg.save()
        with mock.patch.object(move.shutil,"copyfileobj",side_effect=interrupt):
            with self.assertRaises(RuntimeError):
                move.save_point(self.root,require_core=False)
        self.assertEqual(list((self.root/move.BACKUPS).iterdir()),[])
        self.assertEqual(json.loads(self.config.read_bytes())["gateway_send_counter"],self.cfg.gateway_send_counter)

    def test_report_never_overwrites(self):
        self.assertEqual(move.report_result({"ready":True},["--report="+str(self.queue)],None),5)
        self.assertEqual(move.report_result({"ready":True},["--report=relative.json"],None),5)
        new=self.root/"report.json"
        self.assertEqual(move.report_result({"ready":True},["--report="+str(new)],None),0)
        self.assertEqual(json.loads(new.read_bytes()),{"ready":True})

    def test_baked_in_marker_prevents_unverified_start(self):
        with mock.patch.object(sys, "frozen", True, create=True), \
                mock.patch.object(sys, "_MEIPASS", str(self.root), create=True), \
                mock.patch.object(sys, "_starly_handoff", True, create=True), \
                mock.patch.object(host, "messagebox") as box:
            self.assertTrue(move.packaged())
            self.assertFalse(move.prepare(host, background=False))
            box.askokcancel.assert_not_called()
            box.showwarning.assert_called_once()

    def test_check_flags_are_exclusive_and_never_launch(self):
        with mock.patch.object(move, "packaged", return_value=True), \
                mock.patch.object(host, "acquire_single_instance") as acquire, \
                mock.patch.object(host, "BridgeApp") as gui:
            for flags in (["--check"], ["--self-test", "--check-migration"],
                          ["--self-test", "--compat"], ["--report=x.json"]):
                with mock.patch.object(sys, "argv", ["test", *flags]):
                    with self.assertRaises(SystemExit) as stop:
                        host.main()
                    self.assertEqual(stop.exception.code, 5)
            acquire.assert_not_called()
            gui.assert_not_called()

    def test_server_reserves_the_port_before_workers_start(self):
        async def run():
            probe = SimpleNamespace(config=SimpleNamespace(port=0), _run_bound=mock.AsyncMock())
            with mock.patch.object(move, "packaged", return_value=True):
                with socket.socket() as blocker:
                    blocker.bind(("127.0.0.1", 0))
                    probe.config.port = blocker.getsockname()[1]
                    with self.assertRaises(OSError):
                        await host.BridgeServer._run(probe)
                    probe._run_bound.assert_not_awaited()
                probe.config.port = 0
                live = []
                async def init(listener):
                    self.assertFalse(listener.getblocking())
                    live.append(listener.getsockname()[1])
                    raise RuntimeError("mock startup failure")
                probe._run_bound.side_effect = init
                with self.assertRaisesRegex(RuntimeError, "mock startup failure"):
                    await host.BridgeServer._run(probe)
                self.assertTrue(host.is_port_available(live[0]))
        asyncio.run(run())

    def test_preflight_does_not_authorize_on_cancel_or_changed_data(self):
        self.store.transition("id-unique","completed")
        with mock.patch.object(move,"check_bundle"), mock.patch.object(runtime,"core",object()), \
                mock.patch.object(host,"is_port_available",return_value=True), \
                mock.patch.object(host,"messagebox") as box:
            self.assertFalse(move.prepare(host,background=True))
            box.askokcancel.assert_not_called()
            box.askokcancel.return_value=False
            self.assertFalse(move.prepare(host,background=False))
            def changed(*args):
                self.replace(self.config,gateway_last_seq=200)
                return True
            box.askokcancel.side_effect=changed
            self.assertFalse(move.prepare(host,background=False))
            self.assertFalse((self.root/move.BACKUPS).exists())

    def test_last_moment_change_and_missing_profile_cannot_create_a_new_identity(self):
        self.store.transition("id-unique", "completed")
        with mock.patch.object(move,"check_bundle"), mock.patch.object(runtime,"core",object()), \
                mock.patch.object(move,"packaged",return_value=True), \
                mock.patch.object(host,"_handoff_profile", None, create=True), \
                mock.patch.object(host,"is_port_available",return_value=True), \
                mock.patch.object(host,"messagebox") as box:
            box.askokcancel.return_value = True
            self.assertTrue(move.prepare(host,background=False))
            move.verify_launch(host)
            loaded = host.BridgeConfig.load()
            self.assertEqual(loaded.gateway_url, self.cfg.gateway_url)
            self.assertEqual(loaded.gateway_pairing_id, self.cfg.gateway_pairing_id)
            self.assertEqual(loaded.gateway_private_key, self.cfg.gateway_private_key)
            self.assertEqual(loaded.gateway_verified_peer_keys, self.cfg.gateway_verified_peer_keys)
            self.assertEqual(loaded.gateway_received_counters, self.cfg.gateway_received_counters)
            self.assertEqual(loaded.revoked_phone_ids, self.cfg.revoked_phone_ids)
            self.store.enqueue(CodexQueueItem("new", "other", "test"))
            with self.assertRaises(RuntimeError):
                move.verify_launch(host)
            self.config.unlink()
            with self.assertRaises(RuntimeError):
                host.BridgeConfig.load()
            self.assertFalse(self.config.exists())

    def test_deferred_pruning_never_rewrites_old_queue_while_starting(self):
        self.store.transition("id-unique", "completed")
        before = self.contents()
        store = CodexQueueStore(self.queue, terminal_limit=0, defer_prune=True)
        self.assertEqual(self.contents(), before)
        self.assertEqual(store.get("id-unique").state, "completed")
        store.enqueue(CodexQueueItem("new", "other", "test"))
        self.assertIn("id-unique", store.tombstones)
        self.assertFalse(CodexQueueStore(self.queue).enqueue(sample())[1])

    def test_later_restart_recovers_only_same_build_and_valid_profile(self):
        self.store.transition("id-unique","completed")
        with mock.patch.object(move,"check_bundle"), mock.patch.object(move,"build_id",return_value="a") as build, \
                mock.patch.object(host,"is_port_available",return_value=True) as port, \
                mock.patch.object(host,"messagebox") as box:
            with mock.patch.object(runtime,"core",object()):
                box.askokcancel.return_value=True
                self.assertTrue(move.prepare(host,background=False))
                self.assertFalse(move.accepted(self.root))
                move.mark_started(self.root)
                self.assertTrue(move.accepted(self.root))
                self.store.enqueue(CodexQueueItem('second','t','test'))
                self.assertTrue(move.prepare(host,background=True))
                build.return_value="b"
                self.assertFalse(move.prepare(host,background=True))
                build.return_value="a"
                port.return_value=False
                self.assertFalse(move.prepare(host,background=True))
                port.return_value=True
                self.replace(self.config,token_protected="broken")
                self.assertFalse(move.prepare(host,background=True))
            box.askokcancel.assert_called_once()
