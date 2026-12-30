"""Isolated Windows integration. No real pairing, credentials, gateway or task."""
import asyncio
import base64
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
import json
from pathlib import Path
import secrets
import socket
import ssl
import sys
import tempfile

from cryptography import x509
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from check_node import (EXE,HOST,A,B,node,addr,connect,serve,appended,get,Client,pack,Native,
                        generate_device_identity,GatewayCrypto,InvalidStatus)

PHONE = "phone-00000000-abcd"
OTHER = "phone-12345678-abcd"

async def manage(proc,op,**params):
    proc.stdin.write((pack(dict(desktop=op,**params))+"\n").encode())
    await proc.stdin.drain()
    return json.loads(await asyncio.wait_for(proc.stdout.readline(),5))

async def udp(sock,info,kind,**params):
    nonce=params.pop("nonce",secrets.token_hex(12))
    p=dict(type="starly_"+kind,nonce=nonce,version=1,**params)
    loop=asyncio.get_running_loop()
    await loop.sock_sendto(sock,pack(p).encode(),(HOST,info["pairingPort"]))
    data,src=await asyncio.wait_for(loop.sock_recvfrom(sock,4096),4)
    msg=json.loads(data)
    assert src==(HOST,info["pairingPort"]) and msg["nonce"]==nonce
    return msg

def connect_as(info,token,phone=PHONE):
    return connect(f"ws://{HOST}:{info['port']}/?token={token}&deviceId={phone}",proxy=None)
async def rejected(info,token,phone=PHONE):
    try:
        async with connect_as(info,token,phone):
            raise AssertionError("obsolete credential accepted")
    except InvalidStatus as e:
        assert e.response.status_code==403
async def ready(ws,info):
    c=Client(ws,info)
    for kind in ("hello","codex_snapshot","codex_queue_snapshot"):
        assert (await c.read())["type"]==kind
    return c

async def lan(root,cfg):
    path=root/"lab-desktop.dpapi"
    async with node(root,cfg) as (p,i):
        assert "token" not in i
        async with node(root,cfg,fails=True) as reason:
            assert b"already open" in reason
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
            sock.bind((HOST,0))
            sock.setblocking(False)
            offer=await udp(sock,i,"discover")
            assert offer["type"]=="starly_offer" and offer["port"]==i["port"] and offer["deviceId"]==i["deviceId"]
            assert not {"code","token"}.intersection(offer)
            code=(await manage(p,"pair"))["code"]
            pair=dict(code=code,nonce=secrets.token_hex(12))
            reply=await udp(sock,i,"pair",**pair)
            assert reply==await udp(sock,i,"pair",**pair)
            token=reply["token"]
            assert (await udp(sock,i,"pair",code=code))["type"]=="starly_pair_error"
            await rejected(i,"f"*64)
            async with connect_as(i,token) as one:
                a=await ready(one,i)
                await rejected(i,token,OTHER)
                await a.request("codex_queue_snapshot_request",phoneDisplayName="Sim A")
                assert (await manage(p,"status"))["devices"][0]["name"]=="Sim A"
                await manage(p,"rename",phone=PHONE,name="A-rev")
                await a.request("codex_queue_snapshot_request",phoneDisplayName="Changed")
                assert (await manage(p,"status"))["devices"][0]["name"]=="A-rev"
                assert (await a.request("codex_thread_request"))["thread"]["messages"]
                code=(await manage(p,"pair"))["code"]
                other=(await udp(sock,i,"pair",code=code))["token"]
                assert token!=other
                async with connect_as(i,other,OTHER) as second:
                    b=await ready(second,i)
                    assert len((await manage(p,"status"))["devices"])==2
                    assert len((await manage(p,"remove",phone=OTHER))["devices"])==1
                    await asyncio.wait_for(second.wait_closed(),4)
                    await rejected(i,other,OTHER)
                    await rejected(i,other,PHONE)
                    assert (await a.request("ping"))["type"]=="pong"
                code=(await manage(p,"pair"))["code"]
                for n in range(5):
                    assert (await udp(sock,i,"pair",code="------"))["type"]=="starly_pair_error"
                assert "过多" in (await udp(sock,i,"pair",code=code))["message"]
    stored=path.read_bytes()
    assert all(s.encode() not in stored for s in (i["deviceId"],"Changed","A-rev",token,other))
    async with node(root,cfg) as (p,j):
        assert i["deviceId"]==j["deviceId"] and i["session"]!=j["session"]
        await rejected(j,other,OTHER)
        async with connect_as(j,token) as ws:
            await ready(ws,j)
            assert (await manage(p,"status"))["devices"][0]["name"]=="A-rev"
            # Alter only this test profile. Reject, do not silently overwrite.
            path.write_bytes(b"fault")
            assert "error" in await manage(p,"rename",phone=PHONE,name="lost")
            assert (await manage(p,"status"))["devices"][0]["name"]=="A-rev"
    async with node(root,cfg,fails=True) as reason:
        assert b"encryption failed" in reason
    assert path.read_bytes()==b"fault"
    path.write_bytes(stored)
    print("PASS UDP discovery, name override, device isolation, code limits, live revoke, DPAPI reload, lock and damaged profile")
    return token

def server_cert(root,host):
    ca_key=ec.generate_private_key(ec.SECP256R1())
    server_key=ec.generate_private_key(ec.SECP256R1())
    ca_name=x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,"Disposable Starly Test")])
    name=x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,host)])
    now=datetime.now(timezone.utc)
    def builder(who,key):
        return (x509.CertificateBuilder().subject_name(who).issuer_name(ca_name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
                .not_valid_after(now+timedelta(hours=1)))
    ca=builder(ca_name,ca_key).add_extension(x509.BasicConstraints(ca=True,path_length=0),True).sign(ca_key,hashes.SHA256())
    cert=(builder(name,server_key).add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address(host))]),False)
          .add_extension(x509.BasicConstraints(ca=False,path_length=None),True).sign(ca_key,hashes.SHA256()))
    chain=root/"test.pem"
    chain.write_bytes(cert.public_bytes(serialization.Encoding.PEM)+server_key.private_bytes(
        serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(chain)
    chain.unlink()
    return ctx,base64.b64encode(ca.public_bytes(serialization.Encoding.DER)).decode()

async def gateway(root,cfg,token):
    key,public=generate_device_identity()
    ctx,ca=server_cert(root,HOST)
    _,wrong=server_cert(root,HOST)
    channel=asyncio.Queue()
    async def accept(ws):
        await channel.put(ws)
        await ws.wait_closed()
    async def hello():
        ws=await asyncio.wait_for(channel.get(),6)
        assert ws.request.path=="/ws"
        auth=await get(ws)
        assert auth["type"]=="gateway_auth" and auth["role"]=="bridge"
        return ws,auth
    async with serve(accept,HOST,0,ssl=ctx,max_size=17*1024*1024) as gw:
        link=dict(url=f"wss://{HOST}:{addr(gw)}/ws",testCa=ca,phoneId=PHONE,publicKey=public)
        async with node(root,dict(cfg,gateway=dict(link,testCa=wrong))) as (p,info):
            await asyncio.sleep(.65)
            assert channel.empty(),"untrusted TLS endpoint"
        print("PASS untrusted gateway certificate rejected")
        config=dict(cfg,gateway=link)
        session=secrets.token_hex(32)
        rotated=secrets.token_hex(32)
        async def ready_gateway(ws):
            await ws.send(pack(dict(type="gateway_ready",sessionToken=session,deviceCredential=rotated,
                               knownPeerDevices=[dict(deviceId=PHONE,publicKey=public)])))
        async def receive(ws):
            msg=await get(ws)
            assert msg["type"]=="gateway_send" and msg["targetDeviceId"]==PHONE
            out=crypto.decrypt(msg["payload"],auth["deviceId"])
            await ws.send(pack(dict(type="gateway_accepted",clientMessageId=msg["clientMessageId"])))
            return out,msg["payload"]["counter"]

        async with node(root,config) as (p,info):
            ws,auth=await hello()
            assert auth["deviceId"]==info["deviceId"] and "token" in auth
            crypto=GatewayCrypto(auth["token"],auth["pairingId"],PHONE,private_key=key,
                peer_public_keys={auth["deviceId"]:auth["devicePublicKey"]},allow_new_peer_keys=False,allow_legacy=False)
            await ready_gateway(ws)
            for kind in ("hello","codex_snapshot","codex_queue_snapshot"):
                data,last=await receive(ws)
                assert data["type"]==kind
            async def send(ws,seq,msg):
                frame=dict(type="gateway_message",seq=seq,fromDeviceId=PHONE,fromDevicePublicKey=public,payload=msg)
                await ws.send(pack(frame))
                assert await get(ws)==dict(type="gateway_ack",seq=seq)

            envelope=crypto.encrypt(dict(type="codex_thread_request",threadId=A,id="read-1"),auth["deviceId"])
            await send(ws,1,envelope)
            data,last=await receive(ws)
            assert data["id"]=="read-1" and data["thread"]["messages"][-1]["id"]=="a29"
            assert (await manage(p,"status"))["devices"]==[dict(id=PHONE,name="A-rev",lan=True,remote=True)]
        async with node(root,config) as (p,info):
            ws,current=await hello()
            assert "token" not in current and current.get("sessionToken")==session
            assert current["lastReceivedSeq"]==1 and auth["devicePublicKey"]==current["devicePublicKey"]
            await ready_gateway(ws)
            for kind in ("hello","codex_snapshot","codex_queue_snapshot"):
                data,n=await receive(ws)
                assert data["type"]==kind and n>last and n>64
            await send(ws,2,envelope)
            await send(ws,3,crypto.encrypt(dict(type="ping",id="fresh"),auth["deviceId"]))
            answer,_=await receive(ws)
            assert answer["id"]=="fresh"
            await ws.close(code=1012)
            ws,retry=await hello()
            assert retry["sessionToken"]==session and retry["lastReceivedSeq"]==3
            await ws.send(pack(dict(type="gateway_ready",knownPeerDevices=[dict(deviceId=PHONE,publicKey="invalid")])))
            await asyncio.wait_for(ws.wait_closed(),3)
            ws,retry=await hello()
            assert retry["sessionToken"]==session and "deviceCredential" not in retry
            await ws.close(code=4001)
            ws,retry=await hello()
            assert retry["deviceCredential"]==rotated and "token" not in retry and "sessionToken" not in retry
            await ready_gateway(ws)
            for _ in range(3):
                await receive(ws)
            with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
                sock.bind((HOST,0))
                sock.setblocking(False)
                code=(await manage(p,"pair"))["code"]
                other=(await udp(sock,info,"pair",code=code))["token"]
                async with connect_as(info,other,OTHER) as second:
                    await ready(second,info)
                    assert len((await manage(p,"remove",phone=OTHER))["devices"])==1
                    await asyncio.wait_for(second.wait_closed(),4)
            await send(ws,4,crypto.encrypt(dict(type="ping",id="still-online"),auth["deviceId"]))
            assert (await receive(ws))[0]["id"]=="still-online"
            # Back-to-back frames: an authenticated counter must not execute
            # twice, even when it is given a different transport sequence.
            enc=lambda key: crypto.encrypt(dict(type="ping",id=key),auth["deviceId"])
            one=enc("first")
            for seq,payload in enumerate((one,one,enc("last")),5):
                await ws.send(pack(dict(type="gateway_message",seq=seq,fromDeviceId=PHONE,
                                        fromDevicePublicKey=public,payload=payload)))
            ids,acks=[],[]
            for _ in range(5):
                event=await get(ws)
                if event["type"]=="gateway_ack":
                    acks.append(event["seq"])
                else:
                    assert event["type"]=="gateway_send"
                    ids.append(crypto.decrypt(event["payload"],auth["deviceId"])["id"])
                    await ws.send(pack(dict(type="gateway_accepted",clientMessageId=event["clientMessageId"])))
            assert ids==["first","last"] and acks==[5,6,7]
            print("PASS 1012 reconnect, 4001 credential recovery and unrelated device removal without WSS disconnect")
            async with connect_as(info,token) as local:
                await ready(local,info)
                assert (await manage(p,"remove",phone=PHONE))["devices"]==[]
                await asyncio.wait_for(local.wait_closed(),3)
                await asyncio.wait_for(ws.wait_closed(),3)
                await rejected(info,token)
        async with node(root,config,fails=True) as reason:
            assert b"revoked" in reason
        print("PASS WSS, authenticated gateway resume, credential renewal, counter high-water, replay, pin and dual revoke")

async def repository_gateway(root,cfg):
    """Run the repository gateway on a disposable DB and certificate, never a VPS."""
    from gateway.starly_gateway import GatewayStore,StarlyGateway,_token_hash
    key,public=generate_device_identity()
    ctx,ca=server_cert(root,HOST)
    client_tls=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client_tls.load_verify_locations(cadata=base64.b64decode(ca))
    store=GatewayStore(root/"isolated.sqlite3")
    real=StarlyGateway({},store)
    seeded=asyncio.Queue()

    async def handler(ws):
        if not real.pairings:
            # Enrol only the test identity, then drop the provisioning socket.
            # All subsequent sockets go through the unmodified gateway handler.
            first=await get(ws)
            pair=first["pairingId"]
            real.pairings[pair]=_token_hash(first["token"])
            store.register_device(pair,PHONE,"phone",0,public)
            credential=store.issue_device_credential(pair,PHONE,"phone")
            await seeded.put((first,credential))
            await ws.close(code=1012)
            return
        await real.handle(ws)

    try:
        async with serve(handler,HOST,0,ssl=ctx,max_size=17*1024*1024) as server:
            url=f"wss://{HOST}:{addr(server)}/ws"
            link=dict(url=url,testCa=ca,phoneId=PHONE,publicKey=public)
            config=dict(cfg,gateway=link)
            async with node(root,config) as (_,info):
                first,credential=await asyncio.wait_for(seeded.get(),6)
                pc=info["deviceId"]
                assert first["deviceId"]==pc
                pair=first["pairingId"]
                crypto=GatewayCrypto(first["token"],pair,PHONE,private_key=key,
                    peer_public_keys={pc:first["devicePublicKey"]},allow_new_peer_keys=False,allow_legacy=False)
                async with connect(url,ssl=client_tls,proxy=None,max_size=17*1024*1024) as phone:
                    await phone.send(pack(dict(type="gateway_auth",role="phone",protocol=1,pairingId=pair,
                        deviceId=PHONE,deviceCredential=credential,devicePublicKey=public)))
                    assert (await get(phone))["type"]=="gateway_ready"

                    async def read():
                        for _ in range(10):
                            item=await get(phone)
                            if item["type"] in ("gateway_presence","gateway_accepted"):
                                continue
                            assert item["type"]=="gateway_message",item["type"]
                            assert item["fromDeviceId"]==pc and item["fromDevicePublicKey"]==first["devicePublicKey"]
                            msg=crypto.decrypt(item["payload"],pc)
                            await phone.send(pack(dict(type="gateway_ack",seq=item["seq"])))
                            return msg
                        raise AssertionError("no gateway response")

                    for kind in ("hello","codex_snapshot","codex_queue_snapshot"):
                        assert (await read())["type"]==kind
                    payload=crypto.encrypt(dict(type="codex_thread_request",id="cross",threadId=A),pc)
                    request=dict(type="gateway_send",targetDeviceId=pc,clientMessageId="read-fixture",payload=payload)
                    await phone.send(pack(request))
                    reply=await read()
                    assert reply["id"]=="cross" and reply["thread"]["messages"][-1]["id"]=="a29"
                    await phone.send(pack(request))
                    await phone.send(pack(dict(type="gateway_send",targetDeviceId=pc,clientMessageId="ping-fixture",
                        payload=crypto.encrypt(dict(type="ping",id="roundtrip"),pc))))
                    assert (await read())["id"]=="roundtrip"
    finally:
        store.close()
    print("PASS repository StarlyGateway with disposable SQLite, WSS, encrypted task page and duplicate delivery")

async def interrupted_submission(root,cfg,native,after_add):
    """Drop the lab node before durable intake or after a lost native add reply."""
    key,public=generate_device_identity()
    ctx,ca=server_cert(root,HOST)
    connections=asyncio.Queue()
    async def connect_bridge(ws):
        auth=await get(ws)
        await ws.send(pack(dict(type="gateway_ready",knownPeerDevices=[dict(deviceId=PHONE,publicKey=public)])))
        await connections.put((ws,auth))
        await ws.wait_closed()

    add="thread/queue/add"
    before=native.calls[add]
    uid=secrets.token_hex(16)
    async with serve(connect_bridge,HOST,0,ssl=ctx) as gw:
        link=dict(url=f"wss://{HOST}:{addr(gw)}/ws",testCa=ca,phoneId=PHONE,publicKey=public)
        config=dict(cfg,gateway=link)

        async def receive(kind):
            for _ in range(10):
                msg=await get(ws)
                if msg["type"]=="gateway_ack":
                    continue
                assert msg["type"]=="gateway_send"
                response=crypto.decrypt(msg["payload"],pc)
                await ws.send(pack(dict(type="gateway_accepted",clientMessageId=msg["clientMessageId"])))
                if response["type"]==kind:
                    return response
                assert response["type"]=="codex_queue_event",response["type"]
            raise AssertionError("gateway reply missing")

        def wrap(seq,data):
            return pack(dict(type="gateway_message",seq=seq,fromDeviceId=PHONE,fromDevicePublicKey=public,
                payload=crypto.encrypt(data,pc)))

        async with node(root,config) as (_,info):
            ws,auth=await asyncio.wait_for(connections.get(),5)
            pc=info["deviceId"]
            crypto=GatewayCrypto(auth["token"],auth["pairingId"],PHONE,private_key=key,
                peer_public_keys={pc:auth["devicePublicKey"]},allow_new_peer_keys=False,allow_legacy=False)
            for kind in ("hello","codex_snapshot","codex_queue_snapshot"):
                await receive(kind)
            native.pause_reply=add if after_add else "thread/queue/list"
            native.paused.clear()
            watch=wrap(1,dict(type="codex_watch",threadId=A))
            pending=wrap(2,dict(type="codex_send",threadId=A,syncSession=info["session"],
                deliveryMode="native_queue",id=uid,text="isolated test"))
            await ws.send(watch)
            await ws.send(pending)
            assert await get(ws)==dict(type="gateway_ack",seq=1)
            await asyncio.wait_for(native.paused.wait(),4)
            # Closing only this child node's control pipe stops the service
            # while the native read / write reply is deliberately withheld.
        async with node(root,config) as (_,second):
            ws,auth=await asyncio.wait_for(connections.get(),5)
            assert auth["lastReceivedSeq"]==1 and second["session"]!=info["session"]
            for kind in ("hello","codex_snapshot","codex_queue_snapshot"):
                await receive(kind)
            await ws.send(pending)
            assert (await receive("error"))["id"]==uid
            await ws.send(wrap(3,dict(type="codex_queue_receipt_request",threadId=A,queueId=uid,id="lookup")))
            receipt=await receive("codex_queue_receipt")
            assert receipt["status"]==("found" if after_add else "unknown")
            assert not after_add or receipt["item"]["queueId"]==uid
            assert native.calls[add]==before+int(after_add)
            assert sum(r["clientUserMessageId"]==uid for r in native.rows[A])==int(after_add)
    print("PASS interrupted WSS intake:", "original add recovered once" if after_add else "no add, stale session rejected")

async def main(root):
    for t in (A,B):
        (root/t).mkdir()
        (root/t/"snapshot.jsonl").write_bytes(b"".join(appended(i) for i in range(30)))
    native=Native()
    async with serve(native.handle,HOST,0) as proxy:
        cfg=dict(desktop=True,threads=[dict(id=A,title="A"),dict(id=B,title="B")],proxyPort=addr(proxy),proxyKey=native.key)
        token=await lan(root,cfg)
        await gateway(root,cfg,token)
        with tempfile.TemporaryDirectory(prefix="starly-node-") as folder:
            separate=Path(folder)
            for task in (A,B):
                (separate/task).mkdir()
                (separate/task/"snapshot.jsonl").write_bytes((root/task/"snapshot.jsonl").read_bytes())
            await repository_gateway(separate,cfg)
        assert not native.calls
        print("PASS no native RPC calls in desktop pairing and read-only WSS tests")
        for after_add in (False,True):
            with tempfile.TemporaryDirectory(prefix="starly-node-") as folder:
                separate=Path(folder)
                for task in (A,B):
                    (separate/task).mkdir()
                    (separate/task/"snapshot.jsonl").write_bytes((root/task/"snapshot.jsonl").read_bytes())
                await interrupted_submission(separate,cfg,native,after_add)
    if "--tray" in sys.argv:
        proc=await asyncio.create_subprocess_exec(str(EXE),"--tray-demo","--smoke",cwd=root,
            stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
        try:
            out,err=await asyncio.wait_for(proc.communicate(),10)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise
        assert proc.returncode==0,err
        assert json.loads(out)==dict(tray=True,emptyTasks=True,cleaned=True)
        print("PASS Windows tray registered, modified, closed and scratch files removed")

if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="starly-node-") as path:
        asyncio.run(main(Path(path)))
