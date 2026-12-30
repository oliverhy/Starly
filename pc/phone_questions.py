"""In-memory handshake with the optional phone-first hook, scoped to one tool call."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import time

try:
    from pc.desktop_questions import DesktopTail, DesktopQuestion, PRIVATE, valid_id
    from pc.phone_question_hook import ENDPOINT, WAIT_SECONDS, answer_reason, encode, sign
except ImportError:
    from desktop_questions import DesktopTail, DesktopQuestion, PRIVATE, valid_id
    from phone_question_hook import ENDPOINT, WAIT_SECONDS, answer_reason, encode, sign

# The handler only applies to ordinary questions, never permission or credential prompts.
SENSITIVE = re.compile(r"授权|审批|授权码|动态码|允许执行|权限请求|管理员权限|安全验证|登录凭证|"
                       r"\b(?:approve|approval|authorize|permission|credentials?|passcode|PIN|2FA|MFA)\b", re.I)


def ordinary(form):
    return all(not SENSITIVE.search(s) and not PRIVATE.search(s) for q in form.questions
               for s in [q["question"], *(o["label"] for o in q["options"])])


class _LiveCall(DesktopTail):
    expected = ""
    received = False

    def _event(self, event):
        data = event.get("payload")
        if (self.expected and event.get("type") == "response_item" and isinstance(data, dict)
                and data.get("type") == "function_call_output" and data.get("call_id") in self.proposed
                and self.proposed[data["call_id"]].public_id == self.identity):
            output = data.get("output")
            self.received = isinstance(output, str) and self.expected in output
        super()._event(event)


@dataclass
class _Offer:
    form: DesktopQuestion
    tail: _LiveCall
    deadline: float
    adjustable: bool = False
    control: str = ""
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    answer: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())
    confirmed: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())


class PhoneQuestionBroker:
    def __init__(self, resolve, changed, online, *, endpoint=ENDPOINT, wait=WAIT_SECONDS, handshake=5.0):
        self.resolve, self.changed, self.online = resolve, changed, online
        self.endpoint, self.wait, self.handshake = endpoint, wait, handshake
        self.pending: dict[str, _Offer] = {}
        self._secret = secrets.token_bytes(32)
        self._server = None
        self._clients = set()
        self._seen = {}

    async def start(self):
        self.endpoint.parent.mkdir(parents=True, exist_ok=True)
        self._server = await asyncio.start_server(self._client, "127.0.0.1", 0, limit=1024)
        port = self._server.sockets[0].getsockname()[1]
        tmp = self.endpoint.with_suffix(".tmp-" + secrets.token_hex(6))
        try:
            with open(tmp, "xb") as f:
                f.write(encode({"port": port, "secret": self._secret.hex(), "waitControl": 2}))
            os.replace(tmp, self.endpoint)
        except OSError:
            self._server.close()
            tmp.unlink(missing_ok=True)
            raise

    def release(self):
        for offer in self.pending.values():
            if not offer.answer.done():
                offer.answer.set_result(None)

    async def close(self):
        if self._server:
            self._server.close()
            self.release()
            for client in list(self._clients):
                client.cancel()
            await asyncio.gather(*self._clients, return_exceptions=True)
            await self._server.wait_closed()
            try:
                if json.loads(self.endpoint.read_bytes()).get("secret") == self._secret.hex():
                    self.endpoint.unlink()
            except (OSError, ValueError, AttributeError):
                pass

    def snapshot(self):
        rows = []
        for key, offer in self.pending.items():
            if offer.answer.done():
                continue
            row = {**offer.form.phone_payload(), "approvalId": key, "canReply": True,
                   "replyRoute": "bridge", "phoneFirst": True}
            if offer.adjustable:
                row["waitToken"] = offer.control
                row["waitRemainingMs"] = (-1 if offer.deadline == float("inf") else
                    max(0, int((offer.deadline - time.monotonic()) * 1000)) if offer.control else 0)
            rows.append(row)
        return rows

    def acknowledge(self, key, minutes=None):
        offer = self.pending.get(key) if isinstance(key, str) else None
        if offer and not offer.ready.is_set() and not offer.answer.done() and time.monotonic() < offer.deadline:
            seconds = self.wait
            if offer.adjustable and type(minutes) is int and minutes in (0, 2, 5, 10, 30):
                seconds = minutes * 60 if minutes else float("inf")
            offer.deadline = time.monotonic() + seconds
            offer.ready.set()
            if offer.adjustable:
                offer.control = secrets.token_hex(16)
                self.changed()

    def control(self, key, token, action):
        # Compare and consume one revision synchronously across all paired devices.
        offer = self.pending.get(key) if isinstance(key, str) else None
        if (not offer or not offer.control or token != offer.control or not self.online()
                or offer.answer.done() or time.monotonic() >= offer.deadline):
            return False
        if action == "desktop":
            offer.answer.set_result(None)
        elif action == "extend" and offer.deadline != float("inf"):
            offer.deadline += 300
            offer.control = secrets.token_hex(16)
        else:
            return False
        self.changed()
        return True

    async def submit(self, key, answers, validate):
        offer = self.pending.get(key)
        if (not offer or not self.online() or offer.deadline <= time.monotonic()
                or offer.answer.done()):
            raise ValueError("手机回答时间已过或已处理，请核对原问题")
        payload = validate(offer.form.questions, answers)["answers"]
        if any(PRIVATE.search(a["answers"][0]) for a in payload.values()) or len(encode(payload)) > 12000:
            raise ValueError("回答过长或可能含有敏感信息，未提交")
        # Claim synchronously. A second phone cannot race a queued reply.
        offer.answer.set_result(payload)
        self.changed()
        try:
            return await asyncio.wait_for(asyncio.shield(offer.confirmed), 7)
        except TimeoutError:
            return False

    async def _client(self, reader, writer):
        if len(self._clients) >= 12 or not self.online():
            writer.close()
            return
        task = asyncio.current_task()
        self._clients.add(task)
        try:
            async with asyncio.timeout(2):
                request, proof = json.loads(await reader.readline())
                if not hmac.compare_digest(proof, sign(self._secret, request)):
                    return
                adjustable = len(request) == 5 and request[-1] == "wait-v2"
                nonce, thread, call, identity = request[:4] if adjustable else request
                if not all(valid_id(s) for s in request):
                    return
                path = await asyncio.to_thread(self.resolve, thread)
                if not path:
                    return
                tail = _LiveCall(thread, Path(path))
                tail.identity = identity
                for _ in range(8):
                    await asyncio.to_thread(tail.refresh)
                    if call in tail.proposed:
                        break
                    await asyncio.sleep(.10)
                form = tail.proposed.get(call)
                if (not form or form.public_id != identity or not ordinary(form)
                        or not -5 < time.time() - form.timestamp < 40):
                    return
            now = time.monotonic()
            self._seen = {k: until for k, until in self._seen.items() if until > now}
            if (identity in self._seen or any(o.form.public_id == identity for o in self.pending.values())
                    or len(self._seen) >= 256 or not self.online()
                    or len(self.pending) >= 8):
                return
            self._seen[identity] = now + self.wait + 60
            await self._offer(nonce, form, tail, reader, writer, adjustable)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError):
            pass  # Closing the local stream gives control back to Codex.
        finally:
            self._clients.discard(task)
            writer.close()

    async def _offer(self, nonce, form, tail, reader, writer, adjustable=False):
        key = "native-question-async-first-" + form.public_id.rsplit("-", 1)[1]
        start = time.monotonic()
        offer = _Offer(form, tail, start + self.handshake, adjustable)
        heartbeat = start + 15
        self.pending[key] = offer
        disconnected = asyncio.create_task(reader.read(1))
        self.changed()
        try:
            while not offer.answer.done():
                now = time.monotonic()
                if not self.online() or disconnected.done() or now >= offer.deadline:
                    return
                if adjustable and now >= heartbeat:
                    # Keep a live extension, never hold an abandoned or completed turn.
                    await asyncio.to_thread(tail.refresh)
                    if tail.proposed.get(form.call_id) != form:
                        return
                    writer.write(b"\n")
                    await writer.drain()
                    heartbeat = time.monotonic() + 15
                await asyncio.wait((offer.answer, disconnected), timeout=.4, return_when=asyncio.FIRST_COMPLETED)
            payload = offer.answer.result()
            if not payload:
                return
            # The hook stdin and its transcript must still agree when we commit.
            await asyncio.to_thread(tail.refresh)
            if (tail.proposed.get(form.call_id) != form or disconnected.done()
                    or time.monotonic() >= offer.deadline or not self.online()):
                return
            tail.expected = answer_reason(form, payload)
            proof = sign(self._secret, [nonce, form.public_id, payload])
            writer.write(encode([payload, proof]) + b"\n")
            await writer.drain()
            # Wait for actual delivery to this tool call, not merely socket delivery.
            for _ in range(28):
                await asyncio.sleep(.2)
                await asyncio.to_thread(tail.refresh)
                if tail.received or form.call_id not in tail.proposed:
                    break
        finally:
            disconnected.cancel()
            self.pending.pop(key, None)
            if not offer.confirmed.done():
                offer.confirmed.set_result(tail.received)
            self.changed()
