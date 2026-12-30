"""Real USB device via built-in OpenSSL. No install, private data or system CA changes."""
import asyncio
import base64
import contextlib
import hashlib
import json
from pathlib import Path
import secrets
import ssl
import subprocess
import sys
import tempfile

from websockets.frames import Frame, Opcode
from check_desktop import server_cert
from check_node import HOST, EXE, appended, pack, addr

N=5500
COUNT=25
THREAD="00000000-0000-4000-8000-000000000001"

def recipe(port, reconnect):
    # This is just a set of precomputed WebSocket requests, not an executable.
    key=base64.b64encode(secrets.token_bytes(16)).decode()
    one=secrets.token_hex(16)
    uri=f"/read-{one}"
    data=(f"GET {uri} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: Upgrade\r\n"
          f"Upgrade: websocket\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode()
    def frame(**v):
        return Frame(Opcode.TEXT,pack(v).encode()).serialize(mask=True)
    for n in range(1 if reconnect else COUNT):
        start=N*2-n*15
        cursor="rollout:"+("a" if start%2 else "u")+str(start//2) if n else ""
        data+=frame(type="codex_thread_request",threadId=THREAD,id=f"r{n}",limit=15,
                    historyMode="text",beforeMessageId=cursor)
    if not reconnect:
        data+=frame(type="codex_watch",threadId=THREAD)
        data+=frame(type="ping",id="usb")
    return uri.encode(),data

async def exercise(proc,rt,request,route,phone,reconnect):
    reader,writer=await asyncio.open_connection(HOST,rt["port"])
    digest=hashlib.sha256()
    total=0
    async def feed(method,**kw):
        data=pack(dict(events=[dict(method=method,now=1795940470,
                  params=dict(threadId=THREAD,turnId="usb-run",**kw))]))
        proc.stdin.write(data.encode()+b"\n")
        await proc.stdin.drain()
    async def forward(raw):
        nonlocal total
        total+=len(raw)
        digest.update(raw)
        phone.write(raw)
        await phone.drain()
    async def frame():
        head=await reader.readexactly(2)
        assert head[0]==0x81 and head[1]<128
        n=head[1]
        if n>=126:
            width=2 if n==126 else 8
            header=await reader.readexactly(width)
            head+=header
            n=int.from_bytes(header,"big")
        assert n<=4*1024*1024
        body=await reader.readexactly(n)
        await forward(head+body)
        return json.loads(body)
    try:
        # Only this exact one-shot request can reach the disposable test node.
        handshake,frames=request.split(b"\r\n\r\n",1)
        writer.write(handshake.replace(route,b"/?token="+rt["token"].encode(),1)+b"\r\n\r\n")
        await writer.drain()
        header=await reader.readuntil(b"\r\n\r\n")
        assert header.startswith(b"HTTP/1.1 101 ")
        await forward(header)
        assert (await frame())["labReadOnly"]
        assert (await frame())["threads"][0]["readOnly"]
        writer.write(frames)
        await writer.drain()
        for n in range(1 if reconnect else COUNT):
            msg=await frame()
            assert msg["id"]==f"r{n}" and msg["thread"]["readOnly"]
            rows=msg["thread"]["messages"]
            if reconnect:
                assert [x["text"] for x in rows if x["id"]=="unit"]==["结束"]
                return digest.hexdigest(),total
            ids=[x["id"] for x in rows if x["role"] in ("user","assistant")]
            end=2*N-15*n
            assert ids==[("a" if i%2 else "u")+str(i//2) for i in range(end-15,end)],n
            assert msg["thread"]["historyCursor"]=="rollout:"+ids[0]
        assert (await frame())["type"]=="pong"
        await feed("turn/started")
        assert (await frame())["thread"]["status"]=="active"
        for n in range(1,33):
            await feed("item/agentMessage/delta",itemId="unit",delta="流式💡")
            row=(await frame())["thread"]["messages"][0]
            assert row["id"]=="unit" and row["text"]=="流式💡"*n
        await feed("item/completed",item=dict(id="unit",phase="final_answer",type="agentMessage",text="结束"))
        assert (await frame())["thread"]["messages"][0]["text"]=="结束"
        await feed("turn/completed",turn=dict(id="usb-run",status="completed"))
        assert (await frame())["thread"]["status"]=="idle"
        return digest.hexdigest(),total
    finally:
        writer.close()
        with contextlib.suppress(ConnectionResetError):
            await writer.wait_closed()

def hdc(*args):
    p=subprocess.run(["hdc","-t",sys.argv[2],*args],capture_output=True,timeout=25)
    info=(p.stdout+p.stderr).decode("utf-8","replace").strip()
    if p.returncode: raise RuntimeError(info[:200])
    return info

@contextlib.contextmanager
def usb_route(host):
    remote=40000+secrets.randbelow(20000)
    a,b=f"tcp:{remote}",f"tcp:{host}"
    def listed():
        return any(a in x and b in x for x in hdc("fport","ls").splitlines())
    old=hdc("fport","ls")
    if a in old or b in old: raise RuntimeError("port already in use")
    try:
        status=hdc("rport",a,b)
        if "success" not in status.lower() and "ok" not in status.lower():
            raise RuntimeError(status)
        yield remote
    finally:
        if listed():
            hdc("rport","rm",a,b)
        if listed():
            hdc("fport","rm",a,b)
        assert not listed()

@contextlib.contextmanager
def fixture(root,data):
    p=root/("starly_usb_"+secrets.token_hex(12))
    p.write_bytes(data)
    name=f"/data/local/tmp/{p.name}"
    assert "No such file" in hdc("shell","ls",name)
    try:
        hdc("file","send",str(p),name)
        assert hdc("shell","sha256sum",name).startswith(hashlib.sha256(data).hexdigest())
        yield name
    finally:
        hdc("shell","rm","-f",name)
        assert "No such file" in hdc("shell","ls",name)

async def trial(root,bridge,tls,ca):
    proc=await asyncio.create_subprocess_exec(str(bridge),"--serve",str(root/"snapshot.jsonl"),
        cwd=root,stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE)
    try:
        rt=json.loads(await asyncio.wait_for(proc.stdout.readline(),10))
        assert rt["thread"]==THREAD
        for reconnect in (False,True):
            uri,data=recipe(rt["port"],reconnect)
            done=asyncio.get_running_loop().create_future()
            used=False
            async def handle(reader,phone):
                nonlocal used
                try:
                    got=await asyncio.wait_for(reader.readexactly(len(data)),5)
                    if got!=data or used: return
                    used=True
                    answer=await asyncio.wait_for(exercise(proc,rt,got,uri,phone,reconnect),14)
                    done.set_result(answer)
                except Exception as e:
                    if not done.done(): done.set_exception(e)
                finally:
                    phone.close()
                    with contextlib.suppress(OSError):
                        await phone.wait_closed()
            async with await asyncio.start_server(handle,HOST,0,ssl=tls) as server:
                with fixture(root,data) as request, usb_route(addr(server)) as port:
                    # Files are random test data and a public CA. Never install
                    # credentials or load executable content on the handset.
                    cmd=(f"openssl s_client -quiet -ign_eof -verify_return_error -verify_ip 127.0.0.1 "
                         f"-CAfile {ca} -connect 127.0.0.1:{port} < {request} | openssl dgst -sha256")
                    result=await asyncio.to_thread(hdc,"shell",cmd)
                    if not done.done():
                        raise RuntimeError("TLS client did not reach local fixture: "+result[:300])
                    digest,count=done.result()
                    assert digest in result,result[:300]
                    print(bridge.parent.parent.name,"USB-TLS", "reconnect" if reconnect else "history + stream",
                          count,"bytes PASS sha256",digest[:12],flush=True)
    finally:
        proc.stdin.close()
        try: await asyncio.wait_for(proc.wait(),5)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
        assert proc.returncode==0

async def main(root):
    targets=subprocess.check_output(["hdc","list","targets","-v"],timeout=10).decode().splitlines()
    assert sys.argv[2].isalnum() and any(x.split()[:3]==[sys.argv[2],"USB","Connected"] for x in targets)
    tls,der=server_cert(root,HOST)
    with (root/"snapshot.jsonl").open("xb") as out:
        for i in range(N): out.write(appended(i,8192))
    with fixture(root,ssl.DER_cert_to_PEM_cert(base64.b64decode(der)).encode()) as ca:
        for binary in [EXE]+[Path(arg).resolve() for arg in sys.argv[3:]]:
            assert binary.name=="StarlyBridgeLab.exe" and binary.is_file()
            await trial(root,binary,tls,ca)
    print("PASS clean phone and remove USB mappings")

if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="starly-usb-") as tmp:
        asyncio.run(main(Path(tmp)))
