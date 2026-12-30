"""Use production assertions plus generated differential tests in one private folder."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import random
import tempfile
import unittest

from adapter import Core,Reference,check_same,isolated,packed,THREAD
from replay import NativeReplay,ReferenceReplay,NOW


def run_suite(root,code,dll):
    from pc.test_dsh_timeline import TimelineTurnMetadataTests
    class Comparison(TimelineTurnMetadataTests):
        pages=0
        def read_records(self,records,before="",limit=100,*,text_history=False):
            # A newly generated unrelated history is NOT a log append.
            # Reusing a growing file with the same inode would make the real
            # persistent index resume at offsets from the previous test.
            directory=Path(tempfile.mkdtemp(dir=root))
            path=directory/"snapshot.jsonl"
            path.write_bytes(b"".join(json.dumps(r).encode()+b"\r\n" for r in records))
            ref=Reference(path,code)
            core=Core(dll,path,code)
            try:
                expected=ref.page(before,limit,text_history)
                value=core.page(before,limit,text_history)
                check_same(expected,value)
                Comparison.pages+=1
                return value
            finally:
                core.close()
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(Comparison)
    result=unittest.TextTestRunner(verbosity=1).run(suite)
    if not result.wasSuccessful():
        raise AssertionError("existing timeline assertions failed")
    print("timeline",result.testsRun,"incl. paired page reads",Comparison.pages)


def appends(path,code,dll):
    path.write_bytes(b"")
    ref=Reference(path,code)
    core=Core(dll,path,code)
    count=0
    def compare():
        nonlocal count
        check_same(ref.page(),core.page(),f"append{count}")
        check_same(ref.index(),core.run("index"),f"append{count}:offsets")
        count+=1
    def append(data):
        with path.open("ab") as w:
            w.write(data)
        compare()
    try:
        compare()
        append(b'bad {task_started}\nnull\n')
        append(b'{"timestamp":"2026-11-01T02:13:01Z","type":"event_msg","payload":{"type":"task_started","turn_id":"t"}}\n')
        append(b'{"type":"turn_context","payload":{"model":"test","sandbox_policy":{"type":"read_only"}}}\n')
        msg=packed({"timestamp":"2026-12-19T12:13:14.567Z","type":"response_item",
                    "payload":{"type":"message","role":"assistant",
                    "content":[{"type":"output_text","text":"A📎汉字"}]}})
        k=msg.index("📎".encode())
        append(msg[:k])
        for b in msg[k:]:
            append(bytes([b]))
        append(b"\r\n")
        append(b'{"type":"event_msg","payload":{"type":"turn_aborted","turn_id":"t"}}')
        check_same(ref.page("stale"),core.page("stale"))
        path.write_bytes(msg)
        compare()
        path.write_bytes(msg.replace(b"A",b"B"))
        os.utime(path,(NOW,NOW))
        compare()
        replacement=path.with_suffix(".part")
        replacement.write_bytes(msg)
        os.utime(replacement,(NOW,NOW))
        replacement.replace(path)
        compare()
        for i in range(70):
            append(b"\n"+packed({"timestamp":"2026-09-10T01:02:03Z","type":"response_item",
                  "payload":{"type":"function_call","call_id":str(i),"name":"shell"}})+b"\n")
        print("incremental pages and offsets",count)
    finally:
        core.close()


def stream(path,code,dll):
    core=Core(dll,path,code)
    ref,live=ReferenceReplay(code),NativeReplay(core)
    count=0
    def event(method,**params):
        return {"method":method,"now":NOW+count//5,"params":{"threadId":THREAD,"turnId":"a",**params}}
    def send(*events):
        nonlocal count
        check_same(ref.flush(events,True),live.flush(events,True),f"frame{count}")
        count+=1
    try:
        send(event("turn/started"))
        send(event("thread/status/changed",turnId="",status={"type":"idle"}))
        send(event("turn/plan/updated",turnId="old",plan=[{"step":"old","status":"inProgress"}]))
        send(event("turn/completed",turn={"id":"old","status":"completed"}))
        send(event("turn/plan/updated",plan=[{"step":"准备","status":"inProgress"}]))
        send(event("item/started",item={"id":"action","type":"fileChange","changes":[{"path":"a.txt"}]}))
        send(event("item/completed",item={"id":"action","type":"fileChange",
                                          "changes":[{"path":"a.txt"}],"status":"failed"}))
        delta="item/agentMessage/delta"
        send(event(delta,itemId="1",delta="a",phase="commentary"),event(delta,itemId="2",delta="b"))
        send(event(delta,itemId="1",delta="🎨"),event(delta,itemId="1",delta="🎨"))
        send(event("item/completed",item={"id":"1","type":"agentMessage","text":"最终文字"}))
        send(event(delta,itemId="1",delta="late"),event(delta,itemId="1",delta="duplicate"))
        send(event("item/started",item={"id":"1","type":"agentMessage","text":"late"}))
        send(event("item/completed",item={"id":"1","type":"agentMessage","text":"最终文字"}))
        send(event("turn/completed",turn={"id":"a","status":"interrupted"}))
        send(event("thread/status/changed",status={"type":"idle"}))
        send(event("turn/started",turnId="b"))
        send(event("turn/started"))
        send(event("item/started",item={"id":"action2","type":"commandExecution"}))
        send(event("item/completed",item={"id":"unknown","type":"fileChange","changes":[]}))
        send(event("item/completed",item={"id":"action","type":"fileChange","changes":[]}))
        send(event("turn/completed",turn={"id":"a","status":"completed"}))
        for i in range(112):
            send(event(delta,itemId=f"item-{i}",turnId="b",delta="甲"))
        send(event(delta,itemId="item-1",turnId="b",delta="已淘汰的 ID"))
        send(event("turn/completed",turn={"id":"b","status":"failed"}))
        send()
        try:
            live.flush([event("turn/started"),event(delta,itemId="x",threadId="different",delta="z")])
        except RuntimeError as ex:
            if "mixed streams" not in str(ex):raise
        else:raise AssertionError("wrong stream accepted")
        send()
        print("stream snapshots",count)
    finally:
        core.close()

def random_joins(path,code,dll):
    core=Core(dll,path,code)
    rng=random.Random(1208)
    try:
        for i in range(500):
            def row(j):
                return {"id":rng.choice([f"n-{j}",f"{j:024x}"]),"timestamp":12+j,
                        "text":rng.choice(["重复","好","附件"]),"turnId":rng.choice(["","t"]),
                        "role":rng.choice(["assistant","activity","user"]),"images":[],
                        "resources":[],"activityStatus":rng.choice(["running","failed","completed"])}
            group=[row(j) for j in range(15)]
            history={"messages":group,"hasMoreBefore":True,"historyCursor":"rollout:test"}
            live=[]
            for j,m in enumerate(group):
                if rng.random()<.3:continue
                entry=dict(m)
                if rng.random()<.4:
                    entry["id"]=f"x{j}"
                    if rng.random()<.6:entry["aliases"]=[m["id"]]
                if rng.random()<.4:entry["turnId"]="t"
                if m["role"]=="assistant":entry["phase"]="final_answer"
                if m["role"]=="activity":entry.update(activityStatus="failed",activityDetailVersion=1)
                live.append(entry)
            live.insert(rng.randrange(len(live)+1),row(16))
            native={"messages":live,"id":THREAD}
            expected=code.CodexAppServerClient._merge_native_timeline(native,history)
            check_same(expected,core.run("merge",native=native,local=history),f"join{i}")
        print("generated timeline joins",i+1)
        for outcome in ("completed", "failed", "interrupted"):
            row = {"id":"answer","role":"assistant","turnId":"t","turnState":outcome,"text":"final"}
            history = {"messages":[row],"hasMoreBefore":False}
            native = {"messages":[dict(row,turnState="active",text="final plus discarded draft")]}
            for left, right in ((native, history), (history, native)):
                expected = code.CodexAppServerClient._merge_native_timeline(left,right)
                assert expected["messages"][0]["text"] == "final"
                check_same(expected,core.run("merge",native=left,local=right),"terminal-"+outcome)
        print("terminal draft checks",6)
    finally:
        core.close()


def attachment_changes(path,code,dll):
    """Only the generated fixture may resolve. No real user's files."""
    folder=Path(tempfile.mkdtemp(dir=path.parent))
    path=folder/"snapshot.jsonl"
    sample=folder/"offline.txt"
    original=code._local_path
    code._local_path=lambda p: sample if p==sample.as_posix() and sample.is_file() else None
    source="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/w8AAgMBApnlxhEAAAAASUVORK5CYII="
    parts=[{"type":"text","text":"private-output"},
           {"type":"image","image_url":source},{"type":"input_image","imageUrl":source}]
    def encode(kind,**payload):
        return packed({"type":"response_item","timestamp":"2026-12-04T02:03:04.890Z",
                       "payload":{"type":kind,"turn_id":"turn",**payload}})+b"\r\n"
    rows=[encode("task_started"),
          encode("message",role="user",content=[{"type":"input_text","text":"📷\n两张图\n测试"},
                 {"type":"input_image","image_url":source},{"type":"input_image","url":source}]),
          encode("function_call_output",call_id="two",output=parts),
          encode("message",role="assistant",content=[{"type":"output_text",
                 "text":f"🙂 [查看附件]({sample.as_posix()}) [网页](https://example.invalid/)"}]),
          encode("task_complete")]
    path.write_bytes(b"".join(rows))
    ref=Reference(path,code)
    core=Core(dll,path,code)
    try:
        for content in (b"",b"abc",b"new file",b""):
            if content:
                sample.write_bytes(content)
            elif sample.exists():
                sample.unlink()
            page=core.page()
            check_same(ref.page(),page,"attachments")
            prompt,view,reply=page["messages"]
            if len(prompt["images"])!=2 or [r["imageIndex"] for r in view["resources"]]!=[1,2]:
                raise AssertionError("missing or misplaced images")
            resource=reply["resources"][0]
            if resource.get("size",0)!=len(content) or bool(resource.get("localPath"))!=bool(content):
                raise AssertionError("stale resource")
            if "private-output" in json.dumps(page):
                raise AssertionError("unredacted tool data")
        print("attachments and local file changes",4)
    finally:
        core.close()
        code._local_path=original


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--dll",type=Path,required=True)
    dll=ap.parse_args().dll
    with tempfile.TemporaryDirectory(prefix="starly-detached-regression-") as folder:
        root=Path(folder)
        code=isolated(root)
        tempfile.tempdir=str(root)
        run_suite(root,code,dll)
        for case in (appends,stream,random_joins,attachment_changes):
            case(root/"snapshot.jsonl",code,dll)
