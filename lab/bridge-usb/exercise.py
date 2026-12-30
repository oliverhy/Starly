"""Phone-side ArkUI integration, synthetic reads only. No real Bridge, sessions or pairing."""
import argparse
import asyncio
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time

from websockets.asyncio.server import serve
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pc/native/offline_core"))
from bench import appended

BUNDLE = "com.yinhe.starly.usblab"
OFFICIAL = "com.yinhe.starly"
HOST = "127.0.0.1"
THREAD = "00000000-0000-4000-8000-000000000001"
N = 5500

def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)

def run(*args):
    p = subprocess.run(args, capture_output=True, timeout=30)
    require(p.returncode == 0, "HDC operation failed")
    return (p.stdout + p.stderr).decode("utf-8", "replace").strip()

def hdc(*args):
    return run(HDC, "-t", SERIAL, *args)

def verify():
    targets = run(HDC, "list", "targets", "-v").splitlines()
    require(SERIAL.isalnum() and any(x.split()[:3] == [SERIAL,"USB","Connected"] for x in targets),
            "selected USB device not present")
    require(BUNDLE in hdc("shell","bm","dump","-a").split(), "install lab HAP first")
    # Compare metadata only. Never read app data or clear the official bundle.
    return re.findall(r'"(?:versionCode|updateTime|installTime)"\s*:\s*\d+', hdc("shell","bm","dump","-n",OFFICIAL))

def stop():
    hdc("shell", "aa", "force-stop", BUNDLE)

@contextlib.contextmanager
def mapping(port):
    previous = hdc("fport","ls")
    device = 40000 + secrets.randbelow(20000)
    a,b = f"tcp:{device}", f"tcp:{port}"
    require(a not in previous and b not in previous and a != b, "port collision")
    try:
        result = hdc("rport",a,b)
        require("success" in result.lower() or "ok" in result.lower(), "USB route failed")
        yield device
    finally:
        def listed():
            return any(x.split()[:4] == [SERIAL,a,b,"[Reverse]"] for x in hdc("fport","ls").splitlines())
        if listed():
            hdc("fport", "rm", a, b)
        require(not listed(), "USB mapping still active")


def ids(n):
    return [("a" if i%2 else "u")+str(i//2) for i in range(2*N - n*15, 2*N)]

class Trial:
    def __init__(self, proc, pages, capture, short):
        self.proc, self.pages, self.capture, self.short = proc, pages, capture, short
        self.samples = []
        self.streams = {}
        self.handled = False
        self.pending = {}
        self.late = False
        self.step = 'launch'

    async def feed(self, method, turn_id, **extra):
        params = dict(threadId=THREAD, turnId=turn_id, **extra)
        packet = dict(events=[dict(method=method,now=int(time.time()),params=params)])
        self.proc.stdin.write(json.dumps(packet,ensure_ascii=False).encode()+b"\n")
        await self.proc.stdin.drain()

    async def packet(self, expected, timeout=6):
        self.step = expected
        value = self.pending.pop(expected,None)
        while value is None:
            value = json.loads(await asyncio.wait_for(self.ws.recv(), timeout))
            # Concurrent WebSocket.send promises on the telemetry channel can
            # complete out of order. There is only one verification at a time.
            if isinstance(value,dict) and value["name"] in ('verify','unit','burst','viewport') and value["name"]!=expected:
                require(value['name'] not in self.pending,'duplicate control response')
                self.pending[value["name"]]=value
                value=None
        if expected == "dump":
            require(isinstance(value,list),"failed to read samples")
            self.samples.extend(value)
            return
        require(value.get("name") == expected, "expected "+expected+", got "+str(value)[:128])
        return value

    async def check(self, pages, expected, at_end=False, request=True):
        if request:
            await self.ws.send("verify")
        state = await self.packet("verify")
        seen = state["id"].split(",")
        order = ids(pages)+list(expected)
        if seen != order:
            print("ids", len(seen),seen[:3],seen[-4:],"wanted",len(order),order[:3],order[-4:],flush=True)
        require(seen == order and state['v']==len(order), "missing, duplicated or reordered text")
        for key in ("unit","burst"):
            row = await self.packet(key)
            if key in expected:
                require(row["v"]==1 and row["id"]==expected[key],
                        f"{key}: UI mismatch count={row['v']} len={len(row['id'])}/{len(expected[key])}")
            else:
                require(row["v"]==0, "unexpected stream")
        end = await self.packet("viewport")
        if at_end:
            require(end['v']==1, "not at latest after landing")
        return end

    async def stream(self, key, interval, count, pages, expected):
        turn = "phone-"+key
        await self.feed("turn/started",turn)
        await asyncio.sleep(0.15)
        start = time.monotonic()
        offsets = []
        text = ""
        title = "常速" if key=="unit" else "密集"
        for i in range(count):
            await asyncio.sleep(max(0,start+i*interval-time.monotonic()))
            offsets.append(round((time.monotonic()-start)*1000,2))
            delta = (title+' · **只读输出** 💡\n\n' if i==0 else '') + f" 片段{i+1:02d}"
            if i and i%8==0: delta += "中文校验\n\n"
            text += delta
            await self.feed("item/agentMessage/delta",turn,itemId=key,delta=delta)
        self.streams[key] = offsets
        await asyncio.sleep(0.48)
        expected[key]=text.rstrip()
        await self.check(pages, expected, True)
        if self.capture:
            await self.snapshot(key)
        final = text + "\n\n**本次输出结束**"
        await self.feed("item/completed",turn,item=dict(id=key,phase="final_answer",type="agentMessage",text=final))
        await asyncio.sleep(0.09)
        await self.feed("turn/completed",turn,turn=dict(id=turn,status="completed"))
        await asyncio.sleep(0.52)
        expected[key]=final
        state=await self.check(pages,expected,True)
        require(state['id'] in ('idle','completed'),"status not idle "+str(state))
        print(key, count, "chunks OK", flush=True)


    async def snapshot(self, name):
        await asyncio.to_thread(screenshot,self.capture,name)

    async def exercise(self):
        await self.packet('list',9)
        await asyncio.sleep(0.38)
        await self.ws.send('open')
        await self.packet('latest',8)
        await asyncio.sleep(0.78)
        await self.check(1, {}, True)
        print("latest visible, verified 15",flush=True)
        if self.capture:
            await self.snapshot('first')
        for page in range(2,self.pages+2):
            await self.ws.send("older")
            await self.check(page,{},request=False)
            if self.capture and page==2:
                await self.snapshot('older')
        print("pages",self.pages,"OK",flush=True)
        if self.pages:
            await self.ws.send('end')
            end = await self.packet('end')
            if end['v']!=1:
                self.late=True
                print('landing not ready at 800ms, checking after animation',flush=True)
                await asyncio.sleep(.72)
                if self.capture:
                    await self.snapshot('landing')
                await self.check(self.pages+1,{},True)
        expected={}
        if not self.short:
            await self.stream('unit',0.080,32,self.pages+1,expected)
            await self.stream('burst',0.012,64,self.pages+1,expected)
        await self.ws.send('dump')
        await self.packet("dump")
        await self.ws.send('disconnect')
        await self.packet('detached')
        return dict(marks=self.samples,streams=self.streams,late=self.late)

def foreground(launch=False):
    data=hdc("shell","hidumper","-s","WindowManagerService","-a","-a")
    focus=re.search(r"^Focus window:\s*(\d+)\s*$",data,re.M)
    if not focus:
        return False
    pids={x[2] for x in (r.split() for r in data.splitlines())
          if len(x)>=4 and x[1]=='0' and x[3]==focus.group(1) and x[2].isdecimal()}
    # Don't take the phone back from a user who has switched to another app.
    for name in ((OFFICIAL,BUNDLE,'com.ohos.launcher') if launch else (BUNDLE,)):
        if hdc("shell","pidof",name).strip() in pids:
            return True
    return False

def screenshot(folder,name):
    require(foreground(),"not focused, no screenshots")
    remote="/data/local/tmp/usb_lab_"+secrets.token_hex(10)+".jpeg"
    try:
        hdc("shell","snapshot_display","-f",remote)
        require(foreground(),"focus changed")
        local=folder/(name+".jpeg")
        hdc("file","recv",remote,str(local))
        require(local.is_file() and local.stat().st_size>512, "screenshot missing")
    finally:
        hdc("shell","rm","-f",remote)

async def trial(root,exe,args,capture):
    require(exe.is_file() and exe.name=="StarlyBridgeLab.exe","test Bridge only")
    mode="--serve-usb" if args.direct else "--serve"
    proc=await asyncio.create_subprocess_exec(str(exe),mode,str(root/"snapshot.jsonl"),
                  cwd=root,stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,
                  creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        rt=json.loads(await asyncio.wait_for(proc.stdout.readline(),12))
        require(rt["thread"]==THREAD and re.fullmatch(r'[a-f0-9]{64}',rt['token']),"wrong server")
        session = Trial(proc,args.pages,capture,args.short)
        done=asyncio.get_running_loop().create_future()
        ticket=secrets.token_hex(16)
        device_key=rt['token'] if args.direct else secrets.token_hex(32)
        wire=[]
        async def on_connect(ws):
            if ws.request.path!="/"+ticket or session.handled:
                return
            session.handled=True
            session.ws=ws
            try:
                await session.packet("control")
                await ws.send(f"{port}:"+device_key)
                result=await session.exercise()
                result['wire']=wire
                if not done.done():
                    done.set_result(result)
            except Exception as e:
                print("error at",session.step, type(e).__name__,flush=True)
                with contextlib.suppress(Exception):
                    await ws.send('dump')
                    await session.packet("dump",1)
                    print("last marks", str(session.samples[-8:])[:900],flush=True)
                if not done.done():
                    done.set_exception(e)

        # Compare unchanged binaries behind the same loopback-only USB adapter.
        # The handset and the Rust server have separate per-run credentials.
        async def handset(ws):
            if not secrets.compare_digest(ws.request.path, "/?token="+device_key):
                return
            started={}
            async def upstream(rust):
                async for data in ws:
                    m=json.loads(data)
                    if m.get('type') not in ('ping','codex_thread_request','codex_snapshot_request','codex_watch'):
                        raise ValueError('unexpected operation')
                    if m.get('threadId') not in ('',THREAD,None):
                        raise ValueError('wrong task')
                    if m['type']=='codex_thread_request':
                        started[m['id']]=time.monotonic_ns()
                    await rust.send(data)
            async def down(rust):
                async for data in rust:
                    now=time.monotonic_ns()
                    await ws.send(data)
                    if started:
                        m=json.loads(data)
                        if m.get('id') in started:
                            wire.append((now-started.pop(m['id']))/1e6)
            async with connect(f"ws://{HOST}:{rt['port']}/?token="+rt["token"],proxy=None,compression=None) as rust:
                tasks=[asyncio.create_task(f(rust)) for f in (upstream,down)]
                try:
                    await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for task in tasks: task.cancel()
                    for res in await asyncio.gather(*tasks,return_exceptions=True):
                        if isinstance(res,Exception) and not isinstance(res,ConnectionClosed): raise res

        async with contextlib.AsyncExitStack() as stack:
            server=await stack.enter_async_context(serve(on_connect,HOST,0,origins=['http://127.0.0.1'],
                                                        compression=None,max_size=2**20))
            ctrl=server.sockets[0].getsockname()[1]
            rt_port=rt["port"]
            if not args.direct:
                relay=await stack.enter_async_context(serve(handset,HOST,0,origins=['http://127.0.0.1'],
                                                            compression=None,max_size=16384))
                rt_port=relay.sockets[0].getsockname()[1]
            with mapping(rt_port) as port, mapping(ctrl) as control:
                require(foreground(launch=True),"phone in use or locked; no launch")
                stop()
                try:
                    status=await asyncio.to_thread(hdc,"shell","aa","start","-a","EntryAbility","-b",BUNDLE,
                                                  "--ps","usbControl",str(control),"--ps","usbTicket",ticket)
                    require('success' in status.lower(),"HAP did not start")
                    result=await asyncio.wait_for(done,(120 if capture else 36)+args.pages*2)
                    require(foreground(), "lab no longer in foreground")
                    return result
                finally:
                    stop()
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(),6)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
        require(proc.returncode==0, "fixture not stopped cleanly")


async def main(args):
    before=verify()
    args.out.mkdir(parents=True,exist_ok=False)
    require(0<=args.pages<=125 and 1<=args.rounds<=20,"test range")
    with tempfile.TemporaryDirectory(prefix="starly-usb-app-") as tmp:
        root=Path(tmp)
        history=root/"snapshot.jsonl"
        with history.open("xb") as data:
            for i in range(N):
                data.write(appended(i,8192))
        print('fixture', history.stat().st_size,flush=True)
        for number in range(args.rounds):
            for exe in (args.exe[::-1] if number%2 else args.exe):
                exe=exe.resolve()
                tag=f"{number:02d}-{exe.parent.parent.name}"
                print(tag,flush=True)
                result=await trial(root,exe,args,args.out if args.shots and number==0 and exe==args.exe[0].resolve() else None)
                result["exe"]=hashlib.sha256(exe.read_bytes()).hexdigest()
                result["bytes"]=history.stat().st_size
                result["transport"]="usb-direct" if args.direct else "usb-adapter"
                result["pages"]=args.pages
                result["turns"]=N
                result["orderVerified"]=True
                result["expectedStreams"]=[] if args.short else ["unit","burst"]
                with (args.out/(tag+".json")).open('x',encoding='utf8') as out:
                    json.dump(result,out,ensure_ascii=False,indent=1)
    require(before and before==verify(),"official app metadata changed")
    print("PASS: official version, installation and update times unchanged",flush=True)

if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("serial")
    ap.add_argument("exe",nargs="+",type=Path)
    ap.add_argument("--out", type=Path,required=True)
    ap.add_argument("--pages", type=int,default=8)
    ap.add_argument("--rounds", type=int,default=1)
    ap.add_argument("--shots",action="store_true")
    ap.add_argument("--short",action="store_true")
    ap.add_argument("--direct",action="store_true")
    args=ap.parse_args()
    HDC=Path(os.environ["DEVECO_HOME"])/"sdk/default/openharmony/toolchains/hdc.exe"
    SERIAL=args.serial
    asyncio.run(main(args))
