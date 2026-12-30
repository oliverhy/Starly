"""Only run explicit, reviewed diagnostic modes of a verified Rust bundle."""
from __future__ import annotations
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

from check_bundle import verify
from test_legacy import isolated, THREAD, OLD_ID, OLD_TEXT

def fingerprint(home):
    return {str(f.relative_to(home)):(f.stat().st_mtime_ns,sha256(f.read_bytes()).digest())
            for f in home.rglob("*") if f.is_file()}

def run(base,folder):
    from pc import starly_bridge as old
    from pc.codex_queue import CodexQueueStore,CodexQueueItem
    home=base/"StarlyBridge"
    assert old.CONFIG_DIR.resolve()==home.resolve()
    exe=folder/"StarlyBridge.exe"
    report=base/"报告 只读.json"
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(
        ("CARGO","PYTHON","RUST","NODE_","VIRTUAL_ENV","CONDA","STARLY_"))}
    # Never let a local developer runtime shadow a missing shipped dependency.
    root=Path(env["SYSTEMROOT"]).resolve(strict=True)
    env["PATH"]=str(root/"System32")+os.pathsep+str(root)
    def call(*params,program=exe):
        # No unflagged/background entry even when a test case is edited.
        assert {"--self-test","--check-migration"}.intersection(params)
        assert not any(v=="--background" or v=="--compat" for v in params)
        before=fingerprint(home)
        done=subprocess.run([str(program),*params],capture_output=True,cwd=base,env=env,
                            timeout=35,creationflags=subprocess.CREATE_NO_WINDOW)
        assert before==fingerprint(home), "check mutated the sample profile"
        assert done.returncode in (0,2,3,5),done.returncode
        assert not done.stderr
        return done.returncode,done.stdout

    args=["--self-test","--report="+str(report)]
    assert call(*args)==(0,b"")
    doc=json.loads(report.read_bytes())
    assert doc["ready"] and not doc["issues"] and doc["coreLinked"]
    assert {"package","phone-capabilities","pairing-qr"}<=set(doc["checks"])
    assert {"public-gateway","live-model","device"}<=set(doc["notRun"])
    original=(report.stat().st_mtime_ns,report.read_bytes())
    assert call(*args)==(5,b"")
    assert original==(report.stat().st_mtime_ns,report.read_bytes())
    assert call("--self-test","--check-migration")== (5,b"")
    assert call("--self-test","--report=wrong.json")== (5,b"")
    assert not (base/"wrong.json").exists()
    assert not home.exists()

    cfg=old.BridgeConfig(port=19217,token=secrets.token_urlsafe(32),
        gateway_token=secrets.token_urlsafe(32),gateway_url="wss://example.invalid:8443",
        native_questions_enabled=False,autostart_enabled=False)
    cfg.save()
    store=CodexQueueStore(home/"codex_queue.json")
    store.enqueue(CodexQueueItem(OLD_ID,THREAD,OLD_TEXT,delivery_mode="native_queue"))
    code,out=call("--check-migration")
    assert code==2,code
    state=json.loads(out)
    assert not state["ready"] and state["profileValid"]
    assert state["pending"]==1 and "pending" in state["issues"]
    if state["occupied"]: assert "occupied" in state["issues"]
    assert state["port"]==19217 and state["questions"] is False
    for value in (cfg.token,cfg.gateway_token,cfg.gateway_url,OLD_ID,OLD_TEXT,THREAD,str(home)):
        assert value not in json.dumps(state,ensure_ascii=False)
    broken=base/"fragment"
    broken.mkdir()
    for file in folder.iterdir():
        if file.name!="StarlyQuestion.exe":
            shutil.copyfile(file,broken/file.name)
    fragment=broken/exe.name
    try:
        code,bad=call("--self-test",program=fragment)
    finally:
        # A terminated Windows process may still have its image mapped briefly.
        # Retry only our disposable copy, never the released executable or test.
        deadline=time.monotonic()+5
        while True:
            try:
                fragment.unlink(missing_ok=True)
                break
            except PermissionError as exc:
                if exc.winerror not in (5,32) or time.monotonic()>=deadline:
                    raise
                time.sleep(.1)
    assert code==3 and "package" in json.loads(bad)["issues"]
    print(json.dumps(dict(selfTest=doc["checks"],release=doc["release"],
        windowsOnlyPath=True,readOnly=True,pendingBlocked=True,occupied=state["occupied"],
        missingHelperBlocked=True,preventOverwrite=True)))

if __name__=="__main__":
    if sys.platform!="win32" or not __debug__: raise SystemExit("requires assertions on Windows")
    cli=argparse.ArgumentParser()
    cli.add_argument("folder",type=Path)
    cli.add_argument("archive",type=Path)
    opts=cli.parse_args()
    folder=opts.folder.resolve(strict=True)
    verify(folder,opts.archive.resolve(strict=True))
    with tempfile.TemporaryDirectory(prefix="starly-qa-") as tmp:
        base=Path(tmp)
        isolated(base)
        run(base,folder)
