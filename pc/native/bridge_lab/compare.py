"""Fresh, low priority, disposable Windows processes. Never launch StarlyBridge.exe."""
from __future__ import annotations
import argparse
import ctypes as c
import json
import os
import socket
import statistics as stats
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/"offline_core"))
from adapter import Reference, isolated, packed, signature
from bench import appended
from replay import ReferenceReplay,frames
from check_question import isolated as env, identify, sign, answer_reason, encode

DWORD=c.c_uint32
SIZE=c.c_size_t
WIDE=c.c_ulonglong
class Limits(c.Structure):
    _fields_=[("times",WIDE*2),("flags",DWORD),("minimum",SIZE),("maximum",SIZE),
              ("processes",DWORD),("affinity",SIZE),("priority",DWORD),("schedule",DWORD)]
class Extended(c.Structure):
    _fields_=[("limits",Limits),("io",WIDE*6),("processLimit",SIZE),("jobLimit",SIZE),
              ("processPeak",SIZE),("jobPeak",SIZE)]
class Cpu(c.Structure):
    _fields_=[("user",WIDE),("system",WIDE),("period",WIDE*2),("faults",DWORD),
              ("total",DWORD),("active",DWORD),("terminated",DWORD)]
class Job:
    """Count the frozen Python bootloader and its child, not just one pid."""
    def __init__(self):
        self.api=c.WinDLL("kernel32",use_last_error=True)
        self.api.CreateJobObjectW.restype=c.c_void_p
        self.h=c.c_void_p(self.api.CreateJobObjectW(None,None))
        if not self.h: raise c.WinError(c.get_last_error())
    def add(self,proc):
        if not self.api.AssignProcessToJobObject(self.h,c.c_void_p(int(proc._handle))):
            raise c.WinError(c.get_last_error())
    def read(self):
        cpu,peak=Cpu(),Extended()
        for kind,obj in ((1,cpu),(9,peak)):
            if not self.api.QueryInformationJobObject(self.h,kind,c.byref(obj),c.sizeof(obj),None):
                raise c.WinError(c.get_last_error())
        return {"cpu_ms":(cpu.user+cpu.system)/10000,"peak_commit_mb":peak.jobPeak/1e6,"processes":cpu.total}
    def close(self):
        self.api.CloseHandle(self.h)

def med(records):
    return {key:round(stats.median(row[key] for row in records),4) for key in records[0]}

def question(exe,base):
    key=os.urandom(32)
    event={"session_id":"test","turn_id":"turn","tool_use_id":"call","tool_name":"request_user_input_async",
           "hook_event_name":"PreToolUse","tool_input":{"questions":[{"title":"选择颜色","options":["蓝","绿"]}]}}
    form=identify(event)
    assert exe.name=="StarlyQuestion.exe" and exe.is_file()
    with tempfile.TemporaryDirectory(dir=base) as temp,socket.socket() as srv:
        folder=Path(temp)
        srv.bind(("127.0.0.1",0))
        srv.listen()
        srv.settimeout(10)
        endpoint=folder/"StarlyBridge"/"phone-question.json"
        endpoint.parent.mkdir()
        endpoint.write_bytes(encode({"secret":key.hex(),"port":srv.getsockname()[1]}))
        job=Job()
        try:
            start=time.perf_counter()
            with subprocess.Popen([exe],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                  cwd=folder,env=env(folder)) as p:
                job.add(p)
                p.stdin.write(encode(event))
                p.stdin.close()
                with srv.accept()[0] as sock:
                    sock.settimeout(3)
                    with sock.makefile("rb") as file:
                        request,proof=json.loads(file.readline(1024))
                    ready=(time.perf_counter()-start)*1000
                    assert proof==sign(key,request)
                    assert request[1:]==["test","call",form.public_id]
                    answers={"q0":{"answers":["绿"]}}
                    sock.sendall(encode([answers,sign(key,[request[0],form.public_id,answers])])+b"\n")
                reply=p.stdout.readline(65536)
                answered=(time.perf_counter()-start)*1000
                assert p.wait(timeout=8)==0 and reply, "helper failed"
                data=json.loads(reply)["hookSpecificOutput"]
                assert data["permissionDecisionReason"]==answer_reason(form,answers)
                info=job.read()
                return {**info,"launch_to_request_ms":ready,"launch_to_reply_ms":answered}
        finally:
            job.close()

def reference(path):
    # Same reference adapter as offline_core, with the deployed index DLL,
    # disabled sockets, no Codex launch, writable files only in the sandbox.
    code=isolated(Path.cwd())
    engine=Reference(path,code)
    live=ReferenceReplay(code)
    print('{"ready":true}',flush=True)
    for raw in sys.stdin.buffer:
        req=json.loads(raw)
        start=time.perf_counter_ns()
        if req["op"]=="page":
            result={"page":engine.page(req.get("before",""))}
        else:
            result=live.flush(req['events'])
        elapsed=(time.perf_counter_ns()-start)//1000
        print(packed({"us":elapsed,"result":result}).decode(),flush=True)

def transaction(p,data):
    p.stdin.write(packed(data)+b"\n")
    p.stdin.flush()
    reply=json.loads(p.stdout.readline())
    assert "result" in reply, reply.get("error")
    return reply["result"],reply["us"]/1000

def reader(cmd,base):
    fingerprints=[]
    job=Job()
    try:
        with tempfile.TemporaryDirectory(dir=base) as temp:
            start=time.perf_counter()
            with subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                  cwd=temp,env=env(temp)) as p:
                job.add(p)
                try:
                    assert json.loads(p.stdout.readline())["ready"]
                    ready=1000*(time.perf_counter()-start)
                    cpu_at_ready=job.read()["cpu_ms"]
                    page={"op":"page","textHistory":True,"limit":15}
                    initial,first=transaction(p,page)
                    latest=initial["page"]
                    def check(obj):
                        rows=obj["messages"]
                        assert sum(row["role"] in ("assistant","user") for row in rows)==15
                        fingerprints.append(signature({key:obj[key] for key in
                            ["messages","historyCursor","hasMoreBefore","updateMode"]}))
                    check(latest)
                    warm=[]
                    for i in range(16):
                        result,tm=transaction(p,page)
                        check(result["page"])
                        warm.append(tm)
                    page_times=[]
                    cursor=latest["historyCursor"]
                    for _ in range(12):
                        assert cursor
                        result,tm=transaction(p,dict(page,before=cursor.removeprefix("rollout:")))
                        check(result["page"])
                        page_times.append(tm)
                        cursor=result["page"]["historyCursor"]
                    stream=[]
                    for events in frames(latest,frames=100,batch=8):
                        if events[0]["method"] in ("item/started","item/completed") and events[0]["params"]["item"]["id"]=="cmd":
                            continue
                        result,tm=transaction(p,{"op":"stream","events":events})
                        stream.append(tm)
                        delta=result["delta"]
                        fingerprints.append(signature([result["version"],None if not delta else
                            [delta.get("status"),[[msg["id"],msg["text"]] for msg in delta["messages"]]]]))
                    work_cpu=job.read()["cpu_ms"]-cpu_at_ready
                finally:
                    p.stdin.close()
                    p.wait(timeout=10)
                assert not p.returncode
                return {**job.read(),"worker_ready_ms":ready,"work_cpu_ms":work_cpu,"first_page_ms":first,
                    "warm_page_ms":stats.median(warm),"older_page_ms":stats.median(page_times),
                    "stream_103_batches_ms":sum(stream)},fingerprints
    finally:
        job.close()

def main():
    cli=argparse.ArgumentParser()
    cli.add_argument("--release",type=Path,required=True)
    cli.add_argument("--previous",type=Path,required=True)
    cli.add_argument("--trials",type=int,default=5)
    args=cli.parse_args()
    a,b=args.previous.resolve(),args.release.resolve()
    assert 1<=args.trials<=10
    print("sizes(bytes)",{f.name:f.stat().st_size for f in [a/"StarlyBridge.exe",a/"StarlyQuestion.exe"]})
    print("lab(bytes)",{f.name:f.stat().st_size for f in [b/"StarlyBridgeLab.exe",b/"StarlyQuestion.exe",b/"StarlyPreview.exe"]})
    with tempfile.TemporaryDirectory() as folder:
        base=Path(folder)
        path=base/"snapshot.jsonl"
        with path.open("xb") as f:
            for i in range(5500):
                f.write(appended(i,8192))
        print("fixture",path.stat().st_size,flush=True)
        helpers={"current":[],"rust":[]}
        workers={"current":[],"rust":[]}
        expected=None
        for i in range(args.trials):
            for label,program in ([("current",a),("rust",b)][::1 if i%2==0 else -1]):
                result=question(program/"StarlyQuestion.exe",base)
                assert result["processes"]==(2 if label=="current" else 1),result
                helpers[label].append(result)
                cmd=[sys.executable,"-B","-X","utf8",str(Path(__file__).resolve()),"--reference",str(path)] if label=="current" else [str(b/"StarlyBridgeLab.exe"),"--batch",str(path)]
                measurement,checks=reader(cmd,base)
                workers[label].append(measurement)
                if expected is None:
                    expected=checks
                assert checks==expected, [n for n,(x,y) in enumerate(zip(expected,checks)) if x!=y][:10]
                print(i,label,"ok",len(checks),flush=True)
        for name,records in (("helper",helpers),("worker",workers)):
            print(name,json.dumps({k:med(v) for k,v in records.items()}))
        print("PASS: every page and stream signature consistent")

if __name__=="__main__":
    if sys.argv[1:2]==["--reference"]:
        reference(Path(sys.argv[2]))
    else:
        main()
