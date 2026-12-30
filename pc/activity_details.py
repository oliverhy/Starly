"""Bounded, read-only metadata for activities that appeared in a task timeline.

The store never contains command lines, arguments, stdout/stderr, diffs, or
absolute paths. It is populated by normal task reads, not by phone-supplied
paths or Codex RPCs initiated by a detail request.
"""
from collections import OrderedDict
import re
import threading
import time
from typing import Any

DETAIL_VERSION = 1
MAX_DETAILS = 2048
MAX_AGE_SECONDS = 30 * 60
MAX_OUTPUT_SAMPLE = 64 * 1024
_NAME = re.compile(r"[A-Za-z0-9_\-. \u3400-\u9fff]{1,96}")
_SENSITIVE = re.compile(
    r"password|passwd|credential|secret|token|certificat|keystore|id_[rd]sa|id_ed25519|"
    r"^\.env|^\.git|^auth\b|\.(?:pem|key|pfx|p12|jks|kdbx)$|[a-zA-Z0-9]{33,}", re.I)
_CHANGE_KIND = {"add": "add", "create": "add", "update": "update", "modify": "update",
                "delete": "delete", "remove": "delete", "rename": "rename", "move": "rename"}
_ACTIVITY_STATES = {"running", "completed", "failed", "incomplete"}


def safe_change_name(value: object) -> str:
    if not isinstance(value, str) or len(value) > 4096:
        return ""
    name = value.replace("\\", "/").rsplit("/", 1)[-1]
    return name if _NAME.fullmatch(name) and name not in (".", "..") and not _SENSITIVE.search(name) else ""


_PARSED_ACTIONS = {"read": "读取文件", "listfiles": "列出文件", "search": "搜索代码"}
_PROGRAM_ACTIONS = {
    "rg": "搜索代码", "grep": "搜索代码", "select-string": "搜索文本",
    "get-content": "读取文件", "cat": "读取文件", "get-childitem": "列出文件",
    "ls": "列出文件", "get-process": "查看进程", "get-filehash": "核对文件哈希",
    "test-path": "检查路径", "get-item": "查看文件信息", "pytest": "运行测试",
    "hvigorw": "运行鸿蒙构建", "hvigorw.bat": "运行鸿蒙构建",
    "npm test": "运行测试", "cargo test": "运行测试", "cargo build": "构建项目",
    "git status": "检查工作区", "git diff": "对比代码修改", "git log": "查看提交记录",
    "hdc list": "查看已连接设备", "hdc install": "安装应用", "hdc file recv": "接收设备文件",
    "hdc shell snapshot_display": "截取设备画面", "hdc shell hidumper": "查询设备状态",
    "hdc shell uitest": "操作设备界面", "hdc shell aa": "调用应用管理器",
}


def public_command_action(item: dict[str, Any]) -> str:
    """Return only a fixed verb phrase. Never interpolate shell text or tool output."""
    actions = item.get("commandActions", item.get("parsed_cmd"))
    if isinstance(actions, list) and len(actions) == 1 and isinstance(actions[0], dict):
        verb = _PARSED_ACTIONS.get(str(actions[0].get("type", "")).lower().replace("_", ""))
        if verb:
            return verb
    cmd = item.get("command")
    if isinstance(cmd, list) and all(isinstance(a, str) for a in cmd[:8]):
        cmd = " ".join(a[:1024] for a in cmd[:8])
    if not isinstance(cmd, str):
        return ""
    text = cmd[:1024].strip().lower()
    wrapper = re.match(r"""^["']?(?:[^"'\r\n]*[\\/])?(?:pwsh|powershell|bash|sh)(?:\.exe)?["']?\s+(?:-noprofile\s+)?(?:-command|-lc|-c)\s+""", text)
    if wrapper:
        text = text[wrapper.end():].strip()
        if len(text) >= 2 and text[0] in "'\"" and text[-1] == text[0]:
            text = text[1:-1].strip()
    tokens = text.split(None, 8)
    if not tokens:
        return ""
    program = tokens[0].replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".exe")
    if program == "hdc" and tokens[1:2] == ["-t"]:
        tokens = [program] + tokens[3:]
    if program == "rg" and "--files" in tokens[1:4]:
        return "列出文件"
    if program in ("python", "python3") and tokens[1:3] in (["-m", "unittest"], ["-m", "pytest"]):
        return "运行测试"
    if program == "node" and len(tokens) > 1 and tokens[1].endswith(("-regression.cjs", ".test.js")):
        return "运行回归测试"
    for width in (3, 2, 1):
        verb = _PROGRAM_ACTIONS.get(" ".join([program] + tokens[1:width]))
        if verb:
            return verb
    return ""


def _integer(value: object, minimum: int, maximum: int) -> int | None:
    return value if type(value) is int and minimum <= value <= maximum else None


def _duration_ms(source: dict[str, Any]) -> int | None:
    duration = source.get("durationMs", source.get("duration_ms", source.get("duration")))
    if isinstance(duration, dict):
        secs = _integer(duration.get("secs"), 0, 7 * 86400)
        nanos = _integer(duration.get("nanos", 0), 0, 999_999_999)
        duration = secs * 1000 + nanos // 1_000_000 if secs is not None and nanos is not None else None
    return _integer(duration, 0, 7 * 86_400_000)


def public_activity_detail(kind: str, status: str, source: dict[str, Any]) -> dict[str, Any] | None:
    if kind not in ("command", "file") or status not in _ACTIVITY_STATES:
        return None
    data: dict[str, Any] = {"version": DETAIL_VERSION, "kind": kind, "status": status}
    duration = _duration_ms(source)
    if duration is not None:
        data["durationMs"] = duration
    if kind == "command":
        code = _integer(source.get("exitCode", source.get("exit_code")), -(1 << 31), (1 << 31) - 1)
        if code is not None:
            data["exitCode"] = code
        output = source.get("aggregatedOutput", source.get("aggregated_output", source.get("output")))
        if isinstance(output, str):
            sample = output[:MAX_OUTPUT_SAMPLE]
            data["outputLines"] = sample.count("\n") + int(bool(sample) and not sample.endswith("\n"))
            data["outputCountPartial"] = len(output) > len(sample)
    else:
        changes = source.get("changes")
        if isinstance(changes, (list, dict)):
            data["changeCount"] = len(changes)
            files: list[dict[str, str]] = []
            values = changes.items() if isinstance(changes, dict) else (
                (value.get("path"), value) for value in changes if isinstance(value, dict))
            for index, (path, value) in enumerate(values):
                if index >= 24 or len(files) >= 12:
                    break
                name = safe_change_name(path)
                if not name:
                    continue
                raw_kind = value.get("kind", value.get("type")) if isinstance(value, dict) else None
                if isinstance(raw_kind, dict):
                    raw_kind = raw_kind.get("type")
                change = _CHANGE_KIND.get(raw_kind.lower(), "") if isinstance(raw_kind, str) else ""
                files.append({"name": name, "change": change})
            data["files"] = files
    return data if len(data) > 3 else None


class ActivityDetailCache:
    def __init__(self, capacity: int = MAX_DETAILS, max_age: float = MAX_AGE_SECONDS) -> None:
        self._capacity = max(1, capacity)
        self._max_age = max(0, max_age)
        self._values: OrderedDict[tuple[str, str, str], tuple[float, dict[str, Any]]] = OrderedDict()
        self._lock = threading.Lock()

    def remember(self, thread: str, activity: dict[str, Any], detail: dict[str, Any] | None) -> None:
        turn, item = activity.get("turnId"), activity.get("id")
        if not detail or not all(isinstance(part, str) and 0 < len(part) <= 160 for part in (thread, turn, item)):
            return
        key = (thread, turn, item)
        with self._lock:
            self._values[key] = (time.monotonic(), detail)
            self._values.move_to_end(key)
            while len(self._values) > self._capacity:
                self._values.popitem(last=False)
        activity["activityDetailVersion"] = DETAIL_VERSION

    def get(self, thread: str, turn: str, item: str) -> dict[str, Any] | None:
        key = (thread, turn, item)
        with self._lock:
            entry = self._values.get(key)
            if entry is None:
                return None
            if time.monotonic() - entry[0] > self._max_age:
                del self._values[key]
                return None
            self._values.move_to_end(key)
            return entry[1]


activity_details = ActivityDetailCache()
