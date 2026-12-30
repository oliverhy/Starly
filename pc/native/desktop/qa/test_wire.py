"""Real loopback check for the isolated Rust host. Not included in releases.
The lab must be compiled without active dispatch and must never use a live profile.
"""
from __future__ import annotations
import argparse
import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from urllib.parse import urlencode

sys.dont_write_bytecode=True
from test_reader import setup
from test_legacy import THREAD,isolated
import websockets
from websockets.exceptions import ConnectionClosed

def png(n):
    def part(what,payload):
        return (struct.pack(">I",len(payload))+what+payload+
                struct.pack(">I",zlib.crc32(what+payload)))
    header=struct.pack(">IIBBBBB",16,9,8,2,0,0,0)
    pixels=(b"\0"+bytes([7,24,n])*16)*9
    return (b"\x89PNG\r\n\x1a\n"+part(b'IHDR',header)+
            part(b'IDAT',zlib.compress(pixels))+part(b'IEND',b''))

def ark_defaults():
    """Read only field literals. Do not build the application or execute ArkTS."""
    import re
    from pathlib import Path
    source=(Path(__file__).resolve().parents[4]/"entry/src/main/ets/service/RemoteInputClient.ets").read_text("utf-8")
    def fields(name,file=source):
        body=file.split("class "+name+" ",1)[1].split("\n}",1)[0]
        raw=re.findall(r"(?m)^\s*(\w+): [^=\n;]+ = ([^\n;]+);",body)
        return {key:(val[1:-1] if val.startswith("'") else json.loads(val)) for key,val in raw}
    default=fields("CodexWireMessage")
    assert len(default)>34 and default["turnId"]==default["threadId"]==default["imageTransferId"]==""
    block=Path(__file__).resolve().parents[4]/"entry/src/main/ets/service/CodexFileTransfer.ets"
    return {"":default,"codex_file_stage":fields("FileBlock",block.read_text('utf-8')),
            "codex_queue_snapshot_request":fields("QueueSnapshotRequest"),
            "codex_thread_request":fields("CodexResumeRequest"),"codex_resource_request":fields("AttachmentReadRequest"),
            "codex_activity_detail_request":fields("ActivityDetailRequest")}

phone=None

# Deliberately restrict output to packet names and IDs of our own synthetic fixture.
class Client:
    def __init__(self,sock):
        self.sock=sock
        self.observed=[]
        self.count=0
    async def recv(self):
        result=json.loads(await self.sock.recv())
        self.observed.append(result["type"])
        self.count+=1
        return result
    async def until(self,match,tag,seconds=8):
        async def drain():
            while True:
                msg=await self.recv()
                if match(msg): return msg
        try:
            return await asyncio.wait_for(drain(),seconds)
        except asyncio.TimeoutError:
            raise AssertionError(("wire timeout",tag,self.observed[-8:])) from None
    async def send(self,data):
        kind=data["type"]
        if phone and kind.startswith('codex_'):
            data=({} if kind=='codex_file_stage' else phone[""])|phone.get(kind,{})|data
            if kind=='codex_queue_cancel': data['threadId']=''
        await self.sock.send(json.dumps(data,ensure_ascii=False))
    async def ask(self,kind,req,expect='ack',**params):
        await self.send(dict(type=kind,id=req,**params))
        def pick(m):
            return m.get('id')==req and m['type'] not in ('codex_thread_preview','codex_progress')
        msg=await self.until(pick,req)
        assert msg['type']==expect,(kind,req,msg['type'],expect,str(msg.get('message',''))[:140])
        return msg

async def verify_auth(connect):
    # The profile and token belong exclusively to this test instance.
    for mode in ("wrong","browser","phone-wrong","repeated"):
        async with connect('phone-qa-refused',mode) as bad:
            try:
                await asyncio.wait_for(bad.recv(),3)
            except ConnectionClosed as e:
                assert e.rcvd is not None and e.rcvd.code==4001
            else:
                raise AssertionError("invalid client could read the bridge")

async def hello(c):
    h=await c.recv()
    assert h["type"]=="hello"
    assert h["syncProtocol"]>=2 and h["imageBatchLimit"]==9
    assert h["codexMetrics"]
    return h

async def read(c,media_enabled):
    listing=await c.ask("codex_snapshot_request","list","codex_snapshot")
    assert [t["id"] for t in listing["threads"]]==[THREAD]
    features=['codexMetrics','threadReadControl']
    if media_enabled: features.extend(['resourceReadControl','fileStage','imageChunkUpload','imagePreupload','nativeQueueImages'])
    assert not listing.get("nativeSettings") and not listing.get("codexPrediction")
    for feature in features:
        assert listing.get(feature),("missing phone capability",feature)
    if media_enabled: assert listing['imageBatchLimit']==9
    session=listing["syncSession"]
    assert session
    pages=[]
    cursor=""
    for i in range(2):
        if i: await asyncio.sleep(.15)  # Same 120-ms read-request minimum as the phone.
        page=await c.ask("codex_thread_request","read"+str(i),"codex_thread",threadId=THREAD,
            limit=15,beforeMessageId=cursor,historyMode="text",acceptFirstPreview=True,acceptInlineFrames=True)
        block=page["thread"]
        assert block["id"]==THREAD and session==block["syncSession"]
        ids=[m["id"] for m in block['messages'] if m['id'][:1] in ('u','a') and m['id'][1:].isdigit()]
        pages.append({'ids':ids,'hasMore':block['hasMoreBefore']})
        cursor=block['historyCursor']
        assert cursor
    from test_reader import check
    assert check(pages,48)==30
    return session

def expires():
    return int(time.time()*1000)+14000

async def queue(a,b,session):
    async def snap(client,i):
        await asyncio.sleep(.15)
        out=await client.ask('codex_queue_snapshot_request','snap'+str(i),'codex_queue_snapshot')
        assert out['receiptLookup']==1 and out['queueEpoch']
        return out
    async def lookup(client,i,key):
        await asyncio.sleep(.15)
        return await client.ask('codex_queue_receipt_request','check'+str(i),'codex_queue_receipt',
                                queueId=key,threadId=THREAD)
    empty=await snap(a,0)
    assert not empty['items']
    key='qa-session-queue'
    data=dict(threadId=THREAD,text='测试消息·不投递',deliveryMode='native_queue',submitMode='enter')
    results=await asyncio.gather(a.ask('codex_send',key,**data),b.ask('codex_send',key,**data))
    assert all(x['queueId']==key for x in results)
    pending=await snap(b,1)
    assert pending['queueRevision']>empty['queueRevision'] and pending['queueEpoch']==empty['queueEpoch']
    assert len(pending['items'])==1
    row=pending['items'][0]
    assert row['queueId']==key and row['state']=='queued' and row['canEditText']
    await a.ask("codex_send",key,'error',**dict(data,text='不能覆盖原指令'))
    assert (await lookup(a,1,'missing-qa-item'))['status']=='unknown'
    fields=dict(threadId=THREAD,queueId=key,syncSession=session,textRevision=row['textRevision'])
    await a.ask("codex_queue_edit","bad-session","error",expiresAt=expires(),text='过期会话',
                **dict(fields,syncSession=session+'x'))
    await asyncio.sleep(.15)
    await a.ask("codex_queue_edit","edit-1",expiresAt=expires(),text="编辑后·仍然不投递",**fields)
    await asyncio.sleep(.15)
    await a.ask("codex_queue_edit","old-rev","error",expiresAt=expires(),text="不能覆盖新版本",**fields)
    item=(await lookup(b,2,key))["item"]
    assert item['text']=="编辑后·仍然不投递" and item['textRevision']>row['textRevision']
    await b.ask('codex_queue_cancel','cancel-1',queueId=key,threadId=THREAD,expiresAt=expires())
    item=(await lookup(a,3,key))['item']
    assert item["state"] in ("canceled","cancelled")
    return key

async def media(a,b,profile):
    from pc.file_stages import FileStages
    legacy=FileStages(profile/"phone_attachments")
    owner="phone-qa-1111111"
    photos=[]
    for n in (1,2):
        raw=png(n)
        ref="qa-photo-%d"%n
        photos.append(ref)
        await a.ask("codex_image_stage",ref,"codex_image_ready",transferId=ref,
            originalRequestId=ref,originalOperation='codex_image_stage',imageMimeType="image/png",
            imageBytes=len(raw),chunkIndex=0,chunkCount=1,sha256=hashlib.sha256(raw).hexdigest(),
            data=base64.b64encode(raw).decode())
    token="file-v1-6723a3cd678a4525b97eda46"
    doc=b"starly-qa-document-"*22222+"内部资料·并发与回执\n".encode()
    async def block(client,i,act,ok,expected,**params):
        msg=await client.ask("codex_file_stage","file-stage-"+str(i),"codex_file_ack",transferId=token,
                        action=act,size=len(doc),**params)
        assert msg["ok"]==ok and msg["action"]==act and msg['transferId']==token
        if ok: assert msg["offset"]==expected
    chunk=doc[:384*1024]
    assert len(doc)>len(chunk)
    if phone:
        # Carry the old on-disk transfer into the new server, including an
        # idempotent retransmission of the legacy prefix. No shared live data.
        base={"transferId":token,"size":len(doc)}
        assert legacy.handle(owner,base|{"action":"begin","name":"测试记录.txt"},False,set())==0
        assert legacy.handle(owner,base|{"action":"append","offset":0,
            "data":base64.b64encode(chunk).decode()},False,set())==len(chunk)
    await block(a,0,"begin",True,len(chunk) if phone else 0,name="测试记录.txt")
    for j in (1,2):
        await block(a,j,"append",True,len(chunk),offset=0,data=base64.b64encode(chunk).decode())
    await block(a,3,"begin",True,len(chunk),name="测试记录.txt")
    await block(a,4,"append",True,len(doc),offset=len(chunk),data=base64.b64encode(doc[len(chunk):]).decode())
    await block(a,5,"finish",True,len(doc),sha256=hashlib.sha256(doc).hexdigest())
    # Simulate returning to the legacy reader, preserving metadata and bytes.
    saved=Path(legacy.resolve(owner,[token],False).splitlines()[1])
    assert saved.is_relative_to(profile/"phone_attachments") and saved.read_bytes()==doc
    async def send(client,key,refs,kind):
        await client.ask("codex_image_send",key,kind,text="多附件测试，无外发",threadId=THREAD,submitMode="enter",
                         deliveryMode="native_queue",imageStageIds=refs,imageBatchCount=len(refs))
    await send(b,'other-photos',photos,'error')
    await asyncio.sleep(.15)
    await send(b,'other-doc',[token],'error')
    key='multi-photos-and-file'
    refs=[photos[0],token,photos[1]]
    await send(a,key,refs,"ack")
    await asyncio.sleep(.15)
    await send(a,key,refs,"ack")
    out=await a.ask('codex_queue_receipt_request','media-receipt','codex_queue_receipt',queueId=key,threadId=THREAD)
    item=out['item']
    assert item['imageCount']==2 and item['state']=='queued' and "测试记录.txt" in item['text']
    await a.ask('codex_queue_cancel','cancel-media',queueId=key,threadId=THREAD,expiresAt=expires())
    return key

def small_pdf():
    # A test rectangle, no fonts, executable actions, attachments or external links.
    doc=bytearray(b"%PDF-1.4\n")
    marks=[]
    content=b"0.15 0.4 0.6 rg 10 10 65 65 re f\n"
    for body in (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 96 96] /Resources << >> /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n"%len(content)+content+b"endstream",
    ):
        marks.append(len(doc))
        doc.extend(b"%d 0 obj\n"%len(marks)+body+b"\nendobj\n")
    xref=len(doc)
    doc.extend(b"xref\n0 5\n0000000000 65535 f \n")
    for mark in marks: doc.extend(b"%010d 00000 n \n"%mark)
    doc.extend(b"trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"%xref)
    return bytes(doc)

def resources(base,log):
    from io import BytesIO
    import wave
    from zipfile import ZipFile,ZIP_DEFLATED
    # Sibling of the isolated .codex, never pointing at a user's actual files.
    wd=base/"选择 预览"
    wd.mkdir()
    audio=BytesIO()
    with wave.open(audio,'wb') as f:
        f.setsampwidth(2)
        f.setnchannels(1)
        f.setframerate(8000)
        f.writeframes(b"\x01\x00"*24000)
    office=BytesIO()
    with ZipFile(office,"w",compression=ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml",
             '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
             '<w:body><w:p><w:r><w:t>离线文档内容</w:t></w:r></w:p></w:body></w:document>')
    assets={
        "图.png":png(13),
        "声音.wav":audio.getvalue(),
        "报告.docx":office.getvalue(),
        "数据.csv":"日期,合计\n2026年,1234".encode(),
        "说明.html":'<p>离线读取</p><script>alert(123)</script>'.encode(),
        "方块.pdf":small_pdf(),
    }
    import shutil
    import subprocess
    # Only fixture creation uses 7-Zip. Reading 7z on the PC must work via
    # the same System32 tool the shipped service uses, without extraction.
    sample="starly-archive-fixture.txt"
    secret=b"list names only; never extract or display entry contents"
    archive=BytesIO()
    with ZipFile(archive,"w",compression=ZIP_DEFLATED) as zf:
        zf.writestr(sample,secret)
    assets["压缩.zip"]=archive.getvalue()
    seven=Path(os.environ.get("ProgramFiles",r"C:\Program Files"))/"7-Zip"/"7z.exe"
    if seven.is_file():
        (wd/sample).write_bytes(secret)
        subprocess.run([seven,"a","-t7z","-mx=1","-mmt=1","fixture.7z",sample],
                       cwd=wd,stdout=subprocess.DEVNULL,check=True,timeout=15)
        assets["压缩.7z"]=(wd/"fixture.7z").read_bytes()
    tool=shutil.which("ffmpeg")
    if tool:
        # Optional QA input generator only. The shipped decoder uses Windows APIs.
        movie=wd/"视频.mp4"
        subprocess.run([tool,"-hide_banner","-loglevel","error","-nostdin","-threads","1",
            "-f","lavfi","-i","color=c=blue:s=160x90:d=1.2:r=12",
            "-an","-c:v","libx264","-threads","1","-pix_fmt","yuv420p","-movflags","faststart",str(movie)],
            check=True,timeout=15,cwd=wd)
        assets[movie.name]=movie.read_bytes()
    links=[]
    for name,data in assets.items():
        p=wd/name
        p.write_bytes(data)
        if phone and name=="视频.mp4":
            links.append('<video controls><source src="'+p.as_uri()+'?cache=7#t=1" type="video/mp4"></video>')
        elif phone and name=="声音.wav":
            links.append('![试听](<'+p.as_uri()+'#t=1>)')
        else:
            links.append('['+name+'](<'+p.as_posix()+'>)')
    lines=log.read_bytes().splitlines()
    def set_content(raw):
        row=json.loads(raw)
        p=row["payload"]
        if p.get("id") not in ("a46","a47"): return raw
        p["content"][0]["text"]+="\n\n"+"\n\n".join(links[:4] if p["id"]=="a46" else links[4:])
        return json.dumps(row,ensure_ascii=False).encode()
    log.write_bytes(b'\n'.join(map(set_content,lines))+b'\n')
    return wd,assets

async def check_resources(c,fixture):
    wd,assets=fixture
    await asyncio.sleep(.16)
    task=await c.ask("codex_thread_request","assets","codex_thread",threadId=THREAD,
        limit=15,historyMode="text",acceptInlineFrames=True)
    cards=[card for text in task["thread"]["messages"] if text["id"] in ("a46","a47")
           for card in text.get("resources",[])]
    assert len(cards)==len(assets),("artifact count",len(cards))
    atlas={v['name']:v for v in cards if v.get('resourceId')}
    assert str(wd).replace("\\","/") not in json.dumps(cards,ensure_ascii=False)
    assert set(atlas)==set(assets),("artifacts",list(atlas))
    async def fetch(name,kind="",expect='codex_resource',**params):
        card=atlas[name]
        args=dict(threadId=THREAD,resourceId=card["resourceId"],version=card["version"])
        if kind: args['previewMode']=kind
        args.update(params)
        await asyncio.sleep(.16)
        msg=await c.ask('codex_resource_request',secrets.token_hex(12),expect,**args)
        if expect=='error': return None
        assert msg["resourceId"]==args["resourceId"]
        if kind: assert msg["previewMode"]==kind and msg["version"]==card["version"]
        result=base64.b64decode(msg["data"],validate=True)
        assert len(result)==msg["size"]
        return result
    assert await fetch("图.png")==assets["图.png"]
    assert (await fetch("图.png","thumbnail")).startswith(b'\xff\xd8')
    assert (await fetch("声音.wav","range",offset=5,length=578))==assets["声音.wav"][5:583]
    pdf=json.loads(await fetch("方块.pdf","document",page=0))
    assert "data:image/jpeg;base64," in json.dumps(pdf)
    await fetch("方块.pdf","document","error",page=1)
    for filename in ("压缩.zip","压缩.7z"):
        if filename not in assets: continue
        listing=await fetch(filename,"document",page=0)
        assert b"starly-archive-fixture.txt" in listing and b"list names only" not in listing
    if "视频.mp4" in assets:
        expected=assets["视频.mp4"]
        poster=await fetch("视频.mp4","poster")
        assert len(poster)<=256*1024 and poster.startswith(b'\xff\xd8')
        assert (await fetch("视频.mp4","range",offset=len(expected)-45,length=200))==expected[-45:]
        await fetch("视频.mp4","range","error",offset=len(expected),length=1)
        assert (await fetch("视频.mp4","range",offset=0,length=512))==expected[:512]
    await fetch("图.png","thumbnail","error",version="wrong")
    await fetch("声音.wav","range","error",threadId=THREAD[:-1]+'0',offset=1,length=32)
    for name,excerpt in [('报告.docx','离线文档内容'),('数据.csv','1234'),('说明.html','离线读取')]:
        obj=json.loads(await fetch(name,"document",page=0))
        content=json.dumps(obj,ensure_ascii=False)
        assert excerpt in content and 'alert(123)' not in content,(name,'unsafe or missing preview',list(obj))
    (wd/"图.png").write_bytes(png(45)+b'test')
    await fetch("图.png","thumbnail","error")
    print(json.dumps({"artifactCards":len(cards),"mp4":"视频.mp4" in assets,"pdf":True,
                      "sevenZip":"压缩.7z" in assets,"staleRejected":True,"threadBound":True}),flush=True)

async def follow(a,b,log,session):
    """Late data must never leak from the watch into the list-only device."""
    from bench import appended
    # Establish a baseline after both clients have been online for a moment.
    await asyncio.sleep(.2)
    latest=await a.ask("codex_thread_request","fresh-before-tail","codex_thread",threadId=THREAD,
        limit=15,historyMode="text",acceptInlineFrames=True)
    prior=latest["thread"]
    assert prior.get("syncSession")==session
    def stream_filter(m):
        return m["type"]=="codex_thread" and not m.get("id") and m.get("thread",{}).get("id")==THREAD
    async def await_item(c,name):
        def changed(msg):
            return stream_filter(msg) and any(m["id"]==name for m in msg['thread'].get("messages",[]))
        return (await c.until(changed,name,10))['thread']
    seen=[]
    def save(payload):
        with log.open("ab") as writer:
            writer.write(payload)
            writer.flush()
    add=appended(48,1024)
    marker=add.index("已完成48".encode("utf8"))
    # Pause after a single byte of a CJK codepoint, splitting JSON and UTF8.
    save(add[:marker+1])
    first=await await_item(a,"u48")
    assert all(m['id']!='a48' for m in first['messages'])
    save(add[marker+1:])
    final=await await_item(a,"a48")
    rows=[m for m in final['messages'] if m['id']=='a48']
    assert len(rows)==1 and rows[0]["text"]=="已完成48"
    for pkt in [prior,first,final]:
        assert pkt.get("syncSession")==session
        seen.append(pkt["contentSequence"])
    assert seen[2]>seen[1]>=seen[0]
    assert final["revision"]>first["revision"]
    # A list-only subscriber must receive the change, but not a full transcript.
    packet=await b.until(lambda m:m["type"] in ("codex_task_delta","codex_thread"),
                         "list-only joined",6)
    assert packet["type"]=="codex_task_delta" and packet['thread']['id']==THREAD
    assert 'messages' not in packet['thread']
    return {"partial":True,"complete":True,"sequences":seen}

async def two_devices(a,b,log,session):
    """A manual refresh or an unsubscribe must not steal the other client's watch cursor."""
    from bench import appended
    def match(n):
        return lambda m: (m["type"]=="codex_thread" and not m.get("id") and
            any(row.get("id")==f"a{n}" for row in m.get("thread",{}).get("messages",[])))
    async def watched(c,n):
        msg=await c.until(match(n),f"subscriber missing {n}",9)
        ref=msg["thread"]
        assert ref["syncSession"]==session
        rows=[row["text"] for row in ref["messages"] if row.get("id")==f"a{n}"]
        assert rows==[f"已完成{n}"]
        return ref["contentSequence"]
    async def reread(c,n):
        req=await c.ask("codex_thread_request",f"manual-{n}","codex_thread",
            threadId=THREAD,limit=15,historyMode="text",acceptInlineFrames=True)
        assert req["thread"]["syncSession"]==session
        assert match(n)(req|{"id":""}),("missing on manual refresh",n)
        return req["thread"]["contentSequence"]
    async def converges(n,watch,manual):
        # A full read can observe the newly appended file *before* the push
        # publisher assigns its cursor. Check actual catch-up, not simultaneity.
        assert 0<manual<=watch,("manual advanced past publisher",watch,manual)
        await asyncio.sleep(.24)
        pkt=await b.ask("codex_thread_request",f"catchup-{n}","codex_thread",
            threadId=THREAD,limit=15,historyMode="text",contentSession=session,afterContentSequence=manual)
        assert pkt["thread"]["contentSequence"]==watch
        if pkt["thread"]["updateMode"]=="replay":
            chain=pkt["contentReplay"]
            at=manual
            for delta in chain:
                assert delta["contentBase"]==at
                at=delta["contentSequence"]
            assert at==watch
            if manual<watch:
                assert any(match(n)({"type":"codex_thread","thread":d}) for d in chain)
        else:
            assert pkt["thread"]["updateMode"]=="latest" and match(n)(pkt|{"id":""})
    def update(n):
        with log.open("ab") as file:
            file.write(appended(n,1024))
    await asyncio.sleep(.2)
    update(49)
    seq_a,seq_b=await asyncio.gather(watched(a,49),reread(b,49))
    await converges(49,seq_a,seq_b)
    await b.send({"type":"codex_watch","id":"subscribe-b","threadId":THREAD,
                  "acceptTextDeltas":True,"acceptInlineFrames":True})
    await asyncio.sleep(.25)
    await reread(b,49)
    update(50)
    pair=await asyncio.gather(watched(a,50),watched(b,50))
    assert pair[0]==pair[1] and pair[0]>seq_a,("while subscribed",seq_a,seq_b,pair)
    await b.send({"type":"codex_watch","id":"leave-b","threadId":""})
    await asyncio.sleep(.3)
    update(51)
    seq_a,seq_b=await asyncio.gather(watched(a,51),reread(b,51))
    await converges(51,seq_a,seq_b)
    assert seq_a>pair[0],("after leave",seq_a,seq_b,pair)
    return [pair[0],seq_a]

async def run(base,exe,full):
    from pc.secret_store import unprotect_secret
    from pc.codex_queue import CodexQueueStore
    log,db=setup(base/'.codex',48)
    fixture=resources(base,log) if full else None
    proc=await asyncio.create_subprocess_exec(str(exe),'wire',cwd=base,
        stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        line=await asyncio.wait_for(proc.stdout.readline(),15)
        if not line.startswith(b'listening:'):
            raise AssertionError("offline host launch failed")
        port=int(line.split(b':')[-1].strip())
        profile=base/'StarlyBridge'
        cfg=json.loads((profile/'config.json').read_text('utf8'))
        token=unprotect_secret(cfg["token_protected"])
        assert token and 1024<=port<65536
        def connect(device,mode='ok'):
            qs=urlencode(dict(token=secrets.token_urlsafe() if mode in ('wrong','phone-wrong') else token, deviceId=device))
            origin=None
            extra=None
            if mode=='browser': origin='https://example.invalid'
            if mode in ('phone','phone-wrong','repeated'): origin='http://127.0.0.1'
            if mode=='repeated': extra=[("Origin","http://127.0.0.1")]
            return websockets.connect(f"ws://127.0.0.1:{port}/?"+qs,open_timeout=4,proxy=None,
                origin=origin,additional_headers=extra,max_size=16*1024**2)
        await verify_auth(connect)
        async with connect("phone-qa-1111111","phone" if phone else "ok") as one,connect("phone-qa-2222222") as two:
            a,b=Client(one),Client(two)
            await asyncio.gather(hello(a),hello(b))
            await a.send({"type":"codex_watch","id":"watch","threadId":THREAD,
                          "acceptTextDeltas":True,"acceptInlineFrames":True})
            session=await read(a,full)
            if full: await check_resources(a,fixture)
            stream=await follow(a,b,log,session)
            assert (await b.ask('ping','heartbeat'))['message']=='pong'
            keys=[await queue(a,b,session)]
            if full: keys.append(await media(a,b,profile))
            await a.send({'type':'codex_watch','threadId':''})
            assert (await a.ask('ping','finish'))['message']=='pong'
            seen=a.count+b.count
        async with connect("phone-qa-1111111") as one:
            resumed=Client(one)
            await hello(resumed)
            await resumed.send({"type":"codex_watch","id":"restore","threadId":THREAD,
                               "acceptTextDeltas":True,"acceptInlineFrames":True})
            seq=stream["sequences"]
            replay=await resumed.ask("codex_thread_request","rejoin","codex_thread",threadId=THREAD,
                contentSession=session,afterContentSequence=seq[1],limit=15,historyMode="text")
            assert replay["thread"]["updateMode"]=="replay"
            assert replay["thread"]["contentSequence"]==seq[2]
            tail=replay["contentReplay"]
            assert len(tail)==1 and tail[0]["contentBase"]==seq[1]
            assert [m["text"] for m in tail[0]["messages"] if m["id"]=="a48"]==["已完成48"]
            await asyncio.sleep(.16)
            refresh=await resumed.ask("codex_thread_request","prior-session","codex_thread",threadId=THREAD,
                contentSession=session+"-stale",afterContentSequence=seq[1],limit=15,historyMode="text")
            assert refresh["thread"]["updateMode"]=="latest"
            assert any(m["id"]=="a48" for m in refresh["thread"]["messages"])
            stream.update(replayTail=1,staleRefresh=True)
            first=await resumed.ask("codex_queue_receipt_request","return-1","codex_queue_receipt",
                queueId=keys[0],threadId=THREAD)
            assert first['item']['state']=='canceled'
            if full:
                async with connect("phone-qa-2222222") as other:
                    parallel=Client(other)
                    await hello(parallel)
                    stream["dualWatch"]=await two_devices(resumed,parallel,log,session)
    finally:
        if proc.returncode is None:
            try:
                out,_=await asyncio.wait_for(proc.communicate(b'x'),12)
            except asyncio.TimeoutError:
                proc.kill() # Own disposable test harness only.
                await proc.wait()
                raise
    assert proc.returncode==0
    assert json.loads(out)["stopped"]
    store=CodexQueueStore(profile/"codex_queue.json")
    assert not store.load_error and len(store.items)==len(keys)
    for key in keys: assert store.get(key).state=="canceled"
    assert store.get(keys[0]).text=="编辑后·仍然不投递"
    print(json.dumps({"authenticated":2,"denied":4,"history":30,"phoneHeaders":bool(phone),"packets":seen,
        "deliveredToCodex":0,"stream":stream,"media":full,"persistedCancellations":len(keys)}))

if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("exe",type=Path)
    cli.add_argument("--media",action="store_true")
    cli.add_argument("--phone",action="store_true")
    args=cli.parse_args()
    if args.phone: phone=ark_defaults()
    if sys.platform!='win32' or not __debug__: raise SystemExit("requires Windows, assertions enabled")
    with tempfile.TemporaryDirectory(prefix="starly-qa-") as tmp:
        base=Path(tmp)
        isolated(base)
        asyncio.run(run(base,args.exe.resolve(strict=True),args.media))
