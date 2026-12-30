"""Ephemeral loopback client: an isolated snapshot, never a live Starly endpoint."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from websockets.sync.client import connect
from websockets.exceptions import InvalidStatus

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "offline_core"))
from bench import appended

def sync(ws, packet):
    ws.send(json.dumps(packet))
    return json.loads(ws.recv(timeout=5))

def hello(ws):
    assert json.loads(ws.recv(timeout=4))["labReadOnly"]
    assert json.loads(ws.recv(timeout=4))["type"]=="codex_snapshot"

def check(p,path,usb=False):
    runtime=json.loads(p.stdout.readline())
    t=runtime["thread"]
    uri=f"ws://127.0.0.1:{runtime['port']}/?token={runtime['token']}"
    origin="http://127.0.0.1"
    allowed={"origin":origin} if usb else {}
    for bad,options in [(uri+'x',allowed),(uri,{"origin":"http://localhost"}),
        (uri,{} if usb else {"origin":origin}),
        (uri,{"origin":origin,"additional_headers":{"Origin":origin}})]:
        try:
            with connect(bad,proxy=None,open_timeout=3,**options):
                raise AssertionError("unauthorized handshake")
        except InvalidStatus as ex:
            assert ex.response.status_code==403
    req={"type":"codex_thread_request","threadId":t,"id":"a","historyMode":"text","limit":15}
    with connect(uri,proxy=None,**allowed) as ws:
        hello(ws)
        for kind in ["codex_queue_edit","codex_send","codex_queue_cancel","input","codex_turn_steer","codex_resource_request"]:
            assert sync(ws,dict(req,type=kind))["type"]=="error"
        assert sync(ws,dict(req,threadId="wrong"))["type"]=="error"
        latest=sync(ws,req)["thread"]
        first=latest["messages"]
        assert len([r for r in first if r['role'] in ('user','assistant')])==15
        assert latest['updateMode']=='latest' and first[-1]['id']=='a99'
        before=latest["historyCursor"]
        older=sync(ws,dict(req,beforeMessageId=before))["thread"]
        assert older['updateMode']=='older' and older['messages']
        assert not ({r['id'] for r in first}&{r['id'] for r in older['messages']})
        with path.open("ab") as f:
            f.write(appended(100))
        assert sync(ws,req)['thread']['messages'][-1]['id']=='a100'
        ws.send(json.dumps({"type":"codex_watch","threadId":t}))
        assert sync(ws,{"type":"ping"})["type"]=="pong"
        def push(method,**params):
            # appended() uses a fixed 2026-11-29 clock. Replay after the last
            # row, not before the start of a truncated history window.
            ev={"method":method,"now":first[-1]["timestamp"]+60,"params":{"turnId":"tx","threadId":t,**params}}
            p.stdin.write(json.dumps({"events":[ev]}).encode()+b"\n")
            p.stdin.flush()
        push("turn/started")
        assert json.loads(ws.recv(timeout=3))['thread']['status']=='active'
        for i,delta in enumerate(["正在","测试","💡"]):
            push("item/agentMessage/delta",itemId="msg",delta=delta)
            row=json.loads(ws.recv(timeout=3))["thread"]
            assert row["updateMode"]=="delta" and row["messages"][0]["text"]==["正在","正在测试","正在测试💡"][i]
        push("item/completed",item={"type":"agentMessage","id":"msg","phase":"final_answer","text":"已完成"})
        assert json.loads(ws.recv(timeout=3))["thread"]["messages"][0]["text"]=="已完成"
        push("turn/completed",turn={"id":"tx","status":"completed"})
        assert json.loads(ws.recv(timeout=3))["thread"]["status"]=="idle"
        push("item/agentMessage/delta",itemId="msg",delta="late")
        assert sync(ws,{"type":"ping"})["type"]=="pong"
    with connect(uri,proxy=None,**allowed) as ws:
        hello(ws)
        rows=sync(ws,req)['thread']['messages']
        assert [x['text'] for x in rows if x['id']=='msg']==['已完成']
        assert all('late' not in m['text'] for m in rows)
    print("PASS: loopback authentication, read-only, history, incremental tail, deltas, final, reconnect")

def main(usb=False):
    with tempfile.TemporaryDirectory() as folder:
        path=Path(folder)/"snapshot.jsonl"
        path.write_bytes(b"".join(appended(i) for i in range(100)))
        mode="--serve-usb" if usb else "--serve"
        with subprocess.Popen([sys.argv[1],mode,path],cwd=folder,stdin=subprocess.PIPE,stdout=subprocess.PIPE) as proc:
            try:
                check(proc,path,usb)
            finally:
                proc.stdin.close()
                proc.wait(timeout=5)
            assert proc.returncode==0

if __name__=="__main__":
    main()
    if "--usb" in sys.argv[2:]:
        main(True)
