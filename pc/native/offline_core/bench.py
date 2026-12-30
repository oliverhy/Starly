"""Serial differential offline benchmark. Writes sanitized results only if all checks pass."""
from __future__ import annotations
import argparse
import copy
import ctypes as c
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

from adapter import (Core, Reference, activity_sidecar, isolated, signature, THREAD, REPO, HERE, packed)
from fixtures import MIB, stamp, digest
from replay import ReferenceReplay, NativeReplay, frames, live_view
from verify import setup


class Counters(c.Structure):
    _fields_ = [("cb", c.c_uint32), ("faults", c.c_uint32)] + [
        (name, c.c_size_t) for name in (
            "peak", "current", "peak_paged", "paged", "peak_nonpaged", "nonpaged",
            "pagefile", "peak_pagefile", "private")]


def memory():
    api = c.WinDLL("psapi").GetProcessMemoryInfo
    api.restype = c.c_int
    api.argtypes = [c.c_void_p, c.POINTER(Counters), c.c_uint32]
    counters = Counters()
    counters.cb = c.sizeof(counters)
    if not api(c.c_void_p(-1), c.byref(counters), counters.cb):
        raise RuntimeError("memory counter unavailable")
    return [round(x/MIB, 3) for x in (counters.peak, counters.current, counters.private)]


def same_cache_control():
    """Fourth arm: isolate the row-count change from a language change.
    Same RolloutWindow.remember as production except 1536 vs 768 rows.
    Only in the disposable worker; the 2 MiB and per-row caps are unchanged.
    """
    from pc.rollout_window import RolloutWindow
    def remember(self, offset, row):
        cost = len(json.dumps(row, ensure_ascii=False, default=str).encode("utf-8", "replace"))
        if cost > 512 * 1024:
            return
        self.rows[offset] = (copy.deepcopy(row), cost)
        self.weight += cost
        while len(self.rows) > 1536 or self.weight > 2 * MIB:
            _, (_, removed) = self.rows.popitem(last=False)
            self.weight -= removed
    RolloutWindow.remember = remember


def measure(fn, calls=1):
    start_cpu = time.process_time_ns()
    start = time.perf_counter_ns()
    for _ in range(calls):
        value = fn()
    elapsed = time.perf_counter_ns() - start
    cpu = time.process_time_ns() - start_cpu
    return value, [round(x / 1e6 / calls, 6) for x in (elapsed, cpu)]


def appended(i, text_size=1024):
    stamp = "2026-11-29T08:20:10.123Z"
    def record(kind, **data):
        return packed({"type":"event_msg" if kind.startswith("task") else "response_item",
                       "timestamp":stamp,"payload":{"type":kind,"turn_id":f"turn{i}",**data}})+b"\n"
    return b"".join([record("task_started"),
        record("message",role="user",id=f"u{i}",content=[{"type":"input_text","text":f"测试{i}"}]),
        record("function_call",name="exec_command",call_id=f"cmd{i}"),
        record("function_call_output",call_id=f"cmd{i}",exit_code=0,output="x"*text_size),
        record("message",role="assistant",id=f"a{i}",phase="final_answer",
               content=[{"type":"output_text","text":f"已完成{i}"}]),
        record("task_complete")])


def run_tail(args,code,metrics,checks):
    # A new history, never the source or the closed snapshot.
    path=args.scratch/"snapshot.jsonl"
    with path.open("xb") as writer:
        for i in range(400):
            writer.write(appended(i))
    engine = Core(args.dll,path,code) if args.engine=="rust" else Reference(path,code)
    try:
        engine.page()
        totals=[]
        for i in range(args.warm*3):
            with path.open("ab") as w:
                w.write(appended(400+i, 128*1024))
            end,tm=measure(engine.refresh)
            if end!=path.stat().st_size:
                raise AssertionError("bad tail offset")
            metrics.setdefault("append_128k",[]).append(tm)
            with path.open("ab") as w:
                w.write(appended(400+args.warm*3+i, 8192))
            os.utime(path,(1789900000+i,1789900000+i))
            page,tm=measure(engine.page)
            metrics.setdefault("append_and_read_8k",[]).append(tm)
            totals.append(signature(page))
        checks["append"]=signature(totals)
        checks["append_index"]=signature(engine.run("index") if args.engine=="rust" else engine.index())
    finally:
        engine.close()


def worker(args):
    root=args.scratch.resolve(strict=True)
    path=args.history.resolve(strict=True)
    if root.parent!=path.parent or path.name!="snapshot.jsonl":
        raise ValueError("worker must receive a detached snapshot")
    code=isolated(root)
    if args.engine=="cache":
        same_cache_control()
    before=memory()
    rust=args.engine=="rust"
    engine=Core(args.dll,path,code) if rust else Reference(path,code,args.engine=="python")
    metrics,checks={},{}
    def timed(key,f,count=1):
        obj,tm=measure(f,count)
        metrics.setdefault(key,[]).append(tm)
        return obj
    def page_sign(page):
        return signature([page,activity_sidecar(code,page)])
    try:
        latest=timed("first_page",engine.page)
        peak=memory()
        if latest["status"]!="idle" or not latest["messages"]:
            raise RuntimeError("unexpected fixture")
        if not code._rollout_history_index_path().with_suffix(".sqlite3").is_file():
            raise RuntimeError("checkpoint missing")
        checks.update(latest=page_sign(latest),offsets=signature(engine.run("index") if rust else engine.index()))
        cursor=(latest["historyCursor"] or latest.get("contextCursor","")).removeprefix("rollout:")
        if cursor:
            checks["older"]=page_sign(timed("first_older",lambda:engine.page(cursor)))
        for _ in range(1 if args.engine=="python" else args.warm):
            if page_sign(timed("warm_latest",engine.page))!=checks["latest"]:
                raise RuntimeError("unstable warm page")
            if cursor:
                older=timed("warm_older",lambda:engine.page(cursor))
                value=page_sign(older)
                if value!=checks.setdefault("older",value):
                    raise RuntimeError("unstable older page")
        if args.engine in ("hybrid","rust"):
            live=live_view(latest)
            def merge():
                if rust:return engine.run("merge",native=live,local=latest)
                return code.CodexAppServerClient._merge_native_timeline(live,latest)
            for _ in range(args.warm):
                checks["merge"]=signature(timed("merge",merge,5))
            batches=list(frames(latest))
            for name,seed in (("stream_485",None),("stream_loaded_485",latest)):
                for _ in range(args.warm):
                    replay=NativeReplay(engine,seed) if rust else ReferenceReplay(code,seed)
                    def play():
                        return [replay.flush(batch) for batch in batches]
                    values=timed(name,play)
                    result=signature(values)
                    if result!=checks.setdefault(name,result):
                        raise RuntimeError("unstable stream")
            def both():
                if rust:
                    return engine.page(merge=True)
                native=replay.client.cached_native_detail(THREAD)
                return code.CodexAppServerClient._merge_native_timeline(native,engine.page())
            for _ in range(args.warm):
                checks["loaded_read_merge"]=signature(timed("loaded_read_merge",both))
    finally:
        engine.close()
    if args.engine in ("hybrid","rust"):
        run_tail(args,code,metrics,checks)
    print(json.dumps({"timings":metrics,"checks":checks,"first_mem":peak,"initial_mem":before,
                      "peak_all":memory()[0],"older_kind":"history" if latest["historyCursor"] else
                      ("context" if cursor else "none"),"rows":len(latest["messages"])}))

def summary(samples):
    data={}
    for case in sorted({k for x in samples for k in x["timings"]}):
        times=[p for x in samples for p in x["timings"].get(case,[])]
        data[case]={"n":len(times),"p50":round(statistics.median(p[0] for p in times),4),
                    "p95":round(sorted(p[0] for p in times)[math.ceil(len(times)*.95)-1],4),
                    "cpu_mean":round(statistics.mean(p[1] for p in times),4)}
    data["first_peak_mib"]=statistics.median(x["first_mem"][0] for x in samples)
    return data


def child(args,root,path,engine,k):
    job=root/f"{engine}-{k}"
    job.mkdir()
    command=[sys.executable,"-B",__file__,"--dll",str(args.dll.resolve()),"--worker",
             "--engine",engine,"--scratch",str(job),"--history",str(path),"--warm",str(args.warm)]
    run=subprocess.run(command,capture_output=True,timeout=480,
        creationflags=subprocess.BELOW_NORMAL_PRIORITY_CLASS|subprocess.CREATE_NO_WINDOW)
    if run.returncode:
        raise RuntimeError("offline worker failed: "+run.stderr.decode("utf-8","replace")[-1200:])
    return json.loads(run.stdout)

def bench(args):
    with tempfile.TemporaryDirectory(prefix="starly-detached-compare-") as tmp:
        root=Path(tmp)
        path,source,before,sha=setup(root,args.fixture)
        runs={"hybrid":[],"rust":[],"python":[],"cache":[]}
        checks={}
        for k in range(args.trials):
            order=["hybrid","rust"] if k%2==0 else ["rust","hybrid"]
            if k<args.python_trials:
                order.insert(k%3,"python")
            if k<args.cache_trials:
                order.insert((k+1)%3,"cache")
            for engine in order:
                sample=child(args,root,path,engine,k)
                for name,value in sample["checks"].items():
                    if value!=checks.setdefault(name,value):
                        raise AssertionError(f"{engine} mismatch in {name}")
                runs[engine].append(sample)
                print(engine,k+1,"first page ms",sample["timings"]["first_page"][0][0],flush=True)
        if stamp(source)!=before or digest(path,path.stat().st_size)!=sha:
            raise RuntimeError("changed source or snapshot; ignore run")
        result={"fixture":sha[:12],"size":path.stat().st_size,"python":sys.version.split()[0],
                "trials":args.trials,"warm":args.warm,"reference":{},
                "summary":{name:summary(rows) for name,rows in runs.items() if rows},"samples":runs}
        for item in ["pc/codex_client.py","pc/rollout_window.py","pc/starly_bridge.py",
                     "pc/native/rollout_index/target/release/starly_rollout_index.dll"]:
            p=REPO/item
            result["reference"][p.name]=digest(p,p.stat().st_size)[:16]
        result["candidate"]=digest(args.dll,args.dll.stat().st_size)[:16]
        result["source_unchanged"]=True
        print(json.dumps(result["summary"]),flush=True)
    if args.report:
        folder=HERE/"results"
        folder.mkdir(exist_ok=True)
        if not args.report.replace("-","").isalnum():
            raise ValueError("expected simple report label")
        (folder/(args.report+".json")).write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--dll",type=Path,required=True)
    ap.add_argument("--fixture")
    ap.add_argument("--worker",action="store_true")
    ap.add_argument("--scratch",type=Path)
    ap.add_argument("--history",type=Path)
    ap.add_argument("--engine",choices=["hybrid","python","rust","cache"])
    ap.add_argument("--warm",type=int,default=5)
    ap.add_argument("--trials",type=int,default=6)
    ap.add_argument("--python-trials",type=int,default=1)
    ap.add_argument("--cache-trials",type=int,default=0)
    ap.add_argument("--report")
    args=ap.parse_args()
    if args.worker:
        worker(args)
    else:
        bench(args)


if __name__=="__main__":
    main()
