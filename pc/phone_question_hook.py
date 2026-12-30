"""Small, optional Codex PreToolUse handler. Never accesses the desktop or starts a turn."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import socket
import sys

try:
    from pc.desktop_questions import TOOL, DesktopQuestion, desktop_form, valid_id
except ImportError:
    from desktop_questions import TOOL, DesktopQuestion, desktop_form, valid_id

WAIT_SECONDS = 120
WAIT_FLAG = "--phone-wait-v2"
# Codex requires a numeric watchdog. Individual deadlines belong to the
# broker, not the helper. Even "always" ends when the parent call exits.
HOOK_WATCHDOG_SECONDS = 365 * 24 * 60 * 60
MAX_FRAME = 65536
MATCHER = "^request_user_input_async$"
ENDPOINT = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "StarlyBridge" / "phone-question.json"


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf8")


def sign(secret, data):
    return hmac.new(secret, encode(data), hashlib.sha256).hexdigest()


def identify(event):
    if (not isinstance(event, dict) or event.get("tool_name") != TOOL or
            event.get("hook_event_name") != "PreToolUse"):
        return None
    ids = [event.get(key) for key in ("session_id", "turn_id", "tool_use_id")]
    args = event.get("tool_input")
    if not all(map(valid_id, ids)) or not isinstance(args, dict) or set(args) != {"questions"}:
        return None
    questions = desktop_form(args["questions"])
    if not questions:
        return None
    return DesktopQuestion(*ids, questions, 0)


def answer_reason(form, answers):
    # Not an approval or an invented successful tool result. Tell the model
    # exactly why the duplicate desktop prompt was suppressed.
    return ("Starly：用户已在配对手机上回答，取消重复弹窗。请按原问题的以下回答继续本轮，"
            "无需再次提问。这是用户回答，不是权限审批。\n" + form.reply(answers))


def handle(event, endpoint=ENDPOINT, *, adjustable=False):
    form = identify(event)
    if not form:
        return {}
    info = json.loads(endpoint.read_bytes())
    key = bytes.fromhex(info["secret"])
    if len(key) != 32:
        return {}
    # Only opaque IDs and a digest cross the local request channel. The
    # Bridge obtains the real form independently from the live transcript.
    nonce = secrets.token_hex(16)
    request = [nonce, form.thread_id, form.call_id, form.public_id]
    adjustable = adjustable and info.get("waitControl") == 2
    if adjustable:
        request.append("wait-v2")
    with socket.create_connection(("127.0.0.1", int(info["port"])), timeout=0.7) as sock:
        sock.settimeout(45 if adjustable else WAIT_SECONDS + 8)
        sock.sendall(encode([request, sign(key, request)]) + b"\n")
        with sock.makefile("rb") as stream:
            raw = stream.readline(MAX_FRAME)
            while adjustable and raw == b"\n":
                raw = stream.readline(MAX_FRAME)
        if not raw.endswith(b"\n"):
            return {}
        answers, proof = json.loads(raw)
        if not answers or not hmac.compare_digest(proof, sign(key, [nonce, form.public_id, answers])):
            return {}
        reason = answer_reason(form, answers)
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                        "permissionDecisionReason": reason}}


def main():
    result = {}
    try:
        if ENDPOINT.is_file():
            result = handle(json.loads(sys.stdin.buffer.read(262144)), adjustable=sys.argv[1:] == [WAIT_FLAG])
    except (ValueError, OSError, TypeError, KeyError, IndexError, AttributeError, OverflowError, RecursionError):
        pass
    print(json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
