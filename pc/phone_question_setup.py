"""User-initiated registration. Never grants trust or edits Codex config.toml."""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys

try:
    from pc.phone_question_hook import MATCHER, WAIT_FLAG, HOOK_WATCHDOG_SECONDS
except ImportError:
    from phone_question_hook import MATCHER, WAIT_FLAG, HOOK_WATCHDOG_SECONDS


def hook_file():
    return Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "hooks.json"


def bundled_helper():
    if not getattr(sys, "frozen", False):
        raise ValueError("请用新版 StarlyBridge.exe 配置手机优先提问。")
    return Path(sys.executable).with_name("StarlyQuestion.exe")


def _unique(items):
    data = dict(items)
    if len(data) != len(items):
        raise ValueError("已有 hooks.json 含重复键，未修改。")
    return data


def _owned(group):
    if not isinstance(group, dict) or group.get("matcher") != MATCHER:
        return False
    hooks = group.get("hooks")
    if not isinstance(hooks, list) or len(hooks) != 1 or not isinstance(hooks[0], dict):
        return False
    cmd = hooks[0].get("command")
    if isinstance(cmd, str):
        cmd = cmd.removesuffix(" " + WAIT_FLAG)
    return (hooks[0].get("type") == "command" and isinstance(cmd, str)
            and Path(cmd.strip('"')).name == "StarlyQuestion.exe")


def configure(path, helper, enable):
    if path.is_symlink():
        raise ValueError("hooks.json 是链接，未修改。")
    before = path.read_bytes() if path.exists() else None
    data = json.loads(before, object_pairs_hook=_unique) if before is not None else {}
    if not isinstance(data, dict) or not isinstance(data.setdefault("hooks", {}), dict):
        raise ValueError("已有 hooks.json 结构不正确，未修改。")
    groups = data["hooks"].setdefault("PreToolUse", [])
    if not isinstance(groups, list):
        raise ValueError("已有 PreToolUse 结构不正确，未修改。")
    after = [g for g in groups if not _owned(g)]
    if enable:
        if (not helper.is_absolute() or not helper.is_file() or helper.is_symlink()
                or helper.name != "StarlyQuestion.exe" or re.search(r'[%!$\x60&|<>^"\r\n]', str(helper))):
            raise ValueError("请将 StarlyQuestion.exe 保留在 Bridge 同目录，路径不能含命令特殊字符。")
        command = subprocess.list2cmdline([str(helper), WAIT_FLAG])
        after.append({"matcher": MATCHER, "hooks": [{"type": "command", "command": command,
                                                     "timeout": HOOK_WATCHDOG_SECONDS}]})
    if groups == after:
        return False
    data["hooks"]["PreToolUse"] = after
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    if before is not None:
        with path.with_name("hooks.json.starly-" + stamp + ".bak").open("xb") as backup:
            backup.write(before)
    tmp = path.with_name("starly-hooks-" + secrets.token_hex(6) + ".tmp")
    try:
        with tmp.open("xb") as stream:
            stream.write((json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+"\n").encode("utf8"))
        if before != (path.read_bytes() if path.exists() else None):
            raise ValueError("现有 hooks.json 已变化，未覆盖。请重试。")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return True
