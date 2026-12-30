"""Read Codex desktop question events without subscribing to or resuming a turn."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import time

TOOL = "request_user_input_async"
OPEN = "<send_user_message_question_reply>"
CLOSE = "</send_user_message_question_reply>"
MAX_AGE = 24 * 3600
MAX_LINE = 384 * 1024
TAIL = 4 * 1024 * 1024
ID = re.compile(r"^[A-Za-z0-9_.:-]{1,160}$")
PRIVATE = re.compile(r"密码|口令|验证码|密钥|私钥|助记词|令牌|password|passphrase|secret|api[ _-]?key|"
                     r"private[ _-]?key|access[ _-]?token|one.time (code|pin)|\botp\b", re.I)


def decode(value):
    if isinstance(value, list):
        value = "".join(part.get("text", "") for part in value
                        if isinstance(part, dict) and isinstance(part.get("text"), str))
    return json.loads(value) if isinstance(value, str) else None


def valid_id(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def desktop_form(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 10:
        return []
    form = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or set(row) - {"title", "options"}:
            return []
        title, options = row.get("title"), row.get("options")
        if options is None:
            options = []
        if (not isinstance(title, str) or not title.strip() or len(title) > 4000 or
                not isinstance(options, list) or len(options) > 16 or
                any(not isinstance(s, str) or not s.strip() or len(s) > 256 for s in options) or
                len(set(options)) != len(options) or PRIVATE.search("\n".join([title, *options]))):
            return []
        form.append({"id": f"q{i}", "header": "", "question": title, "isSecret": False, "isOther": True,
                     "options": [{"label": s, "description": ""} for s in options]})
    return form


@dataclass
class DesktopQuestion:
    thread_id: str
    turn_id: str
    call_id: str
    questions: list[dict]
    timestamp: float

    @property
    def public_id(self):
        identity = json.dumps([self.thread_id, self.turn_id, self.call_id, self.questions])
        return "native-question-async-" + hashlib.sha256(identity.encode()).hexdigest()[:32]

    def phone_payload(self):
        return {"approvalId": self.public_id, "approvalMethod": "item/tool/requestUserInput",
                "isBlocking": False, "questionSource": "desktop-async", "threadId": self.thread_id,
                "turnId": self.turn_id, "questions": self.questions}

    def reply(self, answers):
        rows = [{"questionItemId": json.dumps([TOOL, self.call_id, i], separators=(",", ":")),
                 "question": field["question"], "answer": answers[field["id"]]["answers"][0]}
                for i, field in enumerate(self.questions)]
        return OPEN + "\n" + json.dumps(rows, ensure_ascii=False, separators=(",", ":")) + "\n" + CLOSE


@dataclass
class DesktopTail:
    thread: str
    path: Path
    turn: str = ""
    offset: int = 0
    stamp: tuple = ()
    proposed: dict = field(default_factory=dict)
    pending: dict = field(default_factory=dict)
    receipts: dict = field(default_factory=dict)
    retired: set = field(default_factory=set)

    def _clear(self, turn=""):
        self.turn = turn
        self.pending.clear()
        self.proposed.clear()

    def _retire(self, call):
        self.pending.pop(call, None)
        self.proposed.pop(call, None)
        if len(self.retired) >= 256:
            self.retired.clear()
        self.retired.add(call)

    def _reply(self, text, turn):
        text = text.strip()
        if not text.startswith(OPEN) or not text.endswith(CLOSE):
            return
        rows = json.loads(text[len(OPEN):-len(CLOSE)])
        if not isinstance(rows, list) or not 1 <= len(rows) <= 10:
            return
        by_call = {}
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("answer"), str):
                return
            parts = decode(row.get("questionItemId"))
            if not isinstance(parts, list) or len(parts) != 3 or parts[0] != TOOL or not valid_id(parts[1]):
                return
            _, call, index = parts
            form = self.pending.get(call) or self.proposed.get(call)
            if (not form or (turn and form.turn_id != turn) or type(index) is not int or
                    not 0 <= index < len(form.questions) or row.get("question") != form.questions[index]["question"]):
                return
            group = by_call.setdefault(call, {})
            if index in group:
                return
            group[index] = row["answer"]
        for call, answers in by_call.items():
            form = self.pending.get(call) or self.proposed.get(call)
            # Do not offer a partially answered form for a second submission.
            if len(answers) == len(form.questions):
                if len(self.receipts) >= 32:
                    self.receipts.pop(next(iter(self.receipts)))
                self.receipts[form.public_id] = [answers[i] for i in range(len(answers))]
            self._retire(call)

    def _event(self, event):
        kind, data = event.get("type"), event.get("payload")
        if not isinstance(data, dict):
            return
        name = data.get("type")
        meta = data.get("internal_chat_message_metadata_passthrough")
        turn = data.get("turn_id") or (meta.get("turn_id") if isinstance(meta, dict) else "")
        if kind == "turn_context" or (kind == "event_msg" and name == "task_started"):
            if valid_id(turn) and self.turn != turn:
                self._clear(turn)
        if kind == "event_msg" and name in ("task_complete", "turn_aborted", "turn_complete"):
            if not turn or turn == self.turn:
                self._clear()
            return
        if kind != "response_item":
            return
        if name == "message" and data.get("role") == "user":
            parts = data.get("content")
            if isinstance(parts, list) and len(parts) == 1 and parts[0].get("type") == "input_text":
                self._reply(parts[0]["text"], turn)
            return
        call = data.get("call_id")
        if not valid_id(call) or call in self.retired:
            return
        if name == "function_call_output":
            form = self.proposed.pop(call, None)
            if form and decode(data.get("output")) == {"accepted": True}:
                self.pending[call] = form
            return
        if (name != "function_call" or data.get("name") != TOOL or
                data.get("status") not in (None, "completed") or not valid_id(turn or self.turn)):
            return
        if turn and turn != self.turn:
            self._clear(turn)
        stamp = datetime.fromisoformat(event["timestamp"]).timestamp()
        args = decode(data.get("arguments"))
        if not isinstance(args, dict) or set(args) != {"questions"}:
            return
        form = desktop_form(args["questions"])
        if form and len(self.pending) + len(self.proposed) < 32 and call not in self.pending:
            self.proposed[call] = DesktopQuestion(self.thread, self.turn, call, form, stamp)

    def refresh(self):
        st = self.path.stat()
        stamp = (st.st_ino, st.st_size, st.st_mtime_ns)
        if stamp == self.stamp:
            return
        reset = (not self.stamp or stamp[0] != self.stamp[0] or st.st_size <= self.stamp[1])
        if reset:
            self._clear()
            self.receipts.clear()
            self.retired.clear()
            self.offset = max(0, st.st_size - TAIL)
        with self.path.open("rb") as stream:
            stream.seek(self.offset)
            if reset and self.offset:
                stream.seek(self.offset - 1)
                stream.readline(TAIL + 1)
                self.offset = stream.tell()
            while stream.tell() < st.st_size:
                raw = stream.readline(MAX_LINE)
                if not raw.endswith(b"\n"):
                    if len(raw) < MAX_LINE:
                        break
                    # Skip oversized images / compactions, never parse a suffix as a new row.
                    while raw and not raw.endswith(b"\n"):
                        raw = stream.readline(MAX_LINE)
                    if not raw:
                        break
                    self.offset = stream.tell()
                    continue
                self.offset = stream.tell()
                if not any(key in raw for key in (b'"task_started"', b'"task_complete"', b'"turn_aborted"',
                                                   b'"turn_complete"', b'"turn_context"', b'request_user_input_async',
                                                   b'send_user_message_question_reply')) and not (
                        self.proposed and b'"function_call_output"' in raw):
                    continue
                try:
                    self._event(json.loads(raw))
                except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
                    continue
        self.stamp = stamp

    def current(self):
        self.refresh()
        now = time.time()
        for call, item in list(self.pending.items()):
            if not -60 <= now - item.timestamp <= MAX_AGE:
                self._retire(call)
        return {form.public_id: form for form in self.pending.values()}


class DesktopQuestionIndex:
    """One caller at a time; keep only a bounded set of live file cursors."""
    def __init__(self):
        self.tails = {}

    def scan(self, candidates):
        result = {}
        for thread, path in candidates.items():
            tail = self.tails.get(thread)
            if not tail or tail.path != path:
                tail = self.tails[thread] = DesktopTail(thread, path)
            try:
                result.update(tail.current())
            except OSError:
                self.tails.pop(thread, None)
        for thread in list(self.tails):
            if thread not in candidates:
                self.tails.pop(thread)
        return dict(list(result.items())[:32])
