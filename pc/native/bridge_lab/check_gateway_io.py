"""Compare atomic DPAPI profile replacements, using Windows directory notifications."""
import asyncio
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import secrets
import struct
import sys
import tempfile
import threading

from check_desktop import PHONE,server_cert
from check_node import (A,EXE,HOST,GatewayCrypto,addr,appended,generate_device_identity,
                        get,node,pack,serve)

def watch(root,ready,done,events):
    k=C.WinDLL("kernel32",use_last_error=True)
    k.CreateFileW.restype=W.HANDLE
    k.CreateFileW.argtypes=(W.LPCWSTR,W.DWORD,W.DWORD,C.c_void_p,W.DWORD,W.DWORD,W.HANDLE)
    k.ReadDirectoryChangesW.argtypes=(W.HANDLE,C.c_void_p,W.DWORD,W.BOOL,W.DWORD,
                                     C.POINTER(W.DWORD),C.c_void_p,C.c_void_p)
    k.ReadDirectoryChangesW.restype=W.BOOL
    k.CloseHandle.argtypes=(W.HANDLE,)
    h=k.CreateFileW(str(root),1,7,None,3,0x02000000,None)
    assert h!=C.c_void_p(-1).value
    buf=C.create_string_buffer(32768)
    used=W.DWORD()
    try:
        while k.ReadDirectoryChangesW(h,buf,len(buf),False,3,C.byref(used),None,None):
            assert used.value
            offset=0
            while True:
                step,action,size=struct.unpack_from("<III",buf,offset)
                name=buf[offset+12:offset+12+size].decode("utf-16-le")
                if name.startswith("start-") and action==1: ready.set()
                if name=="finish" and action==1: return
                if action==5 and name=="lab-desktop.dpapi": events.append(name)
                if not step: break
                offset+=step
        raise C.WinError(C.get_last_error())
    finally:
        k.CloseHandle(h)
        done.set()

async def test(root,exe):
    key,public=generate_device_identity()
    ctx,ca=server_cert(root,HOST)
    (root/A).mkdir()
    (root/A/"snapshot.jsonl").write_bytes(appended(1))
    inbox=asyncio.Queue()
    async def receive(ws):
        await inbox.put(ws)
        await ws.wait_closed()
    async with serve(receive, HOST, 0, ssl=ctx) as gw:
        cfg=dict(desktop=True,threads=[dict(id=A,title="fixture")],proxyPort=addr(gw),
                 proxyKey=secrets.token_hex(32),gateway=dict(url=f"wss://{HOST}:{addr(gw)}/ws",
                 testCa=ca,phoneId=PHONE,publicKey=public))
        async with node(root,cfg,executable=exe) as (_,info):
            ws=await asyncio.wait_for(inbox.get(),6)
            auth=await get(ws)
            pc=info["deviceId"]
            crypto=GatewayCrypto(auth["token"],auth["pairingId"],PHONE,private_key=key,
                peer_public_keys={pc:auth["devicePublicKey"]},allow_new_peer_keys=False,allow_legacy=False)
            await ws.send(pack(dict(type="gateway_ready",knownPeerDevices=[dict(deviceId=PHONE,publicKey=public)])))
            async def decode(v):
                assert v["type"]=="gateway_send"
                msg=crypto.decrypt(v["payload"],pc)
                await ws.send(pack(dict(type="gateway_accepted",clientMessageId=v["clientMessageId"])))
                return msg
            for kind in ("hello","codex_snapshot","codex_queue_snapshot"):
                assert (await decode(await get(ws)))["type"]==kind

            ready,done,events=threading.Event(),threading.Event(),[]
            watcher=threading.Thread(target=watch,args=(root,ready,done,events),daemon=True)
            watcher.start()
            try:
                for n in range(50):
                    (root/f"start-{n}").mkdir()
                    if await asyncio.to_thread(ready.wait,.04):break
                assert ready.is_set()
                for first in range(1,49,12):
                    ids=list(range(first,first+12))
                    for i in ids:
                        msg=dict(type="ping",id=str(i))
                        await ws.send(pack(dict(type="gateway_message",seq=i,fromDeviceId=PHONE,
                            fromDevicePublicKey=public,payload=crypto.encrypt(msg,pc))))
                    acks,replies=[],[]
                    for _ in range(24):
                        v=await get(ws)
                        if v["type"]=="gateway_ack":
                            acks.append(v["seq"])
                        else:
                            answer=await decode(v)
                            assert answer["type"]=="pong"
                            replies.append(int(answer["id"]))
                    assert acks==replies==ids
            finally:
                (root/"finish").mkdir()
                assert await asyncio.to_thread(done.wait,4)
                watcher.join(1)
            print(exe.parent.parent.name,"48 reads, ack/order PASS, profile replacements:",len(events))
        async with node(root,cfg,executable=exe) as (_,info2):
            ws=await asyncio.wait_for(inbox.get(),6)
            resumed=await get(ws)
            assert resumed["deviceId"]==pc and resumed["lastReceivedSeq"]==48
        return len(events)

async def main():
    counts=[]
    for binary in [Path(sys.argv[2]).resolve(),EXE]:
        assert binary.is_file() and binary.name=="StarlyBridgeLab.exe"
        with tempfile.TemporaryDirectory(prefix="starly-node-") as tmp:
            counts.append(await test(Path(tmp),binary))
    assert counts[0]==48 and 0<counts[1]<=48,counts

if __name__=="__main__":
    asyncio.run(main())
