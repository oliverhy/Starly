from __future__ import annotations

import asyncio
import base64
import binascii
import ctypes
import copy
from collections import OrderedDict
from functools import lru_cache
from contextlib import closing, contextmanager
import hashlib
import io
import json
import math
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
import stat as file_stat
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import unquote

from PIL import Image
try:
    from pc import bridge_runtime
    from pc.attachment_preview import family as attachment_family
    from pc.activity_details import activity_details, public_activity_detail, public_command_action, safe_change_name
    from pc.rollout_native_index import MIN_NATIVE_BYTES, scan_cold_prefix
    from pc import rollout_checkpoints as checkpoints
    from pc.native_receipts import receipt_cursor
    from pc.rollout_tail import file_version, Version
    from pc.rollout_window import RolloutCursor, clear_windows, discard_window, latest_lifecycle, open_window
    from pc.bridge_performance import measure_history, performance
except ImportError:
    import bridge_runtime
    from attachment_preview import family as attachment_family
    from activity_details import activity_details, public_activity_detail, public_command_action, safe_change_name
    from rollout_native_index import MIN_NATIVE_BYTES, scan_cold_prefix
    import rollout_checkpoints as checkpoints
    from native_receipts import receipt_cursor
    from rollout_tail import file_version, Version
    from rollout_window import RolloutCursor, clear_windows, discard_window, latest_lifecycle, open_window
    from bridge_performance import measure_history, performance


JsonObject = dict[str, Any]
EventCallback = Callable[[str, JsonObject], Awaitable[None]]
LOCAL_DETAIL_MESSAGE_LIMIT = 15
TEXT_HISTORY_ROW_LIMIT = 192
TEXT_HISTORY_BYTE_LIMIT = 2 * 1024 * 1024
RECENT_HISTORY_CONTEXT_ROWS = 64
RECENT_HISTORY_CONTEXT_BYTES = 384 * 1024
LOCAL_ACTIVITY_LIMIT = 30
TIMELINE_VERSION = 4
SNAPSHOT_THREAD_LIMIT = 100
SNAPSHOT_STATUS_RECONCILE_LIMIT = 20
FAST_LIST_TIMEOUT_SECONDS = 2.5
FAST_LIST_RETRY_SECONDS = 15
LIST_RECOVERY_INTERVAL_SECONDS = 30
APP_SERVER_WRITER_METHODS = {"thread/start", "thread/resume", "turn/start", "turn/steer"}
THREAD_ID_PATTERN = re.compile(r"^[0-9a-fA-F-]{36}$")
ROLLOUT_INDEX_VERSION = 6
ROLLOUT_CACHE_THREADS = 32
ROLLOUT_CACHE_OFFSETS = 1_000_000
ROLLOUT_CHECKPOINT_SECONDS = 10
ROLLOUT_CHECKPOINT_GROWTH = 8 * 1024 * 1024
_rollout_index_lock = threading.RLock()
_rollout_index_loaded_path: Path | None = None
_rollout_index_entries: dict[str, JsonObject] = {}
_rollout_thread_locks: dict[str, tuple[threading.RLock, int]] = {}
_rollout_index_sizes: OrderedDict[str, int] = OrderedDict()
_checkpoint_at: dict[str, float] = {}
_checkpoint_heads: dict[str, checkpoints.Head | None] = {}
_OFFSET_NAMES = checkpoints.NAMES


def read_thread_goal(thread_id: str, database_path: Path | None = None) -> JsonObject:
    """Read Codex's durable goal for a thread without mutating desktop state."""
    if not THREAD_ID_PATTERN.fullmatch(thread_id):
        return {}
    if database_path is None:
        codex_home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
        database_path = codex_home / "goals_1.sqlite"
    if not database_path.is_file():
        return {}
    try:
        connection = sqlite3.connect(
            f"{database_path.resolve().as_uri()}?mode=ro", uri=True, timeout=0.2)
        try:
            row = connection.execute(
                """SELECT goal_id, objective, status, token_budget, tokens_used,
                          time_used_seconds, created_at_ms, updated_at_ms
                   FROM thread_goals WHERE thread_id = ?""",
                (thread_id,),
            ).fetchone()
        finally:
            connection.close()
    except (OSError, sqlite3.Error):
        return {}
    if row is None:
        return {}
    return {
        "goalId": str(row[0] or ""),
        "objective": str(row[1] or ""),
        "status": str(row[2] or ""),
        "tokenBudget": int(row[3]) if row[3] is not None else 0,
        "tokensUsed": int(row[4] or 0),
        "timeUsedSeconds": int(row[5] or 0),
        "createdAt": int(row[6] or 0),
        "updatedAt": int(row[7] or 0),
    }


def find_codex_executable() -> Path | None:
    configured = os.environ.get("STARLY_CODEX_PATH", "").strip()
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.is_file():
            return candidate
    local_app_data = Path(os.environ.get("LOCALAPPDATA", ""))
    candidates = list((local_app_data / "OpenAI" / "Codex" / "bin").glob("*/codex.exe"))
    available: list[tuple[float, Path]] = []
    for candidate in candidates:
        try:
            available.append((candidate.stat().st_mtime, candidate))
        except OSError:
            # An automatic update can remove a version during discovery.
            continue
    if available:
        return max(available, key=lambda item: item[0])[1]
    on_path = shutil.which("codex")
    return Path(on_path) if on_path else None


def _usable_text(value: object) -> str:
    text = str(value or "").strip()
    return "" if "\ufffd" in text else text


def _status_type(value: object) -> str:
    if isinstance(value, dict):
        return str(value.get("type", "notLoaded"))
    return str(value or "notLoaded")


def _rpc_error_text(value: object) -> str:
    if isinstance(value, dict):
        message = str(value.get("message", "") or "").strip()
        if message:
            return message
    return str(value)


def normalize_thread(thread: JsonObject) -> JsonObject:
    cwd = str(thread.get("cwd", ""))
    title = _usable_text(thread.get("name"))
    preview = _usable_text(thread.get("preview"))
    if not title:
        title = Path(cwd).name if cwd else "Codex 任务"
    return {
        "id": str(thread.get("id", "")),
        "title": title[:80],
        "preview": preview[:180],
        "status": _status_type(thread.get("status")),
        "cwd": cwd,
        "updatedAt": int(thread.get("updatedAt", 0) or 0),
        "archived": bool(thread.get("archived", False)),
    }


def read_local_task_list(include_archived: bool, database_path: Path | None = None) -> JsonObject:
    """Read the top-level Codex task catalog without opening rollout files."""
    if database_path is None:
        home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
        candidates = [(int(match.group(1)), path) for path in home.glob("state_*.sqlite")
                      if (match := re.fullmatch(r"state_(\d+)\.sqlite", path.name)) and path.is_file()]
        if not candidates:
            raise FileNotFoundError("Codex task catalog is unavailable")
        database_path = max(candidates)[1]
    with closing(sqlite3.connect(database_path.resolve().as_uri() + "?mode=ro",
                                 uri=True, timeout=0.4)) as connection:
        connection.execute("PRAGMA query_only=ON")
        columns = {row[1] for row in connection.execute("PRAGMA table_info(threads)")}
        if not {"id", "cwd", "updated_at", "archived"} <= columns:
            raise ValueError("Unrecognized Codex task catalog")
        fields = ["id", "cwd", "updated_at", "archived", "name", "title", "preview",
                  "updated_at_ms", "source", "thread_source"]
        projection = ", ".join(field if field in columns else f"NULL AS {field}" for field in fields)
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            f"SELECT {projection} FROM threads WHERE archived IN (0, ?) "
            "ORDER BY archived, updated_at DESC, id DESC LIMIT 10000",
            (int(include_archived),))
        data = []
        for row in rows:
            thread_id = str(row["id"] or "")
            if not THREAD_ID_PATTERN.fullmatch(thread_id):
                continue
            sources = [str(row[field] or "").lower() for field in ("source", "thread_source")]
            if any("subagent" in source or "guardian_review" in source for source in sources):
                continue
            data.append({"id": thread_id, "cwd": str(row["cwd"] or ""),
                         "updatedAt": int(row["updated_at_ms"] or 0) // 1000 or int(row["updated_at"] or 0),
                         "archived": bool(row["archived"]),
                         "name": str(row["name"] or row["title"] or row["preview"] or ""),
                         "preview": str(row["preview"] or ""), "status": "notLoaded"})
    return {"data": data}


def _normalize_quota(rate_response: JsonObject, usage_response: JsonObject) -> JsonObject:
    limits = rate_response.get("rateLimits")
    limits = limits if isinstance(limits, dict) else {}
    primary = limits.get("primary")
    primary = primary if isinstance(primary, dict) else {}
    secondary = limits.get("secondary")
    secondary = secondary if isinstance(secondary, dict) else {}

    def percent(window: JsonObject) -> float:
        number = float(window.get("usedPercent", 0) or 0)
        if not math.isfinite(number):
            raise ValueError("Invalid usage percentage")
        return max(0.0, min(100.0, number))

    used = percent(primary)
    secondary_used = percent(secondary)
    usage = usage_response.get("usage")
    if not isinstance(usage, dict):
        usage = usage_response.get("summary")
    usage = usage if isinstance(usage, dict) else usage_response
    credits = rate_response.get("credits", limits.get("credits"))
    credits = credits if isinstance(credits, dict) else {}
    reset_credits = rate_response.get("rateLimitResetCredits", limits.get("rateLimitResetCredits"))
    reset_credits = reset_credits if isinstance(reset_credits, dict) else {}
    return {
        "remainingPercent": round(100.0 - used, 1) if primary else -1,
        "usedPercent": round(used, 1) if primary else -1,
        "resetAt": int(primary.get("resetsAt", 0) or 0),
        "windowMinutes": int(primary.get("windowDurationMins", 0) or 0),
        "secondaryRemainingPercent": round(100.0 - secondary_used, 1) if secondary else -1,
        "secondaryResetAt": int(secondary.get("resetsAt", 0) or 0),
        "plan": str(rate_response.get("planType", limits.get("planType", "")) or ""),
        "credits": str(credits.get("balance", "") or ""),
        "resetCredits": len(reset_credits.get("credits", []) or []) if reset_credits else -1,
        "lifetimeTokens": int(usage.get("lifetimeTokens", 0) or 0),
    }


def normalize_snapshot(rate_response: JsonObject, usage_response: JsonObject,
                       thread_response: JsonObject,
                       model_response: JsonObject | None = None) -> JsonObject:
    # These optional endpoints are cached separately from thread/list and
    # reused by the read-only fallback. A bad quota must not poison both.
    rate = rate_response if isinstance(rate_response, dict) else {}
    usage = usage_response if isinstance(usage_response, dict) else {}
    try:
        quota = _normalize_quota(rate, usage)
        quota_updated = bool(rate or usage)
    except (ValueError, TypeError, OverflowError):
        quota = _normalize_quota({}, {})
        quota_updated = False
    raw_threads = thread_response.get("data")
    raw_threads = raw_threads if isinstance(raw_threads, list) else []
    threads = [normalize_thread(item) for item in raw_threads if isinstance(item, dict)]
    raw_models = model_response.get("data") if isinstance(model_response, dict) else None
    models = raw_models if isinstance(raw_models, list) else []
    return {
        "available": True,
        "error": "",
        "quota": quota,
        "quotaUpdated": quota_updated,
        "modelsUpdated": isinstance(raw_models, list),
        "threads": threads,
        "models": [item for item in models if isinstance(item, dict) and not item.get("hidden")],
    }


def snapshot_error_message(error: BaseException, section: str) -> str:
    # Do not forward raw HTTP bodies, URLs or credentials to the phone.
    text = str(error).lower()
    if "token_expired" in text or "authentication token is expired" in text:
        return f"{section}读取失败：Codex 登录凭据已过期，请在电脑端检查登录状态"
    if "401" in text or "unauthorized" in text:
        return f"{section}读取失败：Codex 身份验证失败，请在电脑端检查登录状态"
    if isinstance(error, TimeoutError):
        return f"{section}读取超时，请稍后重试"
    return f"{section}暂时无法读取，请检查电脑端 Codex 后重试"


def _thumbnail_image_data_url(raw_bytes: bytes) -> str:
    if not raw_bytes:
        return ""
    try:
        with Image.open(io.BytesIO(raw_bytes)) as opened:
            if opened.width * opened.height > 40_000_000:
                return ""
            opened.thumbnail((720, 720), Image.Resampling.LANCZOS)
            if opened.mode != "RGB":
                rendered = Image.new("RGB", opened.size, "white")
                if "A" in opened.getbands():
                    rendered.paste(opened, mask=opened.getchannel("A"))
                else:
                    rendered.paste(opened)
            else:
                rendered = opened.copy()
            output = io.BytesIO()
            rendered.save(output, format="JPEG", quality=70, optimize=True)
            rendered.close()
        return "data:image/jpeg;base64," + base64.b64encode(output.getvalue()).decode("ascii")
    except (OSError, ValueError):
        return ""


def _embedded_image_data_url(source: str) -> str:
    if not source.startswith("data:image/") or "," not in source:
        return ""
    header, encoded = source.split(",", 1)
    if ";base64" not in header.lower():
        return source if len(source) <= 2 * 1024 * 1024 else ""
    try:
        rendered = _thumbnail_image_data_url(base64.b64decode(encoded, validate=True))
        return rendered or (source if len(source) <= 2 * 1024 * 1024 else "")
    except (ValueError, binascii.Error):
        return ""


def _local_path(raw_path: str) -> Path | None:
    path_text = raw_path.strip()
    if not path_text:
        return None
    from urllib.parse import unquote, urlparse
    if path_text.startswith("file://"):
        parsed = urlparse(path_text)
        decoded_path = unquote(parsed.path)
        if os.name == "nt":
            # Handle both file:///C:/... and file://C:/... forms.
            path_text = (parsed.netloc + decoded_path) if parsed.netloc else decoded_path
        else:
            path_text = decoded_path
    else:
        path_text = unquote(path_text)
    if os.name == "nt" and re.match(r"^/[A-Za-z]:[\\/]", path_text):
        # Codex Markdown renders Windows paths as /C:/..., which pathlib treats
        # as a root-relative path unless the compatibility slash is removed.
        path_text = path_text[1:]
    path = Path(path_text)
    if not path.is_file():
        return None
    try:
        return path.resolve()
    except OSError:
        return None


def _local_image_data_url(raw_path: str) -> str:
    return _local_thumbnail_with_version(raw_path)[0]


def _local_thumbnail_with_version(raw_path: str) -> tuple[str, tuple[str, Version] | None]:
    path = _local_path(raw_path)
    if path is None:
        return "", None
    try:
        version = file_version(path.stat())
        value = _cached_local_thumbnail(str(path), version)
        # A relative path or symlink could point elsewhere next time.
        guard = (raw_path, version) if value and str(path) == raw_path and version[1] else None
        return value, guard
    except OSError:
        return "", None


@lru_cache(maxsize=96)
def _cached_local_thumbnail(path: str, version: Version) -> str:
    size = version[2]
    if size > 6 * 1024 * 1024:
        return ""
    with Path(path).open("rb") as handle:
        raw = handle.read(size + 1)
        if file_version(os.fstat(handle.fileno())) != version:
            raise OSError("image replaced during thumbnail read")
    return _thumbnail_image_data_url(raw) if len(raw) == size else ""


def _image_source(value: object) -> str:
    if isinstance(value, dict):
        for key in ("image_url", "imageUrl", "url", "path", "saved_path", "savedPath"):
            candidate = value.get(key)
            if candidate:
                return _image_source(candidate)
        return ""
    source = str(value or "").strip()
    if source.startswith(("https://", "http://")):
        return source
    if source.startswith("data:image/"):
        return _embedded_image_data_url(source)
    return _local_image_data_url(source)


def _raw_base64_image_source(value: object) -> str:
    source = str(value or "").strip()
    if not source:
        return ""
    if source.startswith(("data:image/", "https://", "http://")):
        return _image_source(source)
    try:
        return _thumbnail_image_data_url(base64.b64decode(source, validate=True))
    except (ValueError, binascii.Error):
        return ""


def _tool_output_images(payload: JsonObject) -> list[str]:
    output = payload.get("output")
    blocks = output if isinstance(output, list) else [output]
    images: list[str] = []
    for block in blocks:
        if not isinstance(block, dict) or str(block.get("type", "")) not in (
                "image", "input_image", "localImage", "inputImage"):
            continue
        source = _image_source(block)
        if source and source not in images:
            images.append(source)
    return images


def _rollout_image_message(raw_line: bytes, timestamp: object, turn_id: object,
                           title: str, images: list[str],
                           item_id: object = "",
                           resources: list[JsonObject] | None = None) -> JsonObject | None:
    unique_images = list(dict.fromkeys(source for source in images if source))
    if not unique_images:
        return None
    timestamp_value = _timestamp_value(timestamp)
    return {
        "id": _stable_message_id(
            item_id, "assistant", title, unique_images, timestamp_value),
        "role": "assistant",
        "text": title,
        "images": unique_images,
        "resources": resources or [],
        "timestamp": timestamp_value,
        "turnId": str(turn_id or ""),
    }


_MARKDOWN_DESTINATION = r"(?:<([^>\r\n]+)>|((?:[^()\r\n]|\([^()\r\n]*\))+))"
_MARKDOWN_IMAGE_PATTERN = re.compile(r"!\[([^\]]*)\]\(" + _MARKDOWN_DESTINATION + r"\)")
_MARKDOWN_LINK_PATTERN = re.compile(r"(?<!!)\[([^\]]+)\]\(" + _MARKDOWN_DESTINATION + r"\)")
_WEB_REFERENCE_DEFINITION = re.compile(
    r'^[ ]{0,3}\[([^\[\]\r\n]{1,120})\]:[ \t]*(?:<(https?://[^<>\s]+)>|(https?://[^<>\s]+))'
    r'(?:[ \t]+(?:"[^"\r\n]*"|\x27[^\x27\r\n]*\x27|\([^()\r\n]*\)))?[ \t]*(?:\r?\n)?$')
_WEB_REFERENCE_LINK = re.compile(r"(?<![\\!])(!?)\[([^\[\]\r\n]{1,512})\]\[([^\[\]\r\n]{0,120})\]")
_BARE_WEB_URL_PATTERN = re.compile(r"(?<![\w\]\(])(https?://[^\s<>\)\]]+)")
_HTML_IMAGE_PATTERN = re.compile(
    r"<img\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"'][^>]*>",
    re.IGNORECASE,
)
_HTML_MEDIA_PATTERN = re.compile(
    r"""<(video|audio)\b([^<>]{0,2048})>(?:\s*<source\b([^<>]{0,2048})>)?(?:\s*</\1\s*>)?""",
    re.IGNORECASE,
)
_HTML_MEDIA_SRC = re.compile(r"""(?:^|\s)src\s*=\s*(["'])([^"']{1,2048})\1""", re.IGNORECASE)
_VISUALIZATION_PATTERN = re.compile(r"visualize(.{1,8192}?)", re.DOTALL)
_MAX_VISUALIZATION_BYTES = 1_000_000


def _unavailable_resource(kind: str, title: str, reason: str) -> JsonObject:
    return {"kind": kind, "title": title[:100], "unavailableReason": reason}


def _visualization_resource(raw_path: str, title: str = "") -> JsonObject:
    """Recognize only local Codex visualization fragments, never arbitrary HTML."""
    path = _local_path(raw_path)
    label = title.strip() or "交互预览"
    if path is None:
        return _unavailable_resource("visualization", label, "missing")
    if path.suffix.lower() != ".html":
        return _unavailable_resource("visualization", label, "unsupported")
    root = (Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) /
            "visualizations").resolve()
    try:
        size = path.stat().st_size
        if not path.is_relative_to(root):
            return _unavailable_resource("visualization", label, "outsideScope")
        if size > _MAX_VISUALIZATION_BYTES:
            return _unavailable_resource("visualization", label, "visualizationTooLarge")
        if size <= 0:
            return _unavailable_resource("visualization", label, "empty")
    except (OSError, ValueError):
        return _unavailable_resource("visualization", label, "missing")
    return {"kind": "visualization", "title": (title.strip() or "交互预览")[:100],
            "name": path.name, "mimeType": "text/html", "size": size,
            "localPath": str(path)}


def _local_resource(raw_path: str, title: str = "", kind: str = "file") -> JsonObject | None:
    # Prefer an actual filename verbatim. Only interpret a suffix as a line
    # reference if the referenced file exists; colons can be valid on POSIX.
    reference = raw_path.strip()
    path = _local_path(reference)
    line_number = 0
    match = re.match(r"^(.*?)(?::([1-9]\d{0,8})(?::[1-9]\d{0,8})?|#L([1-9]\d{0,8}))$",
                     reference, flags=re.IGNORECASE)
    if match and (path is None or reference.lower().startswith("file://") and match.group(3)):
        candidate = _local_path(match.group(1))
        if candidate is not None:
            path = candidate
            line_number = int(match.group(2) or match.group(3))
    if path is None:
        return None
    try:
        size = path.stat().st_size
    except OSError:
        return None
    mime_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if kind == "file" and not line_number and path.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
        kind = "image"
    resource: JsonObject = {
        "kind": kind,
        "title": title.strip() or path.name,
        "name": path.name,
        "mimeType": mime_type,
        "size": size,
        # This field is strictly internal. BridgeServer replaces it with an
        # opaque resource id before anything is sent to a phone.
        "localPath": str(path),
    }
    if line_number:
        resource["line"] = line_number
    return resource


def _web_resource(url: str, title: str = "") -> JsonObject:
    return {
        "kind": "web",
        "title": title.strip() or url,
        "url": url,
    }


def _dedupe_resources(resources: list[JsonObject]) -> list[JsonObject]:
    result: list[JsonObject] = []
    seen: dict[str, JsonObject] = {}
    for resource in resources:
        identity = "|".join((
            str(resource.get("kind", "")),
            str(resource.get("url", "")),
            str(resource.get("localPath", "")),
            str(resource.get("line", "")),
            str(resource.get("unavailableReason", "")),
            str(resource.get("title", "")) if resource.get("unavailableReason") else "",
        ))
        if identity in seen:
            # A resource can occur multiple times in a single reply. Preserve
            # each location while keeping the old one-card-per-resource shape.
            ranges = resource.get("inlineRanges")
            if isinstance(ranges, list):
                previous = seen[identity].setdefault("inlineRanges", [])
                if isinstance(previous, list):
                    for item in ranges:
                        if item not in previous:
                            previous.append(item)
            continue
        seen[identity] = resource
        result.append(resource)
    return result


def _utf16_length(value: str) -> int:
    # ArkTS string offsets count UTF-16 code units, not Python code points.
    return len(value.encode("utf-16-le", errors="surrogatepass")) // 2


def _shift_inline_ranges(resources: list[JsonObject], amount: int) -> None:
    if not amount:
        return
    for resource in resources:
        ranges = resource.get("inlineRanges")
        if isinstance(ranges, list):
            for item in ranges:
                if isinstance(item, dict):
                    item["start"] = int(item.get("start", 0)) + amount


def _remap_inline_images(resources: list[JsonObject], source: list[str], target: list[str]) -> None:
    for resource in resources:
        ranges = resource.get("inlineRanges")
        if not isinstance(ranges, list):
            continue
        for item in ranges:
            if not isinstance(item, dict) or item.get("kind") != "image":
                continue
            index = int(item.get("imageIndex", -1))
            item["imageIndex"] = target.index(source[index]) if 0 <= index < len(source) and \
                source[index] in target else -1


def _offset_inline_images(resources: list[JsonObject], amount: int) -> None:
    for resource in resources:
        ranges = resource.get("inlineRanges")
        if isinstance(ranges, list):
            for item in ranges:
                if isinstance(item, dict) and item.get("kind") == "image":
                    item["imageIndex"] = int(item.get("imageIndex", -1)) + amount


def _expand_markdown_web_references(text: str) -> str:
    if "]:" not in text or "][" not in text:
        return text
    lines = text.splitlines(keepends=True)
    definitions: dict[str, str] = {}
    definition_lines: dict[int, str] = {}
    prose: list[int] = []
    fence_char, fence_length = "", 0

    def key(label: str) -> str:
        return " ".join(label.casefold().split())

    for index, line in enumerate(lines):
        fence = re.match(r"^[ ]{0,3}(`{3,}|~{3,})([^\r\n]*)", line)
        if fence_char:
            if fence and fence[1][0] == fence_char and len(fence[1]) >= fence_length and not fence[2].strip():
                fence_char = ""
            continue
        if fence:
            fence_char, fence_length = fence[1][0], len(fence[1])
            continue
        if line.startswith(("    ", "\t")):
            continue
        match = _WEB_REFERENCE_DEFINITION.fullmatch(line)
        if match and len(definitions) < 128:
            label = key(match[1])
            target = match[2] or match[3]
            # Reuse the ordinary web-link path only. References do not expand
            # the existing local-file access surface or introduce other schemes.
            if label and len(target) <= 4096 and not any(char in target for char in "\\@"):
                definitions.setdefault(label, target)
                definition_lines[index] = label
                continue
        prose.append(index)
    if not definitions:
        return text
    used: set[str] = set()

    def replace(match: re.Match[str]) -> str:
        label = key(match[3] or match[2])
        url = definitions.get(label)
        if url is None:
            return match[0]
        used.add(label)
        return f"{match[1]}[{match[2]}](<{url}>)"

    for index in prose:
        chunks = re.split(r"(`+[^`\n]*`+)", lines[index])
        for part in range(0, len(chunks), 2):
            chunks[part] = _WEB_REFERENCE_LINK.sub(replace, chunks[part])
        lines[index] = "".join(chunks)
    for index, label in definition_lines.items():
        if label in used:
            lines[index] = "\n" if lines[index].endswith("\n") else ""
    return "".join(lines)


def _extract_inline_content(text: str) -> tuple[str, list[str], list[JsonObject]]:
    """Convert Markdown media and links into phone-renderable resources."""
    text = _expand_markdown_web_references(text)
    images: list[str] = []
    resources: list[JsonObject] = []
    marked: list[tuple[JsonObject, str]] = []
    inline_marker = "\ue000starly-inline-"
    while inline_marker in text:
        inline_marker += "_"
    marker_end = inline_marker + "end\ue001"

    def mark(label: str, resource: JsonObject, image: str = "") -> str:
        index = len(marked)
        marked.append((resource, image))
        return f"{inline_marker}{index}:{label}{marker_end}"

    def missing_image(label: str, candidate: str) -> str:
        resource = _local_resource(candidate, label, "image")
        if resource is not None:
            if not (resource["size"] > 6 * 1024 * 1024 and
                    Path(resource["name"]).suffix.lower() in (".png",".jpg",".jpeg",".gif",".webp",".bmp")):
                resource["previewUnavailableReason"] = "unsupported"
        else:
            reason = "unsupported" if candidate.startswith("data:") else "missing"
            resource = _unavailable_resource("image", label, reason)
        resources.append(resource)
        return mark(label, resource)

    def media_link(candidate: str, label: str) -> str | None:
        # Codex also uses image-style Markdown for playable files. Do not run
        # a video through the image decoder or expose its PC path as prose.
        if candidate.startswith("data:"):
            return None
        raw_path = candidate.split("?", 1)[0].split("#", 1)[0]
        path = unquote(raw_path)
        family = attachment_family(path.replace("\\", "/").rsplit("/", 1)[-1])
        if family not in ("video", "audio"):
            return None
        title = label or ("视频" if family == "video" else "音频")
        if candidate.startswith(("https://", "http://")):
            resource = _web_resource(candidate, title)
        else:
            # No network shares, device paths, or implicit relative files.
            local = path.removeprefix("file://").replace("\\", "/")
            resource = None
            if re.match(r"^(?:/?[A-Za-z]:/|/(?!/))", local) and "\x00" not in local:
                resource = _local_resource(raw_path, title)
            if not resource or attachment_family(resource["name"]) != family:
                resource = _unavailable_resource("file", title, "missing")
        resources.append(resource)
        return mark(title, resource)

    def replace_media_tag(match: re.Match[str]) -> str:
        src = _HTML_MEDIA_SRC.search(match[2]) or _HTML_MEDIA_SRC.search(match[3] or "")
        if not src:
            return match[0]
        return media_link(src[2].strip(), "") or "不支持的媒体附件"

    def replace_markdown(match: re.Match[str]) -> str:
        alt = match.group(1).strip()
        candidate = (match.group(2) or match.group(3) or "").strip()
        media = media_link(candidate, alt)
        if media is not None:
            return media
        source = _image_source(candidate)
        if not source:
            return missing_image(alt or "图片", candidate)
        images.append(source)
        if candidate.startswith(("https://", "http://")):
            resource = _web_resource(candidate, alt or "查看图片")
        else:
            resource = _local_resource(candidate, alt or "下载原图", "image")
        if resource is None:
            resource = {"kind": "inlineImage", "title": alt or "图片"}
        resources.append(resource)
        return mark(alt or "图片", resource, source)

    def replace_html(match: re.Match[str]) -> str:
        candidate = match.group(1).strip()
        source = _image_source(candidate)
        if not source:
            return missing_image("图片", candidate)
        images.append(source)
        resource = _web_resource(candidate, "图片") if candidate.startswith(("https://", "http://")) \
            else _local_resource(candidate, "图片", "image")
        if resource is None:
            resource = {"kind": "inlineImage", "title": "图片"}
        resources.append(resource)
        return mark("图片", resource, source)

    def replace_link(match: re.Match[str]) -> str:
        title = match.group(1).strip()
        candidate = (match.group(2) or match.group(3) or "").strip()
        if candidate.startswith(("https://", "http://")):
            resource = _web_resource(candidate, title)
            resources.append(resource)
            return mark(title, resource)
        media = media_link(candidate, title)
        if media is not None:
            return media
        resource = _local_resource(candidate, title)
        if resource is not None:
            resources.append(resource)
            if resource.get("kind") == "image":
                source = _image_source(candidate)
                if source:
                    images.append(source)
                    return mark(title or "图片", resource, source)
            return mark(title, resource)
        if re.match(r"^(?:file://|/?[A-Za-z]:[\\/]|/)", candidate, re.IGNORECASE):
            resource = _unavailable_resource("file", title or "文件", "missing")
            resources.append(resource)
            return mark(title or "文件", resource)
        return match.group(0)

    def replace_visualization(match: re.Match[str]) -> str:
        try:
            data = json.loads(match.group(1))
            if not isinstance(data, dict) or not isinstance(data.get("path"), str):
                raise ValueError("invalid visualization reference")
            title = data.get("title", "")
            resource = _visualization_resource(data["path"], title if isinstance(title, str) else "")
            resources.append(resource)
            return mark("交互预览", resource)
        except (ValueError, TypeError, json.JSONDecodeError):
            pass
        # Do not send the PC's private path when the reference is invalid.
        return "可视化暂不可用，请在电脑端查看"

    def extract_prose(part: str) -> str:
        # Inline code is literal input, not a clickable link or an attachment.
        chunks = re.split(r"(`+[^`\n]*`+)", part)
        for index in range(0, len(chunks), 2):
            chunk = _VISUALIZATION_PATTERN.sub(replace_visualization, chunks[index])
            chunk = re.sub(r"visualize[^\r\n]*", "可视化载入中或格式不受支持", chunk)
            chunk = _MARKDOWN_IMAGE_PATTERN.sub(replace_markdown, chunk)
            chunk = _HTML_MEDIA_PATTERN.sub(replace_media_tag, chunk)
            chunk = _HTML_IMAGE_PATTERN.sub(replace_html, chunk)
            chunk = _MARKDOWN_LINK_PATTERN.sub(replace_link, chunk)
            def replace_bare_url(match: re.Match[str]) -> str:
                original = match.group(1)
                url = original.rstrip(".,;!?，。！？；")
                if not url:
                    return original
                resource = _web_resource(url)
                resources.append(resource)
                return mark(url, resource) + original[len(url):]
            parts = re.split(f"({re.escape(inline_marker)}\\d+:.*?{re.escape(marker_end)})",
                             chunk, flags=re.DOTALL)
            chunk = "".join(part if part.startswith(inline_marker) else
                            _BARE_WEB_URL_PATTERN.sub(replace_bare_url, part) for part in parts)
            chunks[index] = chunk
        return "".join(chunks)

    pieces: list[str] = []
    prose: list[str] = []
    fence_char = ""
    fence_length = 0
    for line in text.splitlines(keepends=True):
        marker = re.match(r"^[ ]{0,3}(`{3,}|~{3,})([^\r\n]*)", line)
        if fence_char:
            pieces.append(line)
            if marker and marker.group(1)[0] == fence_char and \
                    len(marker.group(1)) >= fence_length and not marker.group(2).strip():
                fence_char = ""
                fence_length = 0
            continue
        if marker:
            if prose:
                pieces.append(extract_prose("".join(prose)))
                prose.clear()
            fence_char = marker.group(1)[0]
            fence_length = len(marker.group(1))
            pieces.append(line)
        else:
            prose.append(line)
    if prose:
        pieces.append(extract_prose("".join(prose)))
    marked_text = "".join(pieces).replace("\r\n", "\n").replace("\r", "\n").strip()
    unique_images = list(dict.fromkeys(images))
    pattern = re.compile(re.escape(inline_marker) + r"(\d+):(.*?)" + re.escape(marker_end), re.DOTALL)
    output: list[str] = []
    cursor = 0
    position = 0
    for match in pattern.finditer(marked_text):
        prefix = marked_text[cursor:match.start()]
        label = match.group(2)
        output.extend((prefix, label))
        position += _utf16_length(prefix)
        index = int(match.group(1))
        if 0 <= index < len(marked) and label:
            resource, image = marked[index]
            reference: JsonObject = {"start": position, "length": _utf16_length(label),
                                     "kind": "image" if image else "link"}
            if image:
                reference["imageIndex"] = unique_images.index(image)
            resource.setdefault("inlineRanges", []).append(reference)
        position += _utf16_length(label)
        cursor = match.end()
    output.append(marked_text[cursor:])
    return "".join(output), unique_images, _dedupe_resources(resources)


def _extract_inline_images(text: str) -> tuple[str, list[str]]:
    """Compatibility wrapper for call sites that only need image content."""
    cleaned, images, _resources = _extract_inline_content(text)
    return cleaned, images


def _public_message_phase(value: object) -> str:
    return value if isinstance(value, str) and value in ("commentary", "final_answer") else ""


def _item_content(item: JsonObject) -> tuple[str, str, list[str], list[JsonObject]]:
    item_type = str(item.get("type", ""))
    if item_type == "agentMessage":
        text, images, resources = _extract_inline_content(_usable_text(item.get("text")))
        content = item.get("content")
        if isinstance(content, list):
            _role, content_text, content_images, content_resources = _item_content({
                "type": "userMessage",
                "content": content,
            })
            if content_text and content_text != text:
                _shift_inline_ranges(content_resources, _utf16_length(text + "\n") if text else 0)
                text = "\n".join(part for part in (text, content_text) if part)
            combined_images = list(dict.fromkeys(images + content_images))
            _remap_inline_images(resources, images, combined_images)
            _remap_inline_images(content_resources, content_images, combined_images)
            images = combined_images
            resources = _dedupe_resources(resources + content_resources)
        return "assistant", text, images, resources
    if item_type == "userMessage":
        content = item.get("content")
        parts: list[str] = []
        images: list[str] = []
        direct_resources: list[JsonObject] = []
        if isinstance(content, list):
            for value in content:
                if not isinstance(value, dict):
                    continue
                value_type = str(value.get("type", ""))
                if value_type in ("text", "inputText"):
                    value_text = str(value.get("text", ""))
                    if not value_text.lstrip().startswith('<external_codex_apps_open_page>'):
                        parts.append(value_text)
                elif value_type == "image":
                    source = _image_source(value.get(
                        "url", value.get("path", value.get("imageUrl"))))
                    if source:
                        images.append(source)
                elif value_type in ("localImage", "inputImage"):
                    source = _image_source(value.get("path", value.get("imageUrl")))
                    if source:
                        images.append(source)
                elif value_type in ("resource_link", "resourceLink", "file"):
                    target = str(value.get("uri", value.get("url", value.get("path", ""))))
                    title = str(value.get("title", value.get("name", "")))
                    if target.startswith(("https://", "http://")):
                        direct_resources.append(_web_resource(target, title))
                    else:
                        resource = _local_resource(target, title)
                        if resource is not None:
                            direct_resources.append(resource)
        text, inline_images, resources = _extract_inline_content("\n".join(parts))
        combined_images = images + inline_images
        _offset_inline_images(resources, len(images))
        return "user", text, combined_images, _dedupe_resources(
            direct_resources + resources)
    if item_type == "imageGeneration":
        source = _image_source(item.get("savedPath")) or \
            _raw_base64_image_source(item.get("result"))
        resource = _local_resource(str(item.get("savedPath", "")), "下载生成图片", "image")
        return "assistant", "生成的图片", [source] if source else [], \
            [resource] if resource is not None else []
    return "", "", [], []


def _timestamp_value(value: object) -> int:
    text = str(value or "").strip()
    if not text:
        return 0
    try:
        return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _stable_message_id(item_id: object, role: str, text: str,
                       images: list[str], timestamp: int) -> str:
    """Use Codex's item id across native and rollout views, with a stable fallback."""
    source_id = str(item_id or "").strip()
    if source_id:
        return source_id
    identity = json.dumps({
        "role": role,
        "text": text.strip(),
        "images": images,
        "timestamp": int(timestamp or 0),
    }, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(identity.encode("utf-8")).hexdigest()[:24]


def _redact_activity_text(value: object, limit: int = 600) -> str:
    """Keep public progress summaries useful without relaying likely secrets."""
    text = str(value or "").strip()
    text = re.sub(r"-----BEGIN [^-]+PRIVATE KEY-----.*?-----END [^-]+PRIVATE KEY-----",
                  "[已隐藏私钥]", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", "Bearer [已隐藏]", text,
                  flags=re.IGNORECASE)
    text = re.sub(r"\bsk-[A-Za-z0-9_-]{12,}\b", "[已隐藏密钥]", text)
    text = re.sub(
        r"(?i)\b(password|passwd|token|secret|api[_-]?key)\s*[:=]\s*[^\s,;]+",
        lambda match: f"{match.group(1)}=[已隐藏]", text)
    return text[:limit]


def _tool_display_name(value: object) -> str:
    name = str(value or "").strip().lower()
    labels = {
        "exec": "执行本地操作",
        "wait": "等待后台任务",
        "apply_patch": "修改文件",
        "view_image": "查看图片",
        "web_search": "搜索网页",
        "imagegen": "生成图片",
    }
    return labels.get(name, "调用工具")


def _rollout_activity(record: JsonObject, raw_line: bytes,
                      completed_calls: set[str]) -> JsonObject | None:
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return None
    payload_type = str(payload.get("type", ""))
    call_id = str(payload.get("call_id", ""))
    timestamp = _timestamp_value(record.get("timestamp"))
    turn_id = str(payload.get("turn_id", ""))
    title = ""
    text = ""
    kind = "tool"
    status = "completed"
    if payload_type == "agent_reasoning":
        text = _redact_activity_text(payload.get("text"))
        if not text:
            return None
        title = "思考摘要"
        kind = "reasoning"
    elif payload_type in ("custom_tool_call", "function_call"):
        title = _tool_display_name(payload.get("name"))
        kind = "tool"
        status = "completed" if call_id in completed_calls or \
            str(payload.get("status", "")) == "completed" else "running"
    elif payload_type == "patch_apply_end":
        changes = payload.get("changes")
        names: list[str] = []
        if isinstance(changes, dict):
            names = [safe_change_name(path) for path in list(changes.keys())[:6]]
        title = "文件修改完成" if bool(payload.get("success", False)) else "文件修改失败"
        text = "、".join(name for name in names if name)
        kind = "file"
        status = "completed" if bool(payload.get("success", False)) else "failed"
    elif payload_type == "web_search_end":
        title = "网页搜索完成"
        kind = "web"
    elif payload_type == "mcp_tool_call_end":
        title = "外部工具调用完成"
        kind = "tool"
    elif payload_type == "image_generation_end":
        title = "图片生成完成"
        kind = "image"
    else:
        return None
    return {
        "id": hashlib.sha1(raw_line).hexdigest()[:24],
        "kind": kind,
        "title": title,
        "text": text,
        "status": status,
        "timestamp": timestamp,
        "turnId": turn_id,
    }


def _recent_rollout_activities(path: Path, thread_id: str = "",
                               limit: int = LOCAL_ACTIVITY_LIMIT) -> list[JsonObject]:
    """Return public activity for the latest turn; never expose tool I/O or encrypted reasoning."""
    newest_first: list[JsonObject] = []
    completed_calls: set[str] = set()
    saw_latest_turn = False
    scanned = 0
    for raw_line in _indexed_reverse_jsonl_lines(path, thread_id, "activityOffsets"):
        scanned += 1
        # This is a recent summary, not the paginated history. Bound work for
        # long-running turns that can contain thousands of image/tool events.
        if scanned > max(512, limit * 12):
            break
        try:
            record = json.loads(raw_line)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict):
            continue
        payload_type = str(payload.get("type", ""))
        if payload_type in ("custom_tool_call_output", "function_call_output"):
            call_id = str(payload.get("call_id", ""))
            if call_id:
                completed_calls.add(call_id)
            continue
        if payload_type in ("task_complete", "turn_aborted"):
            saw_latest_turn = True
            continue
        if payload_type == "task_started":
            if saw_latest_turn or newest_first:
                break
            saw_latest_turn = True
            continue
        activity = _rollout_activity(record, raw_line, completed_calls)
        if activity is not None:
            newest_first.append(activity)
            saw_latest_turn = True
    chronological = list(reversed(newest_first))
    if len(chronological) <= limit:
        return chronological
    # Tool-heavy turns can otherwise push every reasoning summary out of the
    # phone window. Reserve up to half the window for public reasoning, then
    # fill the rest with the newest operational events while preserving order.
    reasoning = [item for item in chronological if item.get("kind") == "reasoning"][-limit // 2:]
    reasoning_ids = {str(item.get("id", "")) for item in reasoning}
    remaining = limit - len(reasoning)
    operational = [item for item in chronological
                   if str(item.get("id", "")) not in reasoning_ids][-remaining:]
    selected_ids = {str(item.get("id", "")) for item in reasoning + operational}
    return [item for item in chronological if str(item.get("id", "")) in selected_ids]


def _timeline_image_activity(payload: JsonObject, raw_line: bytes, path: Path,
                             offset: int, timestamp: object) -> JsonObject | None:
    """Expose image references, not image bytes, to a paired phone."""
    output = payload.get("output")
    blocks = output if isinstance(output, list) else [output]
    image_blocks = [(index, block) for index, block in enumerate(blocks)
                    if isinstance(block, dict) and str(block.get("type", "")) in
                    ("image", "input_image", "localImage", "inputImage")]
    if not image_blocks:
        return None
    digest = hashlib.sha256(raw_line).hexdigest()
    resources: list[JsonObject] = []
    for number, (index, block) in enumerate(image_blocks[:16], 1):
        source = str(block.get("image_url", block.get("imageUrl", "")) or "")
        match = re.match(r"^data:(image/(?:png|jpeg|webp|gif));base64,", source, re.IGNORECASE)
        if match and offset >= 0:
            encoded = source[match.end():]
            size = max(0, (len(encoded) * 3 // 4) - (len(encoded) - len(encoded.rstrip("="))))
            mime_type = match.group(1).lower()
            extension = "jpg" if mime_type == "image/jpeg" else mime_type.split("/")[1]
            resources.append({"kind": "image", "title": f"图片 {number}",
                              "name": f"image-{number}.{extension}", "mimeType": mime_type,
                              "size": size, "rolloutPath": str(path), "rolloutOffset": offset,
                              "rolloutHash": digest, "imageIndex": index})
        else:
            local = _local_resource(str(block.get("path", "")), f"图片 {number}", "image")
            if local is not None:
                resources.append(local)
    passthrough = payload.get("internal_chat_message_metadata_passthrough")
    turn_id = str(passthrough.get("turn_id", "")) if isinstance(passthrough, dict) else ""
    return {"id": f"activity-image-{digest[:24]}", "role": "activity",
            "text": f"已查看 {len(image_blocks)} 张图像", "activityKind": "image",
            "activityStatus": "completed",
            "imageCount": len(image_blocks), "images": [], "resources": resources,
            "timestamp": _timestamp_value(timestamp), "turnId": turn_id}


def _response_item_turn_id(payload: JsonObject) -> str:
    metadata = payload.get("internal_chat_message_metadata_passthrough")
    return str(payload.get("turn_id") or
               (metadata.get("turn_id") if isinstance(metadata, dict) else "") or "")


def _event_timestamp_ms(value: object) -> int:
    try:
        return int(datetime.fromisoformat(str(value or "").replace("Z", "+00:00")).timestamp() * 1000)
    except (ValueError, OSError, OverflowError):
        return 0


def _is_command_call(payload: JsonObject) -> bool:
    name = str(payload.get("name", "")).lower()
    source = str(payload.get("input", payload.get("arguments", "")))
    return name in ("exec_command", "shell_command", "run_command", "shell") or \
        (name == "exec" and "exec_command" in source)


def _timeline_command_activity(payload: JsonObject, timestamp: object,
                               completed: bool, terminal: bool) -> JsonObject | None:
    """Expose the state only; never send tool inputs or command output."""
    if not _is_command_call(payload):
        return None
    call_id = str(payload.get("call_id", ""))
    if not call_id:
        return None
    state = "completed" if completed else ("incomplete" if terminal else "running")
    label = {"completed": "已运行命令", "incomplete": "命令未完成",
             "running": "正在运行命令"}[state]
    identity = hashlib.sha256(call_id.encode("utf-8")).hexdigest()[:24]
    return {"id": f"activity-command-{identity}", "role": "activity", "text": label,
            "activityKind": "command", "activityStatus": state, "images": [],
            "resources": [], "timestamp": _timestamp_value(timestamp),
            "turnId": _response_item_turn_id(payload)}


def _native_activity_id(identity: str) -> str:
    return "activity-item-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]


def _structured_timeline_activity(item: JsonObject, turn_id: str, timestamp: int,
                                  completed: bool) -> JsonObject | None:
    kind = str(item.get("type", "")).lower().replace("_", "")
    identity = str(item.get("id", ""))
    if not identity:
        return None
    state = str(item.get("status", "")).lower()
    status = ("failed" if state in ("failed", "declined", "denied") else
              "incomplete" if state in ("interrupted", "cancelled", "canceled") else
              "completed" if completed else "running")
    text = ""
    if kind == "commandexecution":
        kind, label = "command", "运行命令"
        code = item.get("exitCode", item.get("exit_code"))
        if isinstance(code, int) and not isinstance(code, bool):
            text = f"退出码：{code}"
            if code != 0:
                status = "failed"
    elif kind == "filechange":
        kind, label = "file", "文件修改"
        changes = item.get("changes")
        paths = list(changes)[:8] if isinstance(changes, dict) else [
            value.get("path") for value in changes[:8] if isinstance(value, dict)] \
            if isinstance(changes, list) else []
        names = [name for path in paths if (name := safe_change_name(path))]
        text = "\n".join(names)
        if isinstance(changes, (list, dict)) and len(changes) > 8:
            text += f"\n另有 {len(changes) - 8} 项"
    elif kind == "websearch":
        kind, label = "web", "网页搜索"
    elif kind in ("mcptoolcall", "dynamictoolcall", "collabagenttoolcall"):
        kind, label = "tool", "外部工具"
        blocks = item.get("contentItems", item.get("content_items"))
        if not isinstance(blocks, list) and isinstance(item.get("result"), dict):
            blocks = item["result"].get("content")
        if isinstance(blocks, list):
            text = f"返回了 {len(blocks)} 项结果（未同步原始输出）"
    elif kind == "plan":
        label = "执行计划"
        plan = item.get("plan", item.get("text", ""))
        if isinstance(plan, list):
            states = {"completed": "完成", "inProgress": "进行中", "pending": "待处理"}
            state = ""
            lines = []
            for step in plan[:20]:
                if not isinstance(step, dict) or not isinstance(step.get("step"), str):
                    continue
                state = states.get(str(step.get("status", "")), "")
                lines.append(f"- {step['step']}" + (f"（{state}）" if state else ""))
            plan = "\n".join(lines)
        text = _redact_activity_text(plan if isinstance(plan, str) else "", 2000)
    elif kind == "reasoning":
        label = "公开思考摘要"
        summary = item.get("summary", item.get("summary_text"))
        if isinstance(summary, list):
            summary = "\n".join(part for part in summary if isinstance(part, str))
        text = _redact_activity_text(summary if isinstance(summary, str) else "")
        if not text:
            return None
    else:
        return None
    prefix = {"running": "进行中 · ", "failed": "失败 · ", "incomplete": "未完成 · ",
              "completed": "已完成 · "}[status]
    title = ({"running": "正在运行命令", "failed": "命令执行失败",
              "incomplete": "命令未完成", "completed": "已运行命令"}[status]
             if kind == "command" else prefix + label)
    if kind == "command" and (action := public_command_action(item)):
        title = {"running": "正在" + action, "completed": "已" + action,
                 "failed": action + "失败", "incomplete": action + "未完成"}[status]
    return {"id": _native_activity_id(identity), "role": "activity",
            "text": title, "activityDetail": text, "activityKind": kind,
            "activityStatus": status, "turnId": turn_id, "timestamp": timestamp,
            "images": [], "resources": []}


def _reverse_jsonl_lines(path: Path, chunk_size: int = 256 * 1024):
    """Yield a JSONL file from newest to oldest without loading it into memory."""
    with path.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        position = handle.tell()
        buffer = b""
        while position > 0:
            read_size = min(chunk_size, position)
            position -= read_size
            handle.seek(position)
            buffer = handle.read(read_size) + buffer
            lines = buffer.split(b"\n")
            buffer = lines[0]
            for line in reversed(lines[1:]):
                if line:
                    yield line
        if buffer:
            yield buffer


def _rollout_history_index_path() -> Path:
    configured = os.environ.get("STARLY_ROLLOUT_INDEX_PATH", "").strip()
    if configured:
        return Path(configured).expanduser()
    configured_codex_home = os.environ.get("CODEX_HOME", "").strip()
    if configured_codex_home:
        return Path(configured_codex_home).expanduser() / "starly_rollout_history_index.json"
    app_data = os.environ.get("APPDATA", "").strip()
    base = Path(app_data) if app_data else Path.home()
    return base / "StarlyBridge" / "rollout_history_index.json"


def _reset_rollout_history_index_cache() -> None:
    """Reset the in-process cache; used by tests and after an index-path change."""
    global _rollout_index_loaded_path, _rollout_index_entries
    clear_windows()
    latest_lifecycle.cache_clear()
    _cached_titles.cache_clear()
    global _path_home
    with _path_lock:
        _path_home = None
        _paths_by_thread.clear()
    with _rollout_index_lock:
        _rollout_index_loaded_path = None
        _rollout_index_entries = {}
        _rollout_index_sizes.clear()
        _checkpoint_at.clear()
        _checkpoint_heads.clear()


def _load_rollout_history_index(index_path: Path) -> None:
    global _rollout_index_loaded_path, _rollout_index_entries
    if _rollout_index_loaded_path == index_path:
        return
    entries: dict[str, JsonObject] = {}
    try:
        document = json.loads(index_path.read_text(encoding="utf-8"))
        threads = document.get("threads") if isinstance(document, dict) else None
        if isinstance(threads, dict) and int(document.get("version", 0)) == ROLLOUT_INDEX_VERSION:
            entries = {str(key): value for key, value in threads.items()
                       if isinstance(value, dict)}
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError, RecursionError):
        entries = {}
    _rollout_index_loaded_path = index_path
    _checkpoint_at.clear()
    _checkpoint_heads.clear()
    _rollout_index_entries = {k: v for k, v in entries.items() if checkpoints.valid(v)}
    _rollout_index_sizes.clear()
    for key, entry in _rollout_index_entries.items():
        _rollout_index_sizes[key] = sum(len(entry[name]) for name in _OFFSET_NAMES)


def _trim_rollout_cache(key: str) -> None:
    """Under the registry lock, never evict active readers or strand their checkpoints."""
    entry = _rollout_index_entries.get(key)
    if entry is not None:
        _rollout_index_sizes[key] = sum(len(entry[name]) for name in _OFFSET_NAMES)
        _rollout_index_sizes.move_to_end(key)
    elif key not in _rollout_thread_locks:
        _checkpoint_heads.pop(key, None)
        _checkpoint_at.pop(key, None)
    total = sum(_rollout_index_sizes.values())
    if len(_rollout_index_sizes) <= ROLLOUT_CACHE_THREADS and total <= ROLLOUT_CACHE_OFFSETS:
        return
    for victim in list(_rollout_index_sizes):
        # One very large foreground thread can exceed the offset budget
        # alone. Don't force it to reload on every token.
        if len(_rollout_index_sizes) <= 1 or (len(_rollout_index_sizes) <= ROLLOUT_CACHE_THREADS
                                             and total <= ROLLOUT_CACHE_OFFSETS):
            break
        if victim in _rollout_thread_locks:
            continue
        total -= _rollout_index_sizes.pop(victim)
        old = _rollout_index_entries.pop(victim, None)
        _checkpoint_heads.pop(victim, None)
        _checkpoint_at.pop(victim, None)
        if old is not None:
            discard_window(Path(old["path"]), old["detailOffsets"])


@contextmanager
def _rollout_reader(index_path: Path, key: str):
    # Count waiters as well as the active reader. Do not hold a global lock
    # over SQLite, file I/O, a native scan or waiting for another reader.
    with _rollout_index_lock:
        _load_rollout_history_index(index_path)
        lock, users = _rollout_thread_locks.get(key) or (threading.RLock(), 0)
        _rollout_thread_locks[key] = lock, users + 1
    try:
        with lock:
            yield
    finally:
        with _rollout_index_lock:
            _, users = _rollout_thread_locks[key]
            if users > 1:
                _rollout_thread_locks[key] = lock, users - 1
            else:
                del _rollout_thread_locks[key]
                _trim_rollout_cache(key)


def _save_rollout_history_index(index_path: Path, key: str) -> None:
    with performance.measure("index/checkpoint"):
        _checkpoint_heads[key] = checkpoints.save(
            index_path.with_suffix(".sqlite3"), key, ROLLOUT_INDEX_VERSION,
            _rollout_index_entries[key], _checkpoint_heads.get(key))


def _rollout_line_categories(raw_line: bytes,
                             view_image_call_ids: set[str]) -> tuple[bool, bool, bool]:
    is_task_event = b'task_started' in raw_line or b'task_complete' in raw_line or \
        b'turn_aborted' in raw_line
    is_tool_record = b'custom_tool_call' in raw_line or b'function_call' in raw_line
    # Every tool call/output is indexed now. Do not JSON-decode potentially
    # huge embedded image data just to classify the history line.
    detail = b'agent_message' in raw_line or b'"item_completed"' in raw_line or \
        b'"item_started"' in raw_line or b'patch_apply_end' in raw_line or \
        b'web_search_end' in raw_line or b'mcp_tool_call_end' in raw_line or \
        b'agent_reasoning' in raw_line or \
        b'"role":"user"' in raw_line or b'"role": "user"' in raw_line or \
        b'"role":"assistant"' in raw_line or b'"role": "assistant"' in raw_line or \
        is_task_event or b'image_generation_end' in raw_line or is_tool_record
    activity = is_task_event or is_tool_record or \
        b'agent_reasoning' in raw_line or b'patch_apply_end' in raw_line or \
        b'web_search_end' in raw_line or b'mcp_tool_call_end' in raw_line or \
        b'image_generation_end' in raw_line
    settings = b'turn_context' in raw_line
    return detail, activity, settings


class _ScannedOffsets(dict):
    # Scheduling hint only; never a source of completion or delivery state.
    turn_ended = False


def _scan_rollout_offsets(path: Path, start: int,
                          view_image_call_ids: set[str]) -> tuple[JsonObject, int]:
    offsets = _ScannedOffsets({
        "detailOffsets": [],
        "activityOffsets": [],
        "settingsOffsets": [],
    })
    indexed_until = max(0, start)
    with path.open("rb") as handle:
        handle.seek(indexed_until)
        while True:
            offset = indexed_until
            raw_line = handle.readline()
            if not raw_line:
                break
            has_newline = raw_line.endswith(b"\n")
            if not has_newline:
                try:
                    json.loads(raw_line)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    indexed_until = offset
                    break
            detail, activity, settings = _rollout_line_categories(
                raw_line, view_image_call_ids)
            if detail:
                offsets["detailOffsets"].append(offset)
            if activity:
                offsets["activityOffsets"].append(offset)
                if (raw_line.find(b'"task_complete"', 0, 512) >= 0 or
                        raw_line.find(b'"turn_aborted"', 0, 512) >= 0):
                    offsets.turn_ended = True
            if settings:
                offsets["settingsOffsets"].append(offset)
            indexed_until += len(raw_line)
    return offsets, indexed_until


def _rollout_prefix_guard(path: Path, size: int) -> str:
    """Catch replacement/truncate-and-grow; never use samples to bless a same-size rewrite."""
    digest = hashlib.sha256()
    with path.open("rb", buffering=0) as handle:
        starts = (0,) if size <= 3072 else (0, size // 2 - 512, size - 1024)
        width = size if size <= 3072 else 1024
        for start in starts:
            handle.seek(start)
            block = handle.read(width)
            if len(block) != width:
                raise OSError("rollout truncated during indexing")
            digest.update(block)
    return digest.hexdigest()


class _RolloutReplaced(OSError):
    """A different byte layout appeared during a bounded native scan."""


def _scan_first_rollout_index(path: Path, observed: os.stat_result,
                              view_image_call_ids: set[str]) -> tuple[JsonObject, int]:
    guard = _rollout_prefix_guard(path, observed.st_size)
    prefix = scan_cold_prefix(path, observed.st_size)
    if prefix is None and observed.st_size >= MIN_NATIVE_BYTES:
        # The DLL checks the exact length on open. A writer can append between
        # stat() and that check (especially while the DLL loads). Rebase once
        # on verified growth, never spin or reuse offsets after replacement.
        newer = path.stat()
        if newer.st_size > observed.st_size:
            if ((newer.st_ino, newer.st_dev) != (observed.st_ino, observed.st_dev) or
                    _rollout_prefix_guard(path, observed.st_size) != guard):
                raise _RolloutReplaced()
            observed = newer
            guard = _rollout_prefix_guard(path, observed.st_size)
            prefix = scan_cold_prefix(path, observed.st_size)
    if prefix is not None:
        offsets, indexed_until = prefix
        current = path.stat()
        same_file = (current.st_ino, current.st_dev) == (observed.st_ino, observed.st_dev)
        stable = (current.st_size, current.st_mtime_ns) == (observed.st_size, observed.st_mtime_ns)
        appended = (current.st_size > observed.st_size and
                    _rollout_prefix_guard(path, observed.st_size) == guard)
        if not same_file or not (stable or appended):
            raise _RolloutReplaced()
        if indexed_until < current.st_size:
            # Python owns the partial line and everything appended to the
            # scanned prefix. It must not restart a multi-GB scan at zero.
            tail, indexed_until = _scan_rollout_offsets(path, indexed_until, view_image_call_ids)
            for category, values in tail.items():
                offsets[category].extend(values)
        return offsets, indexed_until
    return _scan_rollout_offsets(path, 0, view_image_call_ids)


def _ensure_rollout_offsets(thread_id: str, path: Path, *, with_source: bool = False) -> JsonObject:
    index_path = _rollout_history_index_path()
    key = thread_id or str(path.resolve()).lower()
    with _rollout_reader(index_path, key):
        if key not in _checkpoint_heads:
            with performance.measure("index/restore"):
                persisted, head = checkpoints.load(index_path.with_suffix(".sqlite3"), key, ROLLOUT_INDEX_VERSION)
            _checkpoint_heads[key] = head
            if persisted is not None:
                _rollout_index_entries[key] = persisted
        stat = path.stat()
        resolved_path = str(path.resolve())
        existing = _rollout_index_entries.get(key)
        existing = existing if isinstance(existing, dict) else {}
        old_path = str(existing.get("path", ""))
        old_size = int(existing.get("sourceSize", -1))
        old_mtime = int(existing.get("mtimeNs", -1))
        old_until = int(existing.get("indexedUntil", 0))
        offsets = {name: existing.get(name, []) for name in _OFFSET_NAMES}
        identity = [stat.st_dev, stat.st_ino]
        same_source = (old_path == resolved_path and old_size >= 0 and
                       stat.st_size >= old_size and existing.get("fileId", identity) == identity)
        unchanged = same_source and stat.st_size == old_size and \
            stat.st_mtime_ns == old_mtime and 0 <= old_until <= stat.st_size
        if unchanged:
            return existing if with_source else offsets

        # A same-sized rewrite, replacement, truncation, or path move must not
        # reuse offsets from the old byte layout.
        rebuild = not same_source or stat.st_size == old_size or \
            old_until < 0 or old_until > stat.st_size
        if not rebuild and existing.get("prefixGuard"):
            rebuild = _rollout_prefix_guard(path, old_size) != existing["prefixGuard"]
        start = 0 if rebuild else old_until
        # The index includes every call/output, including those for which
        # the last line is still being written. Resume at its start, not 0.
        view_image_call_ids: set[str] = set()
        # A different mtime with the same size is not proof of a harmless touch:
        # a rewrite can move rows even if its first and last blocks are identical.
        # Verify the complete layout using the same bounded native pass as a cold
        # start. Never hand a multi-GB rebuild to the Python-only append path.
        if rebuild:
            with performance.measure("index/rebuild"):
                try:
                    appended, indexed_until = _scan_first_rollout_index(path, stat, view_image_call_ids)
                except _RolloutReplaced:
                    stat = path.stat()
                    identity = [stat.st_dev, stat.st_ino]
                    same_source = False
                    view_image_call_ids.clear()
                    appended, indexed_until = _scan_rollout_offsets(path, 0, view_image_call_ids)
        else:
            with performance.measure("index/append"):
                appended, indexed_until = _scan_rollout_offsets(path, start, view_image_call_ids)
        after = path.stat()
        if ([after.st_dev, after.st_ino] != identity or after.st_size < max(stat.st_size, indexed_until) or
                (after.st_size == stat.st_size and after.st_mtime_ns != stat.st_mtime_ns)):
            raise OSError("rollout changed while indexing")
        if after.st_size == indexed_until:
            stat = after
        source_size = max(stat.st_size, indexed_until)
        guard = _rollout_prefix_guard(path, source_size)
        if rebuild:
            # Metadata-only touches still invalidate decoded bodies, but a verified
            # identical layout does not need a second full copy of all offsets.
            if not (same_source and old_size == stat.st_size and old_until == indexed_until
                    and offsets == appended):
                _checkpoint_heads[key] = None
            offsets = appended
        else:
            for category in _OFFSET_NAMES:
                offsets[category].extend(appended[category])
        _rollout_index_entries[key] = {
            "path": resolved_path, "fileId": identity,
            "sourceSize": source_size,
            "prefixGuard": guard,
            "indexedUntil": indexed_until,
            "mtimeNs": stat.st_mtime_ns,
            "detailOffsets": offsets["detailOffsets"],
            "activityOffsets": offsets["activityOffsets"],
            "settingsOffsets": offsets["settingsOffsets"],
            "viewImageCallIds": sorted(view_image_call_ids),
        }
        # This is a rebuildable cache, not a delivery receipt. Publish every
        # append in memory, but coalesce SQLite commits even for small threads.
        # Limit replay work after a restart when screenshots arrive in bursts.
        now = time.monotonic()
        head = _checkpoint_heads.get(key)
        if (rebuild or (isinstance(appended, _ScannedOffsets) and appended.turn_ended) or
                now - _checkpoint_at.get(key, -100) >= ROLLOUT_CHECKPOINT_SECONDS or
                (head is not None and indexed_until - head.end >= ROLLOUT_CHECKPOINT_GROWTH)):
            _save_rollout_history_index(index_path, key)
            _checkpoint_at[key] = now
        return _rollout_index_entries[key] if with_source else offsets


def _indexed_reverse_jsonl_records(path: Path, thread_id: str = "",
                                   category: str = "detailOffsets"):
    """Yield indexed byte positions too, so image data can be loaded on demand."""
    try:
        offsets_by_category = _ensure_rollout_offsets(thread_id, path)
        offsets = offsets_by_category.get(category, [])
        offsets = offsets if isinstance(offsets, list) else []
        with path.open("rb") as handle:
            for offset in reversed(offsets):
                handle.seek(offset)
                raw_line = handle.readline().rstrip(b"\r\n")
                if raw_line:
                    yield int(offset), raw_line
    except (OSError, UnicodeError, TypeError, ValueError):
        # A damaged or temporarily unavailable index must never hide history.
        for raw_line in _reverse_jsonl_lines(path):
            yield -1, raw_line


def _indexed_reverse_jsonl_lines(path: Path, thread_id: str = "",
                                 category: str = "detailOffsets"):
    """Yield only history records relevant to the phone, newest first."""
    for _offset, raw_line in _indexed_reverse_jsonl_records(path, thread_id, category):
        yield raw_line


def _rollout_file_thread_id(path: Path) -> str:
    """Read the owning thread id from a rollout without scanning its history."""
    try:
        with path.open("r", encoding="utf-8") as handle:
            for _ in range(32):
                line = handle.readline()
                if not line:
                    break
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if record.get("type") != "session_meta":
                    continue
                payload = record.get("payload")
                if not isinstance(payload, dict):
                    return ""
                return str(payload.get("id") or payload.get("session_id") or "")
    except (OSError, UnicodeError):
        pass
    return ""


ROLLOUT_THREAD_PATTERN = re.compile(r"([0-9a-fA-F-]{36})(?:_[^/\\]+)?\.jsonl$")
_path_lock = threading.Lock()
_path_refresh_lock = threading.Lock()
_path_home: Path | None = None
_path_scan_at = 0.0
_paths_by_thread: dict[str, set[Path]] = {}


def scan_rollout_files() -> dict[str, tuple[str, int, int]]:
    """One directory walk for every thread, also used by the watcher safety net."""
    with _path_refresh_lock:
        return _scan_rollout_directories()


def _scan_rollout_directories(*, versions: bool = True) -> dict[str, tuple[str, int, int]]:
    global _path_home, _path_scan_at, _paths_by_thread
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    result = {}
    paths: dict[str, set[Path]] = {}
    # Discovery needs names only. The watchdog safety net needs *live*
    # metadata: on Windows DirEntry.stat() may still show zero bytes for an
    # open rollout after many appends, even when os.stat sees the new size.
    pending = [home / "archived_sessions", home / "sessions"]
    while pending:
        folder = pending.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if os.name == "nt" and (entry.stat(follow_symlinks=False).st_file_attributes
                                                    & file_stat.FILE_ATTRIBUTE_REPARSE_POINT):
                                continue  # A junction may lead back to an ancestor.
                            pending.append(Path(entry.path))
                            continue
                        match = ROLLOUT_THREAD_PATTERN.search(entry.name)
                        if match is None or not entry.is_file():
                            continue
                        if versions:
                            stat = os.stat(entry.path)
                            result[entry.path] = (match[1], stat.st_mtime_ns, stat.st_size)
                    except OSError:
                        continue
                    paths.setdefault(match[1], set()).add(Path(entry.path))
        except OSError:
            continue
    with _path_lock:
        _path_home, _path_scan_at, _paths_by_thread = home, time.monotonic(), paths
    return result


def note_rollout_file(path: Path) -> None:
    """Only the local watcher, never a remote request, may supply a new file."""
    match = ROLLOUT_THREAD_PATTERN.search(path.name)
    if match:
        with _path_lock:
            if _path_home and any(path.is_relative_to(_path_home / parent)
                                  for parent in ("sessions", "archived_sessions")):
                _paths_by_thread.setdefault(match[1], set()).add(path)


def _find_rollout_file(thread_id: str) -> Path | None:
    if not THREAD_ID_PATTERN.fullmatch(thread_id):
        return None
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    with _path_lock:
        refresh = home != _path_home or time.monotonic() - _path_scan_at > 12
    if refresh:
        with _path_refresh_lock:
            if home != _path_home or time.monotonic() - _path_scan_at > 12:
                _scan_rollout_directories(versions=False)
    with _path_lock:
        matches = tuple(_paths_by_thread.get(thread_id, ()))
    valid: list[tuple[int, int, Path]] = []
    exact_suffix = f"{thread_id}.jsonl"
    for path in matches:
        try:
            stat = path.stat()
        except OSError:
            continue
        if not file_stat.S_ISREG(stat.st_mode):
            continue
        # Preserve compatibility with older/minimal rollouts that lack a
        # session_meta record. Suffixed files must prove ownership so a thread
        # id merely appearing in another filename can never leak its history.
        if not path.name.endswith(exact_suffix) and \
                _rollout_file_thread_id(path) != thread_id:
            continue
        valid.append((stat.st_mtime_ns, stat.st_size, path))
    return max(valid, key=lambda item: (item[0], item[1]))[2] if valid else None


_title_lock = threading.Lock()
_TITLE_CACHE_SOURCE_LIMIT = 8 * 1024 * 1024


def _read_titles(path: Path, only: str | None = None) -> dict[str, str]:
    titles = {}
    with path.open("rb") as handle:
        for line in handle:
            try:
                item = json.loads(line)
            except (ValueError, UnicodeError, RecursionError):
                continue  # A partial final record must not hide earlier names.
            if not isinstance(item, dict):
                continue
            key = str(item.get("id", ""))
            if not key or (only is not None and key != only):
                continue
            title = _usable_text(item.get("thread_name"))
            if title:
                titles[key] = title
    return titles


def _title_layout(path: Path) -> tuple[int, int, int, int]:
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


@lru_cache(maxsize=1)
def _cached_titles(path: Path, layout: tuple[int, int, int, int]) -> dict[str, str]:
    # A single catalog refresh can ask for dozens of different titles.
    # Cache only names, never a session body. Do not cache failed reads.
    titles = _read_titles(path)
    if _title_layout(path) != layout:
        raise OSError("session title index changed during read")
    return titles


def _indexed_thread_title(thread_id: str) -> str:
    path = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "session_index.jsonl"
    try:
        with _title_lock:
            layout = _title_layout(path)
            if layout[2] <= _TITLE_CACHE_SOURCE_LIMIT:
                try:
                    return _cached_titles(path, layout).get(thread_id, "")
                except OSError:
                    pass
        # A changing or exceptionally large index should not occupy the
        # shared cache, nor serialize unrelated fallbacks behind the lock.
        return _read_titles(path, thread_id).get(thread_id, "")
    except OSError:
        return ""


def _rollout_user_message(payload: JsonObject) -> tuple[str, list[str], list[JsonObject]]:
    content = payload.get("content")
    if not isinstance(content, list):
        return "", [], []
    parts: list[str] = []
    images: list[str] = []
    direct_resources: list[JsonObject] = []
    for item in content:
        if not isinstance(item, dict):
            continue
        item_type = str(item.get("type", ""))
        if item_type in ("input_text", "output_text", "text"):
            item_text = str(item.get("text", ""))
            ignored_prefixes = (
                "<environment_context>", "<recommended_plugins>",
                "<permissions instructions>", "<app-context>",
                "<turn_aborted>",
                "<external_codex_apps_open_page>",
            )
            if not item_text.lstrip().startswith(ignored_prefixes):
                parts.append(item_text)
        elif item_type in ("input_image", "image", "local_image"):
            source = _image_source(item.get(
                "image_url", item.get("url", item.get("path"))))
            if source:
                images.append(source)
        elif item_type in ("resource_link", "resourceLink", "file"):
            target = str(item.get("uri", item.get("url", item.get("path", ""))))
            title = str(item.get("title", item.get("name", "")))
            if target.startswith(("https://", "http://")):
                direct_resources.append(_web_resource(target, title))
            else:
                resource = _local_resource(target, title)
                if resource is not None:
                    direct_resources.append(resource)
    text, inline_images, resources = _extract_inline_content("\n".join(parts).strip())
    combined_images = images + inline_images
    _offset_inline_images(resources, len(images))
    return text, combined_images, _dedupe_resources(direct_resources + resources)


def _strip_internal_response_blocks(text: str) -> str:
    return re.sub(
        r"\s*<oai-mem-citation>.*?</oai-mem-citation>\s*$",
        "", text, flags=re.DOTALL).strip()


def _latest_rollout_settings(path: Path, thread_id: str = "",
                             max_records: int = 20_000) -> JsonObject:
    """Read the settings that the desktop actually used for the latest turn."""
    scanned = 0
    for raw_line in _indexed_reverse_jsonl_lines(path, thread_id, "settingsOffsets"):
        scanned += 1
        if scanned > max_records:
            break
        if b'"type":"turn_context"' not in raw_line and b'"type": "turn_context"' not in raw_line:
            continue
        try:
            record = json.loads(raw_line)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        payload = record.get("payload")
        record_type = str(record.get("type", ""))
        payload_type = str(payload.get("type", "")) if isinstance(payload, dict) else ""
        if not isinstance(payload, dict) or \
                (record_type != "turn_context" and payload_type != "turn_context"):
            continue
        collaboration = payload.get("collaboration_mode")
        collaboration_settings = collaboration.get("settings") \
            if isinstance(collaboration, dict) else {}
        collaboration_settings = collaboration_settings \
            if isinstance(collaboration_settings, dict) else {}
        sandbox = payload.get("sandbox_policy")
        sandbox = sandbox if isinstance(sandbox, dict) else {}
        sandbox_type = re.sub(r"[^a-z]", "", str(sandbox.get("type", "")).lower())
        approval_policy = str(payload.get("approval_policy", "")).lower()
        if sandbox_type == "dangerfullaccess":
            permission_mode = "fullAccess"
        elif sandbox_type == "readonly":
            permission_mode = "readOnly"
        elif sandbox_type == "workspacewrite" and approval_policy == "never":
            permission_mode = "autoApprove"
        else:
            permission_mode = "default"
        return {
            "model": str(payload.get("model", collaboration_settings.get("model", ""))),
            "effort": str(payload.get(
                "effort", collaboration_settings.get("reasoning_effort", ""))),
            "permissionMode": permission_mode,
            "serviceTier": str(payload.get(
                "service_tier", payload.get("serviceTier", ""))),
        }
    return {}


def rollout_writer_active(thread_id: str) -> bool | None:
    """Observe the native Windows writer handle without creating/writing files.

    A leftover filename isn't proof of a live writer. Opening an existing lock
    with no sharing fails while Codex holds its writer handle. Unknown versions
    and access errors are deliberately inconclusive, never 'completed'.
    """
    if os.name != "nt" or not THREAD_ID_PATTERN.fullmatch(thread_id):
        return None
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    directory = home / "thread-writer-locks"
    if not (directory / ".coordination.lock").is_file():
        return None
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                       ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    create.restype = ctypes.c_void_p
    close = kernel.CloseHandle
    close.argtypes = [ctypes.c_void_p]
    close.restype = ctypes.c_int
    handle = create(str(directory / f"{thread_id}.lock"), 0x80000000,
                    0, None, 3, 0x80, None)  # GENERIC_READ / OPEN_EXISTING
    if handle == ctypes.c_void_p(-1).value:
        error = ctypes.get_last_error()
        if error in (32, 33):  # sharing/lock violation: a writer is present
            return True
        return False if error == 2 else None
    close(handle)
    return False


def native_submission_status(thread_id: str, client_id: str, enqueued_at: int = 0,
                             known_turn: str = "") -> dict[str, str] | None:
    """Resolve only exact client identities and their own terminal events.

    A missing rollout, text match, or a different turn's completion is never
    permission to replay a submission. The queue persists known_turn.
    """
    if not client_id or len(client_id) > 256:
        return None
    try:
        path = _find_rollout_file(thread_id)
        if path is None:
            return None
        cursor = receipt_cursor(path, thread_id, client_id, enqueued_at)
        evidence = cursor.read(path, client_id, enqueued_at, known_turn, _timestamp_value)
        if evidence and evidence["state"] == "running" and time.time() - path.stat().st_mtime > 5 and \
                rollout_writer_active(thread_id) is False:
            # No writer is not evidence of a successful finish or explicit cancellation.
            evidence["state"] = "delivered"
        return evidence
    except (OSError, ValueError, TypeError, OverflowError):
        return None


def _has_history_text(message: JsonObject) -> bool:
    """Count conversation bodies, not tool, process, or attachment-only rows."""
    role = message.get("role")
    if role not in ("user", "assistant") or message.get("phase") == "commentary" or \
            str(message.get("id", "")).startswith("local-"):
        return False
    text = str(message.get("text", ""))
    if not text.strip() or (role == "assistant" and text.strip() == "生成的图片"):
        return False
    ranges = [(span["start"], span["start"] + span["length"])
              for resource in message.get("resources", [])
              for span in resource.get("inlineRanges", [])
              if span["kind"] == "image" or resource.get("kind") in
              ("image", "inlineImage", "file", "visualization")]
    if not ranges:
        return True
    # Resource ranges use JS/ArkTS UTF-16 offsets, not Python code points.
    encoded = text.encode("utf-16-le", errors="surrogatepass")
    cursor = 0
    for start, end in sorted(ranges):
        if encoded[cursor:2 * start].decode("utf-16-le", errors="surrogatepass").strip():
            return True
        cursor = max(cursor, 2 * end)
    return bool(encoded[cursor:].decode("utf-16-le", errors="surrogatepass").strip())


class _TextHistoryWindow:
    def __init__(self, limit: int, *, recent: bool = False) -> None:
        self.limit = limit
        self.recent = recent
        self.text_count = 0
        self.rows = 0
        self.wire_bytes = 0
        self.context_rows = 0
        self.context_bytes = 0
        self.last_size = 0
        # Scanning backwards: an omission is outside the page only until
        # an older visible row is included. Internal gaps use contextCursor.
        self.leading_omitted = False

    def accept(self, message: JsonObject) -> bool | None:
        """True includes a row, None skips excess recent context, False ends the page."""
        if self.text_count >= self.limit or self.rows >= TEXT_HISTORY_ROW_LIMIT:
            return False
        body = _has_history_text(message)
        size = len(json.dumps(message, ensure_ascii=False, separators=(",", ":"))
                   .encode("utf-8", errors="surrogatepass")) + 1
        # A long run of tool records must not exhaust the opening page before
        # it reaches any conversation. Older pages still preserve their
        # contiguous cursor so explicitly paged context cannot disappear.
        if self.recent and self.rows and not body and (
                self.context_rows >= min(RECENT_HISTORY_CONTEXT_ROWS, TEXT_HISTORY_ROW_LIMIT - self.limit) or
                self.context_bytes + size > RECENT_HISTORY_CONTEXT_BYTES or
                self.wire_bytes + size > TEXT_HISTORY_BYTE_LIMIT):
            self.leading_omitted = True
            return None
        # Bound tool-heavy and image-heavy responses. Don't consume the first
        # row that doesn't fit: it will be the first candidate on the next page.
        if self.rows and self.wire_bytes + size > TEXT_HISTORY_BYTE_LIMIT:
            return False
        self.leading_omitted = False
        self.rows += 1
        self.wire_bytes += size
        self.last_size = size
        if body:
            self.text_count += 1
        elif self.recent:
            self.context_rows += 1
            self.context_bytes += size
        return True

    def last_became_context(self) -> bool:
        # Legacy rollout response items can acquire their commentary phase
        # only when paired with the adjacent event. Reclassify that same row.
        self.text_count -= 1
        if not self.recent:
            return True
        if self.rows > 1 and (self.context_rows >= min(RECENT_HISTORY_CONTEXT_ROWS, TEXT_HISTORY_ROW_LIMIT - self.limit) or
                self.context_bytes + self.last_size > RECENT_HISTORY_CONTEXT_BYTES):
            self.leading_omitted = True
            self.rows -= 1
            self.wire_bytes -= self.last_size
            return False
        self.context_rows += 1
        self.context_bytes += self.last_size
        return True


def _prepare_rollout_row(path: Path, record: JsonObject, raw_line: bytes, offset: int) -> JsonObject:
    """Normalize immutable data once. Derive running/failed, aliases and turn ids per page."""
    payload = record["payload"]
    kind = str(payload.get("type", ""))
    stamp = record.get("timestamp")
    compact = {"type": kind, "turn_id": payload.get("turn_id", "")}
    row: JsonObject = {"timestamp": stamp, "payload": compact}
    visible = detail = None
    if kind == "agent_message" or (kind == "message" and record.get("type") == "response_item"):
        role = "assistant" if kind == "agent_message" else payload.get("role")
        if role not in ("user", "assistant"):
            return row
        compact["role"] = role
        if kind == "agent_message":
            text, images, resources = _extract_inline_content(_strip_internal_response_blocks(
                str(payload.get("message", ""))))
        else:
            text, images, resources = _rollout_user_message(payload)
            if role == "assistant":
                text = _strip_internal_response_blocks(text)
        if text or images or resources:
            timestamp = _timestamp_value(stamp)
            visible = {
                "id": _stable_message_id(payload.get("id"), role, text, images, timestamp),
                "role": role, "text": text, "images": images, "resources": resources,
                "timestamp": timestamp, "turnId": _response_item_turn_id(payload),
            }
            if role == "assistant":
                visible["phase"] = _public_message_phase(payload.get("phase"))
        # A path can vanish or be replaced without the rollout changing.
        if (any(resource.get("localPath") or resource.get("unavailableReason") for resource in resources)
                or any(isinstance(block, dict) and block.get("type") in ("image", "input_image", "local_image")
                       and not str(block.get("image_url", block.get("url", ""))).startswith(
                           ("https://", "http://", "data:image/"))
                       for block in payload.get("content") or ())):
            row["cacheable"] = False
    elif kind in ("item_started", "item_completed") and isinstance(payload.get("item"), dict):
        item = payload["item"]
        compact.update(item_id=item.get("id", ""), started_at_ms=payload.get("started_at_ms"))
        visible = _structured_timeline_activity(item, str(compact["turn_id"]),
                                                _timestamp_value(stamp), kind == "item_completed")
        if visible is not None:
            detail = public_activity_detail(visible["activityKind"], visible["activityStatus"], item)
    elif kind in ("patch_apply_end", "web_search_end", "mcp_tool_call_end", "agent_reasoning"):
        fallback = _rollout_activity(record, raw_line, set())
        if fallback is not None:
            visible = {**fallback, "role": "activity", "text": fallback["title"],
                       "activityDetail": fallback["text"], "images": [], "resources": [],
                       "activityKind": fallback["kind"], "activityStatus": fallback["status"]}
            detail = public_activity_detail(fallback["kind"], fallback["status"], payload)
    elif kind == "image_generation_end":
        saved = str(payload.get("saved_path", payload.get("savedPath", "")))
        if saved and not saved.startswith(("https://", "http://", "data:image/")):
            source, guard = _local_thumbnail_with_version(saved)
        else:
            source, guard = _image_source(saved), None
        source = source or _raw_base64_image_source(payload.get("result"))
        image = _local_resource(saved, "下载生成图片", "image")
        visible = _rollout_image_message(raw_line, stamp, payload.get("turn_id"), "生成的图片",
                                         [source], payload.get("id"), [image] if image else [])
        if visible is not None:
            visible["phase"] = "commentary"
        if guard and image and image.get("localPath") == saved and image.get("size") == guard[1][2]:
            row["imageVersion"] = guard
        else:
            row["cacheable"] = not saved
    elif kind in ("custom_tool_call_output", "function_call_output"):
        compact["call_id"] = str(payload.get("call_id", ""))
        row["result"] = public_activity_detail("command", "completed", payload)
        visible = _timeline_image_activity(payload, raw_line, path, offset, stamp)
    elif kind in ("custom_tool_call", "function_call"):
        compact["call_id"] = str(payload.get("call_id", ""))
        compact["turn_id"] = _response_item_turn_id(payload)
        # Never retain the input or command line in the window.
        if _is_command_call(payload):
            compact["name"] = "exec_command"
    if visible is not None and "imageVersion" not in row and any(
            r.get("localPath") for r in visible.get("resources", ())):
        row["cacheable"] = False
    row["visible"], row["detail"] = visible, detail
    return row


def _validate_rollout_source(path: Path, indexed: JsonObject, stat: os.stat_result) -> None:
    identity = [stat.st_dev, stat.st_ino]
    size = indexed["sourceSize"]
    if indexed.get("fileId", identity) == identity:
        if stat.st_size == size and stat.st_mtime_ns == indexed["mtimeNs"]:
            return
        # A busy writer can append between any two reads. Keep the verified
        # prefix for this page; the next incremental read owns the new tail.
        if stat.st_size > size and indexed.get("prefixGuard") == _rollout_prefix_guard(path, size):
            return
    raise _RolloutReplaced("rollout changed during page read")


def _open_rollout_window(thread_id: str, path: Path):
    return open_window(path, lambda: _ensure_rollout_offsets(thread_id, path, with_source=True),
                       lambda record, raw, offset: _prepare_rollout_row(path, record, raw, offset),
                       _validate_rollout_source)


def _rollout_status(path: Path, thread_id: str, event: str) -> tuple[str, str]:
    if event == "turn_aborted":
        return "interrupted", event
    if event == "task_started":
        # Startup grace covers a file/handle publication race; time alone
        # must never finish a long-running task.
        if time.time() - path.stat().st_mtime > 5 and rollout_writer_active(thread_id) is False:
            return "interrupted", "turn_aborted"
        return "active", event
    return "idle", event


@measure_history(summary=True)
def read_rollout_state(thread_id: str, metadata: JsonObject | None = None,
                       *, required: bool = False) -> JsonObject | None:
    """Observe only a real lifecycle event, without hydrating messages or images."""
    path = _find_rollout_file(thread_id)
    if path is None:
        return None
    stat = path.stat()
    identity = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
    recent = ()
    if stat.st_size > 128 * 1024:
        cached = _rollout_index_entries.get(thread_id)
        if (cached and cached.get("fileId") == list(identity[:2]) and
                cached.get("path") == str(path.resolve()) and
                cached.get("mtimeNs") == stat.st_mtime_ns and
                cached.get("sourceSize") == cached.get("indexedUntil") == stat.st_size):
            # The index writer only appends to existing arrays. Snapshot just
            # the tail and ignore hints from a newer write or another layout.
            hints = tuple(cached["activityOffsets"][-256:])
            if hints and hints[-1] < stat.st_size:
                recent = hints
    lifecycle = latest_lifecycle(path, identity, required, recent)
    if not lifecycle:
        return None
    kind, turn_id = lifecycle
    status, event = _rollout_status(path, thread_id, kind)
    meta = dict(metadata or {})
    meta.update(id=thread_id, name=meta.get("title") or _indexed_thread_title(thread_id),
                updatedAt=int(stat.st_mtime), status=status)
    return {**normalize_thread(meta), "rolloutEvent": event,
            **({"inferredAbort": True} if kind != event else {}),
            "completedTurnId": turn_id if event in ("task_complete", "turn_aborted") else "",
            "activeTurnId": turn_id if status == "active" else "",
            "messages": [], "activities": [], "summaryOnly": True}


def recent_text_preview(thread_id: str) -> JsonObject | None:
    """One public body for a slow opening; no offsets, cursor or status effects."""
    path = _find_rollout_file(thread_id)
    if path is None:
        return None
    with path.open("rb") as handle:
        end = handle.seek(0, os.SEEK_END)
        start = max(0, end - 512 * 1024)
        handle.seek(start)
        lines = handle.read(end - start).split(b"\n")
    for line in reversed(lines[1:] if start else lines):
        if not line or len(line) > 128 * 1024 or b"message" not in line:
            continue
        try:
            record = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        payload = record.get("payload") if isinstance(record, dict) else None
        if not isinstance(payload, dict) or payload.get("type") not in ("message", "agent_message"):
            continue
        # Normalize identically to the real page. Never forward a raw line,
        # attachments, system/developer text or tool output as a preview.
        visible = _prepare_rollout_row(path, record, line, 0).get("visible")
        if visible and visible.get("role") in ("user", "assistant") and visible.get("text"):
            return {"role": visible["role"], "text": visible["text"][:2048]}
    return None


@measure_history()
def read_rollout_thread_detail(thread_id: str,
                               metadata: JsonObject | None = None,
                               before_message_id: str = "",
                               limit: int = LOCAL_DETAIL_MESSAGE_LIMIT,
                               *, text_history: bool = False, include_anchor: bool = False) -> JsonObject | None:
    """Read a stable page of visible messages from Codex's append-only history."""
    path = _find_rollout_file(thread_id)
    if path is None:
        return None
    meta = dict(metadata or {})
    if not meta.get("cwd"):
        try:
            with path.open("r", encoding="utf-8") as handle:
                first = json.loads(handle.readline())
            payload = first.get("payload")
            if isinstance(payload, dict):
                meta["cwd"] = str(payload.get("cwd", ""))
        except (OSError, UnicodeError, json.JSONDecodeError):
            pass
    if not meta.get("title"):
        meta["title"] = _indexed_thread_title(thread_id)
    meta["id"] = thread_id
    meta["name"] = str(meta.get("title", ""))
    meta["updatedAt"] = int(path.stat().st_mtime)

    for attempt in range(2):
        try:
            with _open_rollout_window(thread_id, path) as cursor:
                return _read_rollout_page(thread_id, path, meta, cursor, before_message_id, limit, text_history,
                                          include_anchor=include_anchor)
        except _RolloutReplaced:
            if attempt:
                raise
            meta["updatedAt"] = int(path.stat().st_mtime)


def _read_rollout_page(thread_id: str, path: Path, meta: JsonObject, cursor: RolloutCursor,
                       before_message_id: str, limit: int, text_history: bool, *, include_anchor: bool = False) -> JsonObject:
    page_limit = max(1, min(int(limit or LOCAL_DETAIL_MESSAGE_LIMIT), 100))
    if bridge_runtime.core is not None and TIMELINE_VERSION == 4:
        page = bridge_runtime.read_page(cursor, path, before_message_id, page_limit, text_history, include_anchor)
        if page is not None:
            state = page["page"]
            recorded = state["rolloutEvent"]
            status, event = _rollout_status(path, thread_id, recorded)
            if recorded != event:
                state["inferredAbort"] = True
                state["rolloutEvent"] = event
                state["completedTurnId"] = state["activeTurnId"]
                state["activeTurnId"] = ""
            normalized = normalize_thread({
                "id": thread_id, "name": meta.get("title", ""), "preview": meta.get("preview", ""),
                "status": status, "cwd": meta.get("cwd", ""), "updatedAt": meta.get("updatedAt", 0),
                "archived": meta.get("archived", False),
            })
            for message in state["messages"]:
                activity_details.remember(thread_id, message, page["details"].get(message["id"]))
            cursor.bytes_read, cursor.decoded, cursor.hits = page["bytesRead"], page["decoded"], page["hits"]
            normalized.update(state)
            return _with_rollout_settings(path, thread_id, cursor, normalized)
    text_window = _TextHistoryWindow(page_limit, recent=not before_message_id) if text_history else None
    context_anchor = ""
    text_has_more = False
    newest_first: list[JsonObject] = []
    latest_task_event = ""
    latest_turn_id = ""
    completed_calls: set[str] = set()
    command_results: dict[str, JsonObject] = {}
    activity_metadata: dict[str, JsonObject] = {}
    terminal_turn = False
    structured_ids: set[str] = set()
    structured_commands: dict[str, JsonObject] = {}
    # In reverse order, a tool output opens a span until its exact call_id is
    # seen. A nested Codex command can replace the wrapper only inside an
    # unambiguous span of that turn, not just because its timestamp is close.
    output_command_spans: dict[str, list[tuple[JsonObject, int]]] = {}
    # Walking backwards, a terminal event identifies the turn containing the
    # following older tool records. For a still-running turn, its start event
    # comes later in the scan; attach that identity only after it is observed.
    timeline_turn_id = ""
    timeline_turn_state = ""
    unassigned_timeline_items: list[JsonObject] = []
    paired_response: JsonObject | None = None
    paired_response_time = 0.0
    cursor_found = not before_message_id
    # Skip later turns' tool payloads, not their start/end markers. Re-read
    # the anchor itself to preserve the exclusive cursor and response aliases.
    anchor = cursor.window.anchors.get(before_message_id, -1)
    # When the next cursor is an activity, replay the previous page's
    # contiguous tool group as well. A completion can precede its matching
    # command in this reverse walk. Re-reading the bounded cached group keeps
    # aliases and exit states across a page cut without replaying newer pages.
    group_end = -1
    while True:
        page_full = text_has_more if text_window else len(newest_first) > page_limit
        seeking = not cursor_found and anchor >= 0 and cursor.end > anchor + 1
        # At the exact cutoff there may be nothing to skip. Only seek past
        # tools after seeing a real omitted row at this edge of the window.
        fast_seek = bool(text_window and text_window.recent and text_window.leading_omitted and
                         text_window.context_rows >= RECENT_HISTORY_CONTEXT_ROWS and
                         text_window.text_count < page_limit)
        record = cursor.previous(
            stop=anchor + 1 if seeking else 0,
            turn_only=seeking or (cursor_found and page_full and paired_response is None),
            bodies_only=fast_seek)
        if record is None:
            if seeking:
                continue
            break
        payload = record["payload"]
        payload_type = payload["type"]
        is_user = payload.get("role") == "user"
        is_assistant = payload.get("role") == "assistant"
        is_agent = payload_type == "agent_message"
        if payload_type in ("task_started", "task_complete", "turn_aborted") or is_user:
            paired_response = None
        if payload_type in ("task_started", "task_complete", "turn_aborted"):
            group_end = -1
            completed_calls.clear()
            command_results.clear()
            structured_ids.clear()
            structured_commands.clear()
            output_command_spans.clear()
        if payload_type in ("task_complete", "turn_aborted"):
            terminal_turn = True
            unassigned_timeline_items.clear()
            timeline_turn_id = str(payload.get("turn_id", ""))
            timeline_turn_state = "completed" if payload_type == "task_complete" else "interrupted"
        elif payload_type == "task_started":
            terminal_turn = False
            started_turn_id = str(payload.get("turn_id", ""))
            if started_turn_id and not timeline_turn_id:
                for item in unassigned_timeline_items:
                    known_turn_id = str(item.get("turnId", ""))
                    if not known_turn_id or known_turn_id == started_turn_id:
                        item["turnId"] = started_turn_id
                        item["turnState"] = "active"
            unassigned_timeline_items.clear()
            timeline_turn_id = ""
            timeline_turn_state = ""
        if payload_type in ("task_started", "task_complete", "turn_aborted") and \
                not latest_task_event:
            latest_task_event = payload_type
            latest_turn_id = str(payload.get("turn_id", ""))
        visible_message = record.get("visible")
        public_detail = record.get("detail")
        if payload_type in ("item_started", "item_completed") and visible_message is not None:
            identity = str(visible_message["id"])
            if identity in structured_ids:
                visible_message = None
            else:
                structured_ids.add(identity)
                if visible_message.get("activityKind") == "command":
                    structured_commands[str(payload["item_id"])] = visible_message
                    if payload_type == "item_completed" and len(output_command_spans) == 1:
                        commands = next(iter(output_command_spans.values()))
                        # One wrapper may contain several structured commands.
                        started_ms = payload.get("started_at_ms")
                        if len(commands) < 32:
                            commands.append((visible_message, started_ms if isinstance(started_ms, int) else 0))
        elif payload_type in ("custom_tool_call_output", "function_call_output"):
            call_id = payload["call_id"]
            if call_id:
                completed_calls.add(call_id)
                output_command_spans.setdefault(call_id, [])
                result = record.get("result")
                if result is not None and len(command_results) < 128:
                    command_results.setdefault(call_id, result)
        elif payload_type in ("custom_tool_call", "function_call"):
            call_id = str(payload.get("call_id", ""))
            candidates = output_command_spans.pop(call_id, [])
            result = command_results.pop(call_id, None)
            visible_message = _timeline_command_activity(
                payload, record.get("timestamp"), call_id in completed_calls, terminal_turn)
            if visible_message is not None:
                turn_id = visible_message["turnId"] or timeline_turn_id
                direct = structured_commands.get(call_id)
                if direct is not None and turn_id and direct.get("turnId") not in ("", turn_id):
                    direct = None
                # Prefer an explicitly shared ID. For nested tools, additionally
                # reject commands already started before the enclosing call.
                started_ms = _event_timestamp_ms(record.get("timestamp")) if candidates else 0
                canonical = direct or next((command for command, command_start in candidates
                                            if (not turn_id or command.get("turnId") in ("", turn_id)) and
                                            (not started_ms or not command_start or command_start >= started_ms)),
                                           None)
                if canonical is not None:
                    alias = str(visible_message["id"])
                    aliases = canonical.setdefault("aliases", [])
                    if alias not in aliases:
                        aliases.append(alias)
                    if before_message_id == alias:
                        cursor_found = True
                    visible_message = None
                elif result is not None:
                    if result.get("exitCode", 0) != 0:
                        visible_message.update(activityStatus="failed", text="命令执行失败")
                    result["status"] = visible_message["activityStatus"]
                    public_detail = result
        if visible_message is not None:
            # Codex writes an event followed by the canonical response item.
            # Reverse iteration sees the response first. Pair these one-to-one,
            # retaining the event id as an alias for phones that saw it live.
            try:
                exact_time = datetime.fromisoformat(
                    str(record.get("timestamp", "")).replace("Z", "+00:00")).timestamp()
            except ValueError:
                exact_time = 0.0
            if is_agent and payload_type == "agent_message":
                event_turn = _response_item_turn_id(payload)
                if paired_response is not None and exact_time > 0 and \
                        0 <= paired_response_time - exact_time <= 2 and \
                        paired_response["text"] == visible_message["text"] and \
                        paired_response["images"] == visible_message["images"] and \
                        (not event_turn or not paired_response["turnId"] or
                         event_turn == paired_response["turnId"]):
                    paired_response["aliases"] = [visible_message["id"]] \
                        if visible_message["id"] != paired_response["id"] else []
                    if visible_message.get("phase") and not paired_response.get("phase"):
                        counted = (text_window is not None and newest_first and
                                   newest_first[-1] is paired_response and _has_history_text(paired_response))
                        paired_response["phase"] = visible_message["phase"]
                        if counted and text_window is not None and not _has_history_text(paired_response) and \
                                not text_window.last_became_context():
                            newest_first.pop()
                            if not context_anchor and newest_first:
                                context_anchor = newest_first[-1]["id"]
                            if unassigned_timeline_items and unassigned_timeline_items[-1] is paired_response:
                                unassigned_timeline_items.pop()
                    if event_turn and not paired_response["turnId"]:
                        paired_response["turnId"] = event_turn
                    if before_message_id == visible_message["id"]:
                        cursor_found = True
                    paired_response = None
                    continue
                paired_response = None
            elif is_assistant and payload_type == "message":
                paired_response = visible_message
                paired_response_time = exact_time
            else:
                paired_response = None
            message_id = str(visible_message.get("id", ""))
            if visible_message["role"] != "activity":
                group_end = -1
            if message_id and (cursor_found or message_id == before_message_id):
                cursor.remember_anchor(message_id, max(group_end, cursor.end))
            if not cursor_found:
                if message_id == before_message_id:
                    cursor_found = True
                    group_end = cursor.end
                    if include_anchor:
                        newest_first.append(visible_message)
            else:
                if text_window is not None:
                    keep = False if text_has_more else text_window.accept(visible_message)
                    if keep is None and not context_anchor and newest_first:
                        context_anchor = newest_first[-1]["id"]
                    text_has_more = keep is False
                else:
                    keep = len(newest_first) <= page_limit
                if keep:
                    newest_first.append(visible_message)
                    if public_detail is not None:
                        activity_metadata[message_id] = public_detail
                    known_turn_id = str(visible_message.get("turnId", ""))
                    if timeline_turn_id and (not known_turn_id or known_turn_id == timeline_turn_id):
                        visible_message["turnId"] = timeline_turn_id
                        visible_message["turnState"] = timeline_turn_state
                    elif not timeline_turn_id:
                        unassigned_timeline_items.append(visible_message)
        page_has_more = text_has_more if text_window is not None else len(newest_first) > page_limit
        if cursor_found and page_has_more and latest_task_event and \
                paired_response is None:
            break

    if before_message_id and not cursor_found:
        newest_first = []
    has_more_before = text_has_more if text_window is not None else len(newest_first) > page_limit
    messages = list(reversed(newest_first if text_window is not None else newest_first[:page_limit]))
    for message in messages:
        activity_details.remember(thread_id, message, activity_metadata.get(message["id"]))
    recorded_event = latest_task_event
    status, latest_task_event = _rollout_status(path, thread_id, latest_task_event)
    normalized = normalize_thread({
        "id": thread_id,
        "name": meta.get("title", ""),
        "preview": meta.get("preview", ""),
        "status": status,
        "cwd": meta.get("cwd", ""),
        "updatedAt": meta.get("updatedAt", 0),
        "archived": meta.get("archived", False),
    })
    normalized["messages"] = messages
    normalized["timelineVersion"] = TIMELINE_VERSION
    # Execution belongs in the ordered messages, not in a second footer.
    normalized["activities"] = []
    normalized["activeTurnId"] = latest_turn_id if status == "active" else ""
    normalized["completedTurnId"] = latest_turn_id if latest_task_event in ("task_complete", "turn_aborted") else ""
    if text_window and text_window.recent:
        # An exclusive second cursor repairs holes INSIDE the sparse preview;
        # the ordinary cursor still points outside the 15-body window.
        internal = context_anchor and messages and context_anchor != messages[0]["id"]
        normalized["contextCursor"] = f"rollout:{context_anchor}" if internal else ""
        has_more_before = has_more_before or text_window.leading_omitted
    normalized["hasMoreBefore"] = has_more_before
    normalized["historyCursor"] = f"rollout:{messages[0]['id']}" if has_more_before and messages else ""
    normalized["historyCursorStale"] = bool(before_message_id and not cursor_found)
    normalized["updateMode"] = "older" if before_message_id else "latest"
    normalized["rolloutEvent"] = latest_task_event
    if recorded_event != latest_task_event:
        normalized["inferredAbort"] = True
    return _with_rollout_settings(path, thread_id, cursor, normalized)


def _with_rollout_settings(path: Path, thread_id: str, cursor: RolloutCursor,
                           normalized: JsonObject) -> JsonObject:
    if cursor.window.settings_key != cursor.settings_key:
        cursor.window.settings = _latest_rollout_settings(path, thread_id)
        cursor.window.settings_key = cursor.settings_key
    normalized.update(cursor.window.settings)
    return normalized


NATIVE_CACHE_THREADS = 24
NATIVE_CACHE_BYTES = 8 * 1024 * 1024


def _native_detail_size(value: object) -> int:
    # Only measured for settled snapshots. Never encode a growing transcript
    # (or copy its binary attachments) on each streamed token.
    if isinstance(value, dict):
        return sys.getsizeof(value) + sum(_native_detail_size(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return sys.getsizeof(value) + sum(_native_detail_size(v) for v in value)
    return sys.getsizeof(value)


class CodexAppServerClient:
    def __init__(self, event_callback: EventCallback | None = None) -> None:
        self.executable = find_codex_executable()
        self.event_callback = event_callback
        self.process: asyncio.subprocess.Process | None = None
        self.reader_task: asyncio.Task[None] | None = None
        self.stderr_task: asyncio.Task[None] | None = None
        self.pending: dict[int, asyncio.Future[JsonObject]] = {}
        self.next_id = 1
        self.start_lock = asyncio.Lock()
        self.thread_locks: dict[str, asyncio.Lock] = {}
        self.thread_status: dict[str, str] = {}
        self.thread_metadata: dict[str, JsonObject] = {}
        # Threads resumed by this one long-running App Server can be read from
        # the native in-memory event source. Desktop-owned threads stay on the
        # read-only rollout path to avoid stealing their writer.
        self.subscribed_threads: set[str] = set()
        self.owned_threads: set[str] = set()
        self.writer_operation_lock = asyncio.Lock()
        self.approval_requests: dict[str, tuple[int | str, str, JsonObject]] = {}
        self.approval_details: dict[str, tuple[str, JsonObject]] = {}
        self.approval_epoch = secrets.token_hex(8)
        self.approval_revision = 0
        self.catalog_cache: dict[str, tuple[float, JsonObject]] = {}
        self.native_details: dict[str, JsonObject] = {}
        self._idle_native_sizes: OrderedDict[str, int] = OrderedDict()
        self._idle_native_bytes = 0
        self.native_cache_pins: Callable[[], set[str]] = set
        self.native_versions: dict[str, int] = {}
        # The protocol reader runs ahead of the asynchronous event consumer.
        # Keep its current turn separate from the projected timeline.
        self._wire_turns: dict[str, str] = {}
        self._wire_finished: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._finished_turns: OrderedDict[tuple[str, str], str] = OrderedDict()
        # Read receipts prevent delayed starts, but unlike a wire receipt
        # must not consume the actual completion callback or its notification.
        self._read_finished: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._finished_items: OrderedDict[tuple[str, str, str], None] = OrderedDict()
        self.state_db_listing_supported = True
        self.turn_paging_supported = True
        self.initialized_process: asyncio.subprocess.Process | None = None
        self.writer_state_uncertain = False
        self.fast_list_retry_at = 0.0
        self.list_recovery_retry_at = 0.0
        self.list_recovery_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self.process and self.process is self.initialized_process and self.process.returncode is None:
            return
        async with self.start_lock:
            if self.process and self.process is self.initialized_process and self.process.returncode is None:
                return
            if self.process is not None:
                if self.process.returncode is None:
                    raise TimeoutError("Codex App Server did not finish initialization")
                await self._stop_process()
            flags = 0x08000000 if os.name == "nt" else 0
            self.approval_epoch = secrets.token_hex(8)
            self.approval_revision = 0
            for attempt in range(2):
                # Desktop updates replace the versioned bin directory. Resolve
                # at every new process launch, without disrupting a live server.
                self.executable = find_codex_executable()
                if self.executable is None:
                    raise RuntimeError("未找到 Codex 桌面端，请先安装或启动 Codex")
                try:
                    self.process = await asyncio.create_subprocess_exec(
                        str(self.executable), "app-server",
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                        creationflags=flags,
                        limit=32 * 1024 * 1024,
                    )
                    break
                except FileNotFoundError:
                    if attempt:
                        raise RuntimeError("Codex 程序正在更新，请稍后重试") from None
            self.reader_task = asyncio.create_task(self._reader_loop())
            self.stderr_task = asyncio.create_task(self._drain_stderr())
            await self.request("initialize", {
                "clientInfo": {"name": "starly", "title": "Starly", "version": "2.1.0"},
                "capabilities": {"experimentalApi": True},
            })
            await self._write({"method": "initialized", "params": {}})
            self.initialized_process = self.process

    async def stop(self) -> None:
        # Reads may ask start() for a fresh process during idle handoff. Finish
        # closing the old transport before a new reader/child can be installed.
        async with self.start_lock:
            await self._stop_process()

    async def _stop_process(self) -> None:
        process = self.process
        self.process = None
        self.initialized_process = None
        tasks = [task for task in (self.reader_task, self.stderr_task) if task]
        self.reader_task = None
        self.stderr_task = None
        if process and process.returncode is None:
            # EOF lets Codex flush its history, release writer handles and close
            # its MCP children. terminate() alone can orphan those subprocesses.
            if process.stdin:
                process.stdin.close()
            try:
                await asyncio.wait_for(process.wait(), timeout=4)
            except asyncio.TimeoutError:
                if os.name == "nt":
                    await asyncio.to_thread(subprocess.run, [
                        "taskkill", "/PID", str(process.pid), "/T", "/F"],
                        capture_output=True, creationflags=0x08000000, timeout=10)
                if process.returncode is None:
                    process.kill()
                await process.wait()
        current_task = asyncio.current_task()
        wait_tasks: list[asyncio.Task[None]] = []
        for task in tasks:
            if task is not current_task:
                task.cancel()
                wait_tasks.append(task)
        if wait_tasks:
            await asyncio.gather(*wait_tasks, return_exceptions=True)
        restart_error = RuntimeError("Codex 服务正在重新连接")
        for future in list(self.pending.values()):
            if not future.done():
                future.set_exception(restart_error)
        self.pending.clear()
        self.approval_requests.clear()
        self.approval_details.clear()
        self.approval_revision += 1
        self.subscribed_threads.clear()
        self.owned_threads.clear()
        self.writer_state_uncertain = False
        self.native_details.clear()
        self._idle_native_sizes.clear()
        self._idle_native_bytes = 0
        self.native_versions.clear()
        self._wire_turns.clear()
        self._wire_finished.clear()
        self._finished_turns.clear()
        self._read_finished.clear()
        self._finished_items.clear()

    async def request(self, method: str, params: JsonObject | None = None,
                      timeout: float = 15) -> JsonObject:
        if method != "initialize":
            await self.start()
        request_id = self.next_id
        self.next_id += 1
        future = asyncio.get_running_loop().create_future()
        self.pending[request_id] = future
        try:
            await self._write({"id": request_id, "method": method, "params": params or {}})
            return await asyncio.wait_for(future, timeout=timeout)
        except (TimeoutError, OSError, asyncio.CancelledError):
            if method in APP_SERVER_WRITER_METHODS:
                self.writer_state_uncertain = True
            raise
        finally:
            self.pending.pop(request_id, None)

    async def change_goal(self, thread_id: str, action: str, *,
                          expected_goal_id: str = "", expected_objective: str = "",
                          objective: str = "", token_budget: object = None) -> JsonObject:
        """Apply an explicit phone user action via Codex, never edit its SQLite DB.

        Do not resume a desktop-owned thread or start a model turn here. Pausing
        the goal stops future continuation; interrupting a turn is separate.
        """
        if not THREAD_ID_PATTERN.fullmatch(thread_id) or action not in ("pause", "resume", "edit"):
            raise ValueError("目标操作参数无效")
        if not expected_goal_id or not expected_objective:
            raise ValueError("请先刷新目标，再进行操作")
        if action == "edit":
            objective = objective.strip()
            if not objective or len(objective) > 4000:
                raise ValueError("目标内容应为 1～4000 个字符")
            if token_budget is not None and (type(token_budget) is not int or
                    token_budget <= 0 or token_budget > 10**12):
                raise ValueError("Token 预算应为正整数，或留空表示不限")
        lock = self.thread_locks.setdefault(f"goal:{thread_id}", asyncio.Lock())
        async with self.writer_operation_lock, lock:
            response = await self.request("thread/goal/get", {"threadId": thread_id})
            current = response.get("goal")
            if not isinstance(current, dict):
                raise ValueError("该目标已被清除，请刷新任务")
            durable = read_thread_goal(thread_id)
            goal_id = str(durable.get("goalId") or thread_id)
            if goal_id != expected_goal_id or current.get("objective") != expected_objective:
                raise ValueError("电脑端目标已修改，请刷新后再操作")
            status = str(current.get("status", ""))
            params: JsonObject = {"threadId": thread_id, "origin": "user"}
            if action == "pause":
                if status == "paused":
                    return self._normalize_api_goal(current, goal_id, durable)
                if status != "active":
                    raise ValueError("目标当前不是进行中，请刷新后再操作")
                params["status"] = "paused"
            elif action == "resume":
                if status == "active":
                    return self._normalize_api_goal(current, goal_id, durable)
                if status not in ("paused", "blocked", "usageLimited", "budgetLimited"):
                    raise ValueError("已完成的目标不能直接继续，请先修改为新目标")
                params["status"] = "active"
            else:
                params.update(objective=objective, tokenBudget=token_budget)
                # Replacing a terminal objective is a new goal. Leave it paused
                # until the user explicitly chooses Continue.
                params["status"] = status if status in ("active", "paused", "blocked") else "paused"
            result = await self.request("thread/goal/set", params)
            goal = result.get("goal")
            if not isinstance(goal, dict):
                raise RuntimeError("Codex 未返回目标操作结果，请刷新确认")
            durable = read_thread_goal(thread_id)
            return self._normalize_api_goal(goal, str(durable.get("goalId") or goal_id), durable)

    @staticmethod
    def _normalize_api_goal(goal: JsonObject, goal_id: str,
                            durable: JsonObject | None = None) -> JsonObject:
        value = dict(goal)
        value["goalId"] = goal_id
        value["status"] = {"usageLimited": "usage_limited", "budgetLimited": "budget_limited"}.get(
            str(goal.get("status", "")), str(goal.get("status", "")))
        value["tokenBudget"] = goal.get("tokenBudget") or 0
        # The RPC uses seconds; the phone/durable goal store use milliseconds.
        for key in ("createdAt", "updatedAt"):
            stamp = int(goal.get(key, 0) or 0)
            value[key] = stamp * 1000 if stamp < 10**11 else stamp
        if durable and durable.get("objective") == value.get("objective") and \
                durable.get("status") == value.get("status"):
            value.update(durable)
        return value

    async def _list_threads(self, archived: bool) -> JsonObject:
        data: list[JsonObject] = []
        cursor = ""
        seen: set[str] = set()
        for _ in range(100):
            params: JsonObject = {"limit": SNAPSHOT_THREAD_LIMIT, "archived": archived,
                                  "sortKey": "updated_at", "sortDirection": "desc",
                                  "sourceKinds": ["cli", "vscode", "appServer", "unknown"]}
            if cursor:
                params["cursor"] = cursor
            if self.state_db_listing_supported:
                params["useStateDbOnly"] = True
            try:
                response = await self.request("thread/list", params)
            except RuntimeError as error:
                if self.state_db_listing_supported and any(value in str(error).lower()
                        for value in ("usestate", "unknown field", "invalid params")):
                    self.state_db_listing_supported = False
                    params.pop("useStateDbOnly", None)
                    params.pop("sourceKinds", None)
                    response = await self.request("thread/list", params)
                else:
                    raise
            page = response.get("data") if isinstance(response, dict) else None
            if not isinstance(page, list):
                raise ValueError("Invalid task list response")
            for item in page:
                if (not isinstance(item, dict) or not isinstance(item.get("id"), str)
                        or not item["id"].strip()):
                    raise ValueError("Invalid task list row")
                if not isinstance(item.get("updatedAt", 0), (int, float, str, type(None))):
                    raise ValueError("Invalid task list timestamp")
                data.append(item)
            next_cursor = str(response.get("nextCursor") or "")
            if not next_cursor:
                break
            if next_cursor in seen:
                raise RuntimeError("Codex task pagination repeated its cursor")
            seen.add(next_cursor)
            cursor = next_cursor
        else:
            raise RuntimeError("Codex task pagination exceeded its bounded limit")
        return {"data": list({str(item.get("id", "")): item for item in data}.values())}

    async def refresh_catalog(self) -> JsonObject:
        if time.monotonic() < self.fast_list_retry_at:
            return {**self._cached_catalog(), "section": "catalog"}
        endpoints = (("account/rateLimits/read", 60), ("account/usage/read", 60),
                     ("model/list", 300))
        warnings: list[str] = []
        async def refresh(method: str, ttl: int) -> None:
            cached = self.catalog_cache.get(method)
            if cached and time.monotonic() - cached[0] < ttl:
                return
            try:
                params = {"limit": 50, "includeHidden": False} if method == "model/list" else {}
                response = await self.request(method, params)
                self.catalog_cache[method] = (time.monotonic(), response)
            except Exception as error:
                warnings.append(snapshot_error_message(error, "模型或额度"))
        await asyncio.gather(*(refresh(method, ttl) for method, ttl in endpoints))
        result = self._cached_catalog()
        result["section"] = "catalog"
        result["warning"] = "；".join(warnings)
        return result

    def _cached_catalog(self) -> JsonObject:
        sources = [self.catalog_cache.get(method, (0.0, {}))[1] for method in
                   ("account/rateLimits/read", "account/usage/read", "model/list")]
        return normalize_snapshot(sources[0], sources[1], {"data": []}, sources[2])

    async def fast_snapshot(self, include_archived: bool = False) -> JsonObject:
        if time.monotonic() >= self.fast_list_retry_at:
            try:
                return await asyncio.wait_for(
                    self._fast_app_server_snapshot(include_archived), timeout=FAST_LIST_TIMEOUT_SECONDS)
            except TimeoutError:
                self.fast_list_retry_at = time.monotonic() + FAST_LIST_RETRY_SECONDS
            except (OSError, ValueError, RuntimeError, TypeError, OverflowError):
                return await self._local_task_snapshot(include_archived, "任务列表暂时无法读取")
        local = await self._local_task_snapshot(include_archived, "任务列表读取超时，请稍后重试")
        self._schedule_list_recovery()
        return local

    async def _fast_app_server_snapshot(self, include_archived: bool) -> JsonObject:
        results = await asyncio.gather(self._list_threads(False), self._list_threads(True)) \
            if include_archived else (await self._list_threads(False),)
        data = list(results[0]["data"])
        if include_archived:
            known = {str(item.get("id", "")) for item in data}
            data.extend({**item, "archived": True} for item in results[1]["data"]
                        if str(item.get("id", "")) not in known)
        return self._make_fast_snapshot({"data": data}, "app-server")

    async def _local_task_snapshot(self, include_archived: bool, error: str) -> JsonObject:
        try:
            catalog = await asyncio.to_thread(read_local_task_list, include_archived)
            return self._make_fast_snapshot(catalog, "local-db")
        except (OSError, sqlite3.Error, ValueError, TypeError):
            return {"available": False, "error": error, "quota": {}, "threads": []}

    def _make_fast_snapshot(self, catalog: JsonObject, source: str) -> JsonObject:
        rate, usage, models = (self.catalog_cache.get(method, (0, {}))[1] for method in
                               ("account/rateLimits/read", "account/usage/read", "model/list"))
        result = normalize_snapshot(rate, usage, catalog, models)
        result["listSource"] = source
        for task in result["threads"]:
            thread_id = str(task["id"])
            previous = self.thread_metadata.get(thread_id, {})
            previous_time = int(previous.get("updatedAt", 0) or 0)
            listed_time = task["updatedAt"]
            if source == "local-db":
                task.update(statusSource="local-db", statusObservedAt=0)
                if previous_time >= listed_time:
                    task.update({key: previous[key] for key in
                                 ("status", "statusSource", "statusObservedAt", "statusEvent")
                                 if key in previous})
            elif thread_id in self.thread_status:
                task["status"] = self.thread_status[thread_id]
            # A rollout can complete while thread/list or the DB read is in
            # flight. Do not label older text with that newer live revision.
            # Archive membership and same-second renames still come from the list.
            if previous_time > listed_time and previous.get("statusSource") == "local-history":
                task["updatedAt"] = previous_time
                for key in ("title", "preview"):
                    if previous.get(key):
                        task[key] = previous[key]
            if (previous_time >= listed_time and previous.get("statusSource") == "local-history"
                    and previous.get("status") == task.get("status")):
                task.update({key: previous[key] for key in
                             ("statusSource", "statusObservedAt", "statusEvent") if key in previous})
            self.thread_metadata[thread_id] = dict(task)
        return result

    def _schedule_list_recovery(self) -> None:
        if time.monotonic() < self.list_recovery_retry_at or (
                self.list_recovery_task and not self.list_recovery_task.done()):
            return
        self.list_recovery_task = asyncio.create_task(self._recover_list_reader())

    async def _recover_list_reader(self) -> None:
        if self.writer_operation_lock.locked():
            return
        async with self.writer_operation_lock:
            if self.owned_threads or self.pending or self.approval_requests or self.writer_state_uncertain:
                return
            self.list_recovery_retry_at = time.monotonic() + LIST_RECOVERY_INTERVAL_SECONDS
            try:
                await self.stop()
                await asyncio.wait_for(self._list_threads(False), timeout=FAST_LIST_TIMEOUT_SECONDS)
            except (TimeoutError, OSError, RuntimeError, ValueError):
                return
            self.fast_list_retry_at = 0.0
        if self.event_callback:
            await self.event_callback("codex/listReaderRecovered", {})

    async def wait_for_list_recovery(self) -> None:
        if self.list_recovery_task is not None:
            await asyncio.gather(self.list_recovery_task, return_exceptions=True)
            self.list_recovery_task = None

    async def snapshot(self, include_archived: bool = False, list_only: bool = False) -> JsonObject:
        last_error: Exception | None = None
        for attempt in range(2):
            try:
                requests = [
                    asyncio.sleep(0, result=self.catalog_cache.get("account/rateLimits/read", (0, {}))[1])
                        if list_only else self.request("account/rateLimits/read"),
                    asyncio.sleep(0, result=self.catalog_cache.get("account/usage/read", (0, {}))[1])
                        if list_only else self.request("account/usage/read"),
                    self._list_threads(False),
                    asyncio.sleep(0, result=self.catalog_cache.get("model/list", (0, {}))[1])
                        if list_only else self.request("model/list", {"limit": 50, "includeHidden": False}),
                ]
                if include_archived:
                    requests.append(self._list_threads(True))
                # Quota/model endpoints may fail independently (expired usage
                # credentials, unsupported API, etc.). They must not erase a
                # successfully read task list or restart a healthy App Server.
                responses = await asyncio.gather(*requests, return_exceptions=True)
                for index in ([2, 4] if include_archived else [2]):
                    result = responses[index]
                    if isinstance(result, BaseException):
                        raise result
                    if not isinstance(result, dict) or not isinstance(result.get("data"), list):
                        raise ValueError("Invalid task list response")
                warnings: list[str] = []
                for index, section in ((0, "订阅额度"), (1, "订阅用量"), (3, "模型列表")):
                    result = responses[index]
                    if isinstance(result, BaseException):
                        warnings.append(snapshot_error_message(result, section))
                        responses[index] = {}
                rate, usage, threads, models = responses[:4]
                snapshot = normalize_snapshot(rate, usage, threads, models)
                snapshot["warning"] = "；".join(warnings)
                for thread in snapshot["threads"]:
                    thread["archived"] = False
                if include_archived and len(responses) > 4:
                    archived_snapshot = normalize_snapshot({}, {}, responses[4])
                    for thread in archived_snapshot["threads"]:
                        thread["archived"] = True
                    known_ids = {str(thread.get("id", "")) for thread in snapshot["threads"]}
                    snapshot["threads"].extend(
                        thread for thread in archived_snapshot["threads"]
                        if str(thread.get("id", "")) not in known_ids)
                for thread in snapshot["threads"]:
                    thread_id = str(thread.get("id", ""))
                    if thread_id:
                        self.thread_metadata[thread_id] = dict(thread)
                if not list_only:
                    await self._reconcile_snapshot_thread_statuses(snapshot["threads"])
                for thread in snapshot["threads"]:
                    thread_id = str(thread.get("id", ""))
                    if thread_id in self.thread_status:
                        thread["status"] = self.thread_status[thread_id]
                return snapshot
            except Exception as error:
                last_error = error
                has_active_turn = any(status == "active" for status in self.thread_status.values())
                if attempt == 0 and not has_active_turn and not self.owned_threads and not self.writer_state_uncertain:
                    await self.stop()
                    await asyncio.sleep(0.2)
                    continue
                break
        error_text = snapshot_error_message(last_error or RuntimeError(), "任务列表")
        return {"available": False, "error": error_text, "quota": {}, "threads": []}

    async def _reconcile_snapshot_thread_statuses(
            self, threads: list[JsonObject]) -> None:
        """Resolve unknown/stale list states from the append-only rollout."""
        candidates: list[tuple[JsonObject, str]] = []
        for index, thread in enumerate(threads):
            thread_id = str(thread.get("id", ""))
            if not thread_id:
                continue
            if self._wire_turns.get(thread_id):
                # A list row has no turn identity. Only the live stream or
                # a matching detail read may retire an observed writer.
                continue
            listed_status = str(thread.get("status", "notLoaded"))
            if listed_status in ("idle", "systemError", "interrupted"):
                # A terminal app-server list result is already authoritative
                # and must replace an old phone/bridge-side active cache.
                self.thread_status[thread_id] = listed_status
            elif listed_status == "active" or \
                    self.thread_status.get(thread_id) == "active" or \
                    (listed_status == "notLoaded" and
                     index < SNAPSHOT_STATUS_RECONCILE_LIMIT):
                candidates.append((thread, thread_id))
            elif listed_status == "notLoaded":
                # Older unloaded history is idle for list rendering. Its exact
                # terminal state is recovered on demand when the user opens it.
                self.thread_status.setdefault(thread_id, "idle")
        if not candidates:
            return
        # Legacy snapshot callers need only lifecycle transitions, not images
        # or the conversation for every candidate on the first screen.
        details = await asyncio.gather(*(
            asyncio.to_thread(read_rollout_state, thread_id, self.thread_metadata.get(thread_id))
            for _, thread_id in candidates
        ))
        for (thread, thread_id), detail in zip(candidates, details):
            if detail is None or self._wire_turns.get(thread_id):
                continue
            persisted_status = str(detail.get("status", "notLoaded"))
            persisted_updated_at = int(detail.get("updatedAt", 0) or 0)
            listed_updated_at = int(thread.get("updatedAt", 0) or 0)
            # A previous rollout can still exist for a brand-new turn for a
            # brief moment. Only accept history at least as recent as the list
            # entry. This also resolves notLoaded after a Bridge restart, when
            # no in-memory active cache exists to trigger the old reconciliation.
            if persisted_status != "notLoaded" and persisted_updated_at >= listed_updated_at:
                self.thread_status[thread_id] = persisted_status

    async def thread_detail(self, thread_id: str, before_message_id: str = "",
                            limit: int = LOCAL_DETAIL_MESSAGE_LIMIT,
                            *, text_history: bool = False,
                            local_preview: asyncio.Future | None = None) -> JsonObject:
        source, separator, cursor_id = before_message_id.partition(":")
        if separator and source in ("rollout", "native"):
            before_message_id = cursor_id
        else:
            source = ""
        async def local_page():
            # Include the wait for an executor slot; history/page times the
            # actual disk reader independently once a worker starts.
            with performance.measure("thread/local"):
                page = await asyncio.to_thread(read_rollout_thread_detail, thread_id,
                                               self.thread_metadata.get(thread_id),
                                               before_message_id, limit, text_history=text_history)
            if local_preview is not None and not local_preview.done():
                local_preview.set_result(page)
            return page

        if thread_id in self.subscribed_threads and not before_message_id:
            # Both sources are read-only. A slow app server must not delay the
            # start of local I/O; failed native reads reuse the same local page.
            async def native_page():
                with performance.measure("thread/native"):
                    return await self.native_thread_detail(
                        thread_id, before_message_id, limit,
                        **({"text_history": True} if text_history else {}))

            native, local = await asyncio.gather(native_page(), local_page(), return_exceptions=True)
            if isinstance(native, asyncio.CancelledError) or isinstance(local, asyncio.CancelledError):
                raise asyncio.CancelledError
            if isinstance(native, Exception):
                # Process reconnects and App Server upgrades may temporarily
                # lose the subscription. Durable rollout history remains the
                # safe recovery source and never resumes a desktop writer.
                if not isinstance(native, TimeoutError):
                    self.subscribed_threads.discard(thread_id)
                if isinstance(local, BaseException):
                    raise local
                local_detail = local
                if isinstance(native, TimeoutError) and local_detail is None:
                    # Don't repeat the same slow read. The public live window
                    # can still be useful until the next scheduled refresh.
                    cached = self.cached_native_detail(thread_id)
                    if not cached or not cached.get("messages"):
                        raise native
                    page = self._page_thread_detail(cached, "", limit, text_history=text_history)
                    if cached.get("hasMoreBefore") and page["messages"]:
                        page.update(hasMoreBefore=True, historyCursor=f"native:{page['messages'][0]['id']}")
                    page.update(statusSource="app-server", statusObservedAt=int(time.time()))
                    return page
            else:
                if isinstance(local, (OSError, UnicodeError, ValueError)):
                    local = None
                elif isinstance(local, BaseException):
                    raise local
                with performance.measure("thread/merge"):
                    merged = self._merge_native_timeline(native, local)
                    if text_history and local is not None and local.get("messages"):
                        merged = self._page_recent_merged_thread(merged, local, limit, native)
                merged.update(statusSource="app-server", statusObservedAt=int(time.time()))
                return merged
        else:
            local_detail = None if source == "native" else await local_page()
        if local_detail is not None and not local_detail.get("historyCursorStale"):
            # The desktop writes task_started/task_complete to the rollout even
            # when the bridge-owned app-server does not receive that task's
            # notifications. Treat the newest persisted event as authoritative;
            # otherwise an old in-memory "active" value can keep a completed
            # desktop task running forever on the phone.
            if not before_message_id:
                live = self.native_details.get(thread_id)
                ended = self.reconcile_rollout_end(thread_id, local_detail)
                current = self._wire_turns.get(thread_id)
                if ended:
                    local_detail = {**local_detail, "status": ended, "activeTurnId": ""}
                    final_id = local_detail["completedTurnId"]
                    if live and live.get("completedTurnId") == final_id:
                        tail = {**local_detail, "messages": [
                            row for row in live["messages"] if row.get("turnId") == final_id]}
                        disk_page = local_detail
                        local_detail = self._merge_native_timeline(tail, disk_page)
                        if text_history and disk_page.get("messages"):
                            local_detail = self._page_recent_merged_thread(local_detail, disk_page, limit, tail)
                    self._finish_turn_rows(local_detail, final_id, ended)
                elif current:
                    # A timeout can leave the log one turn behind the socket.
                    # Preserve the stream and the disk paging namespace.
                    tail = {**local_detail, "messages": [], "status": "active",
                            "activeTurnId": current, "completedTurnId": "", "rolloutEvent": ""}
                    if live:
                        tail["messages"] = [row for row in live["messages"] if row.get("turnId") == current]
                        tail["updatedAt"] = max(int(live.get("updatedAt") or 0),
                                                int(local_detail.get("updatedAt") or 0))
                    disk_page = local_detail
                    local_detail = self._merge_native_timeline(tail, disk_page)
                    if text_history and disk_page.get("messages"):
                        local_detail = self._page_recent_merged_thread(local_detail, disk_page, limit, tail)
                self.thread_status[thread_id] = str(local_detail.get("status", "idle"))
            elif (source == "rollout" and text_history and thread_id in self.subscribed_threads
                  and local_detail.get("messages") and not local_detail.get("hasMoreBefore")):
                await self._link_native_prefix(thread_id, local_detail, before_message_id)
            local_detail.update(statusSource="local-history", statusObservedAt=int(time.time()))
            return local_detail
        if source == "rollout" and before_message_id:
            return local_detail or {"id": thread_id, "messages": [], "hasMoreBefore": False,
                                    "historyCursorStale": True, "updateMode": "older"}
        version = self.native_versions.get(thread_id, 0)
        response = await self.request("thread/read", {"threadId": thread_id, "includeTurns": True})
        normalized = await self._normalize_read(
            thread_id, response.get("thread"), before_message_id, limit, text_history)
        if before_message_id:
            detail = normalized
        else:
            normalized = self._reconcile_native_read(thread_id, normalized, version, response["thread"])
            self._remember_native_detail(normalized)
            detail = self._page_thread_detail(normalized, "", limit, text_history=text_history)
        detail.update(statusSource="app-server", statusObservedAt=int(time.time()))
        return detail

    async def _normalize_read(self, thread_id: str, thread: object, before: str = "",
                              limit: int = LOCAL_DETAIL_MESSAGE_LIMIT, text_history: bool = False) -> JsonObject:
        if not isinstance(thread, dict) or thread.get("id") != thread_id:
            raise RuntimeError("Codex 没有返回对应的任务详情")
        turns = thread.get("turns")
        # Normalizing thousands of items (including markdown and attachments)
        # must not block socket reads. Only commit live state on the event loop.
        large = isinstance(turns, list) and (len(turns) >= 64 or sum(
                len(t["items"]) for t in turns if isinstance(t, dict)
                and isinstance(t.get("items"), list)) >= 128)

        def read() -> JsonObject:
            if large and before:
                page = self._older_native_window(thread, before, limit, text_history)
                if page is not None:
                    return page
            detail = self._normalize_thread_detail(thread, cache=False)
            if before:
                return self._page_thread_detail(detail, before, limit, text_history=text_history)
            return detail

        return await asyncio.to_thread(read) if large else read()

    def _older_native_window(self, thread: JsonObject, before: str, limit: int,
                             text_history: bool) -> JsonObject | None:
        """For a real item cursor, decode only its predecessors and one lookahead."""
        turns = thread["turns"]
        # Synthesized IDs depend on normalized content. Preserve the exact
        # full-scan semantics for those and unknown formats.
        if not turns or not isinstance(turns[-1], dict) or re.fullmatch(r"[0-9a-f]{24}", before):
            return None
        activity_cursor = before.startswith("activity-item-")
        owner = None
        for i, turn in enumerate(turns):
            if not isinstance(turn, dict) or not isinstance(turn.get("items"), list):
                continue
            for j, item in enumerate(turn["items"]):
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                raw_id = str(item["id"])
                if raw_id.strip() == before or (activity_cursor and _native_activity_id(raw_id) == before):
                    anchor = next(self._native_turn_rows(thread["id"], turn, [item]), None)
                    if not anchor or anchor["id"] != before:
                        return None
                    owner = (i, j)
                    break
            if owner is not None:
                break
        if owner is None:
            return None
        turn_index, item_index = owner
        # Metadata still comes from the newest turn, not the cursor's turn.
        detail = self._normalize_thread_detail(
            {**thread, "turns": [{**turns[-1], "items": []}]}, cache=False)
        size = max(1, min(int(limit or LOCAL_DETAIL_MESSAGE_LIMIT), 100))
        window = _TextHistoryWindow(size) if text_history else None
        rows = []
        for i in range(turn_index, -1, -1):
            turn = turns[i]
            if not isinstance(turn, dict) or not isinstance(turn.get("items"), list):
                continue
            items = turn["items"]
            end = item_index if i == turn_index else len(items)
            segment = (items[j] for j in range(end - 1, -1, -1))
            for row in self._native_turn_rows(thread["id"], turn, segment):
                full = window.accept(row) is False if window else len(rows) >= size
                if full:
                    rows.reverse()
                    detail.update(messages=rows, hasMoreBefore=True,
                                  historyCursor=f"native:{rows[0]['id']}", historyCursorStale=False,
                                  updateMode="older")
                    return detail
                rows.append(row)
        detail.update(messages=list(reversed(rows)), hasMoreBefore=False, historyCursor="",
                      historyCursorStale=False, updateMode="older")
        return detail

    async def _link_native_prefix(self, thread_id: str, local: JsonObject, boundary: str = "") -> None:
        """The last disk page need not be the beginning of the conversation."""
        keys = {key for row in local["messages"] for key in
                (row["id"], *row.get("aliases", [])) if key}
        # The last disk page can consist entirely of disk-only rows. Its
        # exclusive boundary is still a valid join to the native prefix.
        if boundary:
            keys.add(boundary)
        head = local["messages"][0]
        head_keys = {head["id"], *head.get("aliases", [])}
        detail = self.native_details.get(thread_id)
        if detail:
            # A log-only command can precede the first common row. A truncated
            # native window cannot prove the earliest match unless it owns the head.
            candidates = head_keys if detail.get("hasMoreBefore") else keys
            for index, row in enumerate(detail.get("messages", [])):
                if row.get("id") in candidates or candidates.intersection(row.get("aliases", [])):
                    if index or detail.get("hasMoreBefore"):
                        local.update(hasMoreBefore=True, historyCursor=f"native:{row['id']}")
                    return
            if not detail.get("hasMoreBefore"):
                return
        # A local preview can be paged before the first native window exists.
        # Never install this read as live state or acquire a writer.
        try:
            result = await self.request(
                "thread/read", {"threadId": thread_id, "includeTurns": True}, timeout=4)
            thread = result.get("thread")
            if not isinstance(thread, dict) or thread.get("id") != thread_id:
                return
            anchor = await asyncio.to_thread(self._native_prefix_anchor, thread, keys)
            if anchor:
                local.update(hasMoreBefore=True, historyCursor=f"native:{anchor}")
        except (RuntimeError, OSError, ValueError, asyncio.TimeoutError):
            return  # Keep a valid disk page even when the optional lookup fails.

    def _native_prefix_anchor(self, thread: JsonObject, keys: set[str]) -> str:
        earlier = False
        activities = any(key.startswith("activity-item-") for key in keys)
        for turn in thread.get("turns") or []:
            if not isinstance(turn, dict) or not isinstance(turn.get("items"), list):
                continue
            for item in turn["items"]:
                if not isinstance(item, dict):
                    continue
                raw_id = str(item.get("id") or "").strip()
                if earlier and raw_id and raw_id not in keys:
                    # Most rows have a stable native ID. Do not expand markdown,
                    # local files or public command details for unrelated rows.
                    if not activities or item.get("type") in ("userMessage", "agentMessage", "imageGeneration"):
                        continue
                    if _native_activity_id(str(item["id"])) not in keys:
                        continue
                row = next(self._native_turn_rows(thread["id"], turn, [item]), None)
                if row:
                    if row["id"] in keys:
                        return row["id"] if earlier else ""
                    earlier = True
        return ""

    @staticmethod
    def _update_timeline_item(existing: JsonObject, message: JsonObject) -> None:
        """An in-flight snapshot can be older than a delta for the very same item."""
        if existing.get("turnId") and message.get("turnId") and existing["turnId"] != message["turnId"]:
            return
        if not existing.get("turnId") and message.get("turnId"):
            existing["turnId"] = message["turnId"]
        prior = existing.get("turnState")
        state = message.get("turnState")
        if state and (not existing.get("turnState") or
                      (existing["turnState"] == "active" and state in ("completed", "interrupted", "failed"))):
            existing["turnState"] = state
        if existing.get("role") == message.get("role") == "assistant":
            phase = message.get("phase")
            if phase and not existing.get("phase"):
                existing["phase"] = phase
            current, live = existing.get("text"), message.get("text")
            # The persisted/read body wins a tie between two terminal rows:
            # a completed event can stamp the last draft before the final read.
            # In either order a known terminal body beats its longer draft.
            terminal = ("completed", "failed", "interrupted")
            if ((message.get("id") == existing.get("id") or message.get("id") in existing.get("aliases", ())
                 or existing.get("id") in message.get("aliases", ())) and
                    isinstance(live, str) and live and isinstance(current, str) and live != current and
                    (not current or prior not in terminal) and
                    (live.startswith(current) or (prior == "active" and state in terminal and current.startswith(live))) and
                    (not phase or phase == existing.get("phase")) and
                    message.get("images", []) == existing.get("images", []) and
                    message.get("resources", []) == existing.get("resources", [])):
                existing["text"] = live
        if (message.get("activityDetailVersion") and existing.get("turnId") == message.get("turnId")
                and existing.get("id") == message.get("id")):
            existing["activityDetailVersion"] = message["activityDetailVersion"]
        if (existing.get("role") == "activity" and existing.get("activityStatus") == "running" and
                message.get("activityStatus") not in (None, "running")):
            existing.update({key: message[key] for key in ("text", "activityStatus", "activityDetail")
                             if key in message})

    @staticmethod
    def _merge_native_timeline(native: JsonObject, local: JsonObject | None) -> JsonObject:
        """Keep native live status while recovering persisted inline tool events."""
        if local is None or not local.get("messages"):
            return native
        persisted = [dict(m) for m in local.get("messages", []) if isinstance(m, dict)]
        if not persisted:
            return native
        # A truncated or freshly rebuilt rollout can end before the native
        # history does. The timestamp cut is valid only for a paged prefix.
        messages = CodexAppServerClient._weave_timeline(
            native.get("messages", []), persisted, include_prefix=local.get("hasMoreBefore") is False)
        cursor_source = local if local.get("hasMoreBefore") else native
        return {**native, "messages": messages, "timelineVersion": TIMELINE_VERSION,
                "hasMoreBefore": bool(cursor_source.get("hasMoreBefore")),
                "historyCursor": cursor_source.get("historyCursor", ""),
                "mergedHistory": len(messages) > len(local["messages"]), "updateMode": "latest"}

    @staticmethod
    def _weave_timeline(native: list[JsonObject], persisted: list[JsonObject], *,
                        include_prefix: bool = False) -> list[JsonObject]:
        # The native view frequently timestamps *every* command at turn start.
        # Buffer each missing run up to the next shared item, then weave once.
        # Timestamps are only a fallback for the tail, never a reason to move a
        # new command before a shared predecessor.
        by_id = {str(row["id"]): row for row in persisted if row.get("id")}
        # Aligned pages are common. No alias expansion, placement index or
        # fuzzy matching is necessary; live phases and terminal states still win.
        if all(isinstance(row, dict) and str(row.get("id", "")) in by_id and not row.get("aliases") for row in native):
            for message in native:
                existing = by_id[str(message["id"])]
                if existing != message:
                    CodexAppServerClient._update_timeline_item(existing, message)
            return persisted
        positions = {id(row): i for i, row in enumerate(persisted)}
        for row in persisted:
            for alias in row.get("aliases", []):
                if alias:
                    by_id.setdefault(str(alias), row)
        first_time = int(persisted[0].get("timestamp", 0) or 0)
        text_index: dict[tuple[str, str, str | None], list[JsonObject]] | None = None
        before: dict[int, list[JsonObject]] = {}
        pending: list[JsonObject] = []
        left = 0
        matched: set[int] = set()
        for message in native:
            if not isinstance(message, dict) or not message.get("id"):
                continue
            identity = str(message["id"])
            aliases = message.get("aliases", [])
            existing = by_id.get(identity)
            if existing is None:
                existing = next((by_id[str(key)] for key in aliases if str(key) in by_id), None)
            if existing is None and message.get("role") in ("user", "assistant"):
                at = int(message.get("timestamp", 0) or 0)
                if at > 0:
                    if text_index is None:
                        text_index = {}
                        for row in persisted:
                            if row.get("role") in ("user", "assistant"):
                                key = (row["role"], row.get("text", ""), row.get("turnId"))
                                text_index.setdefault(key, []).append(row)
                    # Repeated short prompts are common. A different turn can
                    # never be a match; stop as soon as a second candidate
                    # makes the fallback ambiguous, even within a single turn.
                    candidates = text_index.get((message["role"], message.get("text", ""), message.get("turnId")), ())
                    for candidate in candidates:
                        if (id(candidate) in matched or
                                abs(int(candidate.get("timestamp", 0) or 0) - at) > 2 or
                                candidate.get("images", []) != message.get("images", []) or
                                candidate.get("resources", []) != message.get("resources", []) or
                                not (re.fullmatch(r"[0-9a-f]{24}", identity) or
                                     re.fullmatch(r"[0-9a-f]{24}", str(candidate.get("id", ""))))):
                            continue
                        if existing is not None:
                            existing = None
                            break
                        existing = candidate
            if existing is None:
                value = dict(message)
                pending.append(value)
                by_id[identity] = value
                for alias in aliases:
                    if alias:
                        by_id.setdefault(str(alias), value)
                continue
            # Preserve the durable ID for paging and publish newly discovered
            # aliases without stealing an ID owned by another persisted row.
            matched.add(id(existing))
            for key in (identity, *aliases):
                if key and str(key) not in by_id:
                    by_id[str(key)] = existing
                    existing["aliases"] = [*existing.get("aliases", []), str(key)]
            CodexAppServerClient._update_timeline_item(existing, message)
            position = positions.get(id(existing))
            if position is None or position < left:
                continue
            if pending:
                if position == 0 and not include_prefix:
                    pending = [row for row in pending if not row.get("timestamp") or
                               int(row["timestamp"]) >= first_time]
                before.setdefault(position, []).extend(pending)
                pending = []
            left = position + 1

        cursor = left
        for row in pending:
            at = int(row.get("timestamp", 0) or 0)
            if not include_prefix and not left and at and at < first_time:
                continue
            while cursor < len(persisted) and (not at or int(persisted[cursor].get("timestamp", 0) or 0) <= at):
                cursor += 1
            before.setdefault(cursor, []).append(row)
        if before:
            woven = []
            for index, row in enumerate(persisted):
                woven.extend(before.get(index, ()))
                woven.append(row)
            woven.extend(before.get(len(persisted), ()))
            persisted = woven
        return persisted

    @staticmethod
    def _page_recent_merged_thread(merged: JsonObject, local: JsonObject, limit: int,
                                   native: JsonObject | None = None) -> JsonObject:
        # New native items can arrive ahead of the append-only log. Clip the
        # combined list again and use the cursor namespace that owns its head.
        page = CodexAppServerClient._page_thread_detail(merged, "", limit, text_history=True)
        # Both sources may already be sparse. A second clipping pass over
        # exactly 64 commands cannot infer what the first pass omitted.
        # Start at the newest surviving gap. Prefer the durable log on ties;
        # a new cut through a log-only row also needs a rollout cursor.
        persisted_ids = {row["id"] for row in local["messages"]}
        anchors = (local.get("contextCursor"), merged.get("contextCursor"), page["contextCursor"])
        for row in reversed(page["messages"][1:]):
            keys = {row["id"], *row.get("aliases", [])}
            link = next((c for c in anchors if c and c.partition(":")[2] in keys), "")
            if link:
                page["contextCursor"] = (f"rollout:{row['id']}" if row["id"] in persisted_ids else link)
                break
        page["hasMoreBefore"] = bool(page.get("hasMoreBefore") or merged.get("hasMoreBefore"))
        if page["hasMoreBefore"] and page["messages"]:
            head = page["messages"][0]["id"]
            persisted = next((m for m in local["messages"] if
                              m["id"] == head or head in m.get("aliases", [])), None)
            if persisted is not None and persisted is not local["messages"][0]:
                # A second cut displaced rows from a previously complete
                # disk page. Read those before crossing into native history.
                page["historyCursor"] = f"rollout:{persisted['id']}"
            elif not local.get("hasMoreBefore") and merged.get("hasMoreBefore"):
                # The persisted head may have a different canonical ID. Use
                # the native ID, not an unresolvable rollout alias.
                keys = {head, *page["messages"][0].get("aliases", [])}
                owner = next((m["id"] for m in (native or {}).get("messages", [])
                              if m["id"] in keys or keys.intersection(m.get("aliases", []))), "")
                cursor = str(merged.get("historyCursor") or "")
                if owner:
                    page["historyCursor"] = f"native:{owner}"
                elif cursor.startswith("native:"):
                    page["historyCursor"] = cursor
                else:
                    page["historyCursor"] = f"native:{head}"
            else:
                page["historyCursor"] = f"rollout:{persisted['id']}" if persisted is not None else f"native:{head}"
        return page

    async def _recent_native_page(self, thread_id: str) -> tuple[JsonObject, JsonObject]:
        """Pipeline two independent reads on the same multiplexed RPC connection."""
        summary = asyncio.create_task(self.request(
            "thread/read", {"threadId": thread_id, "includeTurns": False}))
        reads = [summary]
        try:
            # Let a synchronous rejection stop the operation before even
            # submitting a second read. No round trip is required here.
            await asyncio.sleep(0)
            if summary.done():
                summary.result()
            reads.append(asyncio.create_task(self.request("thread/turns/list", {
                "threadId": thread_id, "limit": 20, "sortDirection": "desc", "itemsView": "full"})))
            header, page = await asyncio.gather(*reads)
            return header, page
        except BaseException:
            # gather alone leaves a sibling outstanding after an error. Only
            # retire our own read futures, never the process or a turn.
            for job in reads:
                job.cancel()
            await asyncio.gather(*reads, return_exceptions=True)
            raise

    async def native_thread_detail(self, thread_id: str, before_message_id: str = "",
                                   limit: int = LOCAL_DETAIL_MESSAGE_LIMIT,
                                   *, text_history: bool = False) -> JsonObject:
        """Read a thread already owned by this App Server without resuming it."""
        version = self.native_versions.get(thread_id, 0)
        has_older = False
        response: JsonObject | None = None
        if self.turn_paging_supported and not before_message_id:
            try:
                summary, page = await self._recent_native_page(thread_id)
                if not isinstance(page.get("data"), list):
                    self.turn_paging_supported = False
                elif isinstance(summary.get("thread"), dict):
                    response = {"thread": {**summary["thread"], "turns": list(reversed(page["data"]))}}
                    has_older = bool(page.get("nextCursor"))
            except RuntimeError as error:
                if any(word in str(error).lower() for word in
                       ("unsupported", "unknown method", "method not found", "experimental")):
                    self.turn_paging_supported = False
                else:
                    raise
        if response is None:
            response = await self.request(
                "thread/read", {"threadId": thread_id, "includeTurns": True})
        detail = await self._normalize_read(thread_id, response.get("thread"), before_message_id, limit, text_history)
        if before_message_id:
            return detail
        detail = self._reconcile_native_read(thread_id, detail, version, response["thread"])
        if has_older:
            detail["hasMoreBefore"] = True
        self._remember_native_detail(detail)
        self.subscribed_threads.add(thread_id)
        paged = self._page_thread_detail(detail, before_message_id, limit, text_history=text_history)
        paged["hasMoreBefore"] = bool(paged.get("hasMoreBefore")) or has_older
        if has_older and not paged.get("historyCursor") and paged["messages"]:
            paged["historyCursor"] = f"native:{paged['messages'][0]['id']}"
        return paged

    def _reconcile_native_read(self, thread_id: str, detail: JsonObject, version: int,
                               thread: JsonObject) -> JsonObject:
        """A paged read can trail either a delta or the terminal event itself."""
        latest = self.native_details.get(thread_id, {})
        current = self._wire_turns.get(thread_id) or latest.get("activeTurnId")
        incoming = detail.get("activeTurnId") or detail.get("completedTurnId") or ""
        ended = self.terminal_status(thread_id, incoming)
        previous = latest.get("completedTurnId")
        changed = version != self.native_versions.get(thread_id, 0)
        # If B is present *before* C in the same read, C really superseded
        # B even if B's terminal notification was lost. A standalone read
        # ending at A cannot prove that and must not override live B.
        prior = current or previous
        turns = thread.get("turns")
        advanced = bool(prior and incoming and prior != incoming and not changed
                        and isinstance(turns, list) and any(
                            isinstance(t, dict) and t.get("id") == prior for t in reversed(turns)))
        if advanced and current:
            prior_turn = next(t for t in reversed(turns) if isinstance(t, dict) and t.get("id") == prior)
            if prior_turn.get("status") in ("completed", "failed", "interrupted"):
                self._record_read_end(thread_id, current, self._terminal_status(prior_turn))
            self._wire_turns.pop(thread_id, None)
            current = ""
        # A completed matching read can recover a lost turn/completed. A
        # delayed read of A, including an empty page, must not close live B.
        keep_current = bool(current and (current != incoming or changed))
        stale = bool((ended or (previous and previous == incoming)) and detail.get("activeTurnId"))
        stale = stale or bool(previous and not advanced and (
            not incoming or (ended and previous != incoming)))
        same_tail = bool(incoming and incoming in (previous, current))
        if latest and (changed or keep_current or stale or same_tail):
            # _merge_native_timeline only copies rows it modifies. Keep the
            # caller's snapshot isolated; do not deep-copy the whole window twice.
            live = latest
            if same_tail and not changed and detail["messages"]:
                live = {**latest, "messages": [m for m in latest["messages"] if m.get("turnId") == incoming]}
            merged = self._merge_native_timeline(live, detail)
            detail["messages"] = merged["messages"]
            detail["updatedAt"] = max(int(detail.get("updatedAt") or 0), int(latest.get("updatedAt") or 0))
        if keep_current:
            detail.update(status="active", activeTurnId=current, completedTurnId="")
        elif (stale or changed) and previous and not advanced:
            detail.update(status=latest["status"], activeTurnId="", completedTurnId=previous)
        elif ended and not (ended == "idle" and detail.get("completedTurnId") == incoming
                            and detail.get("status") in ("systemError", "interrupted")):
            detail.update(status=ended, activeTurnId="", completedTurnId=incoming)
        completed = detail.get("completedTurnId")
        if completed and not detail.get("activeTurnId"):
            if current == completed:
                self._wire_turns.pop(thread_id, None)
            detail["status"] = self._record_read_end(thread_id, completed, detail["status"])
            self._finish_turn_rows(detail, completed, detail["status"])
        return detail

    @staticmethod
    def _live_item_position(messages: list[JsonObject], item_id: str, role: str, turn_id: str) -> int:
        # Most deltas address the last row. A durable ID may have replaced
        # the native ID on a concurrent page read; prefer an exact match.
        alias = -1
        for i in range(len(messages) - 1, -1, -1):
            row = messages[i]
            if row.get("role") != role or (turn_id and row.get("turnId") and row["turnId"] != turn_id):
                continue
            if row.get("id") == item_id:
                return i
            if alias < 0 and item_id in row.get("aliases", ()):
                alias = i
        return alias

    @staticmethod
    def _event_turn_id(params: JsonObject) -> str:
        turn = params.get("turn")
        return str((turn.get("id") if isinstance(turn, dict) else "") or params.get("turnId") or "")

    @staticmethod
    def _terminal_status(turn: object) -> str:
        status = turn.get("status") if isinstance(turn, dict) else ""
        return {"failed": "systemError", "interrupted": "interrupted"}.get(status, "idle")

    def terminal_status(self, thread_id: str, turn_id: str) -> str:
        key = (thread_id, turn_id)
        return (self._wire_finished.get(key) or self._finished_turns.get(key)
                or self._read_finished.get(key, ""))

    def _record_read_end(self, thread_id: str, turn_id: str, status: str) -> str:
        key = (thread_id, turn_id)
        # A generic task_complete in the log does not contain the native
        # error. Never turn a known failure into success on that evidence.
        status = (self._wire_finished.get(key) or self._finished_turns.get(key)
                  or (self._read_finished.get(key) if status == "idle" else "") or status)
        self._read_finished[key] = status
        self._read_finished.move_to_end(key)
        if len(self._read_finished) > 512:
            self._read_finished.popitem(last=False)
        return status

    @staticmethod
    def _finish_turn_rows(detail: JsonObject, turn_id: str, status: str) -> None:
        turn_state = {"systemError": "failed", "interrupted": "interrupted"}.get(status, "completed")
        for activity in detail.get("activities", []):
            if activity.get("turnId") == turn_id and activity.get("status") in ("running", "active"):
                activity["status"] = "completed" if turn_state == "completed" else "incomplete"
        for row in detail.get("messages", []):
            if row.get("turnId") != turn_id:
                continue
            row["turnState"] = turn_state
            if row.get("role") == "activity" and row.get("activityStatus") == "running":
                done = row.get("activityKind") in ("plan", "reasoning") and turn_state == "completed"
                row["activityStatus"] = "completed" if done else "incomplete"
                title = str(row.get("text", "")).removeprefix("进行中 · ")
                row["text"] = ("已完成 · " if done else "未确认完成 · ") + title

    def reconcile_rollout_end(self, thread_id: str, detail: JsonObject) -> str:
        """Retire only a positively identified turn; do not resume or release a writer."""
        turn_id = detail.get("completedTurnId")
        event = detail.get("rolloutEvent")
        if not turn_id or event not in ("task_complete", "turn_aborted") or detail.get("inferredAbort"):
            return ""
        cached = self.native_details.get(thread_id)
        current = self._wire_turns.get(thread_id) or (cached or {}).get("activeTurnId")
        if current and current != turn_id:
            return ""
        status = self._record_read_end(thread_id, turn_id, "interrupted" if event == "turn_aborted" else "idle")
        if current:
            self._wire_turns.pop(thread_id, None)
            self.native_versions[thread_id] = self.native_versions.get(thread_id, 0) + 1
            self.thread_status[thread_id] = status
            if cached and cached.get("activeTurnId") == turn_id:
                # The watcher may beat item/completed. Reconcile matching
                # answer text while the cache still identifies the draft as
                # active, without installing the disk page as a native cursor.
                answers = {m["id"]: m for m in detail.get("messages", []) if m.get("id")
                           and m.get("turnId") == turn_id and m.get("role") == "assistant"}
                if answers:
                    for row in cached.get("messages", []):
                        if row.get("turnId") != turn_id or row.get("role") != "assistant":
                            continue
                        final = answers.get(row.get("id"))
                        if final:
                            self._update_timeline_item(row, final)
                cached.update(status=status, completedTurnId=turn_id, activeTurnId="")
                self._finish_turn_rows(cached, turn_id, status)
                self._account_native_detail(thread_id)
        return status

    def _weak_thread_status(self, thread_id: str, turn_id: str, status: str) -> bool:
        # A thread-only idle/notLoaded hint is not proof that the live turn
        # finished. In particular, the stdout reader can be ahead of callbacks.
        cached = self.native_details.get(thread_id, {})
        current = self._wire_turns.get(thread_id) or cached.get("activeTurnId")
        if current:
            return status != "active" or bool(turn_id and turn_id != current)
        if turn_id and self.terminal_status(thread_id, turn_id):
            return True
        return (status in ("idle", "notLoaded") and
                self.thread_status.get(thread_id, cached.get("status")) in ("interrupted", "systemError"))

    def _superseded_read(self, thread_id: str, turn_id: str) -> bool:
        # A read receipt is not a notification, but once its successor has
        # also ended the delayed callback must not regress the thread.
        last = self.native_details.get(thread_id, {}).get("completedTurnId")
        return bool(last and last != turn_id and (thread_id, turn_id) in self._read_finished)

    def consume_native_event(self, method: str, params: JsonObject) -> bool | None:
        thread_id = str(params.get("threadId", ""))
        if not thread_id or not (method.startswith("item/") or method.startswith("turn/") or
                                 method == "thread/status/changed"):
            return
        turn_id = self._event_turn_id(params)
        turn = params.get("turn")
        item = params.get("item")
        item = item if isinstance(item, dict) else {}
        item_id = str(item.get("id") or params.get("itemId") or "")
        cached = self.native_details.get(thread_id, {})
        current = cached.get("activeTurnId", "")
        key = (thread_id, turn_id)
        other_turn = bool(current and turn_id and current != turn_id)
        if method == "thread/status/changed" and self._weak_thread_status(
                thread_id, turn_id, _status_type(params.get("status"))):
            return False
        if method == "turn/completed" and ((current and current != turn_id)
                                           or self._superseded_read(thread_id, turn_id)):
            return False
        closed = bool(turn_id and (key in self._finished_turns or key in self._read_finished
                                   or cached.get("completedTurnId") == turn_id))
        if (closed and method == "turn/started") or (key in self._finished_turns and method == "turn/completed"):
            return False
        if (closed or other_turn) and method in (
                "turn/plan/updated", "turn/diff/updated", "item/started", "item/agentMessage/delta"):
            return False
        if method in ("item/started", "item/agentMessage/delta") and (
                thread_id, turn_id, item_id) in self._finished_items:
            return False
        prior_activity = None
        if method == "item/completed" and other_turn:
            prior_activity = _structured_timeline_activity(item, turn_id, int(time.time()), True)
            prior_id = prior_activity["id"] if prior_activity else item_id
            if not prior_id or not any(row.get("turnId") == turn_id and (
                    row.get("id") == prior_id or prior_id in row.get("aliases", ()))
                    for row in cached.get("messages", [])):
                return False
        if method == "turn/completed" and turn_id:
            self._finished_turns[key] = self._terminal_status(turn)
            if len(self._finished_turns) > 512:
                self._finished_turns.popitem(last=False)
        if method == "item/completed" and item_id:
            self._finished_items[thread_id, turn_id, item_id] = None
            if len(self._finished_items) > 1024:
                self._finished_items.popitem(last=False)
        self.native_versions[thread_id] = self.native_versions.get(thread_id, 0) + 1
        detail = self.native_details.setdefault(thread_id, {
            **self.thread_metadata.get(thread_id, {}), "id": thread_id,
            "messages": [], "activities": [], "activeTurnId": "", "hasMoreBefore": True,
        })
        now = int(time.time())
        previous_timestamp = detail.get("updatedAt")
        detail["updatedAt"] = now
        if method == "turn/started":
            detail.update(status="active", activeTurnId=turn_id, completedTurnId="")
        elif method == "turn/completed":
            detail.update(status=self._terminal_status(turn), activeTurnId="",
                          completedTurnId=turn_id)
        elif method == "thread/status/changed":
            status = _status_type(params.get("status"))
            detail["status"] = status
            if status != "active":
                detail["activeTurnId"] = ""
        messages = detail.setdefault("messages", [])
        if method == "turn/completed" and turn_id:
            self._finish_turn_rows(detail, turn_id, detail["status"])
        activity_item = None
        if method == "turn/plan/updated":
            activity_item = _structured_timeline_activity(
                {"type": "plan", "id": f"public-plan:{turn_id}", "plan": params.get("plan")},
                turn_id, now, False) if turn_id and isinstance(params.get("plan"), list) else None
        elif method in ("item/started", "item/completed"):
            activity_item = prior_activity or _structured_timeline_activity(
                item, turn_id, now, method == "item/completed")
        if activity_item is not None:
            if detail.get("activeTurnId") == turn_id and turn_id:
                activity_item["turnState"] = "active"
            activity_details.remember(thread_id, activity_item, public_activity_detail(
                activity_item["activityKind"], activity_item["activityStatus"], item))
            self._upsert_timeline_activity(messages, activity_item)
        if method == "item/agentMessage/delta" and item_id:
            index = self._live_item_position(messages, item_id, "assistant", turn_id)
            if index >= 0:
                message = messages[index]
                # On reconnect the first tokens can precede turn/started.
                # Only two values change here. Charge their exact growth,
                # including Python's width change for non-ASCII text, while
                # still enforcing the ordinary LRU and byte budget.
                if thread_id in self._idle_native_sizes and isinstance(previous_timestamp, int):
                    before = sys.getsizeof(message["text"]) + sys.getsizeof(previous_timestamp)
                    message["text"] += str(params.get("delta", ""))
                    growth = sys.getsizeof(message["text"]) + sys.getsizeof(now) - before
                    self._account_native_detail(thread_id, growth)
                    return
            else:
                message = {"id": item_id, "role": "assistant", "text": "", "images": [],
                           "resources": [], "timestamp": now, "turnId": turn_id,
                           "turnState": "active" if turn_id and detail.get("activeTurnId") == turn_id else "",
                           "phase": _public_message_phase(params.get("phase"))}
                messages.append(message)
            message["text"] += str(params.get("delta", ""))
        elif method in ("item/started", "item/completed") and item_id:
            role, text, images, resources = _item_content(item)
            if role and (text or images or resources):
                value = {"id": item_id, "role": role, "text": text, "images": images,
                         "resources": resources, "timestamp": now, "turnId": turn_id,
                         "turnState": "active" if turn_id and detail.get("activeTurnId") == turn_id else ""}
                if role == "assistant":
                    value["phase"] = _public_message_phase(item.get("phase"))
                index = self._live_item_position(messages, item_id, role, turn_id)
                if index >= 0:
                    value["id"] = messages[index]["id"]
                    if messages[index].get("aliases"):
                        value["aliases"] = messages[index]["aliases"]
                    if not value["turnId"]:
                        value["turnId"] = messages[index].get("turnId", "")
                    value["timestamp"] = messages[index].get("timestamp", now)
                    if not value["turnState"]:
                        value["turnState"] = messages[index].get("turnState", "")
                    if role == "assistant" and not value.get("phase") and messages[index].get("phase"):
                        value["phase"] = messages[index]["phase"]
                    messages[index] = value
                else:
                    messages.append(value)
        if len(messages) > 100:
            detail["messages"] = messages[-100:]
            detail["hasMoreBefore"] = True
        if (method != "item/agentMessage/delta" or
                not (detail.get("activeTurnId") or detail.get("status") in ("active", "running"))):
            self._account_native_detail(thread_id)

    def _account_native_detail(self, thread_id: str, growth: int | None = None) -> None:
        sizes = self._idle_native_sizes
        previous = sizes.pop(thread_id, 0)
        self._idle_native_bytes -= previous
        detail = self.native_details[thread_id]
        if detail.get("activeTurnId") or detail.get("status") in ("active", "running"):
            return
        sizes[thread_id] = previous + growth if previous and growth is not None else _native_detail_size(detail)
        self._idle_native_bytes += sizes[thread_id]
        if len(sizes) <= NATIVE_CACHE_THREADS and self._idle_native_bytes <= NATIVE_CACHE_BYTES:
            return
        pinned = set(self.native_cache_pins())
        pinned.update(str(params.get("threadId", "")) for _, params in self.approval_details.values())
        for key in list(sizes):
            if len(sizes) <= NATIVE_CACHE_THREADS and self._idle_native_bytes <= NATIVE_CACHE_BYTES:
                break
            if key in pinned or self.thread_status.get(key) in ("active", "running"):
                continue
            self._idle_native_bytes -= sizes.pop(key)
            self.native_details.pop(key, None)

    @staticmethod
    def _upsert_timeline_activity(messages: list[JsonObject], activity: JsonObject) -> None:
        for index, previous in enumerate(messages):
            if previous.get("id") == activity["id"]:
                activity["timestamp"] = previous.get("timestamp", activity["timestamp"])
                if not activity.get("turnState") and previous.get("turnState"):
                    activity["turnState"] = previous["turnState"]
                if not activity.get("activityDetail"):
                    activity["activityDetail"] = previous.get("activityDetail", "")
                messages[index] = activity
                return
        messages.append(activity)

    def cached_native_detail(self, thread_id: str) -> JsonObject | None:
        detail = self.native_details.get(thread_id)
        if thread_id in self._idle_native_sizes:
            self._idle_native_sizes.move_to_end(thread_id)
        return copy.deepcopy(detail) if detail is not None else None

    async def resume_thread_detail(self, thread_id: str) -> JsonObject:
        async with self.writer_operation_lock, self._thread_lock(thread_id):
            response = await self.request("thread/resume", {"threadId": thread_id}, timeout=30)
            thread = response.get("thread")
            if not isinstance(thread, dict):
                raise RuntimeError("Codex 没有返回恢复后的任务")
            self.subscribed_threads.add(thread_id)
            self.owned_threads.add(thread_id)
            return self._normalize_thread_detail(thread)

    @staticmethod
    def _native_turn_rows(thread_id: str, turn: JsonObject, items):
        turn_status = str(turn.get("status", ""))
        turn_state = "active" if turn_status == "inProgress" else turn_status
        started_at = int(turn.get("startedAt", 0) or 0)
        completed_at = int(turn.get("completedAt", 0) or 0)
        for item in items:
            if not isinstance(item, dict):
                continue
            role, text, images, resources = _item_content(item)
            if role and (text.strip() or images or resources):
                timestamp = started_at if role == "user" else (completed_at or started_at)
                yield {
                    "id": _stable_message_id(
                        item.get("id"), role, text, images, timestamp),
                    "role": role,
                    "phase": _public_message_phase(item.get("phase")) if role == "assistant" else "",
                    "text": text.strip(),
                    "images": images,
                    "resources": resources,
                    "timestamp": timestamp,
                    "turnId": str(turn.get("id", "")),
                    "turnState": turn_state,
                }
            else:
                is_complete = str(item.get("status", "")).lower() in (
                    "completed", "failed", "declined", "interrupted", "cancelled", "canceled")
                activity = _structured_timeline_activity(
                    item, str(turn.get("id", "")), started_at or completed_at,
                    is_complete or turn_status == "completed")
                if activity is not None:
                    if turn_state:
                        activity["turnState"] = turn_state
                    activity_details.remember(thread_id, activity, public_activity_detail(
                        activity["activityKind"], activity["activityStatus"], item))
                    yield activity

    def _normalize_thread_detail(self, thread: JsonObject, *, cache: bool = True) -> JsonObject:
        normalized = normalize_thread(thread)
        messages: list[JsonObject] = []
        active_turn_id = ""
        turns = thread.get("turns")
        if isinstance(turns, list):
            for turn in turns:
                if not isinstance(turn, dict):
                    continue
                # Only the latest turn can be current. Old inProgress records
                # may remain after interruption or a desktop crash.
                active_turn_id = str(turn.get("id", "")) \
                    if str(turn.get("status", "")) == "inProgress" else ""
                items = turn.get("items")
                if isinstance(items, list):
                    messages.extend(self._native_turn_rows(normalized["id"], turn, items))
        normalized["messages"] = messages
        normalized["activities"] = []
        normalized["timelineVersion"] = TIMELINE_VERSION
        normalized["activeTurnId"] = active_turn_id
        last = turns[-1] if isinstance(turns, list) and turns and isinstance(turns[-1], dict) else {}
        if last.get("status") in ("completed", "interrupted", "failed"):
            normalized["completedTurnId"] = str(last.get("id") or "")
        if active_turn_id:
            normalized["status"] = "active"
        elif last.get("status") == "interrupted":
            normalized["status"] = "interrupted"
        elif last.get("status") == "failed":
            normalized["status"] = "systemError"
        elif normalized["status"] != "systemError":
            normalized["status"] = "idle"
        if cache:
            self._remember_native_detail(normalized)
        return normalized

    def _remember_native_detail(self, normalized: JsonObject) -> None:
        thread_id = str(normalized.get("id", ""))
        self.thread_status[thread_id] = str(normalized.get("status", "idle"))
        messages = normalized["messages"]
        cached = dict(normalized)
        cached["messages"] = messages[-100:]
        cached["hasMoreBefore"] = bool(normalized.get("hasMoreBefore")) or len(messages) > 100
        self.native_details[thread_id] = copy.deepcopy(cached)
        self._account_native_detail(thread_id)

    @staticmethod
    def _page_thread_detail(detail: JsonObject, before_message_id: str,
                             limit: int, *, text_history: bool = False) -> JsonObject:
        page_limit = max(1, min(int(limit or LOCAL_DETAIL_MESSAGE_LIMIT), 100))
        raw_messages = detail.get("messages")
        messages = raw_messages if isinstance(raw_messages, list) else []
        cursor_index = len(messages)
        cursor_stale = False
        if before_message_id:
            cursor_index = next((index for index, message in enumerate(messages)
                                 if isinstance(message, dict) and
                                 (str(message.get("id", "")) == before_message_id or
                                  before_message_id in message.get("aliases", []))), -1)
            if cursor_index < 0:
                cursor_stale = True
                cursor_index = 0
        if text_history:
            window = _TextHistoryWindow(page_limit, recent=not before_message_id)
            context_anchor = ""
            newest_first: list[JsonObject] = []
            start_index = cursor_index
            while start_index > 0:
                candidate = messages[start_index - 1]
                keep = window.accept(candidate)
                if keep is None and not context_anchor and newest_first:
                    context_anchor = newest_first[-1]["id"]
                if keep is False:
                    break
                start_index -= 1
                if keep:
                    newest_first.append(candidate)
            page_messages = list(reversed(newest_first))
        else:
            start_index = max(0, cursor_index - page_limit)
            page_messages = messages[start_index:cursor_index]
        payload = dict(detail)
        payload["messages"] = page_messages
        if text_history and not before_message_id:
            internal = context_anchor and page_messages and context_anchor != page_messages[0]["id"]
            payload["contextCursor"] = f"native:{context_anchor}" if internal else ""
        has_more = start_index > 0 or bool(page_messages and messages and page_messages[0] is not messages[0])
        payload["hasMoreBefore"] = has_more
        payload["historyCursor"] = f"native:{page_messages[0]['id']}" if has_more and page_messages else ""
        payload["historyCursorStale"] = cursor_stale
        payload["updateMode"] = "older" if before_message_id else "latest"
        return payload

    async def send_message(self, thread_id: str, text: str, model: str = "",
                           effort: str = "", permission_mode: str = "default",
                           image_data_url: str | list[str] = "", service_tier: str = "",
                           allow_steer: bool = True,
                           client_user_message_id: str = "") -> JsonObject:
        # thread/list and thread/read can see persisted history without loading
        # it into this app-server process. turn/start only accepts a running or
        # resumed thread, so restore the selected history first.
        async with self.writer_operation_lock, self._thread_lock(thread_id):
            resumed = await self.request("thread/resume", {"threadId": thread_id}, timeout=30)
            thread = resumed.get("thread")
            if not isinstance(thread, dict):
                raise RuntimeError("Codex 没有返回恢复后的任务")
            self.subscribed_threads.add(thread_id)
            self.owned_threads.add(thread_id)
            detail = self._normalize_thread_detail(thread)
            input_items: list[JsonObject] = []
            if text:
                input_items.append({"type": "text", "text": text})
            if image_data_url:
                for url in image_data_url if isinstance(image_data_url, list) else [image_data_url]:
                    input_items.append({"type": "image", "url": url})
            settings = self._turn_settings(model, effort, permission_mode, service_tier)
            active_turn_id = str(detail.get("activeTurnId", ""))
            if active_turn_id and not allow_steer:
                raise RuntimeError(
                    f"thread {thread_id} has an active turn; queue must wait")
            if settings:
                await self.request("thread/settings/update", {
                    "threadId": thread_id, **settings,
                }, timeout=30)
            if active_turn_id:
                result = await self.request("turn/steer", {
                    "threadId": thread_id,
                    "expectedTurnId": active_turn_id,
                    "input": input_items,
                }, timeout=30)
            else:
                result = await self.request("turn/start", {
                    "threadId": thread_id,
                    **({"clientUserMessageId": client_user_message_id}
                       if client_user_message_id else {}),
                    "input": input_items,
                    **settings,
                }, timeout=30)
            # A short turn can finish before the RPC response is delivered.
            submitted = self._event_turn_id(result) or active_turn_id
            if not self.terminal_status(thread_id, submitted):
                self.thread_status[thread_id] = "active"
            return result

    async def create_thread(self, cwd: str, text: str, model: str = "",
                            effort: str = "", permission_mode: str = "default",
                            service_tier: str = "", image_data_url: str | list[str] = "",
                            client_user_message_id: str = "") -> JsonObject:
        async with self.writer_operation_lock:
            return await self._create_thread(cwd, text, model, effort, permission_mode,
                                             service_tier, image_data_url, client_user_message_id)

    async def _create_thread(self, cwd: str, text: str, model: str,
                             effort: str, permission_mode: str, service_tier: str,
                             image_data_url: str | list[str], client_user_message_id: str) -> JsonObject:
        settings = self._turn_settings(model, effort, permission_mode, service_tier)
        thread_settings: JsonObject = {
            "cwd": cwd,
            "approvalPolicy": settings.get("approvalPolicy", "on-request"),
            "sandbox": self._thread_sandbox(permission_mode),
        }
        if model:
            thread_settings["model"] = model
        response = await self.request("thread/start", thread_settings, timeout=30)
        thread = response.get("thread")
        if not isinstance(thread, dict) or not str(thread.get("id", "")):
            raise RuntimeError("Codex 没有返回新任务编号")
        thread_id = str(thread["id"])
        self.owned_threads.add(thread_id)
        self.thread_status[thread_id] = "active"
        input_items: list[JsonObject] = [{"type": "text", "text": text}]
        if image_data_url:
            for url in image_data_url if isinstance(image_data_url, list) else [image_data_url]:
                input_items.append({"type": "image", "url": url})
        await self.request("turn/start", {
            "threadId": thread_id,
            **({"clientUserMessageId": client_user_message_id}
               if client_user_message_id else {}),
            "input": input_items,
            **settings,
        }, timeout=30)
        normalized = normalize_thread(thread)
        normalized["cwd"] = cwd
        normalized["status"] = self.thread_status.get(thread_id, "active")
        self.subscribed_threads.add(thread_id)
        self.thread_metadata[thread_id] = normalized
        return {"threadId": thread_id, "thread": normalized}

    @staticmethod
    def _thread_sandbox(permission_mode: str) -> str:
        if permission_mode == "readOnly":
            return "read-only"
        if permission_mode == "fullAccess":
            return "danger-full-access"
        return "workspace-write"

    @staticmethod
    def _turn_settings(model: str, effort: str, permission_mode: str,
                       service_tier: str = "") -> JsonObject:
        settings: JsonObject = {}
        if model:
            settings["model"] = model
        if effort:
            settings["effort"] = effort
        if service_tier:
            settings["serviceTier"] = service_tier
        if permission_mode == "readOnly":
            settings["approvalPolicy"] = "on-request"
            settings["sandboxPolicy"] = {"type": "readOnly", "networkAccess": False}
        elif permission_mode == "fullAccess":
            settings["approvalPolicy"] = "never"
            settings["sandboxPolicy"] = {"type": "dangerFullAccess"}
        elif permission_mode == "autoApprove":
            settings["approvalPolicy"] = "never"
            settings["sandboxPolicy"] = {
                "type": "workspaceWrite", "networkAccess": False,
                "writableRoots": [], "excludeTmpdirEnvVar": False,
                "excludeSlashTmp": False,
            }
        return settings

    def _thread_lock(self, thread_id: str) -> asyncio.Lock:
        lock = self.thread_locks.get(thread_id)
        if lock is None:
            lock = asyncio.Lock()
            self.thread_locks[thread_id] = lock
        return lock

    async def interrupt(self, thread_id: str, turn_id: str) -> JsonObject:
        return await self.request("turn/interrupt", {"threadId": thread_id, "turnId": turn_id})

    def owns_question_turn(self, thread_id: str, turn_id: str) -> bool:
        # Neither a cached thread/read nor an active desktop rollout proves
        # this process is the writer. Require its live turn/started event.
        process = self.process
        return bool(thread_id and turn_id and process is not None and process is self.initialized_process
                    and process.returncode is None and not self.writer_state_uncertain
                    and thread_id in self.owned_threads and self._wire_turns.get(thread_id) == turn_id
                    and self.thread_status.get(thread_id) == "active" and not self.terminal_status(thread_id, turn_id))

    async def answer_owned_question(self, thread_id: str, turn_id: str, client_id: str, text: str) -> JsonObject:
        # Never call send_message here: its resume/start path could take a
        # desktop writer or turn a late answer into a new task.
        async with self.writer_operation_lock, self._thread_lock(thread_id):
            if not self.owns_question_turn(thread_id, turn_id):
                raise ValueError("原轮次已变化，未发送回答")
            return await self.request("turn/steer", {
                "threadId": thread_id, "expectedTurnId": turn_id, "clientUserMessageId": client_id,
                "input": [{"type": "text", "text": text}],
            }, timeout=4)

    async def set_archived(self, thread_id: str, archived: bool) -> None:
        method = "thread/archive" if archived else "thread/unarchive"
        await self.request(method, {"threadId": thread_id}, timeout=30)
        metadata = self.thread_metadata.get(thread_id)
        if metadata is not None:
            metadata["archived"] = archived

    async def rename_thread(self, thread_id: str, name: str) -> None:
        await self.request(
            "thread/name/set", {"threadId": thread_id, "name": name}, timeout=30)
        metadata = self.thread_metadata.get(thread_id)
        if metadata is not None:
            metadata["name"] = name
            metadata["title"] = name

    async def resolve_approval(self, approval_id: str, decision: str,
                               permissions: JsonObject | None = None) -> None:
        if decision not in ("accept", "acceptForSession", "decline", "cancel"):
            raise RuntimeError("审批决定无效")
        existing = self.approval_requests.get(approval_id)
        if existing is not None and existing[1] == "item/tool/requestUserInput":
            raise RuntimeError("此请求需要回答问题，不能按审批处理")
        approval = self.approval_requests.pop(approval_id, None)
        if approval is None:
            raise RuntimeError("审批请求已失效或已处理")
        self.approval_details.pop(approval_id, None)
        self.approval_revision += 1
        request_id, method, requested_permissions = approval
        if method == "item/permissions/requestApproval":
            accepted_permissions = permissions if permissions is not None else requested_permissions
            result: JsonObject = {
                "permissions": accepted_permissions if decision.startswith("accept") else {}
            }
        else:
            result = {"decision": decision}
        try:
            await self._write({"id": request_id, "result": result})
        except Exception as error:
            # The write may have reached the child even if drain failed. Never
            # restore or automatically replay a potentially applied decision.
            raise RuntimeError("审批提交结果不确定，请在电脑端核对") from error

    async def resolve_user_input(self, approval_id: str, answers: list[JsonObject]) -> None:
        approval = self.approval_requests.get(approval_id)
        details = self.approval_details.get(approval_id)
        if approval is None or details is None or approval[1] != "item/tool/requestUserInput":
            raise RuntimeError("问题已失效或已处理")
        questions = details[1].get("questions")
        if not isinstance(questions, list) or not questions or len(questions) > 10:
            raise ValueError("问题格式不受支持")
        if len(answers) != len(questions):
            raise ValueError("请回答所有问题")
        supplied: dict[str, str] = {}
        for answer in answers:
            if not isinstance(answer, dict):
                raise ValueError("回答格式无效")
            question_id = str(answer.get("questionId", ""))
            value = answer.get("value")
            if (not question_id or question_id in supplied or not isinstance(value, str) or
                    not value.strip() or len(value) > 4000):
                raise ValueError("回答内容无效")
            supplied[question_id] = value.strip()
        result: JsonObject = {}
        for question in questions:
            if not isinstance(question, dict) or question.get("isSecret") is True:
                raise ValueError("敏感问题暂不支持远程回答")
            question_id = str(question.get("id", ""))
            if not question_id or question_id not in supplied or question_id in result:
                raise ValueError("问题编号不匹配")
            options = question.get("options")
            if isinstance(options, list) and options and not question.get("isOther", False):
                labels = {str(option.get("label", "")) for option in options if isinstance(option, dict)}
                if supplied[question_id] not in labels:
                    raise ValueError("所选回答不在允许的选项中")
            result[question_id] = {"answers": [supplied[question_id]]}
        # Pop before the first await: concurrent devices cannot answer twice.
        self.approval_requests.pop(approval_id, None)
        self.approval_details.pop(approval_id, None)
        self.approval_revision += 1
        try:
            await self._write({"id": approval[0], "result": {"answers": result}})
        except Exception as error:
            raise RuntimeError("回答提交结果不确定，请核对任务状态") from error

    async def release_thread(self, thread_id: str) -> None:
        try:
            await self.request("thread/unsubscribe", {"threadId": thread_id}, timeout=10)
        except Exception:
            # Older app-server builds may not expose unsubscribe. Stopping the
            # bridge-owned process still releases the thread safely.
            pass
        self.subscribed_threads.discard(thread_id)

    async def release_idle_writers(self) -> bool:
        """Hand idle Bridge-owned writers back without stopping any live turn.

        unsubscribe has a 30 minute unload grace period in current Codex.
        There is no immediate unload RPC. Recycle ONLY this idle child process,
        preserving Bridge/WSS, catalog and durable history. Never kill Desktop,
        remove lock files, or recycle while a turn/goal/approval is active.
        """
        async with self.writer_operation_lock:
            owned = set(self.owned_threads)
            if not owned:
                return True
            if self.pending or self.approval_requests or self.writer_state_uncertain:
                return False
            for thread_id in owned:
                if self._wire_turns.get(thread_id) or self.thread_status.get(thread_id, "active") not in (
                        "idle", "notLoaded", "interrupted", "systemError"):
                    return False
                if read_thread_goal(thread_id).get("status") == "active":
                    return False
                response = await self.request("thread/read", {
                    "threadId": thread_id, "includeTurns": False})
                thread = response.get("thread")
                if not isinstance(thread, dict) or _status_type(thread.get("status")) not in (
                        "idle", "notLoaded", "interrupted", "systemError"):
                    return False
            if self.pending:
                return False
            for thread_id in owned:
                await self.release_thread(thread_id)
            # The process, not the subscription, owns the OS writer handle.
            await self.stop()
            return True

    async def _write(self, value: JsonObject) -> None:
        if not self.process or not self.process.stdin:
            raise RuntimeError("Codex 服务未启动")
        self.process.stdin.write((json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8"))
        await self.process.stdin.drain()

    async def _reader_loop(self) -> None:
        assert self.process and self.process.stdout
        while True:
            line = await self.process.stdout.readline()
            if not line:
                error = RuntimeError("Codex 服务已退出")
                for future in self.pending.values():
                    if not future.done():
                        future.set_exception(error)
                self.approval_requests.clear()
                self.approval_details.clear()
                self.approval_revision += 1
                if self.event_callback:
                    asyncio.create_task(self.event_callback("codex/approvalsUnavailable", {
                        "approvalEpoch": self.approval_epoch,
                        "approvalRevision": self.approval_revision,
                    }))
                return
            try:
                message = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            request_id = message.get("id")
            if isinstance(request_id, int) and ("result" in message or "error" in message):
                future = self.pending.get(request_id)
                if future and not future.done():
                    if "error" in message:
                        future.set_exception(RuntimeError(_rpc_error_text(message["error"])))
                    else:
                        result = message.get("result")
                        future.set_result(result if isinstance(result, dict) else {})
                continue
            method = str(message.get("method", ""))
            params = message.get("params")
            if method and isinstance(params, dict):
                if self._track_status(method, params) is False:
                    continue
            if method == "serverRequest/resolved" and isinstance(params, dict):
                original = params.get("requestId")
                approval_id = f"approval-{self.approval_epoch}-{original}"
                pending = self.approval_requests.get(approval_id)
                details = self.approval_details.get(approval_id)
                if (pending is not None and details is not None and type(original) is type(pending[0]) and
                        details[1].get("threadId") == params.get("threadId")):
                    self.approval_requests.pop(approval_id, None)
                    self.approval_details.pop(approval_id, None)
                    self.approval_revision += 1
                    if self.event_callback:
                        asyncio.create_task(self.event_callback("codex/approvalClosed", {
                            "approvalId": approval_id, "approvalEpoch": self.approval_epoch,
                            "approvalRevision": self.approval_revision,
                        }))
            if request_id is not None and method:
                if method in ("item/commandExecution/requestApproval",
                              "item/fileChange/requestApproval",
                              "item/permissions/requestApproval",
                              "item/tool/requestUserInput"):
                    approval_id = f"approval-{self.approval_epoch}-{request_id}"
                    requested = params.get("permissions")
                    self.approval_requests[approval_id] = (
                        request_id, method, dict(requested) if isinstance(requested, dict) else {})
                    event_params = dict(params)
                    event_params["approvalId"] = approval_id
                    event_params["approvalMethod"] = method
                    self.approval_revision += 1
                    event_params["approvalEpoch"] = self.approval_epoch
                    event_params["approvalRevision"] = self.approval_revision
                    self.approval_details[approval_id] = (method, event_params)
                    if self.event_callback:
                        asyncio.create_task(self.event_callback(method, event_params))
                else:
                    await self._write({
                        "id": request_id,
                        "error": {"code": -32001, "message": "Starly 暂不支持此交互确认，请在电脑端完成"},
                    })
                continue
            if method and isinstance(params, dict) and self.event_callback:
                # Notifications may arrive before the response to turn/start.
                # Never let a slow phone broadcast block the protocol reader.
                asyncio.create_task(self.event_callback(method, params))

    def _track_status(self, method: str, params: JsonObject) -> bool | None:
        thread_id = str(params.get("threadId", ""))
        if not thread_id:
            return
        turn_id = self._event_turn_id(params)
        key = (thread_id, turn_id)
        if method in ("turn/started", "turn/completed") and turn_id and (
                key in self._finished_turns or key in self._wire_finished):
            return False
        if method == "turn/started":
            if turn_id and (key in self._read_finished or
                            self.native_details.get(thread_id, {}).get("completedTurnId") == turn_id):
                return False
            self._wire_turns[thread_id] = turn_id
            self.thread_status[thread_id] = "active"
        elif method == "turn/completed":
            active = self._wire_turns.get(thread_id, self.native_details.get(thread_id, {}).get("activeTurnId"))
            if (active and turn_id != active) or self._superseded_read(thread_id, turn_id):
                return False
            self._wire_turns.pop(thread_id, None)
            # Consume callbacks run asynchronously; fence duplicates even
            # when several lines arrive in the same stdout read.
            if turn_id:
                self._wire_finished[key] = self._terminal_status(params.get("turn"))
                if len(self._wire_finished) > 512:
                    self._wire_finished.popitem(last=False)
            self.thread_status[thread_id] = self._terminal_status(params.get("turn"))
        elif method == "thread/status/changed":
            active = self._wire_turns.get(thread_id, self.native_details.get(thread_id, {}).get("activeTurnId"))
            if active and turn_id and active != turn_id:
                return False
            status = _status_type(params.get("status"))
            if not self._weak_thread_status(thread_id, turn_id, status):
                self.thread_status[thread_id] = status

    async def _drain_stderr(self) -> None:
        assert self.process and self.process.stderr
        while await self.process.stderr.readline():
            pass
