"""Opt-in, loopback-only adapter for the *current* Codex Desktop composer.

This is an experimental UI adapter, not a Codex API. It deliberately has no
navigation, process-launching, system-clipboard, or desktop-settings mutation path.
The renderer selectors and live-output approach were informed by mCodex
(MIT; see docs/THIRD_PARTY_MCODEX_LICENSE.txt).
"""
from __future__ import annotations

import asyncio
import http.client
import json
import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import websockets


@dataclass(frozen=True)
class DesktopCdpResult:
    accepted: bool
    message: str
    uncertain: bool = False


def _port() -> int:
    value = os.environ.get("STARLY_CODEX_CDP_PORT", "9222").strip()
    if not value.isdecimal() or not 1 <= int(value) <= 65535:
        raise ValueError("Codex CDP 端口无效")
    return int(value)


def _discover_page(port: int) -> str:
    """Only trust a single Codex renderer served by the local debug listener."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", "/json/list", headers={"Host": f"127.0.0.1:{port}"})
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError("Codex 本机调试通道不可用")
        raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise RuntimeError("Codex 调试页面列表过大")
        targets = json.loads(raw.decode("utf-8"))
    finally:
        connection.close()
    if not isinstance(targets, list):
        raise RuntimeError("无法识别 Codex 调试页面")
    pages = [item for item in targets if isinstance(item, dict)
             and item.get("type") == "page"
             and re.match(r"^app://-/index\.html(?:[?#]|$)", str(item.get("url", "")))]
    if len(pages) != 1:
        raise RuntimeError("无法唯一确认 Codex 主页面，请关闭多余窗口后重试")
    target = str(pages[0].get("webSocketDebuggerUrl", ""))
    parts = urlsplit(target)
    if (parts.scheme != "ws" or parts.hostname != "127.0.0.1" or parts.port != port
            or parts.username or parts.password or parts.query or parts.fragment
            or not re.fullmatch(r"/devtools/page/[A-Za-z0-9_-]+", parts.path)):
        raise RuntimeError("Codex 调试地址不是可信的本机页面")
    return target


# All guards run inside the renderer's JavaScript event loop. In particular,
# there is no navigate/deep-link code, and the target and draft are checked
# again immediately before the click. An ambiguous result never triggers an
# automatic resend. DOM selectors are deliberately fail-closed on changes.
COMPOSER_SCRIPT = r"""(p => {
  const visible = e => !!e && e.getClientRects().length > 0;
  const clean = s => String(s || '').replace(/\r\n/g, '\n').replace(/\u00a0/g, ' ').trim();
  const norm = s => String(s || '').toLowerCase().replace(/[^a-z0-9]/g, '').replace(/^gpt/, '');
  const fail = (code) => ({ok:false, code});
  const roots = [...document.querySelectorAll('[data-codex-composer-root]')].filter(visible);
  if (roots.length !== 1) return fail('composer');
  const root = roots[0];
  const markers = [...root.querySelectorAll('[data-above-composer-conversation-id]')];
  const ids = [...new Set(markers.map(e => e.getAttribute('data-above-composer-conversation-id')).filter(Boolean))];
  if (ids.length !== 1 || ids[0] !== p.threadId)
    return fail('thread');
  const editors = [...root.querySelectorAll('[contenteditable="true"][role="textbox"]')].filter(visible);
  if (editors.length !== 1) return fail('composer');
  const editor = editors[0];
  const attachments = () => {
    const nodes = [...root.querySelectorAll(
    '[data-testid*="attachment" i], [data-testid*="image-preview" i], [data-testid*="file-preview" i], [data-attachment], [data-attachment-id], img[src^="blob:"], img[src^="data:"], input[type="file"]')]
      .filter(e => e.tagName === 'INPUT' ? !!e.files && e.files.length > 0 : visible(e));
    // Preview wrappers and their nested thumbnails describe the same files.
    const previews = nodes.filter(e => e.tagName !== 'INPUT');
    return previews.length ? previews.filter(e => !previews.some(other => e !== other && e.contains(other))).length :
      nodes.reduce((n, input) => n + input.files.length, 0);
  };
  const draft = () => clean(editor.innerText || editor.textContent);
  // A whitespace-only draft is still a user's draft. Empty editor markup such
  // as <p><br></p> has no textContent and remains usable.
  const hasDraft = () => (editor.textContent || '').length > 0 ||
    editor.querySelectorAll('p').length > 1 || !!editor.querySelector('img, video, canvas, [data-attachment]');
  if (p.action === 'confirmed') return {ok: !hasDraft() && attachments() === 0};
  const busy = [...root.querySelectorAll('button')].some(e => visible(e) &&
    /stop|cancel generation|停止|中止/i.test((e.getAttribute('aria-label') || '') + ' ' + (e.getAttribute('title') || '')));
  if (busy) return fail('busy');
  if ([...document.querySelectorAll('[role="dialog"]')].some(visible)) return fail('dialog');
  const setting = root.querySelector('[data-composer-navigation-target="reasoning"]');
  const label = clean(setting?.textContent).replace(/\s*(?:极高|最高|超高|高|中|低|X-High|High|Medium|Light|Low)\s*$/i, '');
  if (p.model && (!label || norm(label) !== norm(p.model))) return fail('model');
  const effort = setting?.getAttribute('data-selected-reasoning-effort') || '';
  if (p.effort && effort !== p.effort) return fail('effort');
  const permission = root.querySelector('[data-composer-navigation-target="permissions"]');
  const permissionText = clean(permission?.textContent) + ' ' + (permission?.getAttribute('aria-label') || '');
  const permissions = {
    default: /默认|请求批准|请求审批|ask for approval|default/i,
    autoApprove: /替我审批|替我批准|自动审批|自动审核|approve for me|auto.?review/i,
    readOnly: /只读|read.?only/i,
    fullAccess: /完全访问|完整访问|完整存取|full.?access/i
  };
  if (p.permission && (!permissions[p.permission] || !permissions[p.permission].test(permissionText)))
    return fail('permission');
  if (p.tier && p.tier !== 'default') {
    const tier = setting?.getAttribute('data-selected-service-tier') || '';
    if (tier !== p.tier) return fail('tier');
  }
  if (p.action === 'preflight') {
    if (hasDraft() || attachments()) return fail('draft');
    return {ok:true};
  }
  if (p.action === 'stage') {
    if (hasDraft() || attachments()) return fail('draft');
    editor.focus();
    if (p.text && !document.execCommand('insertText', false, p.text)) return fail('staged');
    if (draft() !== clean(p.text)) return fail('staged');
    if (p.imageData) {
      const transfer = new DataTransfer();
      const images = Array.isArray(p.imageData) ? p.imageData : [p.imageData];
      for (const [index, url] of images.entries()) {
        const match = /^data:(image\/(?:png|jpeg|webp|gif));base64,([A-Za-z0-9+/=]+)$/.exec(url);
        if (!match) return fail('staged');
        const binary = atob(match[2]);
        const bytes = new Uint8Array(binary.length);
        for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
        transfer.items.add(new File([bytes], 'starly-' + (index + 1) + '.' + match[1].split('/')[1], {type: match[1]}));
      }
      const event = new ClipboardEvent('paste', {bubbles:true, cancelable:true, clipboardData:transfer});
      editor.dispatchEvent(event);
      if (!event.defaultPrevented) return fail('staged');
    }
    return {ok:true};
  }
  if (p.action === 'ready' || p.action === 'submit') {
    if (draft() !== clean(p.text)) return fail('changed');
    const count = attachments();
    if (p.hasImage && count !== (p.imageCount || 1)) return fail('image');
    if (!p.hasImage && count !== 0) return fail('changed');
    if (p.action === 'ready') return {ok:true};
    let buttons = [...root.querySelectorAll('button')].filter(e => visible(e) &&
      /send|发送/i.test((e.getAttribute('aria-label') || '') + ' ' + (e.getAttribute('title') || '')));
    if (buttons.length === 0) buttons = [...root.querySelectorAll('.composer-surface-chrome button.size-token-button-composer')].filter(visible);
    if (buttons.length !== 1 || buttons[0].disabled || buttons[0].getAttribute('aria-disabled') === 'true') return fail('send');
    buttons[0].click();
    return {ok:true};
  }
  return fail('composer');
})"""


STREAM_SCRIPT = r"""(p => {
  const roots = [...document.querySelectorAll('[data-codex-composer-root]')].filter(e => e.getClientRects().length > 0);
  if (roots.length !== 1) return null;
  const markers = [...roots[0].querySelectorAll('[data-above-composer-conversation-id]')];
  const ids = [...new Set(markers.map(e => e.getAttribute('data-above-composer-conversation-id')).filter(Boolean))];
  if (ids.length !== 1 || ids[0] !== p.threadId) return null;
  const running = [...roots[0].querySelectorAll('button')].some(e => e.getClientRects().length > 0 &&
    /stop|cancel generation|停止|中止/i.test((e.getAttribute('aria-label') || '') + ' ' + (e.getAttribute('title') || '')));
  if (!running) return null;
  const nodes = [...document.querySelectorAll('[data-content-search-unit-key]')].filter(e => e.getClientRects().length > 0);
  for (let i = nodes.length - 1; i >= 0; i--) {
    const node = nodes[i];
    const role = node.closest('[data-message-author-role], [data-message-role], [data-role]') ||
      node.querySelector('[data-message-author-role], [data-message-role], [data-role]');
    const identity = [node.getAttribute('data-content-search-unit-key'), role?.getAttribute('data-message-author-role'),
      role?.getAttribute('data-message-role'), role?.getAttribute('data-role'), role?.getAttribute('aria-label')].filter(Boolean).join(' ');
    if (/(?:^|[-_: ])(?:user|you)(?:$|[-_: ])/i.test(identity)) return null;
    if (!/(?:^|[-_: ])(?:assistant|codex)(?:$|[-_: ])/i.test(identity)) continue;
    const markdown = node.matches('[class*="markdown"]') ? node : node.querySelector('[class*="markdown"]');
    const text = (markdown?.innerText || '').trim();
    if (text) return text.slice(0, 100000);
  }
  return null;
})"""


SETTINGS_SCRIPT = r"""(p => {
  const roots = [...document.querySelectorAll('[data-codex-composer-root]')]
    .filter(e => e.getClientRects().length > 0);
  if (roots.length !== 1) return null;
  const root = roots[0];
  const ids = [...new Set([...root.querySelectorAll('[data-above-composer-conversation-id]')]
    .map(e => e.getAttribute('data-above-composer-conversation-id')).filter(Boolean))];
  if (ids.length !== 1 || ids[0] !== p.threadId) return null;
  const setting = root.querySelector('[data-composer-navigation-target="reasoning"]');
  if (!setting) return null;
  const model = setting.getAttribute('data-selected-model') ||
    (setting.textContent || '').trim().replace(/\s*(?:极高|最高|超高|高|中|低|X-High|High|Medium|Light|Low)\s*$/i, '');
  const effort = setting.getAttribute('data-selected-reasoning-effort') || '';
  const tier = setting.getAttribute('data-selected-service-tier');
  return { model: model.slice(0,96), effort: effort.slice(0,32),
           ...(tier ? {serviceTier: tier.slice(0,32)} : {}) };
})"""


_REASONS = {
    "thread": "请先在电脑端手动打开同一个任务；Starly 不会自动切换桌面任务",
    "composer": "无法唯一确认桌面输入框，请检查 Codex 页面",
    "draft": "桌面输入框已有草稿或附件；为保护内容，未发送",
    "busy": "电脑端任务仍在执行，请稍后重试",
    "dialog": "电脑端有弹窗，请先处理后重试",
    "model": "手机和电脑当前模型不一致或无法确认，请先在电脑上调整",
    "effort": "手机和电脑当前推理强度不一致或无法确认，请先在电脑上调整",
    "permission": "手机和电脑当前权限不一致或无法确认，请先在电脑上调整",
    "tier": "手机和电脑当前速度设置不一致或无法确认，请先在电脑上调整",
    "staged": "无法确认桌面输入是否完整，请检查电脑草稿后再决定如何处理",
    "changed": "桌面草稿或任务发生变化，已停止发送；请检查电脑输入框",
    "image": "无法确认桌面图片附件，已停止发送；请检查电脑输入框",
    "send": "无法唯一确认桌面发送按钮，请检查电脑输入框",
}


class _Session:
    def __init__(self, socket: object) -> None:
        self.socket = socket
        self.next_id = 0

    async def evaluate(self, script: str, params: dict[str, object], *, timeout: float = 5.0) -> object:
        self.next_id += 1
        request_id = self.next_id
        expression = f"({script})({json.dumps(params, ensure_ascii=True)})"
        # One budget per evaluation, including a congested send. DevTools
        # events unrelated to this call must not extend it indefinitely.
        payload = json.dumps({"id": request_id, "method": "Runtime.evaluate",
            "params": {"expression": expression, "returnByValue": True, "awaitPromise": True}})
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        await asyncio.wait_for(self.socket.send(payload), timeout=timeout)
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise asyncio.TimeoutError("Codex 桌面响应超时")
            raw = await asyncio.wait_for(self.socket.recv(), timeout=remaining)
            response = json.loads(raw)
            if response.get("id") != request_id:
                continue
            result = response.get("result", {})
            if response.get("error") or result.get("exceptionDetails"):
                raise RuntimeError("Codex 桌面页面无法执行安全检查")
            return result.get("result", {}).get("value")


class CodexDesktopCdp:
    async def _connect(self):
        port = _port()
        return await asyncio.to_thread(_discover_page, port)

    async def send(self, thread_id: str, text: str, image_data: str | list[str] = "", *,
                   model: str = "", effort: str = "", permission: str = "",
                   tier: str = "") -> DesktopCdpResult:
        params: dict[str, object] = {"threadId": thread_id, "text": text,
            "imageCount": len(image_data) if isinstance(image_data, list) else int(bool(image_data)),
            "hasImage": bool(image_data), "model": model, "effort": effort,
            "permission": permission, "tier": tier}
        stage_started = False
        click_started = False
        try:
            target = await self._connect()
            async with websockets.connect(target, proxy=None, host="127.0.0.1",
                                          port=urlsplit(target).port, open_timeout=3,
                                          close_timeout=1, max_size=16 * 1024 * 1024) as socket:
                session = _Session(socket)
                for action in ("preflight", "stage"):
                    if action == "stage":
                        stage_started = True
                    stage_image = {"imageData": image_data} if action == "stage" and image_data else {}
                    result = await session.evaluate(COMPOSER_SCRIPT, {**params, **stage_image, "action": action})
                    if not isinstance(result, dict) or not result.get("ok"):
                        code = str(result.get("code", "composer")) if isinstance(result, dict) else "composer"
                        return DesktopCdpResult(False, _REASONS.get(code, _REASONS["composer"]))
                ready = None
                for _ in range(32 if isinstance(image_data, list) else 12):
                    ready = await session.evaluate(COMPOSER_SCRIPT, {**params, "action": "ready"})
                    if isinstance(ready, dict) and ready.get("ok"):
                        break
                    if not isinstance(ready, dict) or ready.get("code") != "image":
                        break
                    await asyncio.sleep(0.25)
                if not isinstance(ready, dict) or not ready.get("ok"):
                    code = str(ready.get("code", "composer")) if isinstance(ready, dict) else "composer"
                    return DesktopCdpResult(False, _REASONS.get(code, _REASONS["composer"]))
                # Once the request is sent, a dropped connection cannot tell us
                # whether the click occurred; never replay without confirmation.
                click_started = True
                result = await session.evaluate(COMPOSER_SCRIPT, {**params, "action": "submit"})
                if not isinstance(result, dict) or not result.get("ok"):
                    code = str(result.get("code", "composer")) if isinstance(result, dict) else "composer"
                    return DesktopCdpResult(False, _REASONS.get(code, _REASONS["composer"]))
                for _ in range(20):
                    await asyncio.sleep(0.25)
                    result = await session.evaluate(COMPOSER_SCRIPT, {**params, "action": "confirmed"})
                    if isinstance(result, dict) and result.get("ok"):
                        return DesktopCdpResult(True, "已从当前桌面任务发送")
                return DesktopCdpResult(False, "可能已点击发送，但未确认结果；请先检查桌面任务，勿直接重试", True)
        except Exception:
            if click_started:
                return DesktopCdpResult(False, "发送结果不确定，请先检查桌面任务，勿直接重试", True)
            if stage_started:
                return DesktopCdpResult(False, "桌面连接中断，请先检查输入框中是否留下草稿，再决定如何处理")
            return DesktopCdpResult(False, "未连接 Codex 本机调试通道；请先按说明启用 CDP")

    async def read_stream(self, thread_id: str) -> str:
        target = await self._connect()
        async with websockets.connect(target, proxy=None, host="127.0.0.1",
                                      port=urlsplit(target).port, open_timeout=3,
                                      close_timeout=1, max_size=2 * 1024 * 1024) as socket:
            value = await _Session(socket).evaluate(STREAM_SCRIPT, {"threadId": thread_id})
            return value if isinstance(value, str) else ""

    async def read_settings(self, thread_id: str) -> dict:
        """Read only an already open, uniquely identified desktop composer."""
        target = await self._connect()
        async with websockets.connect(target, proxy=None, host="127.0.0.1",
                                      port=urlsplit(target).port, open_timeout=1,
                                      close_timeout=1, max_size=64 * 1024) as socket:
            value = await _Session(socket).evaluate(SETTINGS_SCRIPT, {"threadId": thread_id})
            return value if isinstance(value, dict) else {}
