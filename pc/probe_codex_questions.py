"""Opt-in, offline proof using a disposable Codex profile and local Responses fixture."""
import asyncio
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

LONG_WAIT = '--long-wait' in sys.argv

TOOL = "request_user_input_async"
ARGS = {"questions": [{"title": "Which color?", "options": ["Blue", "Green"]}]}
ID = "call_starly_color_01"


async def responses(reader, writer, seen):
    try:
        header = (await reader.readuntil(b"\r\n\r\n")).decode("ascii")
        length = next(int(line.split(":")[1]) for line in header.splitlines() if line.lower().startswith("content-length:"))
        data = await reader.readexactly(length)
        if not header.startswith("POST "):
            return
        seen.append(data)
        i = len(seen)
        item = ({"type": "function_call", "name": TOOL, "arguments": json.dumps(ARGS),
                 "call_id": ID, "id": "fc_1", "status": "completed"} if i == 1 else
                {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
                 "content": [{"type": "output_text", "text": "done"}]})
        resp = {"id": f"resp_{i}", "status": "completed", "output": [item]}
        events = [{"type": "response.created", "response": {"id": resp["id"]}},
                  {"type": "response.output_item.added", "output_index": 0, "item": item},
                  {"type": "response.output_item.done", "output_index": 0, "item": item},
                  {"type": "response.completed", "response": resp}]
        body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()
        writer.write(f"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\nContent-Length: {len(body)}\r\n\r\n".encode()+body)
        await writer.drain()
    finally:
        writer.close()


@contextlib.asynccontextmanager
async def server(exe, home):
    env = {k: v for k,v in os.environ.items() if k.upper() in {
        "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC", "PATH", "PATHEXT", "SYSTEMDRIVE", "LANG"}}
    env.update(CODEX_HOME=str(home), USERPROFILE=str(home), HOME=str(home), LOCALAPPDATA=str(home),
               NO_PROXY="127.0.0.1,localhost", HTTP_PROXY="http://127.0.0.1:1",
               HTTPS_PROXY="http://127.0.0.1:1", ALL_PROXY="http://127.0.0.1:1",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    # Do not let short-lived Windows child processes inherit the disposable
    # profile as a working directory. The read-only thread uses the same cwd.
    proc = await asyncio.create_subprocess_exec(exe, "app-server", "--stdio", env=env, cwd=home.parent,
        stdin=-1, stdout=-1, stderr=-3, limit=2**22, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))

    def send(**fields):
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", **fields}).encode()+b"\n")

    async def wait(method=None, params=None):
        if method:
            send(id=1, method=method, params=params)
        while raw := await asyncio.wait_for(proc.stdout.readline(), 175 if LONG_WAIT else 30):
            frame = json.loads(raw)
            if "error" in frame:
                raise ValueError(str(frame["error"])[:320])
            if method and "result" in frame:
                return frame["result"]
            if "id" in frame:
                print("DESKTOP REQUEST", frame.get("method"))
                send(id=frame["id"],result={"contentItems":[{"type":"inputText","text":"desktop"}],"success":True})
            if frame.get("method") == "error":
                raise ValueError(str(frame["params"])[:320])
            if frame.get("method") == "turn/completed":
                return frame["params"]["turn"]["status"]
        raise RuntimeError("App server stopped")
    try:
        await wait("initialize", {"clientInfo":{"name":"starly_offline","version":"1.0.0"},
                                  "capabilities":{"experimentalApi":True}})
        send(method="initialized")
        yield wait
    finally:
        proc.stdin.close()
        await proc.stdin.wait_closed()
        try:
            await asyncio.wait_for(proc.wait(), 3)
        except TimeoutError:
            proc.kill()
            await proc.wait()
        finally:
            # A transient child can still hold the Windows stdout handle.
            proc._transport.close()
            await asyncio.sleep(.05)

async def test(exe, home, cmd, mobile):
    seen = []
    async with await asyncio.start_server(lambda r,w:responses(r,w,seen),"127.0.0.1",0) as srv:
        port = srv.sockets[0].getsockname()[1]
        config = f'''model = "gpt-5"
model_provider = "starly_offline"
[model_providers.starly_offline]
name = "starly_offline"
base_url = "http://127.0.0.1:{port}/v1"
wire_api = "responses"
[features]
hooks = true
plugins = false
[analytics]
enabled = false
'''
        (home / "config.toml").write_text(config, encoding="utf8")
        from pc.phone_question_hook import HOOK_WATCHDOG_SECONDS
        group = {"matcher": "^request_user_input_async$", "hooks": [{"type":"command","command":cmd,"timeout":HOOK_WATCHDOG_SECONDS}]}
        (home / "hooks.json").write_text(json.dumps({"hooks":{"PreToolUse":[group]}}),encoding="utf8")
        async with server(exe,home) as call:
            info = (await call("hooks/list",{"cwds":[str(home.parent)]}))["data"][0]
            hook, = [h for h in info["hooks"] if h.get("command")==cmd and Path(h["sourcePath"]) == home/"hooks.json"]
            assert hook["matcher"] == group["matcher"]
            config += f'\n[hooks.state.{json.dumps(hook["key"])}]\ntrusted_hash={json.dumps(hook["currentHash"])}\n'
        (home / "config.toml").write_text(config,encoding="utf8")
        async with server(exe,home) as call:
            t = await call("thread/start",{"cwd":str(home.parent),"sandbox":"read-only","approvalPolicy":"never",
                "dynamicTools":[{"name":TOOL,"description":"Ask one question","type":"function",
                                 "inputSchema":{"type":"object","properties":{"questions":{"type":"array"}}}}]})
            thread = t["thread"]["id"]
            print("hooks", [h["trustStatus"] for h in (await call("hooks/list",{"threadId":thread}))["data"][0]["hooks"]])
            turn = (await call("turn/start",{"threadId":thread,"input":[{"type":"text","text":"color"}]}))["turn"]["id"]
            outcome = await call()
            print("outcome",outcome, len(seen), b"send_user_message_question_reply" in seen[-1] if seen else False)
            assert outcome == "completed" and len(seen) == 2
            assert (b"send_user_message_question_reply" in seen[-1]) == mobile
            for f in home.glob("sessions/**/*.jsonl"):
                for row in f.read_text(encoding="utf8").splitlines():
                    p=json.loads(row)["payload"]
                    if p.get("call_id")==ID:
                        print("record",p.get("type"),"hook" if "Starly" in str(p.get("output")) else "regular")

async def run(exe, home, helper, mobile, handoff=False):
    from unittest.mock import AsyncMock, Mock, patch
    from pc.starly_bridge import BridgeServer
    from pc.codex_client import _find_rollout_file
    from pc.codex_native_questions import NativeQuestionObserver
    from pc.phone_question_hook import ENDPOINT
    def resolve(thread):
        with patch.dict(os.environ, {"CODEX_HOME": str(home)}):
            return _find_rollout_file(thread)
    observer = NativeQuestionObserver(resolve,lambda:None)
    observer.peer_online = True
    host = BridgeServer.__new__(BridgeServer)
    host.native_questions = observer
    host.config = Mock(revoked_phone_ids=set())
    host._log_wire = Mock()
    host._send_json = AsyncMock()
    phone = object()
    host.connections = {phone}
    host.lan_phone_connections = {phone:"fixture"}
    broker = observer.phone
    broker.endpoint = home / "StarlyBridge" / ENDPOINT.name
    broker.handshake = 1
    await broker.start()
    async def reply():
        async with asyncio.timeout(200 if LONG_WAIT else 45):
            while not (forms := observer.snapshot()["questions"]):
                await asyncio.sleep(.03)
            key = forms[0]["approvalId"]
            receipt = {"type":"codex_question_seen","id":"received","approvalId":key}
            if handoff:
                receipt["waitMinutes"] = 0
            await host._handle_message(object(),receipt)
            assert not broker.pending[key].ready.is_set()
            await host._handle_message(phone,receipt)
            assert broker.pending[key].ready.is_set()
            live = broker.snapshot()[0]
            if handoff:
                assert live["waitRemainingMs"] == -1
                await host._handle_message(phone, {"type":"codex_question_control", "approvalId":key,
                    "waitToken":live["waitToken"], "decision":"desktop",
                    "expiresAt":int(time.time()*1000)+10000})
                assert not broker.snapshot()
                print("manual handoff, no answer submitted", flush=True)
                return
            assert live["waitToken"] and 117000 < live["waitRemainingMs"] <= 120000
            change = {"type":"codex_question_control", "approvalId":key,
                      "waitToken":live["waitToken"], "decision":"extend",
                      "expiresAt":int(time.time()*1000)+10000}
            await host._handle_message(phone, {**change, "expiresAt":1})
            await host._handle_message(object(), change)
            assert broker.snapshot()[0]["waitToken"] == live["waitToken"]
            await host._handle_message(phone, change)
            assert 417000 < broker.snapshot()[0]["waitRemainingMs"] <= 420000
            if LONG_WAIT:
                print("extended; checking delivery after 135 seconds",flush=True)
                await asyncio.sleep(135)
                assert 275000 < broker.snapshot()[0]["waitRemainingMs"] < 286000
            message = {"type":"codex_user_input","id":"answer","approvalId":key,
                       "answers":[{"questionId":"q0","value":"Blue"}],
                       "expiresAt":int(time.time()*1000)+10000}
            await host._handle_message(phone,message)
            ok = host._send_json.await_args.args[1]["type"]=="ack"
            print("confirmed",ok)
            assert ok
            await host._handle_message(phone,message)
            assert host._send_json.await_args.args[1]["type"]=="error"
    try:
        from pc.phone_question_hook import WAIT_FLAG
        cmd = subprocess.list2cmdline([*helper, WAIT_FLAG])
        if mobile or handoff:
            await asyncio.wait_for(asyncio.gather(test(exe,home,cmd,mobile),reply()),timeout=210 if LONG_WAIT else 55)
        else:
            await asyncio.wait_for(test(exe,home,cmd,mobile),timeout=55)
    finally:
        await broker.close()

if __name__ == "__main__":
    helper = [str(Path(sys.argv[2]).resolve())] if len(sys.argv)>2 and sys.argv[2] != "--long-wait" else [
        sys.executable,"-B",str(Path(__file__).with_name("phone_question_hook.py").resolve())]
    for mobile, handoff in ((True,False),(False,True),(False,False)):
        print("mobile received" if mobile else "handoff" if handoff else "no mobile ack",flush=True)
        tmp = tempfile.TemporaryDirectory(prefix="starly-question-probe-")
        try:
            asyncio.run(run(sys.argv[1],Path(tmp.name),helper,mobile,handoff))
        finally:
            for i in range(240):
                try:
                    tmp.cleanup()
                    break
                except OSError as exc:
                    if i==239 or getattr(exc, "winerror", None) not in (5, 32, 145): raise
                    time.sleep(.25)
