"""Launch the shipped Rust question helper against a temporary verified Rust broker."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import time

from test_wire import ark_defaults


THREAD="12345678-1111-4222-9333-456789abcdef"
TOOL="request_user_input_async"
FORM={"questions":[{"title":"测试：选择颜色🎨","options":["海蓝","青绿"]}]}


async def run(exe,helper,root,mode="answer"):
    assert exe.name=="starly-acceptance.exe" and helper.name=="StarlyQuestion.exe"
    (root/".qa-only").touch()
    (root/"Local").mkdir()
    env=dict(os.environ,APPDATA=str(root),LOCALAPPDATA=str(root/"Local"),
             USERPROFILE=str(root),HOME=str(root),CODEX_HOME=str(root))
    log=root/"events.jsonl"
    def record(kind,**fields):
        with log.open("a",encoding="utf-8") as f:
            row={"timestamp":datetime.now(timezone.utc).isoformat(),"type":"response_item",
                 "payload":dict(type=kind,call_id="qa-call",**fields)}
            print(json.dumps(row,ensure_ascii=False),file=f)
    record("function_call",turn_id="turn-1",name=TOOL,arguments=FORM)

    def process(cmd,*args):
        return asyncio.create_subprocess_exec(
            cmd,*args,cwd=root,env=env,stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    broker=await process(exe,"questions")
    async def receive():
        data=await asyncio.wait_for(broker.stdout.readline(),9)
        assert data,"broker exited before ack"
        return json.loads(data)
    async def send(kind,**fields):
        request=defaults|{"id":f"probe-{time.monotonic_ns()}","type":kind}|fields
        broker.stdin.write(json.dumps(request,ensure_ascii=False).encode()+b"\n")
        await broker.stdin.drain()
    async def ask(kind,**fields):
        await send(kind,**fields)
        return await receive()
    async def active():
        packet=await ask("codex_queue_snapshot_request")
        assert packet["type"]=="codex_queue_snapshot"
        return [q["approvalId"] for q in packet["nativeQuestions"]["questions"] if q.get("phoneFirst")]
    async def tool(form):
        event={"session_id":THREAD,"turn_id":"turn-1","tool_use_id":"qa-call",
               "tool_name":TOOL,"hook_event_name":"PreToolUse","tool_input":form}
        cli=await process(helper)
        try:
            out,err=await asyncio.wait_for(cli.communicate(json.dumps(event).encode()),134 if mode=="seen" else 12)
            assert cli.returncode==0 and not err,"helper exited with an error"
            return json.loads(out)
        finally:
            if cli.returncode is None:
                cli.kill()
                await cli.wait()
    defaults=ark_defaults()[""]
    pending=None
    try:
        assert await receive()=={"ready":True}
        for title in ("系统密码", "授权审批", "one time passcode"):
            assert await tool({"questions":[{"title":title,"options":["A","B"]}]})=={}
        assert not await active()
        start=time.monotonic()
        pending=asyncio.create_task(tool(FORM))
        async with asyncio.timeout(5):
            while not (keys:=await active()):
                assert not pending.done(),"normal question not offered"
                await asyncio.sleep(.04)
        assert len(keys)==1
        key=keys[0]
        if mode in ("unseen","seen"):
            if mode=="seen":
                start=time.monotonic()
                await ask("codex_question_seen",approvalId=key)
                # Receipt replay must not extend an already-started two-minute wait.
                await asyncio.sleep(8)
                await ask("codex_question_seen",approvalId=key)
            assert await pending=={}
            elapsed=time.monotonic()-start
            assert (119.7<=elapsed<126 if mode=="seen" else 4.8<=elapsed<9),elapsed
            async with asyncio.timeout(1):
                while await active(): await asyncio.sleep(.04)
            print(json.dumps({"questionTimeout":mode,"returnedToDesktopSec":round(elapsed,2)}),flush=True)
            return
        await ask("codex_question_seen",approvalId=key)
        payload={"approvalId":key,"answers":[{"questionId":"q0","value":"青绿"}],
                 "expiresAt":int(time.time()*1000)+9500}
        await send("codex_user_input",**payload)
        original=(await pending)["hookSpecificOutput"]
        assert original["hookEventName"]=="PreToolUse" and original["permissionDecision"]=="deny"
        reason=original["permissionDecisionReason"]
        rows=json.loads(reason.split("<send_user_message_question_reply>")[1].split("</send_user_message_question_reply>")[0])
        assert len(rows)==1 and rows[0]["answer"]=="青绿" and rows[0]["question"]==FORM["questions"][0]["title"]
        assert json.loads(rows[0]["questionItemId"])==[TOOL,"qa-call",0]
        record("function_call_output",output=reason)
        assert (await receive())["type"]=="ack"
        assert (await ask("codex_user_input",**payload))["type"]=="error"
        assert not await active()
    finally:
        broker.stdin.close()
        try:
            await asyncio.wait_for(broker.wait(),5)
        except asyncio.TimeoutError:
            broker.kill()
            await broker.wait()
            raise
        if pending: await asyncio.gather(pending,return_exceptions=True)
        assert broker.returncode==0,(await broker.stderr.read())[:500]
        assert not list(root.rglob("phone-question.json"))
    print(json.dumps({"questionHelper":"real","roamingVsLocal":"separate","answers":1,
                     "duplicateRejected":True,"sensitiveFallbacks":3,"endpointClean":True}))


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("probe",type=Path)
    cli.add_argument("helper",type=Path)
    cli.add_argument("--check-deadlines",action="store_true")
    opts=cli.parse_args()
    for mode in (("answer","unseen","seen") if opts.check_deadlines else ("answer",)):
        with tempfile.TemporaryDirectory(prefix="starly-qa-") as temp:
            asyncio.run(run(opts.probe.resolve(strict=True),opts.helper.resolve(strict=True),Path(temp),mode))
