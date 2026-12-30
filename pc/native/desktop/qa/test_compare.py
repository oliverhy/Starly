"""Use the previous reader only as an isolated oracle; never read real task logs."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode=True
from test_reader import setup
from test_legacy import THREAD,isolated

def scenario(i):
    t=f'qa-turn-{i}'
    rows=[]
    def add(kind,**kw):
        ty="event_msg" if kind.startswith('task') or kind in ['turn_aborted'] else "response_item"
        rows.append({'type':ty,'timestamp':f'2026-11-29T08:20:{i%60:02d}.123Z',
                    'payload':dict(type=kind,turn_id=t,**kw)})
    def msg(role,label,body,stage=''):
        args=dict(role=role,id=f'{label}{i}',content=[{
            'type':'input_text' if role=='user' else 'output_text','text':body}])
        if stage: args.update(phase=stage)
        add('message',**args)
    add('task_started')
    msg('user','u',f'演示{i}：换行\n重复文字 👩🏻‍💻')
    msg('assistant','c','处理进度…','commentary')
    add('function_call',name='exec_command',call_id=f'cmd-{i}',
        arguments=json.dumps({'cmd':'echo test'},ensure_ascii=False))
    add('function_call_output',call_id=f'cmd-{i}',exit_code=i%2,
        output="Process exited with code "+str(i%2)+"\nOutput:\n"+"y"*350)
    if i%3==0:
        add('custom_tool_call',name='apply_patch',call_id=f'edit-{i}',
            input='*** Begin Patch\n*** Update File: main.rs\n@@\n-old\n+new\n*** End Patch')
        add('custom_tool_call_output',call_id=f'edit-{i}',output="Success")
    if i%4==0:
        msg('assistant','p','完成前的第二段',stage='commentary')
    if i%7==0:
        add('turn_aborted',reason="interrupted")
    else:
        msg('assistant','a',f"最后回复{i}\n\n- 事项\n- **内容**\n\n```rs\nfn hello(){{}}\n```",'final_answer')
        add('task_complete')
    return b''.join(json.dumps(r,ensure_ascii=False).encode()+b'\n' for r in rows)

def oracle(base,log):
    os.environ["STARLY_ROLLOUT_INDEX_PATH"]=str(base/'old-index.json')
    from pc import codex_client as code
    from pc.starly_bridge import BridgeServer
    code._find_rollout_file=lambda tid: log if tid==THREAD else None
    code.scan_cold_prefix=lambda *args:None
    meta=dict(title='测试·f',cwd=str(base/'中文 测试工作区'))
    pages=[]
    before=""
    for _ in range(12):
        # The legacy Codex client strips the transport source before delegating
        # to the lower-level rollout reader (codex_client.py: read_thread).
        block=code.read_rollout_thread_detail(THREAD,meta,before.removeprefix("rollout:"),15,text_history=True)
        assert block and block["id"]==THREAD
        for msg in block['messages']:
            msg["renderKey"]=hashlib.sha256(BridgeServer._message_signature(msg).encode("utf-8")).hexdigest()[:16]
            if "activityDetailVersion" in msg:
                msg['qaDetail']=code.activity_details.get(THREAD,msg.get('turnId'),msg.get('id'))
        pages.append(block)
        before=block.get('historyCursor')
        if not block.get('hasMoreBefore') or not before: break
    assert not pages[-1].get('hasMoreBefore')
    return pages

def main(base,exe):
    log,db=setup(base,0)
    with log.open('ab') as out:
        for i in range(37): out.write(scenario(i))
    def marks():
        return [(p.stat().st_size,p.stat().st_mtime_ns) for p in (log,db)]
    before=marks()
    run=subprocess.run([str(exe),'compare'],creationflags=subprocess.CREATE_NO_WINDOW,
        cwd=base,capture_output=True,timeout=40)
    if run.returncode:
        print("assertion:",run.stderr.decode("utf8","replace")[:420])
        raise RuntimeError("failed to inspect synthetic transcript")
    rust=json.loads(run.stdout)
    old=oracle(base,log)
    assert marks()==before
    def stats(pages):
        return [(len(pg["messages"]),pg.get("historyCursor"),pg.get("historyCursorStale")) for pg in pages]
    assert len(old)==len(rust),(stats(old),stats(rust))
    mismatches={}
    checked=details=0
    for n,(a,b) in enumerate(zip(old,rust)):
        for k in ['hasMoreBefore','historyCursor']:
            if a.get(k)!=b.get(k):
                mismatches.setdefault(k,[]).append([n,'page'])
        left,right=a['messages'],b['messages']
        if len(left)!=len(right):
            raise AssertionError((n,"count",len(left),len(right),
                [m['id'][:20] for m in left[:3]],[m['id'][:20] for m in right[:3]]))
        for i,(p,q) in enumerate(zip(left,right)):
            checked+=1
            if 'qaDetail' in p: details+=1
            for k in set(p)|set(q):
                if p.get(k)!=q.get(k):
                    mismatches.setdefault(k,[]).append([n,i])
                    if len(mismatches[k])==1:
                        print("difference",k,n,i,str(p.get(k))[:105],str(q.get(k))[:105])
    print(json.dumps(dict(pages=len(old),items=checked,details=details,
        changes={k:len(v) for k,v in mismatches.items()})))
    assert not mismatches
if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument('exe',type=Path)
    args=parser.parse_args()
    if sys.platform!="win32" or not __debug__: raise SystemExit("requires Windows, assertions enabled")
    with tempfile.TemporaryDirectory(prefix="starly-qa-") as tmp:
        base=Path(tmp)
        isolated(base)
        main(base,args.exe.resolve(strict=True))
