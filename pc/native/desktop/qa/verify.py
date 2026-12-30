"""Repeatable offline PC Bridge release gates. Not a bundled runtime component.

Start this using a Python with the legacy PC test dependencies and a Cargo on
PATH, from a NEW shell. All Rust clients are connected to synthetic fixtures only.
"""
from __future__ import annotations
import argparse
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile

QA=Path(__file__).resolve().parent
SRC=QA.parent
PC=SRC.parents[1]
WORK=PC.parent

def run(env,*parts):
    print("=>",*(str(t).replace(str(WORK)+os.sep,'') for t in parts),flush=True)
    subprocess.run([str(t) for t in parts],cwd=WORK,check=True,env=env)

def main(target,release,repeat,full,units,archive,folder):
    assert sys.platform=="win32" and __debug__
    with tempfile.TemporaryDirectory(prefix="starly-qa-") as tmp:
        env=dict(os.environ)
        for key in list(env):
            if key.startswith(("STARLY_", "CODEX_")): del env[key]
        env.update(PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1',CARGO_NET_OFFLINE="true",
            CARGO_BUILD_JOBS="1",CARGO_TARGET_DIR=str(target),
            PATH=str(Path(sys.executable).parent)+os.pathsep+env.get("PATH",""))
        env['PYTHONPATH']=str(WORK)+os.pathsep+env.get('PYTHONPATH','')
        # Cargo discovers the local registry/toolchain from the original shell;
        # fixture executables independently enforce .qa-only and directory guards.
        run(env,"node",QA/"inventory.cjs","--release" if full else "--progress")
        if units:
            for crate in ("network","engine","sync","backend","media","harness","shell","host"):
                manifest=SRC/crate/"Cargo.toml"
                if not manifest.exists() and not full: continue
                extra={"network":["--features","interop"],"host":["--features","qa,desktop" if full else "qa"]}.get(crate,[])
                selected=env.copy()
                selection=["--test-threads=1"]
                if crate=="media":
                    tool=shutil.which("ffmpeg.exe",path=env["PATH"])
                    if tool and Path(tool).is_absolute():
                        selected["STARLY_TEST_FFMPEG"]=str(Path(tool).resolve(strict=True))
                        selection+=["--include-ignored"]
                    else:
                        print("No local ffmpeg.exe: extra cold H.264 fixture not run.",flush=True)
                if crate=="shell" and full:
                    # OpenCV is only needed for the independent scanner. A venv
                    # used for WebRTC need not also contain numpy/OpenCV.
                    qrpython=Path(os.environ.get("STARLY_QA_SCANNER",getattr(sys,"_base_executable",sys.executable)))
                    selected["PATH"]=str(qrpython.parent)+os.pathsep+env["PATH"]
                    extra=["--features","interop"]
                run(selected,"cargo","test","--locked","--offline","-q","-j1",
                    "--manifest-path",manifest,*extra,"--",*selection)
        run(env,"cargo","build","--locked","--offline","-q","-j1","--manifest-path",
            QA/"Cargo.toml","--features","reader,wire,pipe,harness" if full else "reader,wire,pipe",
            *(["--release"] if release else []))
        exe=target/("release" if release else "debug")/"starly-acceptance.exe"
        assert exe.is_file()
        env.update(APPDATA=tmp,LOCALAPPDATA=tmp,CODEX_HOME=tmp,USERPROFILE=tmp,HOME=tmp)
        def check(test,*params):
            run(env,sys.executable,QA/("test_"+test+".py"),*params)
        check("legacy","--probe",exe)
        check("compare",exe)
        check("reader",exe,"--deep","--rounds",str(repeat))
        check("proxy",exe)
        if full: check("harness","--probe",exe)
        for turn in range(max(repeat,2 if full else 1)):
            options=["--media"] if full else []
            if turn%2==0: options.append("--phone")
            check("wire",exe,*options)
        if archive:
            run(env,sys.executable,QA/"check_bundle.py",folder,archive)
            check("diagnostics",folder,archive)
            check("questions",exe,folder/"StarlyQuestion.exe")
            check("channel",folder/"starly_channel.exe")

if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--release",action="store_true")
    cli.add_argument("--core-only",action="store_true")
    cli.add_argument("--units",action="store_true")
    cli.add_argument("--repeat",type=int,choices=range(1,11),default=3)
    cli.add_argument("--archive",type=Path)
    cli.add_argument("--folder",type=Path)
    cli.add_argument("--target",type=Path,default=PC/"build-rust-qa")
    args=cli.parse_args()
    if bool(args.folder)!=bool(args.archive):
        cli.error("folder and archive must be supplied together")
    main(args.target.resolve(),args.release,args.repeat,not args.core_only,args.units,args.archive,args.folder)
