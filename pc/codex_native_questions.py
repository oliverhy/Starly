from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import secrets
import time
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from pc.codex_client import CodexAppServerClient

try:
    from pc.phone_questions import PhoneQuestionBroker
    from pc.desktop_questions import DesktopQuestion, DesktopQuestionIndex
    from pc.codex_native_queue import CodexNativeQueueClient, NativeQueueError, NativeQueueRejected
except ImportError:
    from phone_questions import PhoneQuestionBroker
    from desktop_questions import DesktopQuestion, DesktopQuestionIndex
    from codex_native_queue import CodexNativeQueueClient, NativeQueueError, NativeQueueRejected

QUESTION_METHOD = "item/tool/requestUserInput"
NATIVE_QUESTION_PREFIX = "native-question-"
Json = dict[str, object]


def ordinary_questions(value: object) -> list[Json]:
    """Allow only complete non-secret, bounded, ordinary question forms."""
    if not isinstance(value, list) or not 1 <= len(value) <= 10:
        return []
    questions: list[Json] = []
    seen: set[str] = set()
    for question in value:
        if not isinstance(question, dict) or question.get("isSecret", False) is not False:
            return []
        key, header, text = (question.get(field, "") for field in ("id", "header", "question"))
        if (not isinstance(key, str) or not 1 <= len(key) <= 256 or key in seen or
                not isinstance(header, str) or len(header) > 512 or
                not isinstance(text, str) or len(text) > 4000 or not (header or text)):
            return []
        seen.add(key)
        options = question.get("options") or []
        if not isinstance(options, list) or len(options) > 16:
            return []
        choices: list[Json] = []
        labels: set[str] = set()
        for option in options:
            if not isinstance(option, dict):
                return []
            label, description = option.get("label"), option.get("description", "")
            if (not isinstance(label, str) or not label.strip() or len(label) > 256 or label in labels or
                    not isinstance(description, str) or len(description) > 1200):
                return []
            labels.add(label)
            choices.append({"label": label, "description": description})
        questions.append({"id": key, "header": header, "question": text, "isSecret": False,
                          "isOther": question.get("isOther") is True, "options": choices})
    return questions


def question_answer_payload(questions: list[Json], answers: list[Json]) -> Json:
    if not questions or len(answers) != len(questions):
        raise ValueError("请回答所有问题")
    supplied: dict[str, str] = {}
    for answer in answers:
        if not isinstance(answer, dict):
            raise ValueError("回答格式无效")
        question_id, text = answer.get("questionId"), answer.get("value")
        if (not isinstance(question_id, str) or not question_id or question_id in supplied or
                not isinstance(text, str) or not text.strip() or len(text) > 4000):
            raise ValueError("回答内容无效")
        supplied[question_id] = text.strip()
    values: Json = {}
    for question in questions:
        key = str(question["id"])
        if key not in supplied:
            raise ValueError("问题编号不匹配")
        options = question.get("options")
        if options and isinstance(options, list) and not question.get("isOther"):
            if not any(choice.get("label") == supplied[key] for choice in options):
                raise ValueError("所选回答不在允许的选项中")
        values[key] = {"answers": [supplied[key]]}
    return {"answers": values}


def question_result_in_rollout(path: Path | None, item_id: str, expected: Json) -> bool:
    """The original tool output is stronger evidence than a request-closed event."""
    if path is None or not item_id:
        return False
    try:
        with path.open("rb") as file:
            file.seek(0, 2)
            start = max(0, file.tell() - 2 * 1024 * 1024)
            file.seek(start)
            marker = item_id.encode()
            for line in reversed(file.read(2 * 1024 * 1024).splitlines()[bool(start):]):
                if b'"function_call_output"' not in line or marker not in line:
                    continue
                try:
                    event = json.loads(line)
                    payload = event.get("payload", {})
                    if (event.get("type") != "response_item" or payload.get("type") != "function_call_output" or
                            payload.get("call_id") != item_id):
                        continue
                    output = payload.get("output")
                    if isinstance(output, list):
                        output = "".join(str(chunk.get("text", "")) for chunk in output if isinstance(chunk, dict))
                    return isinstance(output, str) and json.loads(output) == expected
                except (AttributeError, ValueError, TypeError):
                    continue
    except (OSError, UnicodeError):
        pass
    return False


@dataclass
class NativeQuestion:
    public_id: str
    request_id: int | str
    thread_id: str
    turn_id: str
    item_id: str
    questions: list[Json]
    expires_at: float = 0
    closed: asyncio.Event = field(default_factory=asyncio.Event)

    def phone_payload(self) -> Json:
        return {"approvalId": self.public_id, "approvalMethod": QUESTION_METHOD, "isBlocking": True,
                "threadId": self.thread_id, "turnId": self.turn_id, "questions": self.questions}


class NativeQuestionObserver:
    """Passive without an eligible peer; attaches only to a loaded waiting turn.

    Owns only its local proxy process. It never starts Codex, starts a turn,
    or changes desktop settings. The proxy used for sending queue items is separate.
    """

    def __init__(self, rollout: Callable[[str], Path | None], changed: Callable[[], None],
                 *, enabled: bool = True, wire: CodexNativeQueueClient | None = None,
                 candidates: Callable[[], dict[str, Path]] | None = None,
                 owner: CodexAppServerClient | None = None) -> None:
        self.owner = owner
        self.candidates = candidates
        self.desktop = DesktopQuestionIndex()
        self.desktop_lock = asyncio.Lock()
        self.desktop_synced = False
        self.desktop_forms: dict[str, DesktopQuestion] = {}
        self.desktop_sending: set[str] = set()
        self.reply_routes: dict[str, str] = {}
        self.wire = wire or CodexNativeQueueClient()
        self.rollout = rollout
        self.changed = changed
        self.phone = PhoneQuestionBroker(rollout, self._updated, lambda: self.enabled and self.peer_online)
        self.epoch = secrets.token_hex(8)
        self.revision = 0
        self.enabled = enabled
        self.peer_online = False
        self._toggle = asyncio.Event()
        self._answers_idle = asyncio.Event()
        self._answers_idle.set()
        self.available = False
        self.synced = False
        self.questions: dict[str, NativeQuestion] = {}
        self.waiting: set[str] = set()
        self.attached: set[str] = set()
        self.unsupported_until: dict[str, float] = {}
        self.loaded_cursor: str | None = None
        self.loaded_cursors: set[str] = set()
        self.retired: deque[str] = deque(maxlen=512)
        self.attempted: deque[str] = deque(maxlen=512)
        self.submitting: dict[str, NativeQuestion] = {}
        self.reader: asyncio.Task[None] | None = None
        self.in_flight: dict[str, asyncio.Future[Json]] = {}
        self.sequence = 0

    def snapshot(self) -> Json:
        forms = [item.phone_payload() for item in self.questions.values()]
        for key, item in self.desktop_forms.items():
            route = self.reply_routes.get(key, "")
            if not self.desktop_synced or (route == "shared" and not (self.available and self.synced)):
                route = ""
            forms.append({**item.phone_payload(), "canReply": bool(route), "replyRoute": route})
        first = self.phone.snapshot()
        forms.extend(first)
        desktop = self.desktop_synced or bool(first)
        return {"epoch": self.epoch, "revision": self.revision, "enabled": self.enabled,
                "available": self.enabled and (desktop or (self.available and self.synced)),
                "sharedAvailable": self.enabled and self.available and self.synced,
                "desktopAvailable": self.enabled and desktop,
                "questions": forms if self.enabled else []}

    def set_enabled(self, enabled: bool) -> None:
        """Called on the Bridge loop. Keep one revision stream across rapid toggles."""
        if self.enabled == enabled:
            return
        self.enabled = enabled
        if not enabled:
            self.phone.release()
        self.synced = False
        self.desktop_synced = False
        self.desktop_forms.clear()
        self.reply_routes.clear()
        self.waiting.clear()
        self.questions.clear()
        self._toggle.set()
        self._updated()

    def _updated(self) -> None:
        self.revision += 1
        self.changed()

    async def connect(self) -> None:
        # The handshake's normal RPC reader is finished before the single
        # persistent pump takes ownership of the stream.
        await self.wire.request("thread/loaded/list", {"limit": 1})
        self.reader = asyncio.create_task(self._read_loop())
        self.available = True

    async def close(self) -> None:
        if self.reader is not None:
            self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)
            self.reader = None
        self._disconnected()
        self.attached.clear()
        self.loaded_cursor = None
        self.loaded_cursors.clear()
        self.unsupported_until.clear()
        self.waiting.clear()
        await self.wire.close()

    def _disconnected(self) -> None:
        if self.available:
            self.available = False
            self.synced = False
            self.questions.clear()
            self._updated()

    async def _read_loop(self) -> None:
        try:
            while True:
                packet = await self.wire._receive_json()
                if isinstance(packet.get("method"), str):
                    self.consume(packet)
                elif isinstance(packet.get("id"), str):
                    future = self.in_flight.get(packet["id"])
                    if future is not None and not future.done():
                        if isinstance(packet.get("result"), dict):
                            future.set_result(packet["result"])
                        else:
                            future.set_exception(NativeQueueRejected("Codex 不支持当前提问同步请求"))
        except asyncio.CancelledError:
            raise
        except (OSError, ValueError, asyncio.IncompleteReadError, NativeQueueError):
            pass
        finally:
            for future in self.in_flight.values():
                if not future.done():
                    future.set_exception(NativeQueueError("Codex 提问通道已断开"))
            self._disconnected()

    async def _rpc(self, method: str, params: Json) -> Json:
        if not self.available or not self.enabled or self._toggle.is_set():
            raise NativeQueueError("Codex 提问通道未连接")
        self.sequence += 1
        request = f"starly-question-rpc-{self.sequence}"
        future = asyncio.get_running_loop().create_future()
        self.in_flight[request] = future
        try:
            async with asyncio.timeout(4):
                await self.wire._send_json({"id": request, "method": method, "params": params})
                return await future
        finally:
            self.in_flight.pop(request, None)

    @staticmethod
    def _is_waiting(status: object) -> bool:
        return (isinstance(status, dict) and status.get("type") == "active" and
                isinstance(status.get("activeFlags"), list) and "waitingOnUserInput" in status["activeFlags"])

    async def scan(self, has_peer: Callable[[], bool] | None = None) -> None:
        if not self.enabled or self._toggle.is_set():
            return
        # Bounded metadata-only reads. An unloaded, idle, approval-only or
        # ordinary running thread never receives a thread/resume here.
        # Rotate one page per scan. A long list must not starve later tasks
        # or multiply the number of metadata calls on every timer tick.
        params: Json = {"limit": 32}
        if self.loaded_cursor:
            params["cursor"] = self.loaded_cursor
        try:
            page = await self._rpc("thread/loaded/list", params)
        except NativeQueueRejected:
            if not self.loaded_cursor:
                raise
            self.loaded_cursor = None
            self.loaded_cursors.clear()
            page = await self._rpc("thread/loaded/list", {"limit": 32})
        loaded = page.get("data")
        if not isinstance(loaded, list):
            raise NativeQueueError("Codex 已加载任务列表格式无效")
        cursor = page.get("nextCursor")
        if (isinstance(cursor, str) and cursor and cursor not in self.loaded_cursors and
                len(self.loaded_cursors) < 256):
            self.loaded_cursor = cursor
            self.loaded_cursors.add(cursor)
        else:
            self.loaded_cursor = None
            self.loaded_cursors.clear()
        ids = list(dict.fromkeys([*self.attached, *[item for item in loaded[:32]
                   if isinstance(item, str) and 0 < len(item) <= 128]]))

        async def read(thread: str) -> str:
            try:
                snapshot = (await self._rpc("thread/read", {"threadId": thread, "includeTurns": False})).get("thread")
                if isinstance(snapshot, dict) and snapshot.get("id") == thread and self._is_waiting(snapshot.get("status")):
                    return thread
            except NativeQueueRejected:
                pass
            return ""

        active: set[str] = set()
        for at in range(0, len(ids), 6):
            active.update(item for item in await asyncio.gather(*(read(key) for key in ids[at:at + 6])) if item)
        self.waiting.intersection_update(active)
        at = time.monotonic()
        expired = [key for key, item in self.questions.items() if item.expires_at and item.expires_at <= at]
        if expired:
            for key in expired:
                self.retired.append(key)
                self.questions.pop(key)
            self._updated()
        self.unsupported_until = {thread: due for thread, due in self.unsupported_until.items()
                                  if due > at}
        for thread in tuple(self.attached):
            if any(item.thread_id == thread for item in self.submitting.values()):
                continue
            if thread not in active or not any(item.thread_id == thread for item in self.questions.values()):
                # Do not leave a writer attached after the question closes.
                # In-flight answer receipts remain in memory independently.
                await self._rpc("thread/unsubscribe", {"threadId": thread})
                self.attached.discard(thread)
                # A read refusal or lost subscription is not a resolution. A
                # still-pending form may be replayed when we can verify it again.
                self._retire_thread(thread, terminal=False)
                if thread in active:
                    # A sensitive/unsupported request has no phone form. A
                    # short cooldown avoids busy resubscribing without hiding
                    # a later ordinary question from the same turn.
                    self.unsupported_until[thread] = at + 4

        for thread in ids:
            if (thread not in active or thread in self.unsupported_until or thread in self.attached or
                    len(self.attached) >= 8):
                continue
            # Recheck immediately before joining; do not use persisted task
            # summaries (or anything sent by a phone) to infer writer ownership.
            if not await read(thread):
                continue
            if not self.enabled or self._toggle.is_set() or (has_peer is not None and not has_peer()):
                return
            self.waiting.add(thread)
            self.attached.add(thread)
            try:
                await self._rpc("thread/resume", {"threadId": thread, "excludeTurns": True})
            except NativeQueueRejected:
                self.waiting.discard(thread)
                self.attached.discard(thread)
                self.unsupported_until[thread] = at + 4
                self._retire_thread(thread, terminal=False)
        if self.enabled and not self._toggle.is_set() and not self.synced:
            self.synced = True
            self._updated()

    async def scan_desktop(self, *, check_access: bool = True) -> None:
        if not self.candidates or not self.enabled:
            return
        async with self.desktop_lock:
            files = self.candidates()
            for question in self.desktop_forms.values():
                tail = self.desktop.tails.get(question.thread_id)
                if tail:
                    files.setdefault(question.thread_id, tail.path)
            found = await asyncio.to_thread(self.desktop.scan, files)
            if not self.enabled or self._toggle.is_set():
                return
            forms = {key: q for key, q in found.items() if key not in self.attempted}
            if not self.desktop_synced or forms != self.desktop_forms:
                self.desktop_synced = True
                self.desktop_forms = forms
                self._updated()
        if check_access and (forms or self.reply_routes):
            active = {}
            records = list(forms.items())
            for at in range(0, len(records), 6):
                group = records[at:at+6]
                matches = await asyncio.gather(*(self._reply_route(q) for _, q in group))
                active.update({key: route for (key, _), route in zip(group, matches) if route})
            active = {key: route for key, route in active.items() if key in self.desktop_forms}
            if active != self.reply_routes:
                self.reply_routes = active
                self._updated()

    async def _watch_desktop(self, has_peer: Callable[[], bool]) -> None:
        # Independent of the daemon: the desktop can own its own app-server.
        while True:
            if self.enabled and has_peer():
                try:
                    await self.scan_desktop()
                except (ValueError, OSError, RuntimeError):
                    if self.desktop_synced:
                        self.desktop_synced = False
                        self.desktop_forms.clear()
                        self._updated()
            elif self.desktop_synced:
                self.desktop_synced = False
                self.desktop_forms.clear()
                self._updated()
            await asyncio.sleep(0.9)

    async def run(self, has_peer: Callable[[], bool]) -> None:
        desktop = asyncio.create_task(self._watch_desktop(has_peer)) if self.candidates else None
        try:
            while True:
                if self._toggle.is_set():
                    self._toggle.clear()
                    # Let a previously submitted answer collect its receipt.
                    # Only this observer's proxy is closed, never the shared daemon.
                    await self._answers_idle.wait()
                    await self.close()
                    continue
                if not self.enabled:
                    self.peer_online = False
                    await self._toggle.wait()
                    continue
                self.peer_online = has_peer()
                if not self.peer_online:
                    if self.reader is not None:
                        await self.close()
                    delay = 2.0
                else:
                    try:
                        if not self.available:
                            await self.close()
                            if self._toggle.is_set() or not has_peer():
                                continue
                            await self.connect()
                        await self.scan(has_peer)
                        delay = 1.5
                    except (OSError, TimeoutError, NativeQueueError):
                        if self._toggle.is_set():
                            continue
                        await self.close()
                        delay = 10.0
                try:
                    await asyncio.wait_for(self._toggle.wait(), delay)
                except TimeoutError:
                    pass
        finally:
            if desktop:
                desktop.cancel()
                await asyncio.gather(desktop, return_exceptions=True)
            await self.close()

    def _retire_thread(self, thread: str, turn: str = "", *, terminal: bool = True) -> None:
        old = [key for key, item in self.questions.items()
               if item.thread_id == thread and (not turn or item.turn_id == turn)]
        if old:
            for key in old:
                if terminal:
                    self.retired.append(key)
                self.questions.pop(key)
            self._updated()

    def consume(self, packet: Json) -> None:
        params = packet.get("params")
        if not isinstance(params, dict):
            return
        method, thread = packet.get("method"), params.get("threadId")
        if not isinstance(thread, str) or thread not in self.attached:
            return
        if method == "serverRequest/resolved":
            request_id = params.get("requestId")
            for key, question in list(self.questions.items()) + list(self.submitting.items()):
                if (thread == question.thread_id and type(request_id) is type(question.request_id) and
                        request_id == question.request_id):
                    question.closed.set()
                    if self.questions.pop(key, None) is not None:
                        self.retired.append(key)
                        self._updated()
            return
        if method in ("turn/completed", "thread/closed", "thread/status/changed"):
            if method == "thread/status/changed" and self._is_waiting(params.get("status")):
                return
            if method == "turn/completed":
                turn = params.get("turn")
                if isinstance(turn, dict) and isinstance(turn.get("id"), str):
                    self._retire_thread(thread, turn["id"])
            else:
                self.waiting.discard(thread)
                self._retire_thread(thread)
            return
        if (not self.enabled or self._toggle.is_set() or method != QUESTION_METHOD or
                params.get("isBlocking") is not True or thread not in self.waiting):
            return
        original, turn_id, item_id = packet.get("id"), params.get("turnId"), params.get("itemId")
        if (type(original) not in (int, str) or (isinstance(original, str) and not 0 < len(original) <= 256) or
                not isinstance(turn_id, str) or not 0 < len(turn_id) <= 128 or
                not isinstance(item_id, str) or not 0 < len(item_id) <= 256):
            return
        form = ordinary_questions(params.get("questions"))
        identity = json.dumps([self.epoch, thread, turn_id, item_id, original], ensure_ascii=False)
        key = NATIVE_QUESTION_PREFIX + hashlib.sha256(identity.encode()).hexdigest()[:32]
        if not form or key in self.retired or key in self.attempted or key in self.questions or len(self.questions) >= 32:
            return
        expiry = params.get("autoResolutionMs")
        expires_at = time.monotonic() + expiry / 1000 if type(expiry) is int and expiry > 0 else 0
        self.questions[key] = NativeQuestion(key, original, thread, turn_id, item_id, form, expires_at)
        self._updated()

    async def answer(self, approval_id: str, answers: list[Json]) -> bool:
        if approval_id.startswith("native-question-async-first-"):
            if not self.enabled or self._toggle.is_set():
                raise ValueError("桌面提问监听已关闭")
            return await self.phone.submit(approval_id, answers, question_answer_payload)
        if approval_id in self.desktop_forms:
            return await self._answer_desktop(approval_id, answers)
        question = self.questions.get(approval_id)
        if (not self.enabled or not self.available or not self.synced or question is None or approval_id in self.attempted or
                (question.expires_at and question.expires_at <= time.monotonic())):
            raise ValueError("问题已失效、已处理或不能重复提交")
        payload = question_answer_payload(question.questions, answers)
        # Claim before the first await. Neither a second phone nor a retry
        # after reconnect can replay a potentially delivered answer.
        self.attempted.append(approval_id)
        self.submitting[approval_id] = question
        self._answers_idle.clear()
        self.questions.pop(approval_id)
        self._updated()
        try:
            async with asyncio.timeout(8):
                await self.wire._send_json({"id": question.request_id, "result": payload})
                await question.closed.wait()
                for _ in range(14):
                    if await asyncio.to_thread(self._has_result, question, payload):
                        return True
                    await asyncio.sleep(0.23)
        except (OSError, TimeoutError, NativeQueueError):
            pass
        finally:
            self.submitting.pop(approval_id, None)
            if not self.submitting and not self.desktop_sending:
                self._answers_idle.set()
        return False

    async def _reply_route(self, question: DesktopQuestion) -> str:
        if self.owner and self.owner.owns_question_turn(question.thread_id, question.turn_id):
            return "bridge"
        if not self.available or not self.synced:
            return ""
        try:
            snapshot = (await self._rpc("thread/read", {"threadId": question.thread_id,
                                                         "includeTurns": False})).get("thread")
        except (OSError, NativeQueueError, TimeoutError):
            return ""
        if (isinstance(snapshot, dict) and snapshot.get("id") == question.thread_id and
                snapshot.get("canAcceptDirectInput", True) is True and
                isinstance(snapshot.get("status"), dict) and snapshot["status"].get("type") == "active"):
            return "shared"
        return ""

    async def _answer_desktop(self, key: str, answers: list[Json]) -> bool:
        question = self.desktop_forms[key]
        payload = question_answer_payload(question.questions, answers)["answers"]
        route = self.reply_routes.get(key)
        if not route or await self._reply_route(question) != route:
            raise ValueError("桌面独立会话不支持回传，请在电脑上回答，未发送")
        # Validate against the file again, including answers entered at the PC during RPC.
        await self.scan_desktop(check_access=False)
        if (not self.enabled or not self.desktop_synced or self.desktop_forms.get(key) != question or
                key in self.attempted or self._toggle.is_set()):
            raise ValueError("问题已关闭或已提交")
        self.attempted.append(key)
        self.desktop_forms.pop(key)
        self._answers_idle.clear()
        self.desktop_sending.add(key)
        self._updated()
        try:
            async with asyncio.timeout(8):
                # Exactly one writer per submission. Never fall back after an
                # ambiguous write, including if the other route comes online.
                if route == "bridge":
                    if not self.owner:
                        return False
                    result = await self.owner.answer_owned_question(
                        question.thread_id, question.turn_id, key, question.reply(payload))
                else:
                    result = await self._rpc("turn/steer", {
                        "threadId": question.thread_id, "expectedTurnId": question.turn_id,
                        "clientUserMessageId": key, "input": [{"type": "text", "text": question.reply(payload)}],
                    })
                if result.get("turnId") != question.turn_id:
                    return False
                expected = [payload[item["id"]]["answers"][0] for item in question.questions]
                for _ in range(24):
                    async with self.desktop_lock:
                        tail = self.desktop.tails.get(question.thread_id)
                        if not tail:
                            return False
                        await asyncio.to_thread(tail.refresh)
                        if key in tail.receipts:
                            return tail.receipts[key] == expected
                    await asyncio.sleep(0.22)
        except NativeQueueRejected:
            raise ValueError("原轮次已变化或电脑不允许回传，请在电脑上核对") from None
        except (OSError, TimeoutError, NativeQueueError, RuntimeError):
            pass
        finally:
            self.desktop_sending.discard(key)
            if not self.desktop_sending and not self.submitting:
                self._answers_idle.set()
        return False

    def _has_result(self, question: NativeQuestion, payload: Json) -> bool:
        return question_result_in_rollout(self.rollout(question.thread_id), question.item_id, payload)
