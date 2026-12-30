"""Offline exercise of shipped starly_channel.exe over an actual local WebRTC data channel.

The synthetic offer is made on the same Windows machine. No ICE server or gateway;
never accepts a remote SDP, address, file or user token as input.
"""
import argparse
import asyncio
import base64
import ipaddress
import json
import os
from pathlib import Path
import secrets
import struct
import tempfile

from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from aioice.ice import get_host_addresses


def local_only(sdp):
    local = {ipaddress.ip_address(a.split("%")[0]) for a in get_host_addresses(True, True)}
    seen=0
    for row in sdp.splitlines():
        if row.startswith("a=candidate:"):
            parts=row.split()
            assert parts[7]=="host"
            addr=ipaddress.ip_address(parts[4].split("%")[0])
            assert addr.is_loopback or addr in local, "candidate must be on this computer"
            seen+=1
    assert seen>0, "no local candidates"


def encode(data):
    raw=json.dumps(data,ensure_ascii=False,separators=(",",":")).encode("utf-8")
    return struct.pack("<I",len(raw))+raw


async def main(exe,workspace):
    assert exe.name=="starly_channel.exe"
    client=RTCPeerConnection(RTCConfiguration(iceServers=[]))
    ready=asyncio.Event()
    received=asyncio.Queue()
    channel=client.createDataChannel("starly-read-v1",ordered=True)
    channel.on("open",ready.set)
    channel.on("message",received.put_nowait)
    session=secrets.token_hex(16)
    env={key:os.environ[key] for key in ("SYSTEMROOT","WINDIR","TEMP","TMP") if key in os.environ}
    proc=await asyncio.create_subprocess_exec(exe,"--channel-v1",stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,cwd=workspace,env=env)
    try:
        async def record(tag):
            raw=await asyncio.wait_for(proc.stdout.readexactly(5),15)
            code,length=struct.unpack("<cI",raw)
            assert code==tag and length<=65536, (code,length)
            return await asyncio.wait_for(proc.stdout.readexactly(length),3)
        await client.setLocalDescription(await client.createOffer())
        local_only(client.localDescription.sdp)
        proc.stdin.write(encode({"verified":True,"ice":[],"sdp":client.localDescription.sdp,
                                 "session":session}))
        await proc.stdin.drain()
        answer=(await record(b"A")).decode()
        local_only(answer)
        await client.setRemoteDescription(RTCSessionDescription(sdp=answer,type="answer"))
        await asyncio.wait_for(ready.wait(),18)
        fragments=0
        data_bytes=0
        for i,operation in enumerate(("codex_thread_request","codex_resource_request")):
            ask={"type":operation,"threadId":"offline-rtc-thread","id":str(i)}
            channel.send(json.dumps(ask))
            assert json.loads(await record(b"R"))==ask
            expected=encode({"type":"codex_thread" if not i else "codex_resource",
                             "id":str(i),"data":("桥📱" if not i else "AP8C")*32768})
            proc.stdin.write(expected)
            await proc.stdin.drain()
            payload=bytearray()
            count=(len(expected)-4+8191)//8192
            transfer=None
            for ix in range(count):
                frame=json.loads(await asyncio.wait_for(received.get(),6))
                assert frame["type"]=="rtc_fragment" and frame["sessionId"]==session
                if transfer is None: transfer=frame["transferId"]
                assert frame["transferId"]==transfer and frame["size"]==len(expected)-4
                assert frame["index"]==ix and frame["count"]==count
                payload.extend(base64.b64decode(frame["data"],validate=True))
            assert await record(b"D")==b""
            assert bytes(payload)==expected[4:]
            fragments+=count
            data_bytes+=len(payload)
        channel.send(json.dumps({"type":"codex_send","id":"qa-denied"}))
        # A disallowed operation closes the channel. It must produce no upstream frame.
        await asyncio.wait_for(proc.wait(),10)
        assert await proc.stdout.read()==b"" and proc.returncode==0
        print(json.dumps({"webrtc":"same-machine","externalIce":False,"readRequests":2,
                          "bytes":data_bytes,"fragments":fragments,"writeRejected":True}))
    finally:
        await client.close()
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("exe",type=Path)
    with tempfile.TemporaryDirectory(prefix="starly-qa-") as temp:
        asyncio.run(main(ap.parse_args().exe.resolve(strict=True),Path(temp)))
