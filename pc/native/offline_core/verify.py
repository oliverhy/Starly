"""Field-for-field comparison on detached snapshots, never log their contents."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import tempfile
from adapter import (Core, Reference, check_same, activity_sidecar, isolated,
                     signature, THREAD)
from fixtures import snapshot, stamp, digest
from replay import NativeReplay, ReferenceReplay, frames, live_view


def compare_pages(code, path, dll, pages):
    ref = Reference(path,code)
    native = Core(dll,path,code)
    # Separate public action caches. Compare both the page and the detailed
    # data behind each disclosure arrow before any other page is read.
    from pc.activity_details import ActivityDetailCache
    stores = [ActivityDetailCache(),ActivityDetailCache()]
    totals = {"pages":0,"rows":0,"bodies":0,"activities":0,"attachments":0,"details":0}
    def check(before="", limit=15, text=True, include=False):
        values=[]
        for engine,cache in zip((ref,native),stores):
            code.activity_details = cache
            page=engine.page(before,limit,text,include)
            values.append((page,activity_sidecar(code,page)))
        (page,side),(new,other)=values
        check_same(page,new,f"page{totals['pages']}")
        check_same(side,other,"activity")
        totals["pages"]+=1
        totals["details"]+=len(side)
        for msg in page["messages"]:
            totals["rows"]+=1
            totals["bodies"]+=int(code._has_history_text(msg))
            totals["activities"]+=int(msg.get("role")=="activity")
            totals["attachments"]+=len(msg.get("images",[]))+len(msg.get("resources",[]))
        return page
    try:
        recent=check()
        check_same(ref.index(),native.run("index"),"index")
        totals["indexed"] = len(ref.index()["offsets"]["detailOffsets"])
        if recent.get("status")!="idle":
            raise RuntimeError("expected completed task")
        check()
        cursor=recent["historyCursor"]
        seen=set()
        for _ in range(pages):
            if not cursor:break
            if cursor in seen:raise RuntimeError("cursor did not advance")
            seen.add(cursor)
            older=check(cursor.removeprefix("rollout:"))
            cursor=older["historyCursor"]
        totals["older_pages"]=len(seen)
        if recent.get("contextCursor"):
            check(recent["contextCursor"].partition(":")[2])
        check(limit=5,text=False)
        check(limit=1)
        live=live_view(recent)
        check_same(code.CodexAppServerClient._merge_native_timeline(live,recent),
                   native.run("merge",native=live,local=recent),"merge")
        check_same(code.CodexAppServerClient._merge_native_timeline(live,recent),
                   native.page(merge=True,live=live),"fused_read_merge")
        totals.update(frames=0,events=0)
        for seed in (None, recent):
            py,rust=ReferenceReplay(code,seed),NativeReplay(native,seed)
            for batch in frames(recent):
                check_same(py.flush(batch,True),rust.flush(batch,True),f"stream{totals['frames']}")
                totals["frames"]+=1
                totals["events"]+=len(batch)
            check_same(code.CodexAppServerClient._merge_native_timeline(
                py.client.cached_native_detail(THREAD),recent),native.page(merge=True),"resident_merge")
        totals.update(policy_calls=native.callbacks,first_page_hash=signature(recent)[:12])
        return totals
    finally:
        native.close()


def setup(root,src):
    path=root/"snapshot.jsonl"
    mode=src.split(":")
    file,original,sha=snapshot(mode[0],path,int(mode[1]) if len(mode)>1 else None)
    return path,file,original,sha


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--dll",type=Path,required=True)
    ap.add_argument("--fixture",required=True)
    ap.add_argument("--pages",type=int,default=5)
    args=ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="starly-detached-check-") as temp:
        root=Path(temp)
        path,source,before,sha=setup(root,args.fixture)
        code=isolated(root)
        results=compare_pages(code,path,args.dll,args.pages)
        if before!=stamp(source) or digest(path,path.stat().st_size)!=sha:
            raise RuntimeError("source changed during check")
        result={"fixture":sha[:12],"bytes":path.stat().st_size,
                "dll":digest(args.dll,args.dll.stat().st_size)[:16],**results}
        print(json.dumps(result))


if __name__=="__main__":
    main()
