"""Cross-build deep history parity + Windows process I/O (includes pipes)."""
from contextlib import ExitStack
from pathlib import Path
import ctypes as C
from ctypes import wintypes as W
import json
import statistics
import subprocess
import sys
import tempfile

from check_node import EXE,appended,pack

kernel=C.WinDLL("kernel32",use_last_error=True)
kernel.GetProcessIoCounters.argtypes=(W.HANDLE,C.POINTER(C.c_ulonglong))
kernel.GetProcessIoCounters.restype=W.BOOL
def io(p):
    counters=(C.c_ulonglong*6)()
    if not kernel.GetProcessIoCounters(int(p._handle),counters):
        raise C.WinError(C.get_last_error())
    return tuple(counters)

def delta(before,after):
    vals=[a-b for a,b in zip(after,before)]
    return dict(read_ops=vals[0],write_ops=vals[1],read_bytes=vals[3],write_bytes=vals[4])

def send(p,**kw):
    p.stdin.write((pack(dict(op="page",textHistory=True,**kw))+"\n").encode())
    p.stdin.flush()
    row=json.loads(p.stdout.readline())
    assert "result" in row,row.get("error")
    result=row["result"]
    return row["us"],(result["page"],result["details"])

def check(root):
    path=root/"snapshot.jsonl"
    with path.open("xb") as f:
        for i in range(5500):
            f.write(appended(i, 90000 if i%159==0 else 8192))
    with ExitStack() as stack:
        nodes=[]
        for binary in [Path(sys.argv[2]).resolve(),EXE]:
            assert binary.name=="StarlyBridgeLab.exe"
            p=stack.enter_context(subprocess.Popen([str(binary),"--batch",str(path)],cwd=root,
                                        stdin=subprocess.PIPE,stdout=subprocess.PIPE))
            assert json.loads(p.stdout.readline())=={"ready":True}
            nodes.append(p)

        def pair(**kw):
            (us,a),(other,b)=[send(p,**kw) for p in nodes]
            assert a==b,("page mismatch",kw)
            return a[0],[us,other]
        last,_=pair(limit=15)
        cursor=last["historyCursor"]
        start=list(map(io,nodes))
        times=[[],[]]
        for page in range(120):
            last,t=pair(before=cursor.removeprefix("rollout:"),limit=15)
            assert not last["historyCursorStale"]
            assert sum(r["role"] in ("user","assistant") for r in last["messages"])==15
            cursor=last["historyCursor"]
            for series,n in zip(times,t): series.append(n)
        for tag,p,b,rows in zip(("previous","candidate"),nodes,start,times):
            print(tag,delta(b,io(p)), "median_us",statistics.median(rows),
                  "last_20_med_us",statistics.median(rows[-20:]),"max_us",max(rows))
        with path.open("ab") as f:
            f.write(appended(5500)+b'{"payload":{"type":"task_')
        pair(before=cursor.removeprefix("rollout:"),limit=15)
        with path.open("ab") as f:
            f.write(b'started","turn_id":"open"}}\n')
        pair(limit=7)
        pair(before="not-a-row",limit=7)
        path.write_bytes(b"".join(appended(i) for i in range(20)))
        pair(before=cursor.removeprefix("rollout:"),limit=15)
        assert pair(limit=15)[0]["messages"][-1]["id"]=="a19"
        print("PASS 120 pages incl. large gaps, append, partial record, missing cursor and rewrite")

if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="starly-parity-") as d:
        check(Path(d))
