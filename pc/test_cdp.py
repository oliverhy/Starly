import asyncio
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import websockets

from pc.codex_cdp import COMPOSER_SCRIPT, CodexDesktopCdp, DesktopCdpResult, _Session, _discover_page
from pc.codex_queue import CodexQueueItem, CodexQueueStore
from pc.starly_bridge import BridgeServer


class SessionDeadlineTests(unittest.IsolatedAsyncioTestCase):
    async def test_background_events_cannot_renew_a_pending_call(self):
        # Advance only the adapter's deadline clock, not asyncio's scheduler.
        socket = mock.AsyncMock()
        session = _Session(socket)
        with mock.patch("pc.codex_cdp.asyncio", wraps=asyncio) as clock:
            timer = mock.Mock(return_value=0.0)
            clock.get_running_loop.return_value = mock.Mock(time=timer)
            clock.TimeoutError = asyncio.TimeoutError

            async def incoming():
                timer.return_value += 2.0
                if timer.return_value < 8:
                    return '{"method":"Page.frameNavigated"}'
                return '{"id":1,"result":{"result":{"value":"too late"}}}'

            socket.recv.side_effect = incoming
            with self.assertRaises(asyncio.TimeoutError):
                await session.evaluate("p => true", {})
            socket.send.assert_awaited_once()
            self.assertLessEqual(socket.recv.await_count, 3)

    async def test_unrelated_response_before_deadline_is_ignored(self):
        socket = mock.AsyncMock()
        socket.recv.side_effect = ['{"id":0}', '{"method":"Page.loadEventFired"}',
                                   '{"id":1,"result":{"result":{"value":"ok"}}}']
        self.assertEqual(await _Session(socket).evaluate("p => true", {}), "ok")
        socket.send.assert_awaited_once()


class DiscoveryTests(unittest.TestCase):
    def test_rejects_remote_or_ambiguous_targets(self):
        def response(targets):
            result = mock.Mock(status=200)
            result.read.return_value = json.dumps(targets).encode()
            return result
        valid = {"type": "page", "url": "app://-/index.html",
                 "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/ABC"}
        with mock.patch("pc.codex_cdp.http.client.HTTPConnection") as factory:
            factory.return_value.getresponse.return_value = response([valid])
            self.assertEqual(_discover_page(9222), valid["webSocketDebuggerUrl"])
            factory.return_value.getresponse.return_value = response([valid, valid])
            with self.assertRaises(RuntimeError):
                _discover_page(9222)
            remote = dict(valid, webSocketDebuggerUrl="ws://192.0.2.1:9222/devtools/page/ABC")
            factory.return_value.getresponse.return_value = response([remote])
            with self.assertRaises(RuntimeError):
                _discover_page(9222)


class QueueIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_background_writer_conflict_never_opens_desktop(self):
        with tempfile.TemporaryDirectory() as directory:
            server = BridgeServer.__new__(BridgeServer)
            server.codex_queue = CodexQueueStore(Path(directory) / "q.json", lambda x: x, lambda x: x)
            item, _ = server.codex_queue.enqueue(CodexQueueItem(
                queue_id="id", thread_id="thread", text="hello", delivery_mode="background"))
            server.codex = mock.Mock()
            server.codex.send_message = mock.AsyncMock(side_effect=RuntimeError("active writer"))
            server.connections = set()
            server._ensure_codex_queue_runtime()
            server._send_codex_queue_item_to_desktop = mock.AsyncMock()
            await server._execute_codex_queue_item(item, {"status": "idle"})
            self.assertEqual(item.state, "waiting_user")
            server._send_codex_queue_item_to_desktop.assert_not_awaited()

    async def test_cdp_is_preserved_and_paused_on_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "q.json"
            store = CodexQueueStore(path, lambda x: x, lambda x: x)
            store.enqueue(CodexQueueItem(queue_id="id", thread_id="thread", text="hello", delivery_mode="cdp"))
            restored = CodexQueueStore(path, lambda x: x, lambda x: x)
            self.assertEqual(restored.get("id").delivery_mode, "cdp")
            restored.pause_desktop_items_on_startup()
            self.assertEqual(restored.get("id").state, "waiting_user")

    async def test_cdp_failure_waits_for_user_without_fallback(self):
        server = BridgeServer.__new__(BridgeServer)
        server.codex = mock.Mock(owned_threads=set())
        server._send_codex_queue_item_to_desktop = mock.AsyncMock()
        item = CodexQueueItem(queue_id="id", thread_id="thread", text="hello", delivery_mode="cdp")
        with mock.patch("pc.starly_bridge.CodexDesktopCdp") as adapter:
            adapter.return_value.send = mock.AsyncMock(return_value=DesktopCdpResult(False, "有草稿"))
            sent, reason = await server._send_codex_queue_item_to_cdp(item)
        self.assertFalse(sent)
        self.assertEqual(reason, "有草稿")
        server._send_codex_queue_item_to_desktop.assert_not_awaited()

    async def test_lock_after_uncertain_click_never_auto_retries_on_unlock(self):
        with tempfile.TemporaryDirectory() as directory:
            server = BridgeServer.__new__(BridgeServer)
            server.codex_queue = CodexQueueStore(Path(directory) / "q.json", lambda x: x, lambda x: x)
            item, _ = server.codex_queue.enqueue(CodexQueueItem(
                queue_id="id", thread_id="thread", text="hello", delivery_mode="cdp"))
            server.codex = mock.Mock()
            server.connections = set()
            server._ensure_codex_queue_runtime()
            server._send_codex_queue_item_to_cdp = mock.AsyncMock(
                return_value=(False, "发送结果不确定，请先检查电脑"))
            with mock.patch("pc.starly_bridge.is_workstation_locked", side_effect=[False, True]):
                await server._execute_codex_queue_item(item, {"status": "idle"})
            self.assertEqual(item.state, "waiting_user")
            self.assertIn("不确定", item.error)

    async def test_stream_only_reaches_opted_in_thread_viewer(self):
        server = BridgeServer.__new__(BridgeServer)
        wanted, other, unopted = mock.Mock(), mock.Mock(), mock.Mock()
        for peer in (wanted, other, unopted):
            peer.send = mock.AsyncMock()
        server.connections = {wanted, other, unopted}
        server.connection_watches = {wanted: "thread-1", other: "thread-2", unopted: "thread-1"}
        server.cdp_stream_connections = {wanted, other}
        server.cdp_stream_last = {}
        server.stop_event = asyncio.Event()
        async def read(thread_id):
            return "live" if thread_id == "thread-1" else ""
        with mock.patch("pc.starly_bridge.CodexDesktopCdp") as adapter:
            adapter.return_value.read_stream = mock.AsyncMock(side_effect=read)
            task = asyncio.create_task(server._poll_cdp_stream())
            for _ in range(30):
                if wanted.send.await_count:
                    break
                await asyncio.sleep(0.01)
            server.stop_event.set()
            await asyncio.wait_for(task, timeout=2)
        self.assertEqual(json.loads(wanted.send.await_args.args[0])["text"], "live")
        self.assertEqual(json.loads(other.send.await_args.args[0])["text"], "")
        unopted.send.assert_not_awaited()

    async def test_uncertain_submission_never_retries_automatically(self):
        adapter = CodexDesktopCdp()
        adapter._connect = mock.AsyncMock(return_value="ws://127.0.0.1:9222/devtools/page/ID")
        calls = []
        async def evaluate(_session, _script, params):
            calls.append(params["action"])
            if params["action"] == "submit":
                raise OSError("connection dropped after click")
            return {"ok": True}
        class Connection:
            async def __aenter__(self): return object()
            async def __aexit__(self, *_args): return False
        with mock.patch("pc.codex_cdp.websockets.connect", return_value=Connection()), \
             mock.patch("pc.codex_cdp._Session.evaluate", evaluate):
            result = await adapter.send("thread-1", "hello")
        self.assertFalse(result.accepted)
        self.assertTrue(result.uncertain)
        self.assertEqual(calls, ["preflight", "stage", "ready", "submit"])


EDGE = Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)") ) / "Microsoft/Edge/Application/msedge.exe"
if "STARLY_TEST_BROWSER" in os.environ:
    # CI may have an isolated Chromium shell instead of an Edge installation
    # that allows debugging. Never connect to the system's open tabs.
    EDGE = Path(os.environ["STARLY_TEST_BROWSER"]).resolve(strict=True)
    if not EDGE.is_file() or EDGE.name.lower() not in {"chrome-headless-shell.exe", "chrome.exe", "msedge.exe"}:
        raise ValueError("expected a local Chromium test binary")


@unittest.skipUnless(EDGE.exists(), "Microsoft Edge is unavailable")
class ComposerBrowserTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.profile = tempfile.TemporaryDirectory(prefix="starly-cdp-test-")
        self.addAsyncCleanup(self.cleanup_profile)
        self.process = subprocess.Popen([
            str(EDGE), "--headless=new", "--disable-gpu", "--no-first-run", "--disable-background-mode",
            "--no-default-browser-check", "--disable-background-networking", "--disable-component-update",
            "--remote-debugging-port=0", f"--user-data-dir={self.profile.name}", "about:blank",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=0x08000000 if os.name == "nt" else 0)
        self.socket = None
        # Keep only this newly launched browser's children in a private job.
        # A Chromium launcher can exit before a detached renderer, even on
        # a successful Browser.close. Never terminate processes by exe name.
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes as w
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.CreateJobObjectW.argtypes = [w.LPVOID, w.LPCWSTR]
            kernel.CreateJobObjectW.restype = w.HANDLE
            kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
            kernel.TerminateJobObject.argtypes = [w.HANDLE, w.UINT]
            kernel.CloseHandle.argtypes = [w.HANDLE]
            job = kernel.CreateJobObjectW(None, None)
            if job:
                self.addCleanup(kernel.CloseHandle, job)
                if kernel.AssignProcessToJobObject(job, int(self.process._handle)):
                    self.addCleanup(kernel.TerminateJobObject, job, 0)
        self.addAsyncCleanup(self.close_fixture)
        port_file = Path(self.profile.name) / "DevToolsActivePort"
        port = None
        for _ in range(300):
            lines = port_file.read_text().splitlines() if port_file.exists() else []
            if lines and lines[0].isdigit():
                port = int(lines[0])
                break
            await asyncio.sleep(0.1)
        self.assertIsNotNone(port, "isolated headless browser did not start")
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.request("GET", "/json/list")
        pages = json.loads(conn.getresponse().read())
        conn.close()
        self.target = next(page["webSocketDebuggerUrl"] for page in pages if page.get("type") == "page")
        self.socket = await websockets.connect(self.target, proxy=None)
        self.session = _Session(self.socket)
        # The debug port can open well before a cold Edge renderer is ready.
        # Wait for this isolated blank tab, then use the production deadlines
        # for the actual composer setup, stage, submit and confirmation.
        ready = await self.session.evaluate("""(() => document.readyState === 'complete' ?
            true : new Promise(resolve => window.addEventListener('load', () => resolve(true), {once:true})))""",
            {}, timeout=30)
        self.assertIs(ready, True)
        self.adapter = CodexDesktopCdp()
        self.adapter._connect = mock.AsyncMock(return_value=self.target)
        await self.reset_page()

    async def close_fixture(self):
        # Ask the isolated profile's browser to close before its original
        # launcher exits. On Windows that launcher can detach, leaving an
        # orphan holding the profile even after taskkill sees no parent.
        if self.socket is not None:
            try:
                await self.socket.send(json.dumps({"id": 2147483647, "method": "Browser.close"}))
                # Let Edge close the debugging socket itself. Closing it here
                # immediately can race delivery of Browser.close on busy hosts.
                await asyncio.wait_for(self.socket.wait_closed(), timeout=5)
            except (OSError, websockets.ConnectionClosed):
                pass
            await self.socket.close()
        # Browser.close is asynchronous. Forcing the parent down immediately
        # can orphan a utility process that still owns load_statistics.db.
        if self.process.poll() is None:
            try:
                await asyncio.to_thread(self.process.wait, 5)
            except subprocess.TimeoutExpired:
                pass  # Fall back to terminating this isolated fixture below.
        # Only terminate the isolated test browser and its children, not any
        # normal user browser. Edge can otherwise leave child processes holding
        # the temporary profile after the original parent has exited.
        if os.name == "nt" and self.process.poll() is None:
            await asyncio.to_thread(subprocess.run, [
                "taskkill", "/PID", str(self.process.pid), "/T", "/F"],
                capture_output=True, creationflags=0x08000000, timeout=10)
        elif self.process.poll() is None:
            self.process.terminate()
        try:
            await asyncio.to_thread(self.process.wait, 5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            await asyncio.to_thread(self.process.wait, 5)

    async def cleanup_profile(self):
        # Edge subprocesses may release their isolated cache files a little
        # after the parent process exits on Windows. Keep teardown meaningful,
        # but retry transient sharing violations instead of hiding errors.
        deadline = asyncio.get_running_loop().time() + 30
        while True:
            try:
                self.profile.cleanup()
                break
            except OSError as exc:
                # A Chromium child can still create a cache file between
                # enumeration and rmdir (ERROR_DIR_NOT_EMPTY on Windows).
                transient = isinstance(exc, PermissionError) or getattr(exc, "winerror", None) == 145
                if not transient or asyncio.get_running_loop().time() >= deadline:
                    raise
                await asyncio.sleep(0.5)

    async def reset_page(self):
        html = '''<div data-codex-composer-root>
          <span data-above-composer-conversation-id="thread-1">task</span>
          <button data-composer-navigation-target="reasoning" data-selected-reasoning-effort="medium">6.1 Sol 中</button>
          <button data-composer-navigation-target="permissions">完全访问权限</button>
          <div contenteditable="true" role="textbox" style="min-height:30px"></div>
          <button aria-label="发送">send</button></div>'''
        script = """(p => { document.body.innerHTML=p.html; window.sent=0;
          const root=document.querySelector('[data-codex-composer-root]');
          const editor=root.querySelector('[role=textbox]');
          root.querySelector('[aria-label=发送]').onclick=()=>{window.sent++; editor.innerHTML='';
            root.querySelectorAll('img').forEach(e=>e.remove())};
          editor.addEventListener('paste', event=>{event.preventDefault();
            window.files = Array.from(event.clipboardData.files).map(file => file.name);
            for (const name of window.files) {
              const image=document.createElement('img'); image.style='width:10px;height:10px';
              image.src='data:image/png;base64,iVBORw0KGgo='; root.append(image);
            }});
          return true; })"""
        await self.session.evaluate(script, {"html": html})

    async def read(self, expression):
        return await self.session.evaluate(f"(p => ({expression}))", {})

    async def test_actual_dom_text_and_image_send(self):
        # Desktop may render several portal markers for the same conversation.
        await self.session.evaluate("(p => {const e=document.createElement('span'); e.setAttribute('data-above-composer-conversation-id','thread-1'); document.querySelector('[data-codex-composer-root]').append(e); return true})", {})
        result = await self.adapter.send("thread-1", "你好", model="gpt-6.1-sol",
                                         effort="medium", permission="fullAccess")
        self.assertTrue(result.accepted, result.message)
        self.assertEqual(await self.read("window.sent"), 1)
        await self.reset_page()
        result = await self.adapter.send("thread-1", "看图", "data:image/png;base64,aGVsbG8=",
                                         model="gpt-6.1-sol", effort="medium", permission="fullAccess")
        self.assertTrue(result.accepted, result.message)
        self.assertEqual(await self.read("window.sent"), 1)

    async def test_multi_image_paste_and_single_submit(self):
        result = await self.adapter.send("thread-1", "compare", [
            "data:image/png;base64,aGVsbG8=", "data:image/jpeg;base64,Yg=="])
        self.assertTrue(result.accepted, result.message)
        self.assertEqual(await self.read("window.files"), ["starly-1.png", "starly-2.jpeg"])
        self.assertEqual(await self.read("window.sent"), 1)

    async def test_existing_draft_wrong_thread_and_wrong_permission_fail_closed(self):
        await self.session.evaluate("(p => {document.querySelector('[role=textbox]').innerText='我的草稿'; return true})", {})
        result = await self.adapter.send("thread-1", "不要覆盖")
        self.assertFalse(result.accepted)
        self.assertIn("草稿", result.message)
        self.assertEqual(await self.read("document.querySelector('[role=textbox]').innerText"), "我的草稿")
        self.assertEqual(await self.read("window.sent"), 0)
        await self.reset_page()
        await self.session.evaluate("(p => {document.querySelector('[role=textbox]').textContent=' '; return true})", {})
        result = await self.adapter.send("thread-1", "不要覆盖空白草稿")
        self.assertFalse(result.accepted)
        self.assertEqual(await self.read("document.querySelector('[role=textbox]').textContent"), " ")
        await self.reset_page()
        result = await self.adapter.send("wrong-thread", "不要切换")
        self.assertFalse(result.accepted)
        self.assertIn("手动打开", result.message)
        self.assertEqual(await self.read("window.sent"), 0)
        result = await self.adapter.send("thread-1", "不要提高权限", permission="readOnly")
        self.assertFalse(result.accepted)
        self.assertIn("权限", result.message)
        self.assertEqual(await self.read("window.sent"), 0)

    async def test_changed_draft_before_submit_never_clicks(self):
        params = {"threadId": "thread-1", "text": "原指令", "hasImage": False,
                  "model": "", "effort": "", "permission": "", "tier": ""}
        result = await self.session.evaluate(COMPOSER_SCRIPT, {**params, "action": "stage"})
        self.assertTrue(result["ok"])
        await self.session.evaluate("(p => {document.querySelector('[role=textbox]').innerText='用户新草稿'; return true})", {})
        result = await self.session.evaluate(COMPOSER_SCRIPT, {**params, "action": "submit"})
        self.assertEqual(result["code"], "changed")
        self.assertEqual(await self.read("window.sent"), 0)
        self.assertEqual(await self.read("document.querySelector('[role=textbox]').innerText"), "用户新草稿")

    async def test_stream_reads_only_the_current_task(self):
        await self.session.evaluate("""(p => {
          const output=document.createElement('div'); output.setAttribute('data-content-search-unit-key','assistant-current');
          output.innerHTML='<div data-role="assistant" class="markdown">实时内容</div>';
          document.body.prepend(output);
          const stop=document.createElement('button'); stop.setAttribute('aria-label','Stop'); stop.innerText='Stop';
          document.querySelector('[data-codex-composer-root]').append(stop); return true;
        })""", {})
        self.assertEqual(await self.adapter.read_stream("thread-1"), "实时内容")
        self.assertEqual(await self.adapter.read_stream("wrong-thread"), "")


if __name__ == "__main__":
    unittest.main()
