"""Edit future turns of one Codex thread, independently of sending.

No turn/start, queue mutation, model fallback, or global config write.
An unloaded task requires explicit one-shot consent and independent idle checks.
Only a verified watcher with a fresh, one-use view may submit a change.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import os
import secrets
import time

try:
    from pc.codex_native_queue import CodexNativeQueueClient, NativeQueueError, NativeQueueRejected
    from pc.codex_telemetry import with_applied_tier
except ImportError:
    from codex_native_queue import CodexNativeQueueClient, NativeQueueError, NativeQueueRejected
    from codex_telemetry import with_applied_tier


GET_SETTINGS = "codex_native_settings_get"
APPLY_SETTINGS = "codex_native_settings_apply"
GET_QUEUED = "codex_queued_settings_get"
APPLY_QUEUED = "codex_queued_settings_apply"
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
TIERS = ("default", "priority", "fast", "ultrafast")


class SettingsUnavailable(Exception):
    """Safe, local status for the requesting device."""


class TemporarySettingsClient(CodexNativeQueueClient):
    """One private stdio server. A shared daemon can retain an idle writer after unsubscribe."""

    async def _connect(self):
        if self.process is not None:
            if self.process.returncode is not None:
                raise NativeQueueError("临时服务已退出")
            return
        executable = self.resolver()
        if not executable:
            raise NativeQueueError("找不到本机 Codex")
        self.process = await asyncio.create_subprocess_exec(
            str(executable), "app-server", "--stdio", stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            creationflags=0x08000000 if os.name == "nt" else 0, limit=self.MAX_FRAME_BYTES)
        await self._request_unlocked("initialize", {
            "clientInfo": {"name": "starly_settings", "version": "1.0"},
            "capabilities": {"experimentalApi": True},
        })
        await self._send_json({"method": "initialized", "params": {}})

    async def _send_json(self, value):
        if value.get("method") not in (
                "initialize", "initialized", "thread/read", "thread/resume", "thread/settings/update",
                "thread/queue/list", "thread/turns/list", "thread/goal/get"):
            raise NativeQueueError("临时连接仅处理设置")
        self.process.stdin.write(json.dumps(value, separators=(",", ":")).encode() + b"\n")
        await self.process.stdin.drain()

    async def _receive_json(self):
        data = await self.process.stdout.readline()
        if not data:
            raise NativeQueueError("临时连接已关闭")
        message = json.loads(data)
        if not isinstance(message, dict) or ("method" in message and "id" in message):
            raise NativeQueueError("临时连接不处理交互请求")
        return message


def _label(value, limit=96):
    return value if (isinstance(value, str) and 0 < len(value) <= limit and
                     value.strip() == value and value.isprintable()) else ""


async def available_models(client):
    """Do not offer unsupported speeds or special operation modes as effort."""
    catalog = {}
    cursor = None
    for _ in range(4):
        params = {"limit": 100, "includeHidden": False}
        if cursor:
            params["cursor"] = cursor
        page = await client.request("model/list", params)
        if not isinstance(page.get("data"), list):
            raise SettingsUnavailable("电脑未返回可用模型，请刷新")
        for row in page["data"]:
            if not isinstance(row, dict) or row.get("hidden"):
                continue
            name = _label(row.get("model"))
            efforts = row.get("supportedReasoningEfforts")
            tiers = row.get("serviceTiers", [])
            if not name or not isinstance(efforts, list) or not isinstance(tiers, list):
                continue
            supported = [opt.get("reasoningEffort") for opt in efforts if isinstance(opt, dict)]
            levels = [v for v in EFFORTS if v in supported]
            if not levels:
                continue
            advertised = [opt.get("id") for opt in tiers if isinstance(opt, dict)]
            # Older Codex catalogs expose speed ids as strings. Never
            # re-enable an old tier if the current field is explicitly empty.
            if "serviceTiers" not in row and isinstance(row.get("additionalSpeedTiers"), list):
                advertised = [v for v in row["additionalSpeedTiers"] if isinstance(v, str)]
            speeds = ["default"] + [v for v in TIERS[1:] if v in advertised]
            if "priority" in speeds and "fast" in speeds:
                speeds.remove("fast")
            default = row.get("defaultReasoningEffort")
            catalog[name] = {"model": name, "displayName": _label(row.get("displayName")) or name,
                             "efforts": levels, "defaultEffort": default if default in levels else levels[0],
                             "tiers": speeds}
            if len(catalog) >= 100:
                break
        cursor = _label(page.get("nextCursor"), 2048)
        if not cursor or len(catalog) >= 100:
            break
    if not catalog:
        raise SettingsUnavailable("没有可用的原生模型，请在电脑检查登录状态")
    return catalog


@dataclass(frozen=True)
class SettingsView:
    thread: str
    model: str
    effort: str
    tier: str
    queued: tuple
    local: tuple
    temporary_turn: str = ""
    read_only: str = ""
    queue_id: str = ""
    queue_revision: int = 0


def _selection(values):
    tier = _label(values.get("serviceTier"), 32)
    return (_label(values.get("model")), _label(values.get("effort"), 32),
            tier if tier in TIERS else "")


def _changes(view, catalog, packet):
    model, effort, tier = (packet.get(k) for k in ("model", "effort", "serviceTier"))
    option = catalog.get(model) if isinstance(model, str) else None
    if (not option or effort not in option["efforts"] or
            (tier not in option["tiers"] and not (tier == "" and not view.tier and model == view.model))):
        raise SettingsUnavailable("模型、思考等级或速度已不可用，请刷新后重选")
    changes = {}
    if model != view.model:
        changes["model"] = model
    if model != view.model or effort != view.effort:
        changes["effort"] = effort
    if tier and (model != view.model or tier != view.tier):
        changes["serviceTier"] = tier
    if not changes:
        raise SettingsUnavailable("设置没有变化，请刷新查看电脑状态")
    return changes


class NativeSettingsService:
    def __init__(self, resolve, factory=CodexNativeQueueClient, *, writer_probe=None,
                 temporary_factory=TemporarySettingsClient):
        self.resolve = resolve
        self.factory = factory
        self.writer_probe = writer_probe
        self.temporary_factory = temporary_factory
        self.views = {}
        self.jobs = {}

    def detach(self, peer):
        self.views.pop(peer, None)
        job = self.jobs.pop(peer, None)
        if job is not None:
            job.cancel()

    async def close(self):
        jobs = list(self.jobs.values())
        self.views.clear()
        for task in jobs:
            task.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        self.jobs.clear()

    async def _current(self, client, thread, inspect_unloaded=False):
        live = await client.read_settings(thread, inspect_unloaded=inspect_unloaded)
        if not live.get("model") or not live.get("effort"):
            raise SettingsUnavailable("共享服务未加载或无法核实此任务设置，请在电脑核对")
        values = await asyncio.to_thread(with_applied_tier, live, thread, self.resolve)
        return _selection(values), live.get("status")

    async def _view(self, client, thread, local_queue):
        entries = await client.list(thread, ids_only=True)
        ids = tuple(_label(entry.get("id"), 256) for entry in entries)
        if not all(ids) or len(set(ids)) != len(ids):
            raise SettingsUnavailable("无法核对原生队列，请刷新后重试")
        selection, status = await self._current(client, thread, True)
        if status in ("idle", "active"):
            return SettingsView(thread, *selection, ids, local_queue())
        if status != "notLoaded":
            raise SettingsUnavailable("无法确认任务状态，请刷新")
        writer = await asyncio.to_thread(self.writer_probe, thread) if self.writer_probe else None
        reason = ""
        turn_id = ""
        if writer is not False:
            reason = ("桌面或其他程序正在使用此任务。可预选下一轮，不会抢占会话。" if writer else
                      "无法确认任务是否被占用，暂时只读。")
        elif ids or local_queue():
            reason = "任务尚未加载且有待处理消息。为避免触发执行，暂时只读。"
        else:
            latest = await client.latest_turn(thread)
            if not latest or latest.get("state") != "completed" or not _label(latest.get("turnId")):
                reason = "尚未确认上一轮正常完成，暂时只读。"
            elif await client.goal_status(thread) not in (None, "complete", "completed"):
                reason = "任务还有未结束的目标，暂时只读。"
            else:
                turn_id = latest["turnId"]
        return SettingsView(thread, *selection, ids, local_queue(), turn_id, reason)

    @staticmethod
    def _fields(model, effort, tier):
        return {"model": model, "effort": effort, "serviceTier": tier}

    async def _connect_once(self, shared, client, view, check, local_queue):
        thread = view.thread
        latest = {"turnId": view.temporary_turn, "state": "completed"}
        if (view.queued or view.local or not self.writer_probe or
                await client.thread_status(thread) != "notLoaded" or
                await shared.thread_status(thread) != "notLoaded" or
                await shared.latest_turn(thread) != latest or
                await shared.goal_status(thread) not in (None, "complete", "completed") or
                await shared.list(thread, ids_only=True) or
                await asyncio.to_thread(self.writer_probe, thread) is not False or local_queue()):
            raise SettingsUnavailable("任务已被占用或有待处理消息，未临时连接")
        check()
        try:
            # Last arbiter is Codex's writer lock. Do not override any settings on resume.
            await client.resume_thread(thread)
        except NativeQueueRejected:
            raise SettingsUnavailable("电脑正在使用此任务或拒绝临时连接，未修改设置") from None
        check()
        current, status = await self._current(client, thread, True)
        if (status != "idle" or current != (view.model, view.effort, view.tier) or
                await client.latest_turn(thread) != latest or
                await client.goal_status(thread) not in (None, "complete", "completed") or
                await client.list(thread, ids_only=True) or
                await client.thread_status(thread) != "idle" or local_queue()):
            raise SettingsUnavailable("连接后任务或设置已变化，请刷新后核对")

    async def execute_queued(self, peer, packet, authorized, queue):
        """Edit a Starly background item, never a thread or a Codex native submission."""
        thread = packet["threadId"]
        target = _label(packet.get("queueId"), 256)
        edit = packet["type"] == APPLY_QUEUED
        previous = self.views.pop(peer, None)
        item = queue.get(target) if target else None
        if (not item or item.thread_id != thread or not item.editable_settings() or not authorized()):
            return {"error": "这条后台消息已开始、已移除或不可修改"}
        if edit and (not previous or previous[0] != packet.get("ticket") or
                     previous[1] <= time.monotonic() or previous[2].thread != thread or
                     previous[2].queue_id != target):
            return {"error": "排队设置已失效，请重新打开"}
        client = self.factory()
        try:
            catalog = await asyncio.wait_for(available_models(client), timeout=6)
            # No await between final checks and durable commit: the worker
            # cannot start a send using the previous selection in between.
            if (not authorized() or queue.get(target) is not item or not item.editable_settings()):
                return {"error": "任务或队列已变化，未修改"}
            model, effort, tier = item.effective_settings()
            view = SettingsView(thread, model, effort, tier, (), (), queue_id=target,
                                queue_revision=item.settings_revision)
            if not edit:
                ticket = secrets.token_hex(16)
                if len(self.views) >= 32:
                    self.views.pop(next(iter(self.views)))
                self.views[peer] = (ticket, time.monotonic() + 120, view)
                return {"queueId": target, "ticket": ticket, "models": list(catalog.values()),
                        "queued": False, "temporary": False, **self._fields(model, effort, tier)}
            if previous[1] <= time.monotonic() or previous[2] != view:
                return {"error": "排队消息设置已变化，请刷新核对"}
            _changes(view, catalog, packet)
            selection = (packet["model"], packet["effort"], packet["serviceTier"])
            queue.update_settings(item, selection)
            return {"queueId": target, "applied": True, "temporary": False, **self._fields(*selection)}
        except SettingsUnavailable as error:
            return {"error": str(error)}
        except (NativeQueueError, OSError, ValueError, RuntimeError, asyncio.TimeoutError):
            return {"error": "暂时无法读取或保存这条排队消息的设置，请刷新核对"}
        finally:
            await client.close()

    async def execute(self, peer, packet, lock, authorized, local_queue):
        """The ticket is connection-scoped, short lived and consumed *before* any write."""
        thread = packet["threadId"]
        edit = packet["type"] == APPLY_SETTINGS
        previous = self.views.get(peer)
        if edit and (not previous or previous[2].queue_id or previous[0] != packet.get("ticket") or
                     previous[1] <= time.monotonic() or previous[2].thread != thread):
            return {"error": "设置面板已失效，请刷新核对；不会重复修改"}
        self.views.pop(peer, None)
        client = self.factory()
        attempted = False
        accepted = False

        def check():
            if not authorized() or (edit and previous[1] <= time.monotonic()):
                raise SettingsUnavailable("连接或任务已变化，请重新打开设置")

        async def transact():
            nonlocal attempted, accepted
            check()
            if not edit:
                view = await self._view(client, thread, local_queue)
                check()
                if view.read_only:
                    # A local draft is not a write capability. Never issue
                    # a ticket or resume the desktop's thread in this branch.
                    result = {"readOnly": view.read_only, **self._fields(view.model, view.effort, view.tier)}
                    try:
                        catalog = await asyncio.wait_for(available_models(client), timeout=3)
                    except (SettingsUnavailable, NativeQueueError, OSError, asyncio.TimeoutError):
                        catalog = {}
                    check()
                    if catalog:
                        result["models"] = list(catalog.values())
                    return result
                catalog = await available_models(client)
                check()
                ticket = secrets.token_hex(16)
                if len(self.views) >= 32:
                    self.views.pop(next(iter(self.views)))
                self.views[peer] = (ticket, time.monotonic() + 120, view)
                return {"ticket": ticket, "models": list(catalog.values()),
                        "queued": bool(view.queued or view.local), "temporary": bool(view.temporary_turn),
                        **self._fields(view.model, view.effort, view.tier)}
            view = previous[2]
            if (packet.get("confirmTemporary", False) is not bool(view.temporary_turn) or
                    (view.temporary_turn and (view.queued or view.local))):
                raise SettingsUnavailable("请核对任务状态并手动确认临时连接")
            catalog = await available_models(client)
            changes = _changes(view, catalog, packet)
            if (view.queued or view.local) and packet.get("confirmQueued") is not True:
                raise SettingsUnavailable("有排队中的消息，请确认修改会影响后续排队消息")
            # Serialize only the final check/write against Starly starts,
            # cancels and steers. The user's desktop can still edit separately.
            async with lock:
                check()
                if view != await self._view(client, thread, local_queue):
                    raise SettingsUnavailable("电脑设置或队列已变化，请刷新核对后再修改")
                writer = self.temporary_factory() if view.temporary_turn else client
                try:
                    if view.temporary_turn:
                        await self._connect_once(client, writer, view, check, local_queue)
                    check()
                    attempted = True
                    await writer.request("thread/settings/update", {"threadId": thread, **changes})
                    accepted = True
                finally:
                    if writer is not client:
                        await asyncio.shield(writer.close())
            expected = (packet["model"], packet["effort"], packet["serviceTier"])
            for delay in (0, .12, .35, .65):
                if delay:
                    await asyncio.sleep(delay)
                actual, _ = await self._current(client, thread, bool(view.temporary_turn))
                if actual[:2] == expected[:2] and (not expected[2] or actual[2] == expected[2]):
                    if view.temporary_turn and await asyncio.to_thread(self.writer_probe, thread) is not False:
                        continue
                    return {"applied": True, "temporary": bool(view.temporary_turn), **self._fields(*actual)}
            return {"error": "电脑已接收，设置待同步。请刷新核对，不会自动重试", "uncertain": True}

        try:
            return await asyncio.wait_for(transact(), timeout=8)
        except NativeQueueRejected:
            if accepted:
                return {"error": "电脑已接收，回读失败。请刷新核对，不会自动重试", "uncertain": True}
            return {"error": "Codex 拒绝了设置请求，请刷新并检查支持的档位"}
        except (SettingsUnavailable, NativeQueueError, OSError, ValueError, asyncio.TimeoutError) as error:
            if attempted:
                return {"error": "修改结果待同步，请刷新核对，不会自动重试", "uncertain": True}
            return {"error": str(error) if isinstance(error, SettingsUnavailable) else
                    "暂时无法读取原生设置，请检查电脑共享服务后刷新"}
        finally:
            await client.close()

    def start(self, peer, execute, send):
        if peer in self.jobs or len(self.jobs) >= 4:
            return False

        async def worker():
            try:
                reply = await execute()
                await send(reply)
            except (OSError, RuntimeError):
                # A disconnected peer must issue a new read, never replay a change.
                return
            finally:
                if self.jobs.get(peer) is asyncio.current_task():
                    self.jobs.pop(peer, None)
        self.jobs[peer] = asyncio.create_task(worker())
        return True
