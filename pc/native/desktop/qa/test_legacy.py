"""Cross-version acceptance test, never embedded in the Rust distribution.

The old serializer and validator are an independent reference, not a dependency
of the desktop binaries. All DPAPI identities and commands below are synthetic.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT))
THREAD="12345678-1111-4222-9333-456789abcdef"
OLD_ID="qa-v1-roundtrip"
NEW_ID="qa-rust-roundtrip"
OLD_TEXT="绝不可发送：验收样例😀"
NEW_TEXT="终端换行\n独立测试·🦀"

def isolated(base):
    for name in list(os.environ):
        if name.startswith(('STARLY_', 'CODEX_')):
            del os.environ[name]
    for key in ('HOME','USERPROFILE','APPDATA','LOCALAPPDATA','CODEX_HOME'):
        os.environ[key]=str(base)
    (base/'.qa-only').touch(exist_ok=False)

def run(base,exe):
    from pc import starly_bridge as old,bridge_migration as legacy
    from pc.codex_queue import CodexQueueStore,CodexQueueItem
    from pc.gateway_crypto import generate_device_identity
    home=base/"StarlyBridge"
    config=home/"config.json"
    queue=home/"codex_queue.json"
    assert old.CONFIG_DIR.resolve()==home.resolve()
    def call(action):
        p=subprocess.run([str(exe),action],cwd=base,capture_output=True,timeout=22,
            creationflags=subprocess.CREATE_NO_WINDOW)
        if p.returncode:
            # Only expose the assertion location and safe constant code, never dump a credential.
            detail=next((l.split("panicked at ")[1][:170] for l in
                p.stderr.decode("utf8","replace").splitlines() if "panicked at " in l),"")
            raise AssertionError(f"probe {action} failed, code={p.returncode}, at={detail}")
        report=json.loads(p.stdout)
        return report
    def fingerprint():
        return {str(f.relative_to(home)):(f.stat().st_mtime_ns,hashlib.sha256(f.read_bytes()).hexdigest())
                for f in home.rglob("*") if f.is_file()}

    if exe:
        assert call("new")["created"]
        assert legacy.inspect(home,occupied=False,require_core=False)["ready"]
        assert config.exists()
        home.rename(base/"new-account")
    _, pk=generate_device_identity()
    cfg=old.BridgeConfig(port=19217,token=secrets.token_urlsafe(32),
        gateway_token=secrets.token_urlsafe(32), gateway_url="wss://example.invalid:8443",
        gateway_peer_public_keys={"qa-mobile":pk},gateway_verified_peer_keys={"qa-mobile":pk},
        gateway_received_counters={"qa-mobile":9},gateway_last_seq=283,gateway_send_counter=298,
        native_questions_enabled=False,revoked_phone_ids={"qa-revoked"},
        phone_display_names={"qa-mobile":"配对设备●"},autostart_enabled=False)
    cfg.save()
    store=CodexQueueStore(queue)
    events=[]
    def compare(label, valid=True, pending=0, unconfirmed=0):
        before=fingerprint()
        oldreport=legacy.inspect(home,occupied=False,require_core=False)
        assert oldreport['profileValid']==valid,label
        if valid:
            assert (oldreport['pending'],oldreport['unconfirmed'])==(pending,unconfirmed),label
        if exe:
            response=call('inspect')
            r=response['profile']
            assert r['profileValid']==valid,label
            if valid:
                assert response['queueOk'],label
                for k in ('queue','dedup','pending','unconfirmed'):
                    assert response['queue'][k]==oldreport[k],(label,k)
                for k in ('port','verifiedPins','revoked','questions','knownPeers','gatewayConfigured'):
                    assert r[k]==oldreport[k],(label,k)
                if pending:
                    assert not r['ready'] and 'pending' in r['issues'],label
            assert not r['ready'] or valid and not pending and not r['occupied'],label
            blob=json.dumps(response,ensure_ascii=False)
            for s in (cfg.token,cfg.gateway_token,cfg.gateway_private_key,pk,cfg.gateway_url,
                      OLD_TEXT,OLD_ID,THREAD,"qa-mobile","qa-revoked"):
                assert s not in blob, "unsanitized report"
        assert fingerprint()==before,label
        events.append(label)
    compare('paired-with-no-queue')
    store.enqueue(CodexQueueItem(OLD_ID,THREAD,OLD_TEXT,delivery_mode='native_queue'))
    compare('queued',pending=1)
    item=store.transition(OLD_ID,"native_queued")
    item.native_position=1
    store.update_text(item,'草稿更新',stage=True)
    compare('pending-edit',pending=1)
    store.update_text(item,item.pending_text)
    store.transition(OLD_ID,'running')
    compare('running',pending=1)
    store.transition(OLD_ID,'unconfirmed')
    compare('unconfirmed',pending=1,unconfirmed=1)
    doc=json.loads(queue.read_bytes())
    doc['items'][0]['nativeReceiptTurnId']='qa-turn-receipt'
    queue.write_text(json.dumps(doc),'utf-8')
    compare('delivered-encoded-as-unconfirmed')
    store=CodexQueueStore(queue)
    assert store.get(OLD_ID).state=='delivered'
    item=CodexQueueItem('qa-done',THREAD,'旧完成记录',delivery_mode='background')
    store.enqueue(item)
    store.transition(item.queue_id,'running')
    store.transition(item.queue_id,'completed')
    compare('mixed-terminal')
    for filename, key, value in [
        (config,'token_protected','not-base64'),
        (config,'gateway_last_seq',-4),
        (config,'gateway_received_counters',{'qa-mobile':True}),
        (config,'gateway_url','ws://not-a-real-server.invalid'),
        (config,'gateway_public_key',pk),
        (config,'gateway_verified_peer_keys',{'qa-mobile':generate_device_identity()[1]}),
        (config,'token','invalid-plaintext'),
        (queue,'version',2),(queue,'items',{}),(queue,'tombstones',[{}]),
    ]:
        original=filename.read_bytes()
        parsed=json.loads(original)
        parsed[key]=value
        filename.write_text(json.dumps(parsed),'utf-8')
        compare('reject-'+key,False)
        filename.write_bytes(original)
    raw=queue.read_bytes()
    for i,broken in enumerate([raw[:50],raw[:-1]+b',"version":1}',
                          raw.replace(b'"payloadProtected":"',b'"payloadProtected":"!',1)]):
        queue.write_bytes(broken)
        compare('bad-queue-'+str(i),False)
    queue.write_bytes(raw)
    compact=CodexQueueStore(home/"compact-sample.json",terminal_limit=0)
    compact.enqueue(CodexQueueItem('qa-compact',THREAD,'合并记录·🌙',delivery_mode='native_queue'))
    compact.transition('qa-compact','running',native_receipt_turn_id='qa-compact-turn')
    compact.transition('qa-compact','completed')
    assert len(compact.tombstones)==1
    complete=json.loads(raw)
    complete['tombstones']=list(compact.tombstones.values())
    queue.write_text(json.dumps(complete),'utf-8')
    compare('compacted-dedup')
    complete['tombstones'][0]['signatureProtected']='broken'
    queue.write_text(json.dumps(complete),'utf-8')
    compare('reject-corrupt-dedup',False)
    complete['tombstones']=json.loads((home/'compact-sample.json').read_bytes())['tombstones']
    queue.write_text(json.dumps(complete),'utf-8')
    if exe:
        before=config.read_bytes()
        assert call('enqueue')['ok']
        new_store=CodexQueueStore(queue,read_only=True)
        assert not new_store.load_error
        assert new_store.get(OLD_ID).state=='delivered'
        assert new_store.get('qa-compact') is None and 'qa-compact' in new_store.tombstones
        assert new_store.get(NEW_ID).text==NEW_TEXT
        assert len([i for i in new_store.items if i.queue_id==NEW_ID])==1
        assert new_store.get(NEW_ID).state=='queued'
        assert before==config.read_bytes()
        assert NEW_TEXT.encode() not in queue.read_bytes()
        compare('queue-rollback',pending=1)
    print(json.dumps({'bridge':'rust-v1' if exe else 'v1-reference-only','cases':len(events),'validated':events}))

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    which=parser.add_mutually_exclusive_group(required=True)
    which.add_argument('--probe',type=Path)
    which.add_argument('--reference-only',action='store_true')
    args=parser.parse_args()
    if sys.platform!='win32' or not __debug__: raise SystemExit("requires Windows, assertions enabled")
    with tempfile.TemporaryDirectory(prefix="starly-qa-") as tmp:
        base=Path(tmp)
        isolated(base)
        run(base,args.probe.resolve(strict=True) if args.probe else None)
