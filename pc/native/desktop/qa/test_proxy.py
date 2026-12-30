"""Run self-hosted proxy simulation on a process boundary. No installed Codex."""
import json
from pathlib import Path
import subprocess
import sys
import shutil
import hashlib
import tempfile
sys.dont_write_bytecode=True
from test_legacy import isolated

def test(exe,mode):
    assert exe.name=="starly-acceptance.exe" and exe.is_absolute() and exe.is_file()
    assert mode in ("pipe-ok","pipe-lost")
    with tempfile.TemporaryDirectory(prefix='starly-qa-') as tmp:
        isolated(Path(tmp))
        # Endpoint::command only accepts a local binary named codex.exe. Use
        # the disposable probe itself, never PATH, a daemon or the user's CLI.
        fixture=Path(tmp).resolve()/"codex.exe"
        with exe.open("rb") as source,fixture.open("xb") as out:
            shutil.copyfileobj(source,out)
        with exe.open("rb") as a,fixture.open("rb") as b:
            assert hashlib.file_digest(a,"sha256").digest()==hashlib.file_digest(b,"sha256").digest()
        p=subprocess.run([str(fixture),mode],cwd=tmp,capture_output=True,timeout=38,
            creationflags=subprocess.CREATE_NO_WINDOW)
        if p.returncode:
            print(p.stderr.decode('utf8','replace')[:680])
            raise AssertionError(mode)
        reply=json.loads(p.stdout)
        assert reply["submitted"]==1 and reply["droppedAck"]==(mode=="pipe-lost")
        assert reply["started"]==int(not reply["droppedAck"])
        assert reply["connected"]>=1
        print(json.dumps(reply))

if __name__=="__main__":
    if sys.platform!="win32" or not __debug__: raise SystemExit("requires Windows, assertions enabled")
    exe=Path(sys.argv[1]).resolve(strict=True)
    for code in ("pipe-ok","pipe-lost"): test(exe,code)
