"""Reader test client and immutable SQLite fixtures, not a runtime component."""
from __future__ import annotations
import argparse
import hashlib
import math
import json
import os
from pathlib import Path
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import closing

sys.dont_write_bytecode = True
from test_legacy import THREAD,isolated
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"offline_core"))
from bench import appended

def setup(base,count):
    folder=base/"sessions"/"2026"/"11"/"29"
    folder.mkdir(parents=True)
    path=folder/("rollout-2026-11-29T08-20-10-"+THREAD+".jsonl")
    with path.open("xb") as out:
        for i in range(count):
            out.write(appended(i,8192))
    db=base/"state_11.sqlite"
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("create table threads(id text primary key, cwd text, updated_at integer, archived integer, title text, source text, rollout_path text)")
        for suffix,archived,source in [('f',0,'vscode'),('a',1,'cli'),('d',0,'subagent')]:
            con.execute("insert into threads values(?,?,?,?,?,?,?)",
                (THREAD[:-1]+suffix, str(base/"中文 测试工作区"), int(time.time()),archived,'测试·'+suffix,source,
                    str(path) if suffix=='f' else ''))
    return path,db

def check(pages,count):
    unique=set()
    for i,pg in enumerate(pages):
        expected=[]
        for n in range(2*count-(i+1)*15,2*count-i*15):
            expected.append(('a' if n%2 else 'u')+str(n//2))
        if pg["ids"]!=expected:
            raise AssertionError(("content-page",i,len(pg["ids"]),pg["ids"][:2],expected[:2]))
        for row in pg["ids"]:
            assert row not in unique
            unique.add(row)
        if i+1 < len(pages): assert pg["hasMore"] is True
    return len(unique)

def test(exe,iterations,deep):
    count,width=(5500,121) if deep else (48,6)
    results=[]
    with tempfile.TemporaryDirectory(prefix='starly-qa-') as tmp:
        base=Path(tmp)
        isolated(base)
        log,db=setup(base,count)
        def mark(p):
            with p.open("rb") as f:
                return (p.stat().st_mtime_ns,hashlib.file_digest(f,"sha256").hexdigest())
        before=[mark(log),mark(db)]
        for _ in range(iterations):
            cmd=subprocess.run([str(exe),'reader',str(width)],cwd=base,
                capture_output=True,timeout=90,creationflags=subprocess.CREATE_NO_WINDOW)
            if cmd.returncode:
                # Fixture run; never forward the raw stream from any actual Codex process.
                print("assertion:",cmd.stderr.decode("utf8","replace")[:440])
                raise RuntimeError("reader failed")
            result=json.loads(cmd.stdout)
            assert len(result['pages'])==width
            assert check(result["pages"],count)==15*width==result["count"]
            results.append(result["pages"])
        assert before==[mark(log),mark(db)]
        times=sorted(p['micros']/1000 for batch in results for p in batch[1:])
        initial=results[-1][0]
        final=results[-1][-1]
        extra=final['scan']-initial['scan']
        assert 0<initial['scan']<=log.stat().st_size and extra==0,(initial['scan'],extra)
        print(json.dumps({"fileBytes":log.stat().st_size,"readOnly":True,
            "indexAtFirstPage":initial['scan'],"historyRescan":extra,
            "decodedBytes":final['decode'],
            "trials":len(results),"uniqueTextsPerTrial":15*width,
            "openMs":statistics.median(batch[0]['micros']/1000 for batch in results),
            "history":len(times),"historyMs":statistics.median(times),
            "p95Ms":times[math.ceil(.95*len(times))-1]}))
if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("probe",type=Path)
    parser.add_argument("--rounds",type=int,default=1,choices=range(1,11))
    parser.add_argument("--deep",action="store_true")
    args=parser.parse_args()
    if sys.platform!="win32" or not __debug__: raise SystemExit("requires Windows, assertions enabled")
    test(args.probe.resolve(strict=True),args.rounds,args.deep)
