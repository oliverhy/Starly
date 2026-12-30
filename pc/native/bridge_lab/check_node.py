"""Rust stage 2: private loopback fixtures only. Never start a daemon or open a user profile."""
import asyncio
import base64
from collections import Counter, defaultdict
from contextlib import asynccontextmanager
import json
from pathlib import Path
import secrets
import sys
import tempfile
import time
import uuid

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed, InvalidStatus

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from gateway_crypto import GatewayCrypto, generate_device_identity
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "offline_core"))
from bench import appended

A, B = (str(uuid.uuid4()) for _ in range(2))
EXE = Path(sys.argv[1]).resolve()
HOST = "127.0.0.1"
LIMIT = 17 * 1024 * 1024
def pack(v):
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))

def expires():
    return int(time.time() * 1000) + 20000

def addr(server):
    return server.sockets[0].getsockname()[1]

async def get(ws):
    return json.loads(await asyncio.wait_for(ws.recv(), 6))

class Native:
    def __init__(self):
        self.key = secrets.token_hex(32)
        self.calls = Counter()
        self.rows = defaultdict(list)
        self.active = {}
        self.drop = set()
        self.goal = None
        self.move = False
        self.reject = False
        self.subscribers = None
        self.pause_reply = None
        self.paused = asyncio.Event()

    async def handle(self, ws):
        listener = False
        try:
            async for raw in ws:
                msg = json.loads(raw)
                method, p = msg["method"], msg["params"]
                if method == "initialized":
                    if listener and self.subscribers is not None:
                        self.subscribers.put_nowait(ws)
                    continue
                self.calls[method] += 1
                if method == "initialize":
                    listener = p["labEventsOnly"]
                    result = dict(labNonce=p["labNonce"], labTestKey="" if self.reject else self.key)
                else:
                    assert not self.reject and not listener
                    result = self.reply(method, p)
                if method == self.pause_reply:
                    self.pause_reply = None
                    self.paused.set()
                    await ws.wait_closed()
                    return
                if method in self.drop:
                    self.drop.remove(method)
                    await ws.close()
                    return
                await ws.send(pack({"id":msg["id"], "result":result}))
        except ConnectionClosed:
            pass

    def reply(self, method, p):
        t = p["threadId"]
        assert t in (A, B)
        rows = self.rows[t]
        if method == "thread/read":
            return {"thread":{"id":t, "status":{"type":"active" if t in self.active else "idle"}}}
        if method == "thread/turns/list":
            return {"data":[{"id":self.active.get(t, "done"), "status":"inProgress" if t in self.active else "completed"}]}
        if method == "thread/goal/get":
            return {"goal":self.goal}
        if method == "thread/queue/list":
            n = int(p.get("cursor", 0))
            return {"data":rows[n:n+1], "nextCursor":str(n+1) if n+1 < len(rows) else None}
        if method == "thread/queue/add":
            row = dict(id=uuid.uuid4().hex, clientUserMessageId=p["clientUserMessageId"], input=p["input"])
            rows.append(row)
            return {"queuedSubmission":row}
        if method == "turn/steer":
            assert self.active[t] == p["expectedTurnId"]
            return {"turnId":self.active[t]}
        row = next(r for r in rows if r["id"] == p["queuedSubmissionId"])
        if method == "thread/queue/update":
            row["input"] = p["input"]
            return {"queuedSubmission":row}
        if method == "thread/queue/delete":
            rows.remove(row)
            if self.move:
                self.move = False
                self.active[t] = "new-turn"
            return {"deleted":True}
        if method == "thread/queue/start":
            assert t not in self.active and row is rows[0]
            rows.pop(0)
            self.active[t] = "started"
            return {"turn":{"id":"started", "status":"inProgress"}}
        raise AssertionError(method)

@asynccontextmanager
async def node(root, cfg, *, fails=False, executable=EXE):
    proc = await asyncio.create_subprocess_exec(str(executable), "--node", str(root), cwd=root,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        proc.stdin.write((pack(cfg)+"\n").encode())
        raw = await asyncio.wait_for(proc.stdout.readline(), 12)
        if not raw:
            reason = await proc.stderr.read()
            assert fails and await proc.wait() == 2, reason
            yield reason
        else:
            assert not fails, "unsafe startup"
            yield proc, json.loads(raw)
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), 4)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise
        assert proc.returncode == (2 if fails else 0), await proc.stderr.read()

class Client:
    def __init__(self, ws, cfg):
        self.ws, self.session = ws, cfg["session"]
        self.seq, self.events = 0, []

    async def read(self):
        msg = await get(self.ws)
        self.seq += 1
        assert msg["syncStreamSeq"] == self.seq
        return msg

    async def request(self, kind, t=A, **params):
        v = dict(type=kind, threadId=t, syncSession=self.session, id=uuid.uuid4().hex)
        v.update(params)
        await self.ws.send(pack(v))
        while True:
            result = await self.read()
            if result.get("id") == v["id"]:
                return result
            self.events.append(result)

    async def watch(self, t):
        await self.ws.send(pack(dict(type="codex_watch",threadId=t)))
        assert (await self.request("ping"))["type"] == "pong"

    async def send(self, key, text="test private queue", t=A, **opts):
        return await self.request("codex_image_send" if "imageData" in opts else "codex_send",
            t, id=key, text=text, deliveryMode="native_queue", **opts)

    async def action(self, kind, key, **opts):
        opts.setdefault("expiresAt",expires())
        return await self.request("codex_queue_"+kind, queueId=key, **opts)

    async def receipt(self, key):
        return (await self.request("codex_queue_receipt_request", queueId=key))["item"]

    async def until(self, key, state):
        async with asyncio.timeout(8):
            while True:
                item = await self.receipt(key)
                if item and item["state"] == state:
                    return item
                await asyncio.sleep(.08)

def uri(cfg):
    return f"ws://{HOST}:{cfg['port']}/?token={cfg['token']}"

@asynccontextmanager
async def client(cfg, t=A):
    async with connect(uri(cfg)+"&deviceId=unit", proxy=None, max_size=LIMIT) as ws:
        c = Client(ws, cfg)
        for kind in ["hello","codex_snapshot","codex_queue_snapshot"]:
            r = await c.read()
            assert r["type"] == kind
            if kind == "codex_snapshot":
                assert {x["id"] for x in r["threads"]} == {A,B}
        if t:
            await c.watch(t)
        yield c

async def sync_check(proc, cfg, root):
    for url, opts in [(uri(cfg)+"1",{}), (uri(cfg),{"origin":"http://localhost"}), (uri(cfg)+"&token=bad",{})]:
        try:
            async with connect(url, proxy=None, **opts):
                raise AssertionError("bad handshake")
        except InvalidStatus as ex:
            assert ex.response.status_code == 403
    async with client(cfg) as a, client(cfg, B) as b:
        page = "codex_thread_request"
        first = (await a.request(page, historyMode="text", limit=15))["thread"]
        assert sum(r["role"] in ("user","assistant") for r in first["messages"]) == 15
        older = (await a.request(page, beforeMessageId=first["historyCursor"], historyMode="text"))["thread"]
        assert older["messages"] and not set(r["id"] for r in first["messages"]).intersection(r["id"] for r in older["messages"])
        assert (await b.request(page,B))["thread"]["messages"][-1]["id"] == "a19"
        def push(method, **params):
            event = {"method":method, "now":first["messages"][-1]["timestamp"]+60,
                     "params":{"threadId":A,"turnId":"stream", **params}}
            proc.stdin.write((pack({"events":[event]})+"\n").encode())
        push("turn/started")
        assert (await a.read())["thread"]["status"] == "active"
        summary = await b.read()
        assert summary["type"] == "codex_task_delta" and "messages" not in summary["thread"]
        for token in "甲🌀乙":
            push("item/agentMessage/delta",itemId="live",delta=token)
            last = (await a.read())["thread"]
        assert last["messages"][0]["text"] == "甲🌀乙"
        push("item/completed",item={"id":"live","type":"agentMessage","phase":"final_answer","text":"final"})
        push("turn/completed",turn={"id":"stream","status":"completed"})
        assert (await a.read())["thread"]["messages"][0]["text"] == "final"
        assert (await a.read())["thread"]["status"] == "idle"

    async with client(cfg) as a:
        resume = dict(contentSession=a.session,afterContentSequence=last["contentSequence"])
        replay = await a.request(page, **resume)
        assert [e["contentBase"] for e in replay["contentReplay"]] == [last["contentSequence"],last["contentSequence"]+1]
        assert replay["contentReplay"][-1]["status"] == "idle"
        full = (await a.request(page, contentSession="stale",afterContentSequence=1))["thread"]
        assert full["updateMode"] == "latest" and [r["text"] for r in full["messages"] if r["id"]=="live"] == ["final"]
        baseline=(await a.request(page,B))["thread"]
        with (root/B/"snapshot.jsonl").open("ab") as f:
            f.write(appended(20))
        hint = await a.read()
        assert hint["type"]=="codex_task_delta" and hint["thread"]["id"]==B
        assert hint["thread"]["contentSequence"]>baseline["contentSequence"]
        assert (await a.request(page, B, **resume))["thread"]["messages"][-1]["id"] == "a20"
        assert (await a.send("unknown",t=B))["type"] == "error"
        assert (await a.send("wrong",syncSession="stale"))["type"] == "error"
    print("PASS sync: auth, separate watches, history, stream, replay, stale cursor and session")

def record(kind, turn, **kw):
    return (pack(dict(type="event_msg", payload=dict(type=kind,turn_id=turn,**kw)))+"\n").encode()

async def queue_check(cfg, native, root):
    async with client(cfg) as a, client(cfg) as b:
        add, update = "thread/queue/add", "thread/queue/update"
        native.reject = True
        assert (await a.send("bad-auth"))["type"]=="error" and not native.calls[add]
        native.reject = False
        native.drop.add(add)
        ack, dup = await asyncio.gather(a.send("first"), b.send("first"))
        assert all(v["type"] == "ack" for v in (ack, dup))
        assert sum(v["duplicate"] for v in (ack,dup))==1 and native.calls[add]==1
        assert (await a.send("first","conflict"))["type"]=="error"
        assert (await a.send("other"))["queueItem"]["position"]==2 and native.calls[add]==2
        assert (await a.action("continue","other"))["type"]=="error"
        assert (await a.action("cancel","other",expiresAt=1))["type"]=="error"
        assert (await a.action("cancel","other"))["queueItem"]["state"]=="canceled"
        native.drop.add(update)
        assert (await a.action("edit","first",text="new",textRevision=0))["type"]=="error"
        row = await b.receipt("first")
        assert row["text"]=="new" and row["textRevision"]==1
        assert (await b.action("edit","first",text="raced",textRevision=0))["type"]=="error"
        assert (await a.send("first"))["queueItem"]["text"]=="new" and native.calls[update]==1
        native.goal = {"status":"active"}
        assert (await b.action("continue","first"))["type"]=="error"
        native.goal = None
        assert (await a.action("continue","first"))["queueItem"]["verifying"]
        assert (await a.action("continue","first"))["type"]=="error"
        assert native.calls["thread/queue/start"]==1
        snap = root/A/"snapshot.jsonl"
        def append(raw):
            with snap.open("ab") as f:
                f.write(raw)
        append(record("item_completed","x",item=dict(type="UserMessage",client_id="wrong",text="new")))
        append(record("task_complete","x"))
        r = record("item_completed","started",item=dict(type="UserMessage",client_id="first"))
        append(r[:-1])
        await asyncio.sleep(1.7)
        assert not (await a.receipt("first"))["deliveryConfirmed"]
        append(r[-1:]+record("task_complete","unrelated"))
        assert (await a.until("first","running"))["receiptTurnId"]=="started"
        append(record("task_complete","started"))
        assert (await b.until("first","completed"))["deliveryConfirmed"]
        assert (await a.send("wrong"))["type"]=="error"
        print("PASS queue: lost add/edit replies, two clients, dedup, stale edits, cancel, goal, exact partial receipts")
        assert (await b.send("guide"))["queueItem"]["steerTurnId"]=="started"
        assert (await a.action("steer","guide",turnId="wrong"))["type"]=="error"
        native.move = True
        assert (await a.action("steer","guide",turnId="started"))["type"]=="error"
        assert (await b.receipt("guide"))["canRestoreToQueue"] and not native.calls["turn/steer"]
        assert (await b.action("continue","guide",restoreQueuedItem=True))["type"]=="ack"
        assert (await b.action("steer","guide",turnId="new-turn"))["type"]=="ack"
        assert (await b.action("steer","guide",turnId="new-turn"))["type"]=="error"
        assert native.calls["turn/steer"]==1
        append(record("item_completed","new-turn",item=dict(type="UserMessage",clientId="guide"))+record("turn_aborted","new-turn"))
        await a.until("guide","canceled")
        native.active.clear()
        images = ["data:image/png;base64,"+base64.b64encode(b"\x89PNG\r\n\x1a\n"+bytes([i])).decode() for i in (1,2)]
        assert (await b.send("pics",imageData=["invalid"]))["type"]=="error"
        assert (await b.send("pics",imageData=images))["queueItem"]["imageCount"]==2
        assert (await a.action("edit","pics",textRevision=0,text="changed"))["queueItem"]["text"]=="changed"
        assert [x["url"] for x in native.rows[A][0]["input"][1:]] == images
        print("PASS queue: steer turn race, manual restore, cancellation receipt, multiple images and edited text")

async def stream_test(root, cfg, native):
    native.subscribers = asyncio.Queue()
    try:
        async with node(root,dict(cfg,listenEvents=True)) as (_, info):
            ws = await asyncio.wait_for(native.subscribers.get(), 5)
            async with client(info,B) as phone:
                async def thread_frame(kind="codex_thread"):
                    # The same socket also receives queue updates from A.
                    # Check that independent channel instead of treating every
                    # server push as text, or dropping arbitrary errors.
                    for _ in range(12):
                        msg = await phone.read()
                        if msg["type"]=="codex_queue_event":
                            assert msg["item"]["queueId"]=="pics" and msg["item"]["threadId"]==A
                            phone.events.append(msg)
                            continue
                        assert msg["type"]==kind and msg["thread"]["id"]==B, msg["type"]
                        return msg["thread"]
                    raise AssertionError("stream starved by queue events")
                async def event(kind,**kw):
                    await ws.send(pack({"method":kind,"params":{"threadId":B,"turnId":"batch",**kw}}))
                await event("turn/started")
                assert (await thread_frame())["status"]=="active"
                snapshot = await phone.request("codex_snapshot_request")
                assert next(t for t in snapshot["threads"] if t["id"]==B)["status"]=="active"
                # Force this interleaving even on very fast test machines.
                async with client(info,A) as other:
                    await other.until("pics","native_queued")
                    edit=await other.action("edit","pics",text="stream-test",textRevision=1)
                    assert edit["type"]=="ack" and edit["queueItem"]["textRevision"]==2
                part = "流式💡"
                for _ in range(96):
                    await event("item/agentMessage/delta",itemId="tokens",delta=part)
                await event("item/completed",item={"type":"agentMessage","id":"tokens","phase":"final_answer","text":part*96+"!"})
                await event("turn/completed",turn={"id":"batch","status":"completed"})

                seen = []
                while True:
                    row = await thread_frame()
                    seen.extend(r["text"] for r in row.get("messages",[]) if r["id"]=="tokens")
                    if row.get("status")=="idle":
                        break
                assert 2<=len(seen)<96 and seen[-2:]==[part*96,part*96+"!"], [(len(x),x[-4:]) for x in seen]
                for first, second in zip(seen,seen[1:]):
                    assert second.startswith(first)
                await ws.close()
                await thread_frame("codex_task_delta")
                assert any(m["type"]=="codex_queue_event" and m["item"]["textRevision"]==2 for m in phone.events)
                full = await phone.request("codex_thread_request",B,contentSession=info["session"],
                                           afterContentSequence=row["contentSequence"])
                assert full["thread"]["updateMode"]=="latest"
                assert [v["text"] for v in full["thread"]["messages"] if v["id"]=="tokens"]==[part*96+"!"]
                print(f"PASS feed: 96 deltas -> {len(seen)-1} updates plus final; idle; reconnect invalidation")
    finally:
        native.subscribers = None

async def relay_test(root, cfg, native):
    private, public = generate_device_identity()
    channel = asyncio.Queue()
    async def accept(ws):
        await channel.put(ws)
        await ws.wait_closed()

    async with serve(accept, HOST, 0, max_size=LIMIT) as gw:
        relay = dict(port=addr(gw),publicKey=public)
        async with node(root,dict(cfg,relay=relay)) as (_, info):
            async def opened():
                ws = await asyncio.wait_for(channel.get(), 6)
                auth = await get(ws)
                assert auth["type"]=="gateway_auth" and auth["role"]=="bridge"
                await ws.send(pack(dict(type="gateway_ready", knownPeerDevices=[
                    dict(deviceId="phone-lab",publicKey=public)])))
                return ws, auth
            ws, auth = await opened()
            crypto = GatewayCrypto(auth["token"],auth["pairingId"],"phone-lab",
                 private_key=private,peer_public_keys={auth["deviceId"]:auth["devicePublicKey"]},
                 allow_new_peer_keys=False,allow_legacy=False)
            async def accepted(frame):
                assert frame["type"]=="gateway_send" and frame["targetDeviceId"]=="phone-lab"
                await ws.send(pack(dict(type="gateway_accepted", clientMessageId=frame["clientMessageId"])))
                return crypto.decrypt(frame["payload"],auth["deviceId"])
            # A fresh hello replaces the obsolete bootstrap.
            first = await get(ws)
            await ws.close()
            ws, auth2 = await opened()
            assert auth == auth2
            retry = await get(ws)
            assert retry["clientMessageId"] != first["clientMessageId"]
            for seq,kind in enumerate(("hello","codex_snapshot","codex_queue_snapshot"),1):
                data = await accepted(retry if seq==1 else await get(ws))
                assert data["type"]==kind and data["syncStreamSeq"]==seq
            def encrypt(v):
                return crypto.encrypt(v,auth["deviceId"])
            def wrap(seq,payload):
                return dict(type="gateway_message",fromDeviceId="phone-lab",fromDevicePublicKey=public,seq=seq,payload=payload)
            async def delivery(msg):
                await ws.send(pack(msg))
                while True:
                    frame = await get(ws)
                    if frame["type"]=="gateway_ack":
                        assert frame["seq"]==msg["seq"]
                        break
                    # Only asynchronous state events can precede the incoming delivery ack.
                    assert (await accepted(frame))["type"]=="codex_queue_event"
            async def response(key):
                while True:
                    result = await accepted(await get(ws))
                    if result.get("id")==key:
                        return result
                    assert result["type"]=="codex_queue_event"
            await delivery(wrap(1,encrypt(dict(type="codex_watch",threadId=B))))
            await delivery(wrap(2,encrypt(dict(type="codex_thread_request",id="read",threadId=B))))
            assert (await response("read"))["thread"]["messages"][-1]["id"]=="a20"
            msg = dict(type="codex_send",threadId=B,syncSession=info["session"],deliveryMode="native_queue",
                       id="relay-msg",text="test private queue")
            env = encrypt(msg)
            adds = native.calls["thread/queue/add"]
            await delivery(dict(wrap(3,env),fromDeviceId="other"))
            await delivery(wrap(4,dict(env,version=1)))
            await delivery(wrap(5,dict(env,tag="AAAAAAAAAAAAAAAAAAAAAA==")))
            await delivery(dict(wrap(6,env),fromDevicePublicKey="wrong"))
            assert native.calls["thread/queue/add"]==adds
            await delivery(wrap(7,env))
            # Drop a business reply, keep its ID and ciphertext across reconnect.
            lost = await get(ws)
            await ws.close()
            ws, auth3 = await opened()
            assert auth3 == dict(auth,lastReceivedSeq=7)
            again = await get(ws)
            assert lost == again
            assert (await accepted(again))["duplicate"] is False
            for kind in ("hello","codex_snapshot","codex_queue_snapshot"):
                assert (await accepted(await get(ws)))["type"]==kind
            await delivery(wrap(7,env))
            await delivery(wrap(8,encrypt(dict(type="codex_watch",threadId=B))))
            await delivery(wrap(7,env))
            await delivery(wrap(9,env))
            await delivery(wrap(10,encrypt(msg)))
            assert (await response("relay-msg"))["duplicate"] is True
            async with client(info,B) as phone:
                assert (await phone.send("relay-msg",t=B))["duplicate"] is True
            assert native.calls["thread/queue/add"]==adds+1
            print("PASS relay: Python/Rust v2, reconnect, no downgrade, pinned peer, authentication, replay and LAN dedup")

async def fast_test(root,cfg,native):
    start="thread/queue/start"
    add="thread/queue/add"
    n=native.calls[start]
    fast=dict(cfg,fastStart=True)
    async with node(root,fast) as (_,info):
        async with client(info,B) as c:
            assert (await c.send("bad-model",t=B,model="unsupported"))["type"]=="error"
            assert native.calls[start]==n
            native.goal={"status":"active"}
            assert (await c.send("held",t=B))["type"]=="ack"
            assert native.calls[start]==n
            assert (await c.action("cancel","held",t=B))["type"]=="ack"
            native.goal=None
            native.drop.add(start)
            r=await c.send("fast",t=B)
            assert r["queueItem"]["verifying"] and native.calls[start]==n+1
            assert not r["queueItem"]["deliveryConfirmed"]
            assert (await c.send("fast",t=B))["duplicate"]
            assert native.calls[start]==n+1
            n_add=native.calls[add]
            assert (await c.send("busy",t=B))["queueItem"]["steerTurnId"]=="started"
            assert native.calls[start]==n+1
            native.active.clear()
    async with node(root,fast) as (_,info):
        async with client(info,B) as c:
            # Neither the ambiguous start nor the now-idle busy item may auto-dispatch on reload.
            await asyncio.sleep(1.7)
            assert (await c.send("busy",t=B))["duplicate"]
            assert (await c.send("fast",t=B))["duplicate"]
            assert native.calls[start]==n+1 and native.calls[add]==n_add+1
            assert (await c.action("cancel","busy",t=B))["type"]=="ack"
            assert (await c.send("fresh",t=B))["type"]=="ack"
            assert native.calls[start]==n+2
            assert (await c.send("fresh",t=B))["duplicate"]
            assert native.calls[start]==n+2
            native.active.clear()
    print("PASS fast start: exact idle head only, no goal or active takeover, no retry after RPC loss or reload")

async def main(root):
    for t,n in ((A,120),(B,20)):
        (root/t).mkdir()
        (root/t/"snapshot.jsonl").write_bytes(b"".join(appended(i) for i in range(n)))
    native = Native()
    async with serve(native.handle,HOST,0,max_size=LIMIT) as server:
        cfg = dict(threads=[dict(id=A,title="任务甲"),dict(id=B,title="任务乙")],
                   proxyKey=native.key,proxyPort=addr(server),journalKey=secrets.token_hex(32))
        async with node(root,cfg) as (proc, runtime):
            async with node(root,cfg,fails=True) as reason:
                assert b"already open" in reason
            await sync_check(proc,runtime,root)
            await queue_check(runtime,native,root)
        assert b"test private queue" not in (root/"lab-queue.v1").read_bytes()
        adds = native.calls["thread/queue/add"]
        async with node(root,cfg) as (_, runtime2):
            async with client(runtime2) as c:
                assert (await c.send("first"))["queueItem"]["state"]=="completed"
                assert (await c.send("stale",syncSession=runtime["session"]))["type"]=="error"
                assert (await c.receipt("pics"))["imageCount"]==2
                assert native.calls["thread/queue/add"]==adds
        async with node(root,dict(cfg,journalKey=secrets.token_hex(32)),fails=True) as reason:
            assert b"journal" in reason
        await stream_test(root,cfg,native)
        await fast_test(root,cfg,native)
        await relay_test(root,cfg,native)
        with (root/"lab-queue.v1").open("ab") as f:
            f.write(b"incomplete")
        async with node(root,cfg,fails=True) as reason:
            assert b"truncated journal" in reason
        print("PASS restart: lock, dedup, restored images, invalid key, interrupted journal")

if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="starly-node-") as folder:
        asyncio.run(main(Path(folder)))
