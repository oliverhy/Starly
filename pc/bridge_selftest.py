"""Bounded packaged smoke test. Local loopback only; no real profile, phone or model."""
from __future__ import annotations

import json
import io
import asyncio
import queue
import secrets
import subprocess
import os
from pathlib import Path
import tempfile

if __package__:
    from . import bridge_migration as move, bridge_runtime as rust, rollout_native_index
    from .rollout_window import RolloutWindow, RolloutCursor
else:
    import bridge_migration as move, bridge_runtime as rust, rollout_native_index
    from rollout_window import RolloutWindow, RolloutCursor


def require(condition):
    if not condition:
        raise RuntimeError("self check failed")


def media_check(root, host):
    import av
    from PIL import Image
    if __package__:
        from .file_stages import _sample_video
    else:
        from file_stages import _sample_video
    video, sheet = root/"sample.mp4",root/"sheet.jpg"
    with av.open(str(video),mode="w",format="mp4") as output:
        stream = output.add_stream("mpeg4",rate=10)
        stream.width,stream.height,stream.pix_fmt=96,64,"yuv420p"
        stream.codec_context.thread_count=1
        for i in range(24):
            with Image.new("RGB",(96,64),(10*i,0,0)) as image:
                frame=av.VideoFrame.from_image(image)
            for packet in stream.encode(frame):
                output.mux(packet)
        for packet in stream.encode():
            output.mux(packet)
    with video.open("rb") as src:
        cover=host.attachment_preview.video_poster(src,video.name)
    with Image.open(io.BytesIO(cover)) as im:
        require(im.size==(96,64))
    _sample_video(video,".mp4",sheet)
    with Image.open(sheet) as im:
        require(im.size==(192,128) and im.getpixel((140,100))[0]>im.getpixel((40,32))[0]+80)


async def loopback(host, cfg, store):
    """Use the real handshake but create no input controller or Codex observer."""
    import websockets

    class Probe(host.BridgeServer):
        def __init__(self):
            self.config = cfg
            self.connections = set()
            self.event_queue = queue.Queue()
            self.codex_queue = store
            self._ensure_sync_state()

        def _log_wire(self,*_args):
            pass

        def _record_sync_timing(self,*_args):
            pass

        def _queue_read(self,*_args,**_kwargs):
            return False

        async def _dispatch_message(self, connection, packet):
            if isinstance(packet,dict) and packet.get("type")=="codex_queue_snapshot_request":
                await self._send_codex_queue_snapshot(connection,"read-only")
            else:
                await connection.close(4003)

    probe = Probe()
    cfg.revoked_phone_ids.add("phone-revoked0")
    begin = rust.metrics["ws_server"]
    async with asyncio.timeout(20), websockets.serve(
            probe._handle_client,"127.0.0.1",0,max_size=host.MAX_WIRE_MESSAGE_SIZE,
            **host.native_transport.options()) as server:
        address = "ws://127.0.0.1:"+str(server.sockets[0].getsockname()[1])
        for key, device, expected in (("wrong","phone-sample00",4001),(cfg.token,"phone-revoked0",4003),
                                      (cfg.token,"phone-sample00",0)):
            async with websockets.connect(address+"/?token="+key+"&deviceId="+device,
                                          proxy=None,compression=None) as client:
                if expected:
                    await client.wait_closed()
                    require(client.close_code == expected)
                    continue
                hello = json.loads(await client.recv())
                require(hello["type"]=="hello" and hello["syncProtocol"]==2)
                await client.send('{"type":"codex_queue_snapshot_request","id":"read-only"}')
                result=json.loads(await client.recv())
                require(result["type"]=="codex_queue_snapshot" and result["id"]=="read-only")
    require(not probe.connections and rust.metrics["ws_server"]>begin)


def bundled_channel(host):
    # The child must execute and reject the invalid frame, not merely exist.
    helper=host.channel_peer.packaged_helper()
    require(helper is not None)
    env={k:v for k,v in os.environ.items() if k.upper() in {"WINDIR","SYSTEMROOT","TEMP","TMP"}}
    p=subprocess.run([str(helper),"--channel-v1"], input=b"\0"*4,
                     stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env,
                     creationflags=0x08000000 if os.name=="nt" else 0,timeout=15)
    require(p.returncode==2 and not p.stdout)


def check_window(root, host, cfg):
    """Construct the packaged UI withdrawn, with no listener, tray or startup changes."""
    from contextlib import ExitStack
    from unittest.mock import patch
    import socket

    tk = host.tk
    saved = tk.Tk
    created = []

    def hidden(*args, **kwargs):
        window = saved(*args, **kwargs)
        window.withdraw()
        created.append(window)
        return window

    # A just-released ephemeral local port avoids conflicts with the user's
    # Bridge. Actual service startup is replaced; no test service is exposed.
    with socket.socket() as temp:
        temp.bind(("127.0.0.1", 0))
        port = temp.getsockname()[1]
    with ExitStack() as stack:
        stack.enter_context(patch.object(host, "CONFIG_DIR", root))
        stack.enter_context(patch.object(host, "CONFIG_PATH", root/move.CONFIG))
        stack.enter_context(patch.object(host, "LOG_PATH", root/"mock.log"))
        stack.enter_context(patch.object(host, "get_lan_ip", return_value="127.0.0.1"))
        stack.enter_context(patch.object(host, "WindowsInput", return_value=None))
        stack.enter_context(patch.object(tk, "Tk", hidden))
        stack.enter_context(patch.object(host.BridgeApp, "_start_tray", return_value=None))
        stack.enter_context(patch.object(move, "packaged", return_value=True))
        start = stack.enter_context(patch.object(host.BridgeServer, "start", return_value=None))
        startup = stack.enter_context(patch.object(host.BridgeApp, "_write_autostart"))
        cfg.port = port
        cfg.save()
        baseline = move._mark(root)
        stack.enter_context(patch.object(host, "_handoff_profile", baseline, create=True))
        try:
            app = host.BridgeApp()
            app.root.update_idletasks()
            require(not app.root.winfo_ismapped() and app.qr_photo.width() > 0)
            require(app.config.gateway_public_key == cfg.gateway_public_key and app.config.token == cfg.token)
            require(app.server.codex_queue.get("check").state == "completed")
            require(move._mark(root) == baseline and start.call_count == 1 and not startup.called)
        finally:
            for window in created:
                window.destroy()


def check(host):
    import pypdfium2 as pdf
    from PIL import Image
    require(host.tk.Tcl().eval("info patchlevel"))
    require(host.Observer is not None)
    require(rollout_native_index._bundled_scanner() is not None)
    bundled_channel(host)
    pdf.PdfDocument.new().close()
    Image.new("RGB",(3,3)).resize((1,1)).close()
    checks=["tk","observer","pdf","image","scanner","channel"]
    with tempfile.TemporaryDirectory(prefix="starly-offline-check-") as name:
        root=Path(name)
        media_check(root, host)
        checks.extend(["mp4-poster","mp4-sampling"])
        prior=host.CONFIG_PATH
        try:
            host.CONFIG_PATH=root/move.CONFIG
            cfg=host.BridgeConfig(token=secrets.token_urlsafe(32),gateway_token=secrets.token_urlsafe(32),
                                  autostart_enabled=False)
            cfg.save()
            loaded=host.BridgeConfig.load()
            require(cfg.gateway_public_key==loaded.gateway_public_key and cfg.token==loaded.token)
        finally:
            host.CONFIG_PATH=prior
        checks.append("dpapi")
        q = host.CodexQueueStore(root/move.QUEUE)
        def sample():
            return host.CodexQueueItem("check","synthetic","不提交",delivery_mode="native_queue")
        q.enqueue(sample())
        require(move.inspect(root,occupied=False)["issues"]==["pending"])
        q.transition("check","running",native_receipt_turn_id="turn")
        q.transition("check","completed")
        require(rust.metrics["queue_state"]>=2)
        require(move.inspect(root,occupied=True)["issues"]==["occupied"])
        backup=move.save_point(root)
        require((root/move.QUEUE).read_bytes()==(backup/move.QUEUE).read_bytes())
        require(not host.CodexQueueStore(root/move.QUEUE).enqueue(sample())[1])
        move.mark_started(root)
        require(move.accepted(root))
        checks.extend(["handoff","queue","dedup","rollback-format"])
        check_window(root, host, cfg)
        checks.extend(["desktop-window","pairing-qr","no-autostart-write"])
        asyncio.run(loopback(host,loaded,q))
        checks.extend(["loopback-login","pairing-rejection","queue-snapshot"])
        replay = host.ThreadReplay()
        start=replay.snapshot_cursor("test")
        events=[replay.append("test",{"text":"合成消息"*500+str(i)}) for i in range(24)]
        require(replay.after("test",start)==events)
        require(replay.windows["test"].stored()*4<replay.total_bytes)
        replay.invalidate("test")
        require(replay.after("test",start) is None)
        checks.append("stream-resume")
        path = root / "test.jsonl"
        line=rust.pack({"type":"response_item","timestamp":"2026-12-25T12:00:00Z",
                        "payload":{"id":"msg","type":"message","role":"assistant","phase":"final_answer",
                                   "content":[{"type":"output_text","text":"合成任务"}]}})+b"\n"
        path.write_bytes(line)
        window=RolloutWindow()
        offsets=[0]
        window.prepare(path.stat(),offsets)
        with path.open("rb") as fh:
            cursor=RolloutCursor(window,fh,offsets,None)
            cursor.indexed_until=len(line)
            page=rust.read_page(cursor,path,"",15,True,False)
            require(page and page["page"]["messages"][0]["text"]=="合成任务")
        window.native_reader=None
        checks.append("history")
    sender=host.GatewayCrypto("k"*40,"fake","pc")
    recipient=host.GatewayCrypto("k"*40,"fake","mobile")
    original={"type":"ping","data":"临时数据"}
    h,body=sender.seal(original)
    wire=rust.relay_wire(h,body,"id","")
    require(recipient.decrypt(json.loads(wire)["payload"])==original)
    checks.append("relay")
    c,s=rust.Wire(True,8192),rust.Wire(False,8192)
    try:
        packet=c.send(1,b"check-",False)+c.send(0,b"ok")
        require(list(s.feed(packet))==[(1,b"check-ok")])
    finally:
        s.close()
        c.close()
    checks.append("websocket")
    return checks
