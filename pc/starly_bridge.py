from __future__ import annotations

import asyncio
import base64
import binascii
import ctypes
import hashlib
import hmac
import io
import ipaddress
import json
import mimetypes
import os
import queue
import re
import secrets
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import urllib.parse
import winreg
from ctypes import wintypes
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

import pystray
import qrcode
import websockets
from PIL import Image, ImageTk

try:
    from watchdog.events import FileSystemEvent, FileSystemEventHandler
    from watchdog.observers import Observer
except ImportError:  # Source checkouts can still use the slower polling fallback.
    FileSystemEvent = object  # type: ignore[assignment,misc]
    FileSystemEventHandler = object  # type: ignore[assignment,misc]
    Observer = None  # type: ignore[assignment,misc]

try:
    from pc import attachment_preview, phone_question_setup, native_transport, channel_peer
    from pc import bridge_migration
    from pc.activity_details import activity_details
    from pc.bridge_icon import render_bridge_icon
    from pc.bridge_performance import performance
    from pc.codex_client import (CodexAppServerClient, THREAD_ID_PATTERN, _find_rollout_file, native_submission_status,
                                 read_rollout_thread_detail, read_rollout_state, read_thread_goal, recent_text_preview,
                                 scan_rollout_files, note_rollout_file, ROLLOUT_THREAD_PATTERN,
                                 rollout_writer_active)
    from pc.codex_cdp import CodexDesktopCdp
    from pc.codex_telemetry import BridgeTelemetry
    from pc.codex_native_settings import NativeSettingsService, GET_SETTINGS, APPLY_SETTINGS, GET_QUEUED, APPLY_QUEUED
    from pc.codex_native_queue import (CodexNativeQueueClient, NativeDaemonGuard, NativeQueueError,
                                       NativeQueueRejected, NativeQueueUnavailable, native_input_matches)
    from pc.codex_native_questions import (NATIVE_QUESTION_PREFIX, NativeQuestionObserver, ordinary_questions)
    from pc.codex_predictions import PredictionService
    from pc.codex_queue import (ACTIVE_STATES, NATIVE_QUEUE_START_ACCEPTED,
                                NATIVE_QUEUE_START_UNCERTAIN, NATIVE_QUEUE_WAIT_IDLE, NATIVE_QUEUE_WAIT_ACTIVE,
                                NATIVE_QUEUE_WAIT_UNLOADED, TERMINAL_STATES,
                                CodexQueueItem, CodexQueueStore)
    from pc.deepseek_harness import DeepSeekBridge, HarnessError, PROTOCOL as DSH_PROTOCOL, REQUESTS as DSH_REQUESTS
    from pc.gateway_client import GatewayBridgeClient, GatewayRelayConnection
    from pc.gateway_crypto import GatewayCrypto, generate_device_identity, device_key_fingerprint
    from pc.image_chunks import MAX_IMAGES, ImageChunkReceiver, ImageStagingCache
    from pc.file_stages import FileStages, FILE_PREFIX
    from pc.inline_frames import InlineFrames
    from pc.secret_store import protect_secret, unprotect_secret
    from pc.sync_runtime import BroadcastStream, ReadDispatcher, ThreadReplay, send_packet
except ImportError:
    import attachment_preview
    import native_transport
    import channel_peer
    import bridge_migration
    import phone_question_setup
    from activity_details import activity_details
    from bridge_icon import render_bridge_icon
    from bridge_performance import performance
    from codex_client import (CodexAppServerClient, THREAD_ID_PATTERN, _find_rollout_file, native_submission_status,
                              read_rollout_thread_detail, read_rollout_state, read_thread_goal, recent_text_preview,
                              scan_rollout_files, note_rollout_file, ROLLOUT_THREAD_PATTERN,
                              rollout_writer_active)
    from codex_cdp import CodexDesktopCdp
    from codex_telemetry import BridgeTelemetry
    from codex_native_settings import NativeSettingsService, GET_SETTINGS, APPLY_SETTINGS, GET_QUEUED, APPLY_QUEUED
    from codex_native_queue import (CodexNativeQueueClient, NativeDaemonGuard, NativeQueueError,
                                    NativeQueueRejected, NativeQueueUnavailable, native_input_matches)
    from codex_native_questions import (NATIVE_QUESTION_PREFIX, NativeQuestionObserver, ordinary_questions)
    from codex_predictions import PredictionService
    from codex_queue import (ACTIVE_STATES, NATIVE_QUEUE_START_ACCEPTED,
                             NATIVE_QUEUE_START_UNCERTAIN, NATIVE_QUEUE_WAIT_IDLE, NATIVE_QUEUE_WAIT_ACTIVE,
                             NATIVE_QUEUE_WAIT_UNLOADED, TERMINAL_STATES,
                             CodexQueueItem, CodexQueueStore)
    from deepseek_harness import DeepSeekBridge, HarnessError, PROTOCOL as DSH_PROTOCOL, REQUESTS as DSH_REQUESTS
    from gateway_client import GatewayBridgeClient, GatewayRelayConnection
    from gateway_crypto import GatewayCrypto, generate_device_identity, device_key_fingerprint
    from image_chunks import MAX_IMAGES, ImageChunkReceiver, ImageStagingCache
    from file_stages import FileStages, FILE_PREFIX
    from inline_frames import InlineFrames
    from secret_store import protect_secret, unprotect_secret
    from sync_runtime import BroadcastStream, ReadDispatcher, ThreadReplay, send_packet


APP_NAME = "StarlyBridge"
APP_TITLE = "Starly 电脑端"
PHONE_LAN_ID_PATTERN = re.compile(r"phone-[A-Za-z0-9._-]{8,120}")
MAX_PHONE_DISPLAY_NAME = 48
MAX_REPORTED_PHONE_NAMES = 128
DEFAULT_PORT = 8765
DEFAULT_DISCOVERY_PORT = 8766
DISCOVERY_PROTOCOL_VERSION = 1
PAIRING_FAILURE_LIMIT = 5
PAIRING_FAILURE_WINDOW_SECONDS = 60
MAX_TEXT_LENGTH = 8000
MAX_IMAGE_BYTES = 6 * 1024 * 1024
DESKTOP_SUBMISSION_TIMEOUT = 45.0
# A public-Gateway response is encrypted and base64-wrapped once more. Keep the
# raw attachment at 6 MiB so the final WSS frame remains below the 16 MiB limit.
MAX_RESOURCE_DOWNLOAD_BYTES = 6 * 1024 * 1024
# Encode whole image first, then split on a base64 boundary. This keeps each
# encrypted relay frame modest while remaining compatible with old clients.
RESOURCE_CHUNK_BASE64_CHARS = 256 * 1024
MAX_PHONE_DETAIL_MESSAGES = 15
MAX_PHONE_ACTIVITIES = 30
MAX_WIRE_MESSAGE_SIZE = 16 * 1024 * 1024
GATEWAY_COUNTER_RESERVATION = 64
LAN_MESSAGE_MIN_INTERVAL_SECONDS = 0.12
LAN_RATE_LIMITED_MESSAGE_TYPES = {
    "input", "enter", "ping", "codex_question_seen", "codex_question_control",
    "codex_snapshot_request", "codex_metrics_request", "codex_prediction_request",
    "codex_queue_snapshot_request", "codex_queue_receipt_request", "codex_queue_cancel", "codex_queue_retry", "codex_queue_continue",
    "codex_queue_steer", "codex_queue_edit", "codex_queue_reorder", GET_SETTINGS, APPLY_SETTINGS, GET_QUEUED, APPLY_QUEUED,
    "codex_thread_request", "codex_resource_request", "codex_activity_detail_request", "codex_image_send", "codex_send",
    "codex_create", "codex_interrupt", "codex_approval_decision", "codex_user_input",
    "codex_archive", "codex_rename", "codex_goal_update",
}
MAX_LOG_BYTES = 8 * 1024 * 1024
MAX_LOG_BACKUPS = 2
LOG_TAIL_READ_BYTES = 256 * 1024
ROLLOUT_READ_RETRY_DELAYS = (0.12, 0.3, 0.75, 1.5, 3.0)
ROLLOUT_WATCH_LEAD_SECONDS = 0.035
ROLLOUT_COALESCE_SECONDS = 0.22
NATIVE_QUEUE_RECOVERED_NOTICE = "已入队，正在同步执行状态；可取消"
NATIVE_QUEUE_UNKNOWN_NOTICE = "已入队，无法确认能否自动开始；可等待或取消，不会自动重发"
NATIVE_QUEUE_MISSING_NOTICE = "Codex 队列里已没有这条指令，执行结果不确定；可关闭待确认，不会重发"
NATIVE_QUEUE_DELIVERED_NOTICE = "电脑已收到并开始执行，未找到本轮结束记录；不会重发"
NATIVE_QUEUE_UNCONFIRMED_NOTICE = "已关闭待确认：此前是否执行仍未知，Starly 不会重发"
NATIVE_QUEUE_RESUME_CHECKING = "已恢复会话，正在核对原指令是否开始；不会重发"
NATIVE_QUEUE_OTHER_ITEMS = "已入队，后台未加载且还有其他排队指令；请在电脑核对或取消"
NATIVE_QUEUE_CONTINUE_EXPIRED = "继续执行请求已过期；原指令未重发，请刷新队列核对"
NATIVE_QUEUE_CONTINUE_MAX_MS = 60000
NATIVE_QUEUE_FAST_WINDOW = 120.0
NATIVE_STEER_STALE = "当前轮已变化或无法核对，未引导；请刷新队列"
NATIVE_STEER_TAKING = "原队列移出结果待核对；不会发送引导或重发"
NATIVE_STEER_DETACHED = "未引导：原队列项已移出，指令仍保留，可手动放回队列"
NATIVE_STEER_SENDING = "引导结果待核对；请勿重复发送"
NATIVE_STEER_ACCEPTED = "已引导当前轮，等待同步执行记录"
CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home())) / APP_NAME
CONFIG_PATH = CONFIG_DIR / "config.json"
LOG_PATH = CONFIG_DIR / "bridge.log"
SINGLE_INSTANCE_MUTEX = "Local\\StarlyBridge.SingleInstance"
_single_instance_handle: int | None = None
READ_MESSAGE_TYPES = {"codex_snapshot_request", "codex_queue_snapshot_request", "codex_queue_receipt_request", "codex_metrics_request",
                      "codex_thread_request", "codex_resource_request", "codex_activity_detail_request"}


class RolloutEventHandler(FileSystemEventHandler):  # type: ignore[misc,valid-type]
    def __init__(self, callback) -> None:
        super().__init__()
        self.callback = callback

    def on_created(self, event: FileSystemEvent) -> None:
        self._handle(event)

    def on_modified(self, event: FileSystemEvent) -> None:
        self._handle(event)

    def on_moved(self, event: FileSystemEvent) -> None:
        destination = str(getattr(event, "dest_path", ""))
        if destination:
            self.callback(destination)

    def _handle(self, event: FileSystemEvent) -> None:
        if not bool(getattr(event, "is_directory", False)):
            self.callback(str(getattr(event, "src_path", "")))


def normalize_gateway_url(value: str) -> str:
    """Return a canonical Gateway /ws URL and reject insecure public transports."""
    raw = value.strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "wss://" + raw
    try:
        parsed = urllib.parse.urlsplit(raw)
        port = parsed.port
    except ValueError as error:
        raise ValueError("服务器地址或端口格式不正确") from error
    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").strip().lower()
    if not hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("服务器地址不能包含账号、查询参数或片段")
    local_hosts = {"127.0.0.1", "localhost", "::1"}
    if scheme != "wss" and not (scheme == "ws" and hostname in local_hosts):
        raise ValueError("公网服务器必须使用 wss:// 加密连接")
    path = parsed.path.rstrip("/")
    if path in ("", "/"):
        path = "/ws"
    if path != "/ws":
        raise ValueError("服务器地址路径必须为 /ws")
    rendered_host = f"[{hostname}]" if ":" in hostname else hostname
    rendered_port = f":{port}" if port is not None else ""
    return f"{scheme}://{rendered_host}{rendered_port}/ws"


def _approval_value(params: dict[str, object], *names: str) -> object:
    for name in names:
        value = params.get(name)
        if value not in (None, "", [], {}):
            return value
    for container_name in ("item", "request", "context", "commandExecution", "fileChange"):
        container = params.get(container_name)
        if isinstance(container, dict):
            for name in names:
                value = container.get(name)
                if value not in (None, "", [], {}):
                    return value
    return ""


def normalize_approval(method: str, params: dict[str, object]) -> dict[str, object]:
    """Add stable, display-safe approval context and conservative risk metadata."""
    normalized = dict(params)
    if method == "item/tool/requestUserInput":
        normalized["questions"] = ordinary_questions(params.get("questions"))
    command_value = _approval_value(params, "command", "cmd", "commandLine")
    if isinstance(command_value, list):
        command = " ".join(str(part) for part in command_value)
    else:
        command = str(command_value or "")
    cwd = str(_approval_value(params, "cwd", "workingDirectory", "workdir") or "")
    reason = str(_approval_value(params, "reason", "message", "justification") or "")
    permissions_value = _approval_value(params, "permissions", "requestedPermissions")
    permissions = permissions_value if isinstance(permissions_value, dict) else {}
    permission_summary = ", ".join(
        f"{key}={json.dumps(value, ensure_ascii=False, separators=(',', ':'))}"
        for key, value in sorted(permissions.items()))

    risk_reasons: list[str] = []
    command_lower = command.lower()
    destructive_patterns = (
        r"\b(rm|rmdir|del|erase|format|diskpart|shutdown|reboot|sudo|runas)\b",
        r"\b(remove-item|clear-disk|format-volume|stop-computer|restart-computer)\b",
        r"\b(set-content|add-content|out-file|move-item|copy-item|rename-item)\b",
        r"\bgit\s+(reset\s+--hard|clean\s+-[a-z]*f)",
        r"\b(reg\s+delete|bcdedit|cipher\s+/w)\b",
        r"\b(invoke-expression|iex)\b",
    )
    if any(re.search(pattern, command_lower) for pattern in destructive_patterns):
        risk_reasons.append("命令可能删除数据、修改系统状态或提升权限")
    if method == "item/permissions/requestApproval" or permissions:
        risk_reasons.append("操作请求扩大当前权限范围")
    if re.search(r"(?:curl|wget|irm|invoke-webrequest).*(?:\||iex|sh\b|bash\b)", command_lower):
        risk_reasons.append("命令可能下载并直接执行远程内容")

    high_risk = bool(risk_reasons)
    risk_level = "high" if high_risk else (
        "medium" if method in (
            "item/commandExecution/requestApproval", "item/fileChange/requestApproval") else "low")
    if not risk_reasons and risk_level == "medium":
        risk_reasons.append("操作将执行命令或修改文件，请核对内容")

    normalized.update({
        "approvalMethod": method,
        "command": command,
        "cwd": cwd,
        "reason": reason,
        "permissions": permissions,
        "permissionsSummary": permission_summary,
        "riskLevel": risk_level,
        "riskReasons": risk_reasons,
        "highRisk": high_risk,
    })
    return normalized


def open_codex_thread(thread_id: str) -> bool:
    if os.name != "nt" or not thread_id:
        return False
    try:
        os.startfile(f"codex://threads/{urllib.parse.quote(thread_id, safe='')}")
        return True
    except OSError:
        return False


CODEX_COMPOSER_FOCUS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [Console]::OutputEncoding
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class StarlyCodexUi {
  [StructLayout(LayoutKind.Sequential)]
  public struct RECT { public int Left, Top, Right, Bottom; }
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int command);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(
    uint flags, uint dx, uint dy, uint data, UIntPtr extra);
}
'@
function Test-ComposerFocus([int]$processId) {
  try {
    $focused = [System.Windows.Automation.AutomationElement]::FocusedElement
    if ([StarlyCodexUi]::GetForegroundWindow() -ne $handle -or
        $focused.Current.ProcessId -ne $processId -or
        $focused.Current.ClassName -notmatch '(^| )ProseMirror( |$)') { return $false }
    $pattern = $null
    if ($focused.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$pattern)) {
      $draft = $pattern.Current.Value
    } elseif ($focused.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$pattern)) {
      $draft = $pattern.DocumentRange.GetText(32)
    } else { exit 5 }
    if (($draft -replace '[\r\n\u200B\uFEFF]', '').Length -gt 0) { exit 4 }
    return $true
  } catch { return $false }
}
function Invoke-ComposerFocus($element, [int]$processId) {
  try {
    $element.SetFocus()
    Start-Sleep -Milliseconds 100
    if (Test-ComposerFocus $processId) { return $true }
  } catch {}
  try {
    $rect = $element.Current.BoundingRectangle
    if ($rect.Width -lt 1 -or $rect.Height -lt 1) { return $false }
    $clickX = [int]($rect.X + $rect.Width / 2)
    $clickY = [int]($rect.Y + [Math]::Min($rect.Height / 2, $rect.Height - 12))
    if ([StarlyCodexUi]::GetForegroundWindow() -ne $handle) { exit 6 }
    [StarlyCodexUi]::SetCursorPos($clickX, $clickY) | Out-Null
    [StarlyCodexUi]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero)
    [StarlyCodexUi]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero)
    Start-Sleep -Milliseconds 140
    return (Test-ComposerFocus $processId)
  } catch { return $false }
}
$threadLabel = $env:STARLY_CODEX_THREAD_TITLE
$deadline = [DateTime]::UtcNow.AddSeconds(12)
while ([DateTime]::UtcNow -lt $deadline) {
  # Reading Chromium's UI Automation tree can block while navigation is in
  # progress. Get the native top-level handle directly from the process.
  $handle = [IntPtr]::Zero
  $mainProcessId = 0
  $windowRect = [StarlyCodexUi+RECT]::new()
  $mainArea = 0
  $processes = @(Get-Process ChatGPT,Codex -ErrorAction SilentlyContinue | Where-Object {
    try { $_.Path -like '*OpenAI.Codex_*' } catch { $false }
  })
  foreach ($process in $processes) {
    $candidateHandle = [IntPtr]$process.MainWindowHandle
    if ($candidateHandle -eq [IntPtr]::Zero) { continue }
    $candidateRect = [StarlyCodexUi+RECT]::new()
    if (-not [StarlyCodexUi]::GetWindowRect($candidateHandle, [ref]$candidateRect)) { continue }
    $area = ($candidateRect.Right - $candidateRect.Left) * ($candidateRect.Bottom - $candidateRect.Top)
    if ($area -gt $mainArea) {
      $handle = $candidateHandle
      $mainProcessId = $process.Id
      $windowRect = $candidateRect
      $mainArea = $area
    }
  }
  if ($handle -eq [IntPtr]::Zero -or $mainArea -lt 300000) {
    Start-Sleep -Milliseconds 350
    continue
  }

  [StarlyCodexUi]::ShowWindow($handle, 9) | Out-Null
  [StarlyCodexUi]::SetForegroundWindow($handle) | Out-Null
  Start-Sleep -Milliseconds 160
  [StarlyCodexUi]::GetWindowRect($handle, [ref]$windowRect) | Out-Null
  $windowWidth = $windowRect.Right - $windowRect.Left
  $windowHeight = $windowRect.Bottom - $windowRect.Top

  # Locate the real contenteditable control first. This keeps working when a
  # browser, terminal, or preview is docked beside the Codex conversation.
  try {
    $root = [System.Windows.Automation.AutomationElement]::FromHandle($handle)
    $candidates = @()
    foreach ($element in $root.FindAll(
        [System.Windows.Automation.TreeScope]::Descendants,
        [System.Windows.Automation.Condition]::TrueCondition)) {
      try {
        $rect = $element.Current.BoundingRectangle
        $bottom = $rect.Y + $rect.Height
        $insideWindow = $rect.X -ge $windowRect.Left -and
          $rect.X + $rect.Width -le $windowRect.Right -and
          $rect.Y -ge $windowRect.Top -and $bottom -le $windowRect.Bottom
        if ($element.Current.ProcessId -eq $mainProcessId -and
            $element.Current.ClassName -match '(^| )ProseMirror( |$)' -and
            -not $element.Current.IsOffscreen -and $element.Current.IsEnabled -and
            $insideWindow -and $rect.Width -ge 160 -and $rect.Height -ge 32 -and
            $bottom -ge ($windowRect.Top + $windowHeight * 0.55)) {
          $candidates += [PSCustomObject]@{
            Element = $element
            Left = $rect.X
            Bottom = $bottom
          }
        }
      } catch {}
    }
    # The Codex conversation is the left-most content pane when another tool
    # is docked on the right. Bottom position breaks ties between candidates.
    foreach ($candidate in @($candidates | Sort-Object Left,
        @{Expression='Bottom'; Descending=$true})) {
      if (Invoke-ComposerFocus $candidate.Element $mainProcessId) {
        Write-Output ('FOCUSED|' + $handle.ToInt64() + '|' + $mainProcessId)
        exit 0
      }
    }
  } catch {}

  # Coordinate fallback tries the left conversation pane first, then wider
  # layouts. Every click is verified before any keyboard input is injected.
  foreach ($bottomOffset in @(72, 108, 145)) {
    foreach ($widthFactor in @(0.35, 0.50, 0.62, 0.74)) {
      $clickX = [int]($windowRect.Left + $windowWidth * $widthFactor)
      $clickY = [int]($windowRect.Bottom - $bottomOffset)
      if ([StarlyCodexUi]::GetForegroundWindow() -ne $handle) { exit 6 }
      [StarlyCodexUi]::SetCursorPos($clickX, $clickY) | Out-Null
      [StarlyCodexUi]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero)
      [StarlyCodexUi]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero)
      Start-Sleep -Milliseconds 160
      if (Test-ComposerFocus $mainProcessId) {
        Write-Output ('FOCUSED|' + $handle.ToInt64() + '|' + $mainProcessId)
        exit 0
      }
    }
  }
  Start-Sleep -Milliseconds 300
}
Write-Output ('TASK_NOT_READY|' + $threadLabel)
exit 3
"""


def focus_codex_composer(thread_title: str) -> tuple[bool, str]:
    flags = 0x08000000 if os.name == "nt" else 0
    environment = os.environ.copy()
    environment["STARLY_CODEX_THREAD_TITLE"] = thread_title
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", CODEX_COMPOSER_FOCUS_SCRIPT],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=16,
            creationflags=flags,
            env=environment,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return False, f"无法调用 Windows UI Automation：{error}"
    output = result.stdout.strip()
    if result.returncode == 0 and re.fullmatch(r"FOCUSED\|[1-9]\d*\|[1-9]\d*", output):
        return True, output
    if result.returncode == 4:
        return False, "桌面输入框已有草稿，未粘贴或发送，请先在电脑处理草稿"
    if result.returncode in (5, 6):
        return False, "无法确认桌面输入框为空且在前台，已暂停发送"
    detail = output or result.stderr.strip() or f"退出码 {result.returncode}"
    return False, f"未找到 Codex 桌面端输入框（{detail}）"


def desktop_model_labels(model: str) -> list[str]:
    value = model.strip()
    if not value:
        return []
    labels = [value]
    pretty = re.sub(r"^gpt-", "GPT-", value, flags=re.IGNORECASE)
    parts = pretty.split("-")
    if len(parts) >= 3:
        labels.extend([pretty, "-".join(parts[1:]), " ".join(parts[1:])])
    return list(dict.fromkeys(label for label in labels if label))


def desktop_effort_labels(effort: str) -> list[str]:
    return {
        "none": ["None", "无"], "minimal": ["Minimal", "最低"],
        "low": ["Low", "低"], "medium": ["Medium", "中"],
        "high": ["High", "高"], "xhigh": ["Extra high", "XHigh", "极高"],
        "max": ["Max", "最高"], "ultra": ["Ultra", "超高"],
    }.get(effort.strip().lower(), [effort.strip()] if effort.strip() else [])


def desktop_permission_labels(permission_mode: str) -> list[str]:
    return {
        "default": ["Default permissions", "Ask for approval", "Default", "默认权限", "请求批准", "请求审批"],
        "autoapprove": ["Auto-review", "Auto review", "Approve for me", "自动审批", "自动审核", "代我审批"],
        "readonly": ["Read only", "Read-only", "只读"],
        "fullaccess": ["Full access", "完全访问权限", "完全访问"],
    }.get(permission_mode.strip().lower(), [])


def desktop_speed_labels(service_tier: str) -> list[str]:
    return {
        "fast": ["Fast", "Priority", "快速"],
        "priority": ["Fast", "Priority", "快速"],
        "standard": ["Standard", "标准"],
    }.get(service_tier.strip().lower(), [])


CODEX_COMPOSER_SETTINGS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class StarlyCodexSettingsUi {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int command);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f,uint x,uint y,uint d,UIntPtr e);
}
'@
function Split-Labels([string]$value) {
  if ([string]::IsNullOrWhiteSpace($value)) { return @() }
  return @($value -split [char]31 | Where-Object { $_ })
}
function Matches([string]$name, [string[]]$labels, [bool]$triggerMatch = $false) {
  $name = $name.Trim()
  foreach ($label in $labels) {
    if ($name.Equals($label, [StringComparison]::OrdinalIgnoreCase) -or
        (($label.Length -gt 2 -or $triggerMatch) -and
         $name.IndexOf($label, [StringComparison]::OrdinalIgnoreCase) -ge 0)) { return $true }
  }
  return $false
}
function Invoke-Element($element) {
  try { ($element.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)).Invoke(); return $true } catch {}
  try { ($element.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern)).Select(); return $true } catch {}
  try {
    $r = $element.Current.BoundingRectangle
    [StarlyCodexSettingsUi]::SetCursorPos([int]($r.X+$r.Width/2),[int]($r.Y+$r.Height/2)) | Out-Null
    [StarlyCodexSettingsUi]::mouse_event(2,0,0,0,[UIntPtr]::Zero)
    [StarlyCodexSettingsUi]::mouse_event(4,0,0,0,[UIntPtr]::Zero)
    return $true
  } catch { return $false }
}
function Descendants($root) {
  return @($root.FindAll([System.Windows.Automation.TreeScope]::Descendants,
    [System.Windows.Automation.Condition]::TrueCondition))
}
function Select-Value($root, [string[]]$triggers, [string[]]$options, [string]$kind) {
  if ($options.Count -eq 0) { return }
  $all = Descendants $root
  foreach ($element in $all) {
    try {
      $type = $element.Current.ControlType
      if (($type -eq [System.Windows.Automation.ControlType]::Button -or
           $type -eq [System.Windows.Automation.ControlType]::MenuItem -or
           $type -eq [System.Windows.Automation.ControlType]::ListItem) -and
          (Matches $element.Current.Name $options)) { return }
    } catch {}
  }
  $trigger = $null
  foreach ($element in $all) {
    try {
      if ($element.Current.ControlType -eq [System.Windows.Automation.ControlType]::Button -and
          (Matches $element.Current.Name $triggers $true)) { $trigger = $element; break }
    } catch {}
  }
  # Current Desktop combines model/effort/speed in a button labelled with the
  # selected model (e.g. "6.1 Sol High"), not "Open model picker". Open that
  # composer button first, then select the named row of its nested menu.
  if ($null -eq $trigger -and $kind -in @('model','effort','speed')) {
    $window = $root.Current.BoundingRectangle
    foreach ($element in $all) {
      try {
        $r = $element.Current.BoundingRectangle
        if ($element.Current.ControlType -eq [System.Windows.Automation.ControlType]::Button -and
            -not $element.Current.IsOffscreen -and $element.Current.IsEnabled -and
            $r.Width -gt 30 -and $r.Width -lt 600 -and $r.Height -gt 10 -and $r.Height -lt 100 -and
            $r.Y -gt ($window.Y + $window.Height * 0.55) -and
            $element.Current.Name -match '(?i)(\d+\.\d+|\b(Sol|Astra|Terra|Luna)\b)') {
          $trigger = $element; break
        }
      } catch {}
    }
  }
  if ($null -eq $trigger -or -not (Invoke-Element $trigger)) { throw "trigger:$kind" }
  for ($depth = 0; $depth -lt 3; $depth++) {
    Start-Sleep -Milliseconds 220
    $all = Descendants $root
    foreach ($element in $all) {
      try {
        if (-not $element.Current.IsOffscreen -and $element.Current.IsEnabled -and
            (Matches $element.Current.Name $options)) {
          if (Invoke-Element $element) { Start-Sleep -Milliseconds 180; return }
        }
      } catch {}
    }
    $row = $null
    foreach ($element in $all) {
      try {
        if (-not $element.Current.IsOffscreen -and $element.Current.IsEnabled -and
            (Matches $element.Current.Name $triggers $true)) { $row = $element; break }
      } catch {}
    }
    if ($null -eq $row -or -not (Invoke-Element $row)) { break }
  }
  throw "option:$kind"
}
$process = @(Get-Process ChatGPT -ErrorAction SilentlyContinue | Where-Object {
  try { $_.Path -like '*OpenAI.Codex_*' -and $_.MainWindowHandle -ne 0 } catch { $false }
} | Sort-Object { $_.MainWindowHandle } | Select-Object -First 1)
if ($process.Count -eq 0) { Write-Output 'SETTING_FAILED|window'; exit 3 }
$handle = [IntPtr]$process[0].MainWindowHandle
[StarlyCodexSettingsUi]::ShowWindow($handle,9) | Out-Null
[StarlyCodexSettingsUi]::SetForegroundWindow($handle) | Out-Null
Start-Sleep -Milliseconds 250
$deadline = [DateTime]::UtcNow.AddSeconds(12)
$lastError = 'task-not-ready'
while ([DateTime]::UtcNow -lt $deadline) {
  try {
    $root = [System.Windows.Automation.AutomationElement]::FromHandle($handle)
    Select-Value $root @('Open model picker','Select model','Model','模型','选择模型') (Split-Labels $env:STARLY_MODEL_LABELS) 'model'
    Select-Value $root @('Reasoning effort','Effort','推理强度') (Split-Labels $env:STARLY_EFFORT_LABELS) 'effort'
    Select-Value $root @('Speed','Service tier','速度') (Split-Labels $env:STARLY_SPEED_LABELS) 'speed'
    Select-Value $root @('Default permissions','Auto-review','Read only','Full access','Permissions','Approval','Sandbox','权限','完全访问','默认权限','自动审批','只读') (Split-Labels $env:STARLY_PERMISSION_LABELS) 'permission'
    Write-Output 'CONFIGURED'; exit 0
  } catch { $lastError = $_.Exception.Message; Start-Sleep -Milliseconds 350 }
}
Write-Output ('SETTING_FAILED|' + $lastError); exit 4
"""


def configure_codex_composer(model: str, effort: str, permission_mode: str,
                             service_tier: str) -> tuple[bool, str]:
    if not any((model, effort, permission_mode, service_tier)):
        return True, "设置与当前任务一致"
    environment = os.environ.copy()
    environment["STARLY_MODEL_LABELS"] = "\x1f".join(desktop_model_labels(model))
    environment["STARLY_EFFORT_LABELS"] = "\x1f".join(desktop_effort_labels(effort))
    environment["STARLY_SPEED_LABELS"] = "\x1f".join(desktop_speed_labels(service_tier))
    environment["STARLY_PERMISSION_LABELS"] = "\x1f".join(
        desktop_permission_labels(permission_mode))
    flags = 0x08000000 if os.name == "nt" else 0
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             CODEX_COMPOSER_SETTINGS_SCRIPT], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=18,
            creationflags=flags, env=environment, check=False)
    except (OSError, subprocess.SubprocessError) as error:
        return False, f"无法设置 Codex 桌面输入框：{error}"
    output = result.stdout.strip()
    if result.returncode == 0 and output.endswith("CONFIGURED"):
        return True, output
    detail = output or result.stderr.strip() or f"退出码 {result.returncode}"
    if "option:permission" in detail and permission_mode == "readOnly":
        return False, "当前 Codex 桌面权限菜单未提供只读选项；请使用后台模式或先在电脑配置只读权限档案。未发送指令，也未提高权限。"
    return False, f"Codex 桌面选项定位失败：{detail}"


def acquire_single_instance() -> bool:
    global _single_instance_handle
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, False, SINGLE_INSTANCE_MUTEX)
    if not handle:
        return False
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return False
    _single_instance_handle = int(handle)
    return True


def is_port_available(port: int) -> bool:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def find_available_port(preferred: int = DEFAULT_PORT) -> int:
    candidates = ([preferred] if 1 <= preferred <= 65535 else []) + [
        port for port in range(DEFAULT_PORT, DEFAULT_PORT + 100) if port != preferred
    ]
    for port in candidates:
        if is_port_available(port):
            return port
    raise RuntimeError("未找到可用的局域网监听端口")


def is_workstation_locked() -> bool:
    """Return whether Windows is currently showing its secure lock desktop."""
    if os.name != "nt":
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user32.OpenInputDesktop.restype = wintypes.HANDLE
    user32.SwitchDesktop.argtypes = [wintypes.HANDLE]
    user32.SwitchDesktop.restype = wintypes.BOOL
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    user32.CloseDesktop.restype = wintypes.BOOL
    desktop = user32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
    if not desktop:
        return True
    try:
        return not bool(user32.SwitchDesktop(desktop))
    finally:
        user32.CloseDesktop(desktop)


def normalize_phone_display_name(value: str) -> str:
    name = value.strip()
    if len(name) > MAX_PHONE_DISPLAY_NAME or any(not char.isprintable() for char in name):
        raise ValueError(f"名称须为 {MAX_PHONE_DISPLAY_NAME} 字以内的单行文字")
    return name


def load_phone_display_names(raw_names: object) -> dict[str, str]:
    names: dict[str, str] = {}
    if not isinstance(raw_names, dict):
        return names
    for device_id, value in raw_names.items():
        if not (isinstance(device_id, str) and 0 < len(device_id) <= 128 and isinstance(value, str)):
            continue
        try:
            name = normalize_phone_display_name(value)
        except ValueError:
            continue
        if name:
            names[device_id] = name
    return names


class BridgeConfig:
    def __init__(self, port: int = DEFAULT_PORT, token: str = "",
                 pairing_code: str = "", gateway_url: str = "",
                 gateway_pairing_id: str = "", gateway_last_seq: int = 0,
                 gateway_send_counter: int = 0,
                 gateway_received_counters: dict[str, int] | None = None,
                 gateway_private_key: str = "", gateway_public_key: str = "",
                 gateway_session_token: str = "", gateway_token: str = "",
                 gateway_device_credential: str = "",
                 gateway_device_id: str = "",
                 autostart_enabled: bool = True,
                 gateway_peer_public_keys: dict[str, str] | None = None,
                 gateway_peer_trust_initialized: bool = False,
                 gateway_verified_peer_keys: dict[str, str] | None = None,
                 revoked_phone_ids: set[str] | None = None,
                 phone_display_names: dict[str, str] | None = None,
                 reported_phone_names: dict[str, str] | None = None,
                 native_questions_enabled: bool = True,
                 gateway_migration_from: str = "") -> None:
        self.port = port
        self.token = token or secrets.token_urlsafe(32)
        self.pairing_code = pairing_code if self._is_valid_pairing_code(pairing_code) else self.new_pairing_code()
        self.gateway_url = gateway_url.strip()
        # Set only for a deliberate move of the *same* gateway database.
        # An ordinary server edit or temporary environment override must not
        # cause previously paired phones to redirect their credentials.
        self.gateway_migration_from = gateway_migration_from.strip()
        self.gateway_pairing_id = gateway_pairing_id.strip() or secrets.token_hex(16)
        self.gateway_last_seq = max(0, gateway_last_seq)
        self.gateway_send_counter = max(0, gateway_send_counter)
        self.gateway_received_counters = dict(gateway_received_counters or {})
        self.gateway_peer_public_keys = dict(gateway_peer_public_keys or {})
        self.gateway_peer_trust_initialized = bool(gateway_peer_trust_initialized)
        self.gateway_verified_peer_keys = dict(gateway_verified_peer_keys or {})
        self.revoked_phone_ids = set(revoked_phone_ids or ())
        self.phone_display_names = dict(phone_display_names or {})
        self.reported_phone_names = dict(reported_phone_names or {})
        if not gateway_private_key or not gateway_public_key:
            gateway_private_key, gateway_public_key = generate_device_identity()
        self.gateway_private_key = gateway_private_key
        self.gateway_public_key = gateway_public_key
        self.gateway_session_token = gateway_session_token
        self.gateway_token = gateway_token or self.token
        self.gateway_device_credential = gateway_device_credential
        self.gateway_device_id = (gateway_device_id.strip() or
                                  f"bridge-{secrets.token_hex(12)}")
        self.autostart_enabled = bool(autostart_enabled)
        self.native_questions_enabled = native_questions_enabled is True
        self._save_lock = threading.RLock()
        self._protected_fields: dict[str, tuple[bytes, str]] = {}
        self._saved_digest: bytes | None = None

    @property
    def gateway_enabled(self) -> bool:
        return self.gateway_url.startswith("wss://") or self.gateway_url.startswith("ws://127.0.0.1")

    @staticmethod
    def _is_valid_pairing_code(value: str) -> bool:
        return len(value) == 6 and value.isascii() and value.isdigit()

    @staticmethod
    def new_pairing_code() -> str:
        return f"{secrets.randbelow(1_000_000):06d}"

    def rotate_pairing_code(self) -> None:
        previous = self.pairing_code
        while self.pairing_code == previous:
            self.pairing_code = self.new_pairing_code()

    @classmethod
    def load(cls) -> "BridgeConfig":
        try:
            raw_config = CONFIG_PATH.read_text(encoding="utf-8")
        except FileNotFoundError:
            if bridge_migration.packaged():
                raise RuntimeError("迁移时找不到原配置，未创建新配对") from None
            config = cls()
            config.save()
            return config
        except OSError as error:
            raise RuntimeError("无法读取桥接配置；原文件已保留，请检查或从备份恢复") from error
        try:
            data = json.loads(raw_config)
            if not isinstance(data, dict):
                raise ValueError("invalid bridge configuration")
            port = int(data.get("port", DEFAULT_PORT))
            protected_token = str(data.get("token_protected", ""))
            plaintext_token = str(data.get("token", ""))
            token = (unprotect_secret(protected_token) if protected_token else plaintext_token) or \
                secrets.token_urlsafe(32)
            protected_gateway_token = str(data.get("gateway_token_protected", ""))
            plaintext_gateway_token = str(data.get("gateway_token", ""))
            environment_gateway_token = os.environ.get("STARLY_GATEWAY_TOKEN", "").strip()
            gateway_token = environment_gateway_token or (
                unprotect_secret(protected_gateway_token) if protected_gateway_token else
                plaintext_gateway_token or token)
            needs_secret_migration = bool(
                plaintext_token or not protected_token or plaintext_gateway_token or
                environment_gateway_token or
                (gateway_token and not protected_gateway_token))
            pairing_code = str(data.get("pairing_code", ""))
            gateway_url = os.environ.get(
                "STARLY_GATEWAY_URL", str(data.get("gateway_url", ""))).strip()
            gateway_pairing_id = os.environ.get(
                "STARLY_GATEWAY_PAIRING_ID", str(data.get("gateway_pairing_id", ""))).strip()
            if bridge_migration.packaged():
                # Only the inspected profile can supply the identity and endpoint.
                # Empty environment variables must not switch off the gateway.
                gateway_pairing_id = str(data["gateway_pairing_id"]).strip()
                gateway_url = str(data.get("gateway_url", "")).strip()
                gateway_token = unprotect_secret(protected_gateway_token)
            gateway_last_seq = int(data.get("gateway_last_seq", 0) or 0)
            gateway_send_counter = int(data.get("gateway_send_counter", 0) or 0)
            raw_received_counters = data.get("gateway_received_counters", {})
            gateway_received_counters = {
                str(key): max(0, int(value))
                for key, value in raw_received_counters.items()
            } if isinstance(raw_received_counters, dict) else {}
            protected_private_key = str(data.get("gateway_private_key_protected", ""))
            gateway_private_key = (unprotect_secret(protected_private_key)
                                   if protected_private_key else "")
            gateway_public_key = str(data.get("gateway_public_key", ""))
            needs_identity_migration = not gateway_private_key or not gateway_public_key
            protected_session_token = str(data.get("gateway_session_token_protected", ""))
            gateway_session_token = (unprotect_secret(protected_session_token)
                                     if protected_session_token else "")
            protected_device_credential = str(
                data.get("gateway_device_credential_protected", ""))
            gateway_device_credential = (unprotect_secret(protected_device_credential)
                                         if protected_device_credential else "")
            gateway_device_id = str(data.get("gateway_device_id", "")).strip()
            autostart_enabled = bool(data.get("autostart_enabled", True))
            raw_peer_keys = data.get("gateway_peer_public_keys", {})
            peer_keys = ({str(key): str(value) for key, value in raw_peer_keys.items()
                          if key and value} if isinstance(raw_peer_keys, dict) else {})
            peer_trust_initialized = bool(data.get("gateway_peer_trust_initialized", False))
            raw_verified_keys = data.get("gateway_verified_peer_keys", {})
            verified_keys = ({str(key): str(value) for key, value in raw_verified_keys.items()
                              if key and value} if isinstance(raw_verified_keys, dict) else {})
            revoked_phone_ids = data.get("revoked_phone_ids", [])
            revoked_phone_ids = ({value for value in revoked_phone_ids
                                  if isinstance(value, str) and 0 < len(value) <= 128}
                                 if isinstance(revoked_phone_ids, list) else set())
            phone_display_names = load_phone_display_names(data.get("phone_display_names"))
            reported_names = load_phone_display_names(data.get("reported_phone_names"))
            reported_names = dict(list(reported_names.items())[-MAX_REPORTED_PHONE_NAMES:])
            # Existing installations were registered under the hostname. Keep
            # that identity when migrating an already-issued device credential.
            if not gateway_device_id and gateway_device_credential:
                gateway_device_id = socket.gethostname()
            needs_device_id_migration = not str(data.get("gateway_device_id", "")).strip()
            if not 1 <= port <= 65535 or len(token) < 32 or len(gateway_token) < 32:
                raise ValueError("invalid config")
            config = cls(port, token, pairing_code, gateway_url,
                         gateway_pairing_id, gateway_last_seq,
                         gateway_send_counter, gateway_received_counters,
                         gateway_private_key, gateway_public_key, gateway_session_token,
                         gateway_token, gateway_device_credential, gateway_device_id,
                         autostart_enabled, peer_keys, peer_trust_initialized, verified_keys,
                         revoked_phone_ids, phone_display_names, reported_names,
                         native_questions_enabled=data.get("native_questions_enabled", True) is True,
                         gateway_migration_from=(
                             str(data.get("gateway_migration_from", ""))
                             if gateway_url == data.get("gateway_url") and
                             gateway_pairing_id == data.get("gateway_pairing_id") else ""))
            if (pairing_code != config.pairing_code or needs_secret_migration or
                    needs_identity_migration or needs_device_id_migration or
                    "autostart_enabled" not in data):
                if not bridge_migration.packaged():
                    config.save()
            return config
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as error:
            # A malformed or temporarily unreadable config is user data, not
            # a request to regenerate credentials and overwrite the original.
            raise RuntimeError("无法读取桥接配置；原文件已保留，请检查或从备份恢复") from error

    def set_native_questions_enabled(self, enabled: bool) -> None:
        with self._save_lock:
            previous = self.native_questions_enabled
            self.native_questions_enabled = enabled
            try:
                self.save()
            except Exception:
                self.native_questions_enabled = previous
                raise

    def set_phone_display_name(self, device_id: str, value: str, *, reported: bool = False) -> bool:
        if not 0 < len(device_id) <= 128:
            raise ValueError("无效的设备编号")
        name = normalize_phone_display_name(value)
        if reported and not name:
            return False
        field = "reported_phone_names" if reported else "phone_display_names"
        with self._save_lock:
            previous: dict[str, str] = getattr(self, field)
            if previous.get(device_id, "") == name:
                return False
            updated = dict(previous)
            updated.pop(device_id, None)
            if name:
                updated[device_id] = name
            if reported and len(updated) > MAX_REPORTED_PHONE_NAMES:
                updated.pop(next(iter(updated)))
            setattr(self, field, updated)
            try:
                self.save()
            except Exception:
                setattr(self, field, previous)
                raise
            return True

    def _protected_field(self, field: str) -> str:
        """Reuse this instance's DPAPI output only while that field is unchanged."""
        value = getattr(self, field)
        if not value:
            self._protected_fields.pop(field, None)
            return ""
        digest = hashlib.sha256(value.encode("utf-8")).digest()
        cached = self._protected_fields.get(field)
        if cached is None or cached[0] != digest:
            cached = (digest, protect_secret(value))
            self._protected_fields[field] = cached
        return cached[1]

    def save(self) -> None:
        with self._save_lock:
            serialized = json.dumps({
                "port": self.port,
                "token_protected": self._protected_field("token"),
                "gateway_token_protected": self._protected_field("gateway_token"),
                "pairing_code": self.pairing_code,
                "gateway_url": self.gateway_url,
                "gateway_migration_from": self.gateway_migration_from,
                "gateway_pairing_id": self.gateway_pairing_id,
                "gateway_device_id": self.gateway_device_id,
                "gateway_last_seq": self.gateway_last_seq,
                "gateway_send_counter": self.gateway_send_counter,
                "gateway_received_counters": self.gateway_received_counters,
                "gateway_peer_public_keys": self.gateway_peer_public_keys,
                "gateway_peer_trust_initialized": self.gateway_peer_trust_initialized,
                "gateway_verified_peer_keys": self.gateway_verified_peer_keys,
                "revoked_phone_ids": sorted(self.revoked_phone_ids),
                "phone_display_names": self.phone_display_names,
                "reported_phone_names": self.reported_phone_names,
                "gateway_private_key_protected": self._protected_field("gateway_private_key"),
                "gateway_public_key": self.gateway_public_key,
                "gateway_session_token_protected": self._protected_field("gateway_session_token"),
                "gateway_device_credential_protected": self._protected_field("gateway_device_credential"),
                "autostart_enabled": self.autostart_enabled,
                "native_questions_enabled": self.native_questions_enabled,
            }, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            digest = hashlib.sha256(serialized).digest()
            if digest == self._saved_digest:
                # Only duplicates take a small verification read. Don't trust
                # a missing/replaced file, even with matching size and mtime.
                try:
                    with CONFIG_PATH.open("rb") as current:
                        if current.read(len(serialized) + 1) == serialized:
                            return
                except OSError:
                    pass
            if not CONFIG_PATH.parent.is_dir():
                CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(
                prefix=f".{CONFIG_PATH.name}.", suffix=".tmp", dir=str(CONFIG_PATH.parent))
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(serialized)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, CONFIG_PATH)
                self._saved_digest = digest
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)


ULONG_PTR = wintypes.WPARAM


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("union",)
    _fields_ = [("type", wintypes.DWORD), ("union", INPUT_UNION)]


class WindowsInput:
    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004
    VK_CONTROL = 0x11
    VK_V = 0x56
    VK_RETURN = 0x0D
    SCAN_CONTROL = 0x1D
    SCAN_V = 0x2F
    SCAN_RETURN = 0x1C
    CF_DIB = 8
    GMEM_MOVEABLE = 0x0002

    def __init__(self) -> None:
        self.user32 = ctypes.windll.user32
        self.kernel32 = ctypes.windll.kernel32
        # ctypes assumes a 32-bit int return value unless a prototype is set.
        # HGLOBAL and the pointer returned by GlobalLock are 64-bit on this
        # build, so leaving the defaults truncates valid handles.
        self.kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        self.kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
        self.kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        self.kernel32.GlobalLock.restype = ctypes.c_void_p
        self.kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        self.kernel32.GlobalUnlock.restype = wintypes.BOOL
        self.kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
        self.kernel32.GlobalFree.restype = wintypes.HGLOBAL
        self.user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        self.user32.SetClipboardData.restype = wintypes.HANDLE

    def foreground_window(self) -> tuple[int, str, int]:
        hwnd = int(self.user32.GetForegroundWindow())
        title_length = int(self.user32.GetWindowTextLengthW(hwnd))
        title = ctypes.create_unicode_buffer(title_length + 1)
        self.user32.GetWindowTextW(hwnd, title, len(title))
        process_id = wintypes.DWORD()
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
        return hwnd, title.value or "未命名窗口", int(process_id.value)

    def _same_target(self, target: str) -> bool:
        hwnd, _, pid = self.foreground_window()
        return bool(hwnd and pid and target == f"FOCUSED|{hwnd}|{pid}")

    def type_text(self, text: str, submit_mode: str, target: str = "") -> tuple[bool, str]:
        hwnd, title, process_id = self.foreground_window()
        if hwnd == 0:
            return False, "电脑上没有活动窗口"
        if process_id == os.getpid():
            return False, "请先最小化 Starly，并在电脑上点中目标输入框"
        encoded = text.encode("utf-16-le")
        units = [int.from_bytes(encoded[index:index + 2], "little") for index in range(0, len(encoded), 2)]
        inputs: list[INPUT] = []
        for unit in units:
            inputs.append(self._keyboard_input(0, unit, self.KEYEVENTF_UNICODE))
            inputs.append(self._keyboard_input(0, unit, self.KEYEVENTF_UNICODE | self.KEYEVENTF_KEYUP))
        if target and not self._same_target(target):
            return False, "桌面焦点已改变，未输入文字，请在电脑核对"
        if not self._send(inputs):
            return False, "Windows 拒绝了文字输入；目标窗口可能以管理员权限运行"
        if submit_mode in ("enter", "ctrl_enter"):
            # UI frameworks process injected Unicode asynchronously. Give the
            # target enough time to commit the text before the physical-style
            # Enter event arrives, especially for longer messages.
            time.sleep(min(1.2, 0.3 + len(units) * 0.006))
            if target and not self._same_target(target):
                return False, "文字已输入，桌面焦点已改变，未按回车，请在电脑核对"
            if not self.press_submit(submit_mode)[0]:
                return False, "文字已输入，但 Windows 拒绝了发送快捷键"
        if submit_mode == "ctrl_enter":
            action = "输入并按 Ctrl+回车"
        elif submit_mode == "enter":
            action = "输入并按回车"
        else:
            action = "输入文字"
        return True, f"已向“{title}”{action}"

    def press_submit(self, submit_mode: str) -> tuple[bool, str]:
        if submit_mode == "ctrl_enter":
            _, title, process_id = self.foreground_window()
            if process_id == os.getpid():
                return False, "请先在电脑上点中目标输入框"
            inputs = [
                self._keyboard_input(self.VK_CONTROL, self.SCAN_CONTROL, 0),
                self._keyboard_input(self.VK_RETURN, self.SCAN_RETURN, 0),
                self._keyboard_input(self.VK_RETURN, self.SCAN_RETURN, self.KEYEVENTF_KEYUP),
                self._keyboard_input(self.VK_CONTROL, self.SCAN_CONTROL, self.KEYEVENTF_KEYUP),
            ]
            if not self._send(inputs):
                return False, "Windows 拒绝了 Ctrl+回车操作"
            return True, f"已向“{title}”按 Ctrl+回车"
        return self.press_enter()

    def paste_image(self, image_bytes: bytes | list[bytes], text: str,
                    submit_mode: str, target: str) -> tuple[bool, str]:
        images = image_bytes if isinstance(image_bytes, list) else [image_bytes]
        if not 1 <= len(images) <= MAX_IMAGES:
            return False, "图片数量无效"
        # Validate the entire selection before placing anything on the clipboard.
        for index, raw in enumerate(images, 1):
            try:
                with Image.open(io.BytesIO(raw)) as source:
                    if source.width * source.height > 25_000_000:
                        raise ValueError("图片尺寸过大")
                    source.verify()
            except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
                return False, f"第 {index} 张图片无效或尺寸过大，未粘贴"
        paste_inputs = [
            self._keyboard_input(self.VK_CONTROL, self.SCAN_CONTROL, 0),
            self._keyboard_input(self.VK_V, self.SCAN_V, 0),
            self._keyboard_input(self.VK_V, self.SCAN_V, self.KEYEVENTF_KEYUP),
            self._keyboard_input(self.VK_CONTROL, self.SCAN_CONTROL, self.KEYEVENTF_KEYUP),
        ]
        sequence = self.user32.GetClipboardSequenceNumber()
        for index, raw in enumerate(images, 1):
            if not self._same_target(target) or self.user32.GetClipboardSequenceNumber() != sequence:
                return False, "桌面焦点或剪贴板已改变，未提交，请在电脑核对"
            try:
                self._set_clipboard_image(raw)
            except (OSError, ValueError, RuntimeError, Image.DecompressionBombError):
                return False, f"第 {index} 张图片无法写入剪贴板，未提交，请核对电脑草稿"
            sequence = self.user32.GetClipboardSequenceNumber()
            if not self._same_target(target) or not self._send(paste_inputs):
                return False, f"第 {index} 张图片未能粘贴，未提交，请核对电脑草稿"
            # Do not replace the DIB while the desktop app is consuming Ctrl+V.
            time.sleep(0.45)
            if not self._same_target(target) or self.user32.GetClipboardSequenceNumber() != sequence:
                return False, "粘贴期间桌面焦点或剪贴板已改变，未提交，请核对电脑草稿"
        if text:
            return self.type_text(text, submit_mode, target)
        if submit_mode in ("enter", "ctrl_enter") and (
                not self._same_target(target) or not self.press_submit(submit_mode)[0]):
            return False, "图片已粘贴，未能提交，请核对电脑草稿"
        return True, f"已向桌面输入框粘贴 {len(images)} 张图片"

    def _set_clipboard_image(self, image_bytes: bytes) -> None:
        if not image_bytes or len(image_bytes) > MAX_IMAGE_BYTES:
            raise ValueError(f"图片大小必须不超过 {MAX_IMAGE_BYTES // (1024 * 1024)} MB")
        with Image.open(io.BytesIO(image_bytes)) as source:
            if source.width * source.height > 25_000_000:
                raise ValueError("图片尺寸过大")
            source.load()
            source.thumbnail((4096, 4096), Image.Resampling.LANCZOS)
            bitmap = source.convert("RGB")
        width, height = bitmap.size
        if width <= 0 or height <= 0 or width * height > 25_000_000:
            raise ValueError("图片尺寸过大")
        row_size = (width * 3 + 3) & ~3
        raw = bitmap.tobytes("raw", "BGR")
        pixels = bytearray(row_size * height)
        for row in range(height):
            source_start = row * width * 3
            target_start = (height - row - 1) * row_size
            pixels[target_start:target_start + width * 3] = \
                raw[source_start:source_start + width * 3]
        header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0,
                             len(pixels), 0, 0, 0, 0)
        dib = header + pixels
        kernel32 = self.kernel32
        user32 = self.user32
        handle = int(kernel32.GlobalAlloc(self.GMEM_MOVEABLE, len(dib)))
        if handle == 0:
            raise OSError("GlobalAlloc failed")
        locked = int(kernel32.GlobalLock(handle))
        if locked == 0:
            kernel32.GlobalFree(handle)
            raise OSError("GlobalLock failed")
        try:
            ctypes.memmove(locked, dib, len(dib))
        finally:
            kernel32.GlobalUnlock(handle)
        if not user32.OpenClipboard(0):
            kernel32.GlobalFree(handle)
            raise OSError("OpenClipboard failed")
        clipboard_owns_handle = False
        try:
            if not user32.EmptyClipboard():
                raise OSError("EmptyClipboard failed")
            if not user32.SetClipboardData(self.CF_DIB, handle):
                raise OSError("SetClipboardData failed")
            clipboard_owns_handle = True
        finally:
            user32.CloseClipboard()
            if not clipboard_owns_handle:
                kernel32.GlobalFree(handle)

    def press_enter(self) -> tuple[bool, str]:
        _, title, process_id = self.foreground_window()
        if process_id == os.getpid():
            return False, "请先在电脑上点中目标输入框"
        inputs = [
            self._keyboard_input(self.VK_RETURN, self.SCAN_RETURN, 0),
            self._keyboard_input(self.VK_RETURN, self.SCAN_RETURN, self.KEYEVENTF_KEYUP),
        ]
        if not self._send(inputs):
            return False, "Windows 拒绝了回车操作"
        return True, f"已向“{title}”按回车"

    def _keyboard_input(self, virtual_key: int, scan_code: int, flags: int) -> INPUT:
        return INPUT(
            type=self.INPUT_KEYBOARD,
            ki=KEYBDINPUT(virtual_key, scan_code, flags, 0, 0),
        )

    def _send(self, inputs: list[INPUT]) -> bool:
        if not inputs:
            return True
        array_type = INPUT * len(inputs)
        sent = int(self.user32.SendInput(len(inputs), array_type(*inputs), ctypes.sizeof(INPUT)))
        return sent == len(inputs)


class DiscoveryProtocol(asyncio.DatagramProtocol):
    """Small LAN-only bootstrap protocol for discovering and pairing Starly."""

    def __init__(self, server: "BridgeServer") -> None:
        self.server = server
        self.transport: asyncio.DatagramTransport | None = None
        self.failed_attempts: dict[str, list[float]] = {}
        self.successful_pairings: dict[tuple[str, str], tuple[float, dict[str, object]]] = {}

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        remote_ip = str(addr[0])
        if not self.server._is_allowed_address(remote_ip) or len(data) > 4096:
            return
        try:
            message = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        if not isinstance(message, dict) or message.get("version") != DISCOVERY_PROTOCOL_VERSION:
            return
        message_type = str(message.get("type", ""))
        nonce = str(message.get("nonce", ""))[:64]
        if not nonce:
            return
        if message_type == "starly_discover":
            self._send({
                "type": "starly_offer",
                "version": DISCOVERY_PROTOCOL_VERSION,
                "nonce": nonce,
                "computer": socket.gethostname(),
                "deviceId": self.server.config.gateway_device_id,
                "host": get_lan_ip(),
                "port": self.server.config.port,
                "pairingPort": DEFAULT_DISCOVERY_PORT,
            }, addr)
            return
        if message_type == "starly_pair":
            self._handle_pair(message, nonce, remote_ip, addr)

    def error_received(self, error: Exception) -> None:
        self.server.event_queue.put(("error", f"局域网发现异常：{error}"))

    def _handle_pair(self, message: dict[str, object], nonce: str,
                     remote_ip: str, addr: tuple[str, int]) -> None:
        now = time.monotonic()
        pairing_key = (remote_ip, nonce)
        cached = self.successful_pairings.get(pairing_key)
        if cached is not None and now - cached[0] < 30:
            self._send(cached[1], addr)
            return
        self.successful_pairings = {
            key: value for key, value in self.successful_pairings.items()
            if now - value[0] < 30
        }
        failures = [attempt for attempt in self.failed_attempts.get(remote_ip, [])
                    if now - attempt < PAIRING_FAILURE_WINDOW_SECONDS]
        self.failed_attempts[remote_ip] = failures
        if len(failures) >= PAIRING_FAILURE_LIMIT:
            self._send_pairing_error(nonce, "尝试次数过多，请一分钟后再试", addr)
            return
        supplied_code = str(message.get("code", ""))
        if not hmac.compare_digest(supplied_code, self.server.config.pairing_code):
            failures.append(now)
            self._send_pairing_error(nonce, "配对码不正确", addr)
            self.server.event_queue.put(("error", f"拒绝了来自 {remote_ip} 的错误六位配对码"))
            return

        self.failed_attempts.pop(remote_ip, None)
        response: dict[str, object] = {
            "type": "starly_paired",
            "version": DISCOVERY_PROTOCOL_VERSION,
            "nonce": nonce,
            "computer": socket.gethostname(),
            "deviceId": self.server.config.gateway_device_id,
            "host": get_lan_ip(),
            "port": self.server.config.port,
            "token": self.server.config.token,
        }
        self.successful_pairings[pairing_key] = (now, response)
        public_key = str(message.get("lanPublicKey", ""))
        if (re.fullmatch(r"[A-Za-z0-9+/]{59}=", public_key) and
                self.server.config.gateway_url.startswith("wss://") and
                self.server.gateway_client is not None and
                self.server.gateway_client.supports_lan_pairing_invite):
            response["publicInvitePending"] = True
            asyncio.create_task(self._send_public_invitation(response, addr, public_key))
        self._send(response, addr)
        self.server.config.rotate_pairing_code()
        self.server.config.save()
        self.server.event_queue.put(("pairing_code_changed", self.server.config.pairing_code))
        self.server.event_queue.put(("paired_bootstrap", f"手机已通过六位码配对：{remote_ip}"))

    async def _send_public_invitation(self, response: dict[str, object],
                                      addr: tuple[str, int], public_key: str) -> None:
        invite = await self.server.create_lan_public_invitation(public_key)
        response.pop("publicInvitePending", None)
        response.update(invite)
        self._send(response, addr)

    def _send_pairing_error(self, nonce: str, message: str,
                            addr: tuple[str, int]) -> None:
        self._send({
            "type": "starly_pair_error",
            "version": DISCOVERY_PROTOCOL_VERSION,
            "nonce": nonce,
            "message": message,
        }, addr)

    def _send(self, message: dict[str, object], addr: tuple[str, int]) -> None:
        if self.transport is None:
            return
        payload = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.transport.sendto(payload, addr)


def _visualization_bytes(path: Path, root: Path, thread_id: str) -> tuple[bytes, str]:
    """Bind the card to the actual bounded HTML, even if an editor preserved its mtime."""
    relative = path.relative_to(root)
    if (not thread_id or thread_id.casefold() not in
            [part.casefold() for part in relative.parts[:-1]] or path.suffix.lower() != ".html" or
            path.resolve(strict=True) != path):
        raise ValueError("可视化引用已失效")
    with path.open("rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 1_000_000:
            raise ValueError("可视化文件不可用")
        metadata = attachment_preview.revision(info)
        raw = handle.read(info.st_size + 1)
        if len(raw) != info.st_size or attachment_preview.revision(os.fstat(handle.fileno())) != metadata:
            raise ValueError("读取时原文件已变化")
    digest = hashlib.blake2s(metadata.encode("ascii"), digest_size=16)
    digest.update(raw)
    return raw, digest.hexdigest()


class _PageFiles:
    """A single projection's metadata; never authorize a subsequent open from this cache."""
    def __init__(self):
        self.entries: dict[str, tuple[Path, os.stat_result] | None] = {}
        self.roots: dict[str, Path] = {}
        self.html_versions: dict[tuple[Path, str], str] = {}
        self.goal: dict | None = None

    def lookup(self, raw: str) -> tuple[Path, os.stat_result] | None:
        if raw not in self.entries:
            try:
                path = Path(raw).resolve(strict=True)
                info = path.stat()
                self.entries[raw] = (path, info) if stat.S_ISREG(info.st_mode) else None
            except (OSError, ValueError, RuntimeError):
                self.entries[raw] = None
        return self.entries[raw]

    def root(self, name: str) -> Path:
        if name not in self.roots:
            self.roots[name] = (Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / name).resolve()
        return self.roots[name]

    def visualization_version(self, path: Path, thread_id: str) -> str:
        key = (path, thread_id)
        if key not in self.html_versions:
            try:
                _, version = _visualization_bytes(path, self.root("visualizations"), thread_id)
            except (OSError, RuntimeError, ValueError):
                version = ""
            self.html_versions[key] = version
        return self.html_versions[key]

    def prepare(self, paths: set[str], roots: set[str], html: set[str], thread_id: str) -> None:
        for name in roots:
            self.root(name)
        for path in paths:
            info = self.lookup(path)
            if info and path in html:
                self.visualization_version(info[0], thread_id)
        # A busy SQLite reader can wait for 200 ms. Keep it off the event
        # loop and sample goal state after any slow file lookups.
        with performance.measure("thread/goal"):
            self.goal = read_thread_goal(thread_id)

    @classmethod
    async def for_read(cls, page: dict) -> _PageFiles:
        files = cls()
        paths: set[str] = set()
        html: set[str] = set()
        roots: set[str] = set()
        for row in page.get("messages") or ():
            if not isinstance(row, dict) or not isinstance(row.get("resources"), list):
                continue
            for ref in row["resources"]:
                if not isinstance(ref, dict) or ref.get("unavailableReason") or ref.get("kind") in ("web", "inlineImage"):
                    continue
                if ref.get("rolloutPath"):
                    paths.add(str(ref["rolloutPath"]))
                    roots.update(("sessions", "archived_sessions"))
                elif ref.get("localPath"):
                    paths.add(str(ref["localPath"]).strip())
                    if ref.get("kind") == "visualization":
                        html.add(str(ref["localPath"]).strip())
                        roots.add("visualizations")
        with performance.measure("thread/files"):
            await asyncio.to_thread(files.prepare, paths, roots, html, str(page.get("id") or ""))
        return files


class BridgeServer:
    def __init__(self, config: BridgeConfig, event_queue: queue.Queue[tuple[str, str]]) -> None:
        self.config = config
        self.event_queue = event_queue
        self.input = WindowsInput()
        self.thread: threading.Thread | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.stop_event: asyncio.Event | None = None
        self.connections: set[object] = set()
        self.lan_close_tasks: set[asyncio.Task] = set()
        self.lan_phone_connections: dict[object, str] = {}
        self.codex: CodexAppServerClient | None = None
        self.codex_refresh_task: asyncio.Task[None] | None = None
        self.codex_snapshot_lock: asyncio.Lock | None = None
        self.codex_snapshot_cache: dict[bool, tuple[float, dict[str, object]]] = {}
        self.pending_desktop_open: set[str] = set()
        self.codex_poll_tasks: dict[str, asyncio.Task[None]] = {}
        self.codex_native_debounce: dict[str, asyncio.TimerHandle] = {}
        self.codex_native_push_locks: dict[str, asyncio.Lock] = {}
        self.codex_writer_release_task: asyncio.Task[None] | None = None
        self.codex_native_terminal_turns: dict[str, str] = {}
        self.rollout_observer: object | None = None
        self.rollout_debounce: dict[str, asyncio.TimerHandle] = {}
        self.rollout_running: set[str] = set()
        self.rollout_tasks: set[asyncio.Task] = set()
        self.rollout_dirty: set[str] = set()
        self.rollout_watch_finished: dict[str, float] = {}
        self.rollout_poll_task: asyncio.Task[None] | None = None
        self.rollout_poll_mtimes: dict[str, tuple[str, int, int]] = {}
        self.question_files: dict[str, Path] = {}
        self.question_catalog: dict[str, Path] = {}
        self.question_catalog_source: dict[str, tuple[str, int, int]] | None = None
        self.rollout_states: dict[str, dict[str, object]] = {}
        self.page_reads: dict[tuple, asyncio.Task] = {}
        self.discovery_transport: asyncio.DatagramTransport | None = None
        self.gateway_client: GatewayBridgeClient | None = None
        self.lan_public_invites: dict[str, asyncio.Future[dict[str, object]]] = {}
        self.gateway_task: asyncio.Task[None] | None = None
        self.gateway_connections: dict[str, GatewayRelayConnection] = {}
        self.rtc_peers: dict[str, object] = {}
        self.rtc_start_tasks: dict[str, asyncio.Task[None]] = {}
        self.rtc_ice_servers: list[object] = []
        self.rtc_ice_expires_at = 0
        self.rtc_ice_refresh: asyncio.TimerHandle | None = None
        self.codex_queue = CodexQueueStore(CONFIG_DIR / "codex_queue.json",
                                           defer_prune=bridge_migration.packaged())
        if bridge_migration.packaged() and self.codex_queue.load_error:
            raise RuntimeError("未能载入原始队列，未开启工作线程")
        self.file_stages = FileStages(CONFIG_DIR / "phone_attachments")
        self.codex_queue_tasks: dict[str, asyncio.Task[None]] = {}
        self.codex_queue_wake_events: dict[str, asyncio.Event] = {}
        self.codex_queue_terminal_events: dict[str, asyncio.Event] = {}
        self.codex_queue_terminal_results: dict[str, str] = {}
        self.codex_native_queue: CodexNativeQueueClient | None = None
        self.predictions = PredictionService()
        self.native_settings = NativeSettingsService(_find_rollout_file, writer_probe=rollout_writer_active)
        self.native_questions: NativeQuestionObserver | None = None
        self.native_question_task: asyncio.Task[None] | None = None
        self.native_question_publish_task: asyncio.Task[None] | None = None
        self.telemetry: BridgeTelemetry | None = None
        self.codex_native_queue_locks: dict[str, asyncio.Lock] = {}
        self.codex_native_missing_since: dict[str, float] = {}
        self.codex_native_status_checked_at: dict[str, float] = {}
        self.codex_native_status_notice: dict[str, str] = {}
        self.codex_queue_epoch = secrets.token_hex(8)
        self.codex_queue_revision = 0
        self.codex_resources: dict[str, dict[str, object]] = {}
        self.image_chunks = ImageChunkReceiver()
        self.read_dispatcher = ReadDispatcher()
        self.connection_watches: dict[object, str] = {}
        self.implicit_watches: dict[object, str] = {}
        self.live_text_connections: set[object] = set()
        self.inline_frame_connections: set[object] = set()
        self.inline_frames = InlineFrames()
        self.live_text_cache: dict[object, dict[str, tuple[str, str]]] = {}
        self.sync_streams: dict[object, BroadcastStream] = {}
        self.cdp_stream_connections: set[object] = set()
        self.cdp_stream_last: dict[object, tuple[str, str]] = {}
        self.cdp_stream_task: asyncio.Task[None] | None = None
        self.sync_session = secrets.token_hex(16)
        self.sync_revisions: dict[str, int] = {}
        self.catalog_refresh_task: asyncio.Task | None = None
        self.sync_perf_last: dict[str, float] = {}

    def start(self) -> None:
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self._thread_main, name="StarlyWebSocket", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        if self.loop and self.stop_event:
            self.loop.call_soon_threadsafe(self.stop_event.set)
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=3)

    def _thread_main(self) -> None:
        try:
            asyncio.run(self._run())
        except Exception as error:
            self.event_queue.put(("error", f"服务启动失败：{error}"))

    async def _run(self) -> None:
        if not bridge_migration.packaged():
            await self._run_bound(None)
            return
        # A port probe in the UI can't reserve the address. Claim it before
        # enabling the remote link, desktop observer or any recovery worker.
        # Pass the same socket to asyncio; don't release it to bind a second
        # time. A failed early startup closes the descriptor as well.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind(("0.0.0.0", self.config.port))
            listener.setblocking(False)
            await self._run_bound(listener)

    async def _run_bound(self, listener: socket.socket | None) -> None:
        self.loop = asyncio.get_running_loop()
        self.stop_event = asyncio.Event()
        self.deepseek = DeepSeekBridge()
        self.read_dispatcher = ReadDispatcher()
        self.overview_dispatcher = ReadDispatcher(workers=2, capacity=16)
        self.resource_dispatcher = ReadDispatcher(workers=2, capacity=24)
        self.file_dispatcher = ReadDispatcher(workers=1, capacity=8)
        self.connection_watches.clear()
        self.implicit_watches.clear()
        self.rollout_running.clear()
        self.rollout_dirty.clear()
        self.rollout_watch_finished.clear()
        self.rollout_states.clear()
        self.sync_streams.clear()
        self.live_text_connections.clear()
        self.inline_frame_connections.clear()
        self.inline_frames = InlineFrames()
        self.live_text_cache.clear()
        self.image_chunks = ImageChunkReceiver()
        self.image_staging = ImageStagingCache()
        self._stage_expiry = None
        self.rtc_peers = {}
        self.rtc_start_tasks = {}
        self.rtc_ice_servers = []
        self.rtc_ice_expires_at = 0
        self.rtc_ice_refresh = None
        self.cdp_stream_connections.clear()
        self.cdp_stream_last.clear()
        self.sync_session = secrets.token_hex(16)
        self.sync_revisions.clear()
        self.thread_replay = ThreadReplay()
        self.codex_snapshot_lock = None
        self.codex_snapshot_cache.clear()
        self.catalog_refresh_task = None
        self.codex_queue_wake_events = {}
        self.codex_queue_terminal_events = {}
        self.codex_queue_terminal_results = {}
        self.codex_native_queue = CodexNativeQueueClient()
        self.native_daemon_guard = NativeDaemonGuard()
        self.codex = CodexAppServerClient(self._handle_codex_event)
        self.native_questions = NativeQuestionObserver(
            _find_rollout_file, self._native_questions_changed, enabled=self.config.native_questions_enabled,
            candidates=self._question_candidates, owner=self.codex)
        self.native_question_task = asyncio.create_task(self.native_questions.run(self._has_question_peer))
        self.telemetry = BridgeTelemetry(_find_rollout_file, CodexNativeQueueClient(track_settings=True),
                                         CodexDesktopCdp())
        self.codex_native_queue_locks = {}
        self.codex_native_missing_since = {}
        self.codex_native_status_checked_at = {}
        self.codex_native_status_notice = {}
        self.codex_queue_epoch = secrets.token_hex(8)
        self.codex_queue_revision = 0
        self.codex.native_cache_pins = lambda: (
            set(self.codex_queue.threads_with_pending()) | set(self.connection_watches.values()) |
            set(self.implicit_watches.values()) | self.pending_desktop_open)
        self.codex_queue.pause_desktop_items_on_startup()
        self._start_codex_queue_workers()
        self._start_rollout_observer()
        self.rollout_poll_mtimes = await asyncio.to_thread(self._scan_rollout_mtimes)
        self.rollout_poll_task = asyncio.create_task(self._poll_rollout_changes())
        self.cdp_stream_task = asyncio.create_task(self._poll_cdp_stream())
        if self.config.gateway_enabled:
            gateway_crypto = GatewayCrypto(
                self.config.gateway_token,
                self.config.gateway_pairing_id,
                self.config.gateway_device_id,
                self.config.gateway_send_counter,
                self.config.gateway_received_counters,
                self._handle_gateway_send_counter,
                self._handle_gateway_receive_counter,
                self.config.gateway_private_key,
                peer_public_keys=self.config.gateway_peer_public_keys,
                peer_key_handler=self._handle_gateway_peer_key,
                allow_new_peer_keys=not self.config.gateway_peer_trust_initialized,
            )
            self.gateway_client = GatewayBridgeClient(
                self.config.gateway_url,
                self.config.gateway_pairing_id,
                self.config.gateway_device_id,
                self.config.gateway_token,
                self._handle_gateway_payload,
                self._handle_gateway_state,
                self.config.gateway_last_seq,
                self._handle_gateway_sequence,
                gateway_crypto,
                self.config.gateway_public_key,
                self.config.gateway_session_token,
                self._handle_gateway_session,
                self.config.gateway_device_credential,
                self._handle_gateway_credential,
                self._handle_gateway_control,
                warning_handler=lambda text: self.event_queue.put(("server", text)),
                trust_initialized_handler=self._handle_gateway_trust_initialized,
                timing_handler=self._record_sync_timing,
            )
            self.gateway_client.revoked_phone_ids.update(self.config.revoked_phone_ids)
            self.gateway_task = asyncio.create_task(self.gateway_client.run())
        discovery_ready = False
        try:
            transport, _protocol = await self.loop.create_datagram_endpoint(
                lambda: DiscoveryProtocol(self),
                local_addr=("0.0.0.0", DEFAULT_DISCOVERY_PORT),
                allow_broadcast=True,
            )
            self.discovery_transport = transport  # type: ignore[assignment]
            discovery_ready = True
        except OSError as error:
            self.event_queue.put(("error", f"自动发现端口 {DEFAULT_DISCOVERY_PORT} 启动失败：{error}"))
        try:
            bind = ({"sock": listener} if listener is not None
                    else {"host": "0.0.0.0", "port": self.config.port})
            async with websockets.serve(
                self._handle_client, **bind,
                max_size=MAX_WIRE_MESSAGE_SIZE,
                ping_interval=20,
                ping_timeout=20,
                **native_transport.options(),
            ):
                if bridge_migration.packaged() and not bridge_migration.accepted(CONFIG_DIR):
                    try:
                        bridge_migration.mark_started(CONFIG_DIR)
                    except (OSError, ValueError, KeyError):
                        self.event_queue.put(("error", "未能记录接管状态，下次启动前请重新检查"))
                try:
                    self.native_questions.phone.online = lambda: (
                        self.config.native_questions_enabled and self._has_question_peer())
                    await self.native_questions.phone.start()
                except OSError:
                    self.event_queue.put(("error", "手机优先提问通道不可用，已保留原桌面提问方式"))
                discovery_text = f"，自动发现端口 {DEFAULT_DISCOVERY_PORT}" if discovery_ready else ""
                self.event_queue.put(("server", f"正在监听端口 {self.config.port}{discovery_text}"))
                await self.stop_event.wait()
        finally:
            if self.native_questions:
                await self.native_questions.phone.close()
            if self.native_question_task is not None:
                self.native_question_task.cancel()
                await asyncio.gather(self.native_question_task, return_exceptions=True)
                self.native_question_task = None
            if self.native_question_publish_task is not None:
                self.native_question_publish_task.cancel()
                await asyncio.gather(self.native_question_publish_task, return_exceptions=True)
                self.native_question_publish_task = None
            self.native_questions = None
            if getattr(self, "rtc_ice_refresh", None):
                self.rtc_ice_refresh.cancel()
                self.rtc_ice_refresh = None
            for task in self.rtc_start_tasks.values():
                task.cancel()
            await asyncio.gather(*self.rtc_start_tasks.values(), return_exceptions=True)
            self.rtc_start_tasks.clear()
            await asyncio.gather(*(peer.close() for peer in self.rtc_peers.values()),
                                 return_exceptions=True)
            self.rtc_peers.clear()
            if self.cdp_stream_task:
                self.cdp_stream_task.cancel()
                await asyncio.gather(self.cdp_stream_task, return_exceptions=True)
                self.cdp_stream_task = None
            writer_release = getattr(self, "codex_writer_release_task", None)
            if writer_release:
                writer_release.cancel()
                await asyncio.gather(writer_release, return_exceptions=True)
            await self.read_dispatcher.close()
            await self.overview_dispatcher.close()
            await self.resource_dispatcher.close()
            await self.file_dispatcher.close()
            reads = list(self.page_reads.values())
            for task in reads:
                task.cancel()
            await asyncio.gather(*reads, return_exceptions=True)
            self.page_reads.clear()
            await self.deepseek.close()
            if self.catalog_refresh_task:
                self.catalog_refresh_task.cancel()
                await asyncio.gather(self.catalog_refresh_task, return_exceptions=True)
            if self.codex:
                await self.codex.wait_for_list_recovery()
            for task in self.codex_queue_tasks.values():
                task.cancel()
            await asyncio.gather(*self.codex_queue_tasks.values(), return_exceptions=True)
            self.codex_queue_tasks.clear()
            await self.predictions.close()
            await self.native_settings.close()
            if self.codex_native_queue is not None:
                await self.codex_native_queue.close()
                self.codex_native_queue = None
            if self.telemetry is not None:
                await self.telemetry.close()
                self.telemetry = None
            self._stop_rollout_observer()
            if self.rollout_poll_task:
                self.rollout_poll_task.cancel()
                await asyncio.gather(self.rollout_poll_task, return_exceptions=True)
                self.rollout_poll_task = None
            for handle in self.rollout_debounce.values():
                handle.cancel()
            self.rollout_debounce.clear()
            outstanding = tuple(self.rollout_tasks)
            for task in outstanding:
                task.cancel()
            await asyncio.gather(*outstanding, return_exceptions=True)
            self.rollout_tasks.clear()
            if self.lan_close_tasks:
                await asyncio.gather(*tuple(self.lan_close_tasks), return_exceptions=True)
            for handle in self.codex_native_debounce.values():
                handle.cancel()
            self.codex_native_debounce.clear()
            if self.gateway_client:
                await self.gateway_client.stop()
            if self.gateway_task:
                self.gateway_task.cancel()
                await asyncio.gather(self.gateway_task, return_exceptions=True)
            for gateway_connection in self.gateway_connections.values():
                self.connections.discard(gateway_connection)
            self.gateway_connections.clear()
            if getattr(self, "_stage_expiry", None) is not None:
                self._stage_expiry.cancel()
                self._stage_expiry = None
            self.image_staging = ImageStagingCache()
            if self.discovery_transport is not None:
                self.discovery_transport.close()
                self.discovery_transport = None
            if self.codex:
                await self.codex.stop()

    def _start_rollout_observer(self) -> None:
        if Observer is None or self.loop is None:
            self.event_queue.put(("server", "Codex 实时监听不可用，将使用轮询兜底"))
            return
        codex_home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
        observer = Observer()
        handler = RolloutEventHandler(self._handle_rollout_path_change)
        watched = 0
        for folder_name in ("sessions", "archived_sessions"):
            folder = codex_home / folder_name
            if folder.is_dir():
                observer.schedule(handler, str(folder), recursive=True)
                watched += 1
        if watched == 0:
            self.event_queue.put(("server", "尚未发现 Codex 会话目录，将使用轮询兜底"))
            return
        observer.start()
        self.rollout_observer = observer
        self.event_queue.put(("server", "Codex 任务实时监听已启动"))

    def _stop_rollout_observer(self) -> None:
        observer = self.rollout_observer
        self.rollout_observer = None
        if observer is None:
            return
        try:
            observer.stop()  # type: ignore[attr-defined]
            observer.join(timeout=2)  # type: ignore[attr-defined]
        except Exception:
            pass

    @staticmethod
    def _scan_rollout_mtimes() -> dict[str, tuple[str, int, int]]:
        return scan_rollout_files()

    async def _poll_rollout_changes(self) -> None:
        """Safety net for missed watchdog events and unavailable observers."""
        while self.stop_event is not None and not self.stop_event.is_set():
            try:
                await asyncio.sleep(3.0 if self.rollout_observer is None else 10.0)
                if not self.connections and not self.codex_queue.threads_with_pending() and not self.pending_desktop_open:
                    continue
                current = await asyncio.to_thread(self._scan_rollout_mtimes)
                previous = self.rollout_poll_mtimes
                self.rollout_poll_mtimes = current
                # Windows can hold mtime steady until the writer closes.
                changed_threads = {stamp[0] for path, stamp in current.items()
                                   if stamp != previous.get(path)}
                # A writer can exit without appending a terminal log entry.
                # Recheck live candidates even when their files didn't change.
                if self.codex is not None:
                    changed_threads.update(thread_id for thread_id, status in
                                           self.codex.thread_status.copy().items()
                                           if status == "active")
                for thread_id in changed_threads:
                    await self._publish_rollout_change(thread_id)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self.event_queue.put(("error", f"Codex 任务轮询异常：{error}"))
                await asyncio.sleep(3.0)

    async def _poll_cdp_stream(self) -> None:
        """Ephemeral live text only for opted-in viewers of the open desktop task."""
        adapter = CodexDesktopCdp()
        while self.stop_event is not None and not self.stop_event.is_set():
            viewers = [connection for connection in list(self.cdp_stream_connections)
                       if connection in self.connections and self.connection_watches.get(connection)]
            if not viewers:
                await asyncio.sleep(1.0)
                continue
            texts: dict[str, str] = {}
            failed = False
            for connection in viewers:
                thread_id = self.connection_watches.get(connection, "")
                if not thread_id:
                    continue
                if thread_id not in texts:
                    try:
                        texts[thread_id] = await adapter.read_stream(thread_id)
                    except (OSError, ValueError, RuntimeError, asyncio.TimeoutError,
                            websockets.WebSocketException):
                        texts[thread_id] = ""
                        failed = True
                current = (thread_id, texts[thread_id])
                if (connection not in self.cdp_stream_connections or
                        self.connection_watches.get(connection) != thread_id or
                        connection not in self.connections):
                    continue
                if self.cdp_stream_last.get(connection) == current:
                    continue
                try:
                    # This is transient display data, not a durable timeline or
                    # task-status update. Do not write text to the bridge log.
                    await asyncio.wait_for(send_packet(connection, {
                        "type": "codex_desktop_stream", "threadId": thread_id,
                        "text": current[1]}), timeout=2)
                    self.cdp_stream_last[connection] = current
                except (OSError, RuntimeError, asyncio.TimeoutError,
                        websockets.WebSocketException):
                    pass
            await asyncio.sleep(2.0 if failed else 0.5)

    def _question_candidates(self) -> dict[str, Path]:
        # Reuse the file watcher and its existing polling fallback; never walk sessions here.
        if self.question_catalog_source is not self.rollout_poll_mtimes:
            self.question_catalog_source = self.rollout_poll_mtimes
            self.question_catalog.clear()
            candidates = sorted(self.rollout_poll_mtimes.items(), key=lambda kv: kv[1][1], reverse=True)
            for path, (thread, stamp, _) in candidates[:20]:
                if time.time_ns() - stamp <= 86400 * 10**9 and "archived_sessions" not in Path(path).parts:
                    self.question_catalog.setdefault(thread, Path(path))
        return {**self.question_catalog, **self.question_files}

    def _note_question_file(self, thread: str, path: Path) -> None:
        if "archived_sessions" in path.parts:
            return
        self.question_files.pop(thread, None)
        self.question_files[thread] = path
        if len(self.question_files) > 16:
            self.question_files.pop(next(iter(self.question_files)))

    def _handle_rollout_path_change(self, path_value: str) -> None:
        path = Path(path_value)
        match = ROLLOUT_THREAD_PATTERN.search(path.name)
        loop = self.loop
        if match is None or loop is None or loop.is_closed():
            return
        note_rollout_file(path)
        loop.call_soon_threadsafe(self._note_question_file, match.group(1), path)
        loop.call_soon_threadsafe(self._debounce_rollout_push, match.group(1))

    def _rollout_required(self, thread_id: str) -> bool:
        queue_store = getattr(self, "codex_queue", None)
        return (thread_id in getattr(self, "pending_desktop_open", ()) or
                (queue_store is not None and queue_store.next_for_thread(thread_id) is not None))

    def _rollout_watched(self, thread_id: str) -> bool:
        # Older clients don't issue codex_watch. Their explicit detail request
        # is an implicit subscription; merely connecting never hydrates a list.
        if not hasattr(self, "connections"):
            return True
        watches = getattr(self, "connection_watches", {})
        implicit = getattr(self, "implicit_watches", {})
        return any(watches.get(peer, implicit.get(peer)) == thread_id for peer in self.connections)

    def _rollout_unneeded(self, thread_id: str) -> bool:
        if self._rollout_watched(thread_id):
            return False
        # No delta will be retained for the unseen body. A reconnect must
        # never get a successful empty replay for an obsolete content cursor.
        replay = getattr(self, "thread_replay", None)
        if replay is not None:
            replay.invalidate(thread_id)
        if self.connections or self._rollout_required(thread_id):
            return False
        performance.record(offlineSkipped=1)
        getattr(self, "rollout_states", {}).pop(thread_id, None)
        getattr(self, "codex_snapshot_cache", {}).clear()
        if self.codex and thread_id not in getattr(self.codex, "owned_threads", ()):
            getattr(self.codex, "thread_status", {}).pop(thread_id, None)
        return True

    def _debounce_rollout_push(self, thread_id: str) -> None:
        self._ensure_sync_state()
        if getattr(self, "stop_event", None) and self.stop_event.is_set():
            return
        if self._rollout_unneeded(thread_id):
            return
        if thread_id in self.rollout_running:
            performance.record(coalesced=1)
            self.rollout_dirty.add(thread_id)
            return
        if thread_id in self.rollout_debounce:
            performance.record(coalesced=1)
            return
        loop = asyncio.get_running_loop()
        def dispatch():
            task = asyncio.create_task(self._publish_rollout_change(thread_id))
            self.rollout_tasks.add(task)
            task.add_done_callback(self.rollout_tasks.discard)

        # React to the first edit after a pause, but never turn a burst of
        # file writes into a scan per token. Unwatched tasks stay inexpensive.
        delay = ROLLOUT_COALESCE_SECONDS
        if self._rollout_watched(thread_id):
            last = self.rollout_watch_finished.get(thread_id, -delay)
            delay = max(ROLLOUT_WATCH_LEAD_SECONDS, last + delay - loop.time())
        self.rollout_debounce[thread_id] = loop.call_later(delay, dispatch)

    async def _publish_rollout_change(self, thread_id: str, *, list_sync: bool = False) -> None:
        self._ensure_sync_state()
        timer = self.rollout_debounce.pop(thread_id, None)
        if timer:
            timer.cancel()
        if self.codex is None or self._rollout_unneeded(thread_id):
            return
        if thread_id in self.rollout_running:
            performance.record(coalesced=1)
            self.rollout_dirty.add(thread_id)
            return
        self.rollout_running.add(thread_id)
        try:
            await self._read_rollout_change(thread_id, list_sync=list_sync)
        except (OSError, UnicodeError, ValueError) as error:
            # Session files can be moved to archived_sessions during a scan.
            # The next filesystem event/poll will retry with the new path.
            self.event_queue.put(("error", f"任务状态读取暂不可用：{type(error).__name__}"))
        finally:
            self.rollout_running.discard(thread_id)
            if self._rollout_watched(thread_id):
                self.rollout_watch_finished.pop(thread_id, None)
                self.rollout_watch_finished[thread_id] = asyncio.get_running_loop().time()
                if len(self.rollout_watch_finished) > 128:
                    self.rollout_watch_finished.pop(next(iter(self.rollout_watch_finished)))
            if thread_id in self.rollout_dirty:
                self.rollout_dirty.discard(thread_id)
                # Coalesce all events during this read into one trailing pass.
                # Return to the event loop first so a hot thread cannot starve peers.
                if self.codex is not None and not (getattr(self, "stop_event", None)
                                                   and self.stop_event.is_set()):
                    self._debounce_rollout_push(thread_id)

    async def _read_rollout_change(self, thread_id: str, *, list_sync: bool = False) -> None:
        metadata = self.codex.thread_metadata.get(thread_id)
        if not self._rollout_watched(thread_id):
            detail = await asyncio.to_thread(read_rollout_state, thread_id, metadata,
                                             required=self._rollout_required(thread_id))
            if detail is not None:
                await self._publish_rollout_detail(thread_id, detail, disk_read=True, list_sync=list_sync)
            return
        last_error: Exception | None = None
        for attempt in range(len(ROLLOUT_READ_RETRY_DELAYS) + 1):
            if not self._rollout_watched(thread_id):
                self.rollout_dirty.add(thread_id)
                return
            try:
                detail = await asyncio.to_thread(read_rollout_thread_detail, thread_id, metadata)
                if detail is not None:
                    if self._rollout_watched(thread_id):
                        await self._publish_rollout_detail(thread_id, detail, disk_read=True)
                    else:
                        self.rollout_dirty.add(thread_id)
                    return
            except (OSError, UnicodeError) as error:
                last_error = error
            if attempt < len(ROLLOUT_READ_RETRY_DELAYS):
                await asyncio.sleep(ROLLOUT_READ_RETRY_DELAYS[attempt])
        error_text = str(last_error or "会话文件尚未写入完整").strip()
        self.event_queue.put(("error", f"Codex 任务 {thread_id[:8]} 实时读取重试失败：{error_text}"))

    async def _publish_rollout_detail(
            self, thread_id: str, detail: dict[str, object],
            source: str = "local-history", *, disk_read: bool = False, list_sync: bool = False) -> None:
        previous = self.rollout_states.get(thread_id, {})
        active = ""
        completed_id = str(detail.get("completedTurnId") or "")
        previous_turn = previous.get("activeTurnId") or previous.get("completedTurnId")
        recent = previous.get("closedTurns", ())
        if source == "local-history":
            # The disk watcher can still be reading the end of A while
            # the native stream has already started B. Fence the whole
            # stale snapshot, not just the notification after the delta.
            active = (getattr(self.codex, "_wire_turns", {}).get(thread_id) or
                      getattr(self, "codex_queue_turns", {}).get(thread_id))
            observed = completed_id or str(detail.get("activeTurnId") or "")
            if active and ((observed and active != observed) or detail.get("inferredAbort")):
                return
            if active and not observed and detail.get("status") not in ("active", "running"):
                # A new log can still contain body rows but no lifecycle
                # record. Don't use an unscoped idle as a completion.
                detail = {**detail, "status": "active", "activeTurnId": active, "rolloutEvent": ""}
            if (completed_id and previous.get("activeTurnId") and previous["activeTurnId"] != completed_id
                    and int(previous.get("updatedAt") or 0) > int(detail.get("updatedAt") or 0)):
                return
            # Only suppress an end that this observer already published.
            # A newly observed native failure may share the same second.
            if observed and observed != previous_turn and observed in recent and not active:
                return
            reconcile = getattr(self.codex, "reconcile_rollout_end", None)
            if completed_id and reconcile:
                reconcile(thread_id, detail)
        previous_messages = previous.get("messages")
        known_messages = previous_messages if isinstance(previous_messages, dict) else {}
        previous_activities = previous.get("activities")
        known_activities = previous_activities if isinstance(previous_activities, dict) else {}
        with performance.measure("thread/diff"):
            current_messages, changed_messages = self._diff_rows(detail, known_messages)
            current_activities, changed_activities = self._diff_rows(
                detail, known_activities, activities=True)
        status = str(detail.get("status", "idle"))
        rollout_event = str(detail.get("rolloutEvent", ""))
        active_turn_id = str(detail.get("activeTurnId", ""))
        # App Server completion is authoritative for Bridge-owned turns. The
        # file watcher can observe task_started just before task_complete is
        # flushed; never regress that same completed turn back to active.
        terminal_turn_id = getattr(
            self, "codex_native_terminal_turns", {}).get(thread_id, "")
        observed_turn_id = active_turn_id or completed_id
        outcome = (getattr(self.codex, "terminal_status", lambda *_: "")(thread_id, observed_turn_id)
                   if observed_turn_id else "")
        if outcome or (terminal_turn_id and observed_turn_id == terminal_turn_id):
            status = outcome or (status if status != "active" else "idle")
            completed_id = observed_turn_id
            active_turn_id = ""
            if source == "local-history":
                rollout_event = "turn_aborted" if status == "interrupted" else "task_complete"
        updated_at = int(detail.get("updatedAt", 0) or 0)
        previous_event = str(previous.get("rolloutEvent", ""))
        previous_status = str(previous.get("status", ""))
        # Consecutive fast turns may both finish between two scans. Status,
        # timestamps and even summary rows can be identical; their IDs are not.
        changed_turn = bool(observed_turn_id and observed_turn_id != previous_turn)
        if (previous and not changed_messages and not changed_activities and
                status == previous_status and rollout_event == previous_event and
                not changed_turn and
                active_turn_id == str(previous.get("activeTurnId", "")) and
                updated_at <= int(previous.get("updatedAt", 0) or 0)):
            return
        if completed_id and completed_id not in recent:
            recent = (*recent[-31:], completed_id)
        self.rollout_states[thread_id] = {
            "closedTurns": recent,
            "messages": current_messages,
            "activities": current_activities,
            "status": status,
            "rolloutEvent": rollout_event,
            "activeTurnId": active_turn_id,
            "completedTurnId": completed_id,
            "updatedAt": updated_at,
        }
        self._ensure_sync_state()
        self.sync_revisions[thread_id] = self.sync_revisions.get(thread_id, 0) + 1
        event_revision = self.sync_revisions[thread_id]
        self.codex.thread_status[thread_id] = status
        snapshot_cache = getattr(self, "codex_snapshot_cache", None)
        if isinstance(snapshot_cache, dict):
            snapshot_cache.clear()
        metadata = self.codex.thread_metadata.setdefault(thread_id, {})
        metadata.update({
            "id": thread_id,
            "name": str(detail.get("title", "")),
            "title": str(detail.get("title", "")),
            "preview": str(detail.get("preview", "")),
            "cwd": str(detail.get("cwd", "")),
            "updatedAt": updated_at,
            "archived": bool(detail.get("archived", False)),
            "status": status,
            "statusSource": source,
            "statusObservedAt": int(time.time()),
            "statusEvent": rollout_event if source == "local-history" else "",
        })
        changed_detail = dict(detail)
        changed_detail.update({key: metadata[key] for key in
                               ("statusSource", "statusObservedAt", "statusEvent")})
        changed_detail["messages"] = changed_messages
        changed_detail["activities"] = changed_activities
        delta = self._phone_thread_detail(changed_detail)
        delta["status"] = status
        delta["activeTurnId"] = active_turn_id
        if completed_id:
            delta["completedTurnId"] = completed_id
        delta["updateMode"] = "delta"
        if detail.get("summaryOnly"):
            delta["updateMode"] = "summary"
            await self._broadcast({"type": "codex_task_delta", "thread": delta})
        else:
            await self._broadcast({"type": "codex_thread", "thread": delta})

        phone_event = ""
        if rollout_event != previous_event or changed_turn:
            if rollout_event == "task_started":
                phone_event = "turn/started"
            elif rollout_event in ("task_complete", "turn_aborted"):
                phone_event = "turn/completed"
        if not phone_event and previous_status and status != previous_status:
            phone_event = "turn/started" if status == "active" else "turn/completed"
        if phone_event == "turn/completed" and status == "interrupted":
            phone_event = "turn/interrupted"
        elif phone_event == "turn/completed" and status == "systemError":
            phone_event = "turn/failed"
        if phone_event and self.sync_revisions.get(thread_id) == event_revision:
            live_turn = True
            if phone_event in ("turn/completed", "turn/interrupted", "turn/failed"):
                # First history reads establish a baseline, not a live completion.
                # Keep the delta above, including closed-turn identity. A real
                # transition, even a fast turn between reads, is still delivered.
                if source == "local-history" and (disk_read or detail.get("summaryOnly")):
                    since = getattr(self, "rollout_live_since", 0)
                    baseline = not previous and (list_sync or not since or updated_at <= since)
                    offline = since and updated_at and updated_at < since
                    live_turn = bool(active or not (baseline or offline))
                    if not live_turn and not self._rollout_required(thread_id):
                        return
                self._signal_codex_queue_terminal(
                    thread_id, "canceled" if status == "interrupted" else
                    ("failed" if status == "systemError" else "completed"),
                    **({"turn_id": completed_id} if completed_id else {}))
            await self._broadcast({
                "type": "codex_event", "event": phone_event,
                "params": {"threadId": thread_id, "updatedAt": updated_at, "liveTurn": live_turn,
                           "turnId": active_turn_id or completed_id or
                                     str(previous.get("activeTurnId", "")),
                           "revision": event_revision, "syncSession": self.sync_session},
            })
            if phone_event == "turn/completed" and thread_id in self.pending_desktop_open:
                self.pending_desktop_open.discard(thread_id)
                asyncio.create_task(self._open_completed_codex_thread(thread_id))
            elif phone_event in ("turn/completed", "turn/interrupted", "turn/failed"):
                await self._schedule_codex_refresh()

    async def _handle_gateway_payload(self, payload: dict[str, object],
                                      source_device_id: str) -> None:
        if self.gateway_client is None or not source_device_id:
            return
        if source_device_id in self.config.revoked_phone_ids:
            return
        gateway_connection = self.gateway_connections.get(source_device_id)
        if gateway_connection is None:
            self.event_queue.put(("gateway_phone_seen", source_device_id))
            gateway_connection = GatewayRelayConnection(
                self.gateway_client, source_device_id)
            self.gateway_connections[source_device_id] = gateway_connection
            self._queue_read(gateway_connection, "initial-queue", lambda:
                             self._send_codex_queue_snapshot(gateway_connection))
        await self._dispatch_message(gateway_connection, payload)
        # The first targeted response is complete before this phone begins
        # receiving unrelated realtime broadcasts.
        if not self.connections:
            self.rollout_live_since = int(time.time())
        self.connections.add(gateway_connection)

    def _handle_gateway_state(self, connected: bool, message: str) -> None:
        self.event_queue.put(("gateway_connected" if connected else "gateway_disconnected", message))
        if not connected:
            # Previously admitted encrypted frames retain their FIFO and ACK
            # ownership. Only stop producing unsent data for the dead route.
            for relay in getattr(self, "gateway_connections", {}).values():
                self._retire_peer_reads(relay)
            if getattr(self, "rtc_ice_refresh", None):
                self.rtc_ice_refresh.cancel()
                self.rtc_ice_refresh = None
            self.rtc_ice_servers = []
            self.rtc_ice_expires_at = 0
            for device_id in set(getattr(self, "rtc_peers", {})) | set(getattr(self, "rtc_start_tasks", {})):
                asyncio.create_task(self._drop_webrtc_peer(device_id))

    def _handle_gateway_sequence(self, seq: int) -> None:
        with self.config._save_lock:
            previous = self.config.gateway_last_seq
            if seq <= previous:
                return
            self.config.gateway_last_seq = seq
            try:
                self.config.save()
            except Exception:
                self.config.gateway_last_seq = previous
                raise

    def _handle_gateway_send_counter(self, counter: int) -> None:
        # Persist a future high-water mark before the first counter in a block
        # is sent. A crash can skip unused counters, but can never reuse one.
        # Received counters remain persisted individually before acknowledgement.
        with self.config._save_lock:
            previous = self.config.gateway_send_counter
            if counter <= previous:
                return
            self.config.gateway_send_counter = counter + GATEWAY_COUNTER_RESERVATION - 1
            try:
                self.config.save()
            except Exception:
                self.config.gateway_send_counter = previous
                raise

    def _handle_gateway_receive_counter(self, device_id: str, counter: int) -> None:
        with self.config._save_lock:
            counters = self.config.gateway_received_counters
            previous = counters.get(device_id)
            if previous is not None and counter <= previous:
                return
            counters[device_id] = counter
            try:
                self.config.save()
            except Exception:
                if previous is None:
                    counters.pop(device_id, None)
                else:
                    counters[device_id] = previous
                raise

    def _handle_gateway_session(self, session_token: str) -> None:
        self.config.gateway_session_token = session_token
        self.config.save()

    def _handle_gateway_credential(self, credential: str) -> None:
        self.config.gateway_device_credential = credential
        self.config.save()

    def _handle_gateway_peer_key(self, device_id: str, public_key: str) -> None:
        with self.config._save_lock:
            previous = self.config.gateway_peer_public_keys.get(device_id)
            self.config.gateway_peer_public_keys[device_id] = public_key
            try:
                self.config.save()
            except Exception:
                if previous is None:
                    self.config.gateway_peer_public_keys.pop(device_id, None)
                else:
                    self.config.gateway_peer_public_keys[device_id] = previous
                raise

    def _handle_gateway_trust_initialized(self) -> None:
        with self.config._save_lock:
            previous = self.config.gateway_peer_trust_initialized
            self.config.gateway_peer_trust_initialized = True
            try:
                self.config.save()
            except Exception:
                self.config.gateway_peer_trust_initialized = previous
                raise
        if self.config.gateway_peer_public_keys:
            self.event_queue.put(("server", "已保留旧设备身份；旧配对尚未独立核验，建议重新安全配对"))

    async def _handle_gateway_control(self, message: dict[str, object]) -> None:
        message_type = str(message.get("type", ""))
        if message_type == "gateway_pairing_created" and message.get("lanRequestId"):
            pending = self.lan_public_invites.get(str(message["lanRequestId"]))
            if pending is not None and not pending.done():
                pending.set_result(message)
            return
        if message_type == "gateway_turn_unavailable":
            self.rtc_ice_servers = []
            self.rtc_ice_expires_at = 0
            return
        if message_type == "gateway_turn_credentials":
            self._accept_webrtc_ice_credentials(message)
            return
        if message_type in ("gateway_pairing_created", "gateway_pairing_request",
                            "gateway_pairing_approved"):
            self.event_queue.put((message_type, json.dumps(
                message, ensure_ascii=False, separators=(",", ":"))))
        elif message_type == "gateway_devices":
            devices = message.get("devices")
            if isinstance(devices, list) and all(
                    isinstance(item, dict) and isinstance(item.get("deviceId"), str)
                    and item["deviceId"] for item in devices):
                self.event_queue.put(("gateway_phone_devices", json.dumps(
                    devices, ensure_ascii=False, separators=(",", ":"))))
        elif message_type == "gateway_peer_snapshot":
            online_ids = {str(value) for value in message.get("peerDevices", [])
                          if str(value)} if isinstance(
                              message.get("peerDevices"), list) else set()
            for device_id in list(self.gateway_connections):
                if device_id not in online_ids:
                    await self._drop_webrtc_peer(device_id)
                    stale_connection = self.gateway_connections.pop(device_id)
                    self._forget_phone_connection(stale_connection)
            self.event_queue.put(("gateway_phone_snapshot", json.dumps(
                message, ensure_ascii=False, separators=(",", ":"))))
        elif message_type == "gateway_presence" and message.get("role") == "phone":
            device_id = str(message.get("deviceId", "")).strip()
            if device_id and not bool(message.get("online", False)):
                await self._drop_webrtc_peer(device_id)
                stale_connection = self.gateway_connections.pop(device_id, None)
                if stale_connection is not None:
                    self._forget_phone_connection(stale_connection)
            self.event_queue.put(("gateway_phone_presence", json.dumps(
                message, ensure_ascii=False, separators=(",", ":"))))

    async def create_lan_public_invitation(self, public_key: str) -> dict[str, object]:
        client = self.gateway_client
        if client is None or not client.supports_lan_pairing_invite or self.lan_public_invites:
            return {}
        request_id = secrets.token_hex(16)
        pending = asyncio.get_running_loop().create_future()
        self.lan_public_invites[request_id] = pending
        try:
            async with asyncio.timeout(3):
                await client.send_control({
                    "type": "gateway_pairing_create", "pairingProtocol": 2,
                    "lanRequestId": request_id, "lanPublicKey": public_key,
                })
                message = await pending
            private, public = generate_device_identity()
            crypto = GatewayCrypto(secrets.token_hex(16), "starly-lan-invite-v1",
                                   "lan-invite-" + request_id,
                                   private_key=private, peer_public_keys={"recipient": public_key})
            envelope = crypto.encrypt({
                "sessionId": str(message.get("sessionId", "")),
                "secret": str(message.get("secret", "")),
                "expiresAt": message.get("expiresAt", 0),
                "gatewayUrl": self.config.gateway_url.split("?", 1)[0] + "?pair=1",
            }, "recipient")
            return {"publicInvite": envelope, "publicInviteKey": public}
        except (ValueError, TimeoutError, RuntimeError, OSError, websockets.ConnectionClosed):
            return {}
        finally:
            self.lan_public_invites.pop(request_id, None)
            pending.cancel()

    def create_public_pairing(self) -> None:
        if not self.loop or not self.gateway_client:
            self.event_queue.put(("error", "公网 Gateway 未连接"))
            return
        asyncio.run_coroutine_threadsafe(self.gateway_client.send_control({
            "type": "gateway_pairing_create",
            "pairingProtocol": 2,
        }), self.loop)

    def remove_paired_phone(self, device_id: str, *, public: bool) -> bool:
        loop = self.loop
        if not loop or not loop.is_running() or not device_id:
            return False
        asyncio.run_coroutine_threadsafe(self._remove_paired_phone(device_id, public=public), loop)
        return True

    async def _remove_paired_phone(self, device_id: str, *, public: bool) -> None:
        if public:
            client = self.gateway_client
            try:
                if client is None or not await client.revoke_phone(device_id):
                    raise RuntimeError("Gateway did not confirm the phone was removed")
            except (OSError, RuntimeError, websockets.WebSocketException):
                self.event_queue.put(("phone_remove_failed", "未能确认公网撤销，请检查网关连接后重试"))
                return
            with self.config._save_lock:
                self.config.revoked_phone_ids.add(device_id)
                try:
                    self.config.save()
                except (OSError, RuntimeError):
                    self.event_queue.put(("error", "公网授权已撤销，但本机移除记录未能保存"))
            relay = self.gateway_connections.pop(device_id, None)
            if relay is not None:
                self._forget_phone_connection(relay)
            await self._drop_webrtc_peer(device_id)
        lan_sockets = [socket for socket, peer in self.lan_phone_connections.items() if peer == device_id]
        await asyncio.gather(*(socket.close(code=4003 if public else 1000,
                                             reason="pairing revoked" if public else "disconnected by user")
                               for socket in lan_sockets), return_exceptions=True)
        self.event_queue.put(("gateway_phone_removed" if public else "lan_phone_closed", device_id))

    def decide_public_pairing(self, request_id: str, approved: bool,
                              device_id: str = "", public_key: str = "") -> bool:
        if not self.loop or not self.gateway_client:
            return False
        if approved:
            try:
                if not self.gateway_client.crypto:
                    raise ValueError("Gateway 加密尚未就绪")
                self.gateway_client.crypto.pin_peer_public_key(device_id, public_key, approved=True)
                with self.config._save_lock:
                    previous = self.config.gateway_verified_peer_keys.get(device_id)
                    self.config.gateway_verified_peer_keys[device_id] = public_key
                    try:
                        self.config.save()
                    except Exception:
                        if previous is None:
                            self.config.gateway_verified_peer_keys.pop(device_id, None)
                        else:
                            self.config.gateway_verified_peer_keys[device_id] = previous
                        raise
            except ValueError:
                self.event_queue.put(("error", "设备公钥无效或已改变，请先核对并重新配对"))
                return False
            except (OSError, RuntimeError):
                self.event_queue.put(("error", "无法安全保存设备身份，配对未提交；请检查本地配置"))
                return False
        asyncio.run_coroutine_threadsafe(self.gateway_client.send_control({
            "type": "gateway_pairing_decision",
            "requestId": request_id,
            "approved": approved,
            "verificationProtocol": 2,
        }), self.loop)
        return True

    def _can_offer_gateway_move(self, phone: str) -> bool:
        cfg = self.config
        source = getattr(cfg, "gateway_migration_from", "")
        if not source or not PHONE_LAN_ID_PATTERN.fullmatch(phone) or phone in cfg.revoked_phone_ids:
            return False
        client = getattr(self, "gateway_client", None)
        pinned = cfg.gateway_verified_peer_keys.get(phone, "")
        if (not pinned or cfg.gateway_peer_public_keys.get(phone) != pinned or
                client is None or client.connection is None or
                client.url != cfg.gateway_url or client.pairing_id != cfg.gateway_pairing_id or
                client.device_id != cfg.gateway_device_id or not cfg.gateway_device_credential or
                not source.startswith("wss://") or not cfg.gateway_url.startswith("wss://")):
            return False
        try:
            return (source != cfg.gateway_url and normalize_gateway_url(source) == source and
                    normalize_gateway_url(cfg.gateway_url) == cfg.gateway_url)
        except ValueError:
            return False

    def _lan_gateway_move(self, phone: str, challenge: str) -> dict[str, object] | None:
        if not re.fullmatch(r"[a-f0-9]{32}", challenge) or not self._can_offer_gateway_move(phone):
            return None
        cfg = self.config
        # Separate one-use context: never consume a live replay counter or
        # forward a bearer/session credential on the plain LAN connection.
        try:
            crypto = GatewayCrypto(
                secrets.token_hex(16), "starly-lan-endpoint-v1:" + challenge,
                cfg.gateway_device_id, private_key=cfg.gateway_private_key,
                peer_public_keys={phone: cfg.gateway_verified_peer_keys[phone]},
                allow_new_peer_keys=False, allow_legacy=False)
            sealed = crypto.encrypt({
                "type": "gateway_move", "challenge": challenge,
                "pairingId": cfg.gateway_pairing_id, "phoneId": phone,
                "fromUrl": cfg.gateway_migration_from, "url": cfg.gateway_url,
            }, phone)
        except (TypeError, ValueError, KeyError):
            return None
        return {"type": "gateway_move", "sealed": sealed}

    async def _handle_client(self, connection: websockets.ServerConnection) -> None:
        remote = connection.remote_address
        remote_ip = str(remote[0]) if remote else ""
        remote_port = str(remote[1]) if isinstance(remote, tuple) and len(remote) > 1 else ""
        peer_label = f"{remote_ip}:{remote_port}" if remote_port else remote_ip
        if not self._is_allowed_address(remote_ip):
            await connection.close(code=4003, reason="local network only")
            return
        query = urllib.parse.parse_qs(urllib.parse.urlparse(connection.request.path).query)
        supplied_token = query.get("token", [""])[0]
        if not hmac.compare_digest(supplied_token, self.config.token):
            await connection.close(code=4001, reason="invalid token")
            self.event_queue.put(("error", f"拒绝了来自 {remote_ip} 的无效配对请求"))
            return
        supplied_device_id = str(query.get("deviceId", [""])[0]).strip()
        lan_device_id = supplied_device_id if PHONE_LAN_ID_PATTERN.fullmatch(supplied_device_id) else peer_label
        if lan_device_id in self.config.revoked_phone_ids:
            await connection.close(code=4003, reason="pairing revoked")
            return
        if not hasattr(self, "lan_phone_connections"):
            self.lan_phone_connections = {}
        first_connection = lan_device_id not in self.lan_phone_connections.values()
        self.lan_phone_connections[connection] = lan_device_id
        if first_connection:
            self.event_queue.put(("client_connected", lan_device_id))
        last_actions: dict[str, float] = {}
        move_available = self._can_offer_gateway_move(lan_device_id)
        try:
            await self._send_json(connection, {
                "type": "hello",
                "gatewayMove": move_available,
                "imageBatchLimit": MAX_IMAGES,
                "computer": socket.gethostname(),
                "version": "2.0.0",
                "syncProtocol": 2,
                "readLanes": 1,
                "threadReadControl": 1,
                "resourceReadControl": 1,
                "codexMetrics": True,
                "nativeSettings": 1,
                "codexPrediction": True,
                "dshProtocol": DSH_PROTOCOL,
                "dshHost": getattr(self.config, "gateway_device_id", ""),
            })
            if lan_device_id in self.config.revoked_phone_ids:
                return
            if not self.connections:
                self.rollout_live_since = int(time.time())
            self.connections.add(connection)
            self._queue_read(connection, "initial-snapshot", lambda:
                             self._send_codex_snapshot(connection), 2)
            self._queue_read(connection, "initial-queue", lambda:
                             self._send_codex_queue_snapshot(connection))
            async for raw in connection:
                if lan_device_id in self.config.revoked_phone_ids:
                    break
                packet = self._decode_request(raw)
                message_type, message_id = self._wire_request_identity(packet)
                if message_type == "gateway_move_request":
                    if move_available:
                        move_available = False
                        reply = self._lan_gateway_move(lan_device_id, message_id)
                        if reply is not None:
                            await self._send_json(connection, reply)
                    continue
                if message_type in LAN_RATE_LIMITED_MESSAGE_TYPES:
                    now = time.monotonic()
                    last_action = last_actions.get(message_type, 0.0)
                    if now - last_action < LAN_MESSAGE_MIN_INTERVAL_SECONDS:
                        # Preserve request identity so the phone can fail the
                        # exact pending card. Per-operation limits prevent a
                        # reconnect snapshot burst from dropping an image.
                        self._log_wire("手机→电脑", connection, packet)
                        await self._send_error(
                            connection, "操作过于频繁", message_id, message_type)
                        continue
                    last_actions[message_type] = now
                await self._dispatch_message(connection, packet)
        except websockets.ConnectionClosed:
            pass
        finally:
            self._forget_phone_connection(connection)
            self.lan_phone_connections.pop(connection, None)
            if lan_device_id not in self.lan_phone_connections.values():
                self.event_queue.put(("client_disconnected", lan_device_id))

    def _retire_peer_reads(self, connection: object) -> None:
        for dispatcher in (getattr(self, "read_dispatcher", None),
                           getattr(self, "overview_dispatcher", None),
                           getattr(self, "resource_dispatcher", None),
                           getattr(self, "file_dispatcher", None)):
            if dispatcher is not None:
                cancelled = dispatcher.cancel_prefix(f"{id(connection)}:")
                if cancelled:
                    performance.record(readCancels=cancelled)

    def _forget_phone_connection(self, connection: object) -> None:
        self.connections.discard(connection)
        self._retire_peer_reads(connection)
        if getattr(self, "native_settings", None) is not None:
            self.native_settings.detach(connection)
        if getattr(self, "predictions", None) is not None:
            self.predictions.detach(connection)
        if not self.connections and not getattr(self, "rollout_observer", None):
            # Without the observer we deliberately suspend the safety poll
            # while offline. The old high-water cannot vouch for that gap.
            replay = getattr(self, "thread_replay", None)
            if replay is not None:
                for key in list(replay.windows):
                    replay.invalidate(key)
        if getattr(self, "deepseek", None) is not None:
            self.deepseek.detach(connection)
        if getattr(self, "image_chunks", None) is not None:
            self.image_chunks.clear_owner(connection)
        if getattr(self, "image_staging", None) is not None:
            self.image_staging.clear_owner(connection)
        getattr(self, "connection_watches", {}).pop(connection, None)
        getattr(self, "implicit_watches", {}).pop(connection, None)
        getattr(self, "live_text_connections", set()).discard(connection)
        getattr(self, "inline_frame_connections", set()).discard(connection)
        getattr(self, "live_text_cache", {}).pop(connection, None)
        getattr(self, "sync_streams", {}).pop(connection, None)
        getattr(self, "cdp_stream_connections", set()).discard(connection)
        getattr(self, "cdp_stream_last", {}).pop(connection, None)

    def _ensure_sync_state(self) -> None:
        if not hasattr(self, "rollout_watch_finished"):
            self.rollout_watch_finished = {}
        if not hasattr(self, "rollout_tasks"):
            self.rollout_tasks = set()
        if not hasattr(self, "rollout_running"):
            self.rollout_running = set()
            self.rollout_dirty = set()
        if not hasattr(self, "implicit_watches"):
            self.implicit_watches = {}
        if not hasattr(self, "sync_session"):
            self.sync_session = secrets.token_hex(16)
        if not hasattr(self, "sync_revisions"):
            self.sync_revisions = {}
        if not hasattr(self, "connection_watches"):
            self.connection_watches = {}
        if not hasattr(self, "live_text_connections"):
            self.live_text_connections = set()
        if not hasattr(self, "inline_frame_connections"):
            self.inline_frame_connections = set()
            self.inline_frames = InlineFrames()
        if not hasattr(self, "live_text_cache"):
            self.live_text_cache = {}
        if not hasattr(self, "sync_perf_last"):
            self.sync_perf_last = {}
        if not hasattr(self, "sync_streams"):
            self.sync_streams = {}
        if not hasattr(self, "lan_close_tasks"):
            self.lan_close_tasks = set()
        if not hasattr(self, "thread_replay"):
            self.thread_replay = ThreadReplay()
        if not hasattr(self, "page_reads"):
            self.page_reads = {}
        if not hasattr(self, "page_previews"):
            self.page_previews: dict[tuple, asyncio.Future] = {}

    def _stamp_snapshot(self, snapshot: dict[str, object]) -> None:
        self._ensure_sync_state()
        # A task revision cannot fence removals, additions, or an empty list.
        # Assign a version once per read, never per (possibly delayed) send.
        snapshot["syncSession"] = self.sync_session
        if snapshot.get("available") is True:
            self.list_sequence = getattr(self, "list_sequence", 0) + 1
            snapshot["listSequence"] = self.list_sequence
            snapshot["catalogSequence"] = getattr(self, "catalog_sequence", 1)
        metadata_by_id = getattr(self.codex, "thread_metadata", {})
        for thread in snapshot.get("threads", []):
            thread_id = str(thread.get("id", ""))
            revision = self.sync_revisions.get(thread_id, 0)
            if revision:
                metadata = metadata_by_id.get(thread_id, {})
                thread.update({key: metadata[key] for key in
                               ("status", "updatedAt", "title", "preview") if key in metadata})
            metadata = metadata_by_id.get(thread_id, {})
            thread.update({key: metadata[key] for key in
                           ("statusSource", "statusObservedAt", "statusEvent") if key in metadata})
            thread.update(revision=revision, syncSession=self.sync_session)

    def _queue_read(self, connection: object, key: str, work, priority: int = 0) -> bool:
        # A cold conversation can have multiple subscribers waiting for the
        # same disk read. Neither that nor a slow catalog should block the
        # other. Keep the existing per-peer cancellation and write paths.
        if key.partition(":")[0] in {"initial-snapshot", "initial-queue", "codex_snapshot_request",
                                    "codex_queue_snapshot_request", "codex_queue_receipt_request", "codex_metrics_request"}:
            if not hasattr(self, "overview_dispatcher"):
                self.overview_dispatcher = ReadDispatcher(workers=2, capacity=16)
            return self.overview_dispatcher.submit(
                f"{id(connection)}:{key}", work, priority, cancellable=key.startswith("codex_metrics_request:"))
        # Slow image ACKs must not consume all the workers for text/history.
        if key.startswith("codex_resource_request:"):
            if not hasattr(self, "resource_dispatcher"):
                self.resource_dispatcher = ReadDispatcher(workers=2, capacity=24)
            return self.resource_dispatcher.submit(f"{id(connection)}:{key}", work, priority)
        if not hasattr(self, "read_dispatcher"):
            self.read_dispatcher = ReadDispatcher()
        return self.read_dispatcher.submit(f"{id(connection)}:{key}", work, priority,
                                           cancellable=key.startswith("codex_thread_request:"))

    async def _drop_webrtc_peer(self, device: str) -> None:
        task = getattr(self, "rtc_start_tasks", {}).pop(device, None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        peer = getattr(self, "rtc_peers", {}).pop(device, None)
        if peer is not None:
            await peer.close()

    def _accept_webrtc_ice_credentials(self, message: dict[str, object]) -> None:
        """Keep short-lived TURN credentials in memory, never in the Bridge log."""
        try:
            if channel_peer.packaged_helper() is not None:
                RTCIceServer = dict
            else:
                from aiortc import RTCIceServer
            expiry = int(message.get("expiresAt", 0))
            servers = message.get("iceServers")
            if not isinstance(servers, list) or not 1 <= len(servers) <= 4 or not time.time() + 30 < expiry <= time.time() + 3600:
                raise ValueError("invalid TURN credentials")
            result = []
            for item in servers:
                if not isinstance(item, dict):
                    raise ValueError("invalid TURN credentials")
                urls = item.get("urls")
                username = str(item.get("username", ""))
                credential = str(item.get("credential", ""))
                if (not isinstance(urls, list) or not 1 <= len(urls) <= 4 or
                        any(not isinstance(url, str) or len(url) > 512 or
                            not url.startswith(("stun:", "turn:", "turns:")) for url in urls) or
                        not username or len(username) > 256 or not credential or len(credential) > 256):
                    raise ValueError("invalid TURN credentials")
                result.append(RTCIceServer(urls=urls, username=username, credential=credential))
            self.rtc_ice_servers = result
            self.rtc_ice_expires_at = expiry
            if getattr(self, "rtc_ice_refresh", None):
                self.rtc_ice_refresh.cancel()
            def refresh() -> None:
                client = self.gateway_client
                if client is not None and client.connection is not None:
                    async def request() -> None:
                        try:
                            await client.send_control({"type": "gateway_turn_request"})
                        except (OSError, RuntimeError, websockets.WebSocketException):
                            pass
                    asyncio.create_task(request())
            self.rtc_ice_refresh = asyncio.get_running_loop().call_later(max(1, expiry - time.time() - 90), refresh)
        except (ImportError, TypeError, ValueError):
            self.rtc_ice_servers = []
            self.rtc_ice_expires_at = 0

    async def _queue_webrtc_offer(self, connection: object, message: dict[str, object]) -> None:
        """Opt-in experiment. SDP travels only through an authenticated Gateway."""
        session_id = str(message.get("sessionId", ""))
        if (os.environ.get("STARLY_EXPERIMENTAL_WEBRTC") != "1" or
                not isinstance(connection, GatewayRelayConnection) or
                not re.fullmatch(r"[0-9a-f]{32}", session_id)):
            return
        device = connection.target_device_id
        known = self.config.gateway_peer_public_keys.get(device, "")
        verified = self.config.gateway_verified_peer_keys.get(device, "")
        crypto = getattr(getattr(self, "gateway_client", None), "crypto", None)
        if (not device or not known or not verified or not hmac.compare_digest(known, verified) or
                crypto is None or crypto.private_key is None or
                not hmac.compare_digest(known, crypto.peer_public_keys.get(device, "")) or
                self.gateway_connections.get(device) is not connection):
            return
        if device in self.rtc_start_tasks or (device not in self.rtc_peers and len(self.rtc_peers) >= 4):
            return
        offer = message.get("offer")
        if not isinstance(offer, dict):
            return

        async def start() -> None:
            peer = None
            try:
                try:
                    from pc.webrtc_transport import ReadOnlyWebRtcPeer
                except ImportError:
                    from webrtc_transport import ReadOnlyWebRtcPeer
                previous = self.rtc_peers.pop(device, None)
                if previous is not None:
                    await previous.close()
                ice_servers = (getattr(self, "rtc_ice_servers", [])
                               if getattr(self, "rtc_ice_expires_at", 0) > time.time() + 30 else [])
                def closed(closed_peer: object) -> None:
                    self._retire_peer_reads(closed_peer)
                    if self.rtc_peers.get(device) is closed_peer:
                        self.rtc_peers.pop(device, None)
                helper = channel_peer.packaged_helper()
                if helper is not None:
                    peer = channel_peer.ChannelPeer(session_id, self._dispatch_message, ice_servers, closed,
                                                    helper=helper)
                else:
                    peer = ReadOnlyWebRtcPeer(session_id, self._dispatch_message, ice_servers, closed)
                self.rtc_peers[device] = peer
                answer = await asyncio.wait_for(peer.answer(offer, verified=True), timeout=15)
                if (self.rtc_peers.get(device) is not peer or
                        self.gateway_connections.get(device) is not connection):
                    await peer.close()
                    return
                await self._send_json(connection, {"type": "codex_webrtc_answer",
                                                   "sessionId": session_id, "answer": answer})
            except (ImportError, OSError, ValueError, RuntimeError, asyncio.TimeoutError):
                if peer is not None:
                    await peer.close()
                if self.rtc_peers.get(device) is peer:
                    self.rtc_peers.pop(device, None)
                if self.gateway_connections.get(device) is connection:
                    await self._send_json(connection, {"type": "codex_webrtc_unavailable",
                                                       "sessionId": session_id})

        task = asyncio.create_task(start())
        self.rtc_start_tasks[device] = task
        def finished(done: asyncio.Task[None]) -> None:
            if self.rtc_start_tasks.get(device) is done:
                self.rtc_start_tasks.pop(device, None)
            if not done.cancelled():
                done.exception()
        task.add_done_callback(finished)

    def _record_sync_timing(self, operation: str, elapsed: float, size: int = 0) -> None:
        performance.stage(operation, elapsed)
        self._ensure_sync_state()
        now = time.monotonic()
        if elapsed < 2 and now - self.sync_perf_last.get(operation, 0) < 15:
            return
        self.sync_perf_last[operation] = now
        events = getattr(self, "event_queue", None)
        if events is not None:
            events.put(("server", f"同步耗时 {operation}: {round(elapsed * 1000)} ms，{size} bytes"))

    async def _dispatch_message(self, connection: object, raw: str | bytes | dict) -> None:
        packet = self._decode_request(raw)
        operation, request_id = self._wire_request_identity(packet)
        if operation == "codex_file_stage" and isinstance(packet, dict):
            # The phone waits for the per-block ACK. Never occupy the relay
            # receive loop with the final digest or a video decode.
            if not 0 < len(request_id) <= 160:
                return
            if not self._paired_private_connection(connection):
                await self._stage_phone_file(connection, packet, request_id)
                return
            if not hasattr(self, "file_dispatcher"):
                self.file_dispatcher = ReadDispatcher(workers=1, capacity=8)
            key = f"{id(connection)}:upload:{request_id}"
            if not self.file_dispatcher.submit(key, lambda: self._stage_phone_file(connection, packet, request_id)):
                await self._send_json(connection, {"type": "codex_file_ack", "id": request_id, "ok": False,
                    "transferId": str(packet.get("transferId", ""))[:96], "action": str(packet.get("action", ""))[:8],
                    "error": "电脑正在处理其他附件，请重试"})
            return
        if operation not in READ_MESSAGE_TYPES:
            await self._handle_message(connection, packet)
            return
        admitted = time.monotonic()
        async def process() -> None:
            # WebRTC reads have a per-request reply adapter, not an entry in
            # the broadcast set. Only discard work for a positively closed LAN socket.
            if isinstance(getattr(connection, "close_code", None), int):
                return
            started = time.monotonic()
            self._record_sync_timing(f"{operation}/queue", started - admitted)
            try:
                await self._handle_message(connection, packet)
            except Exception:
                await self._send_error(connection, "读取暂时失败，请重试", request_id, operation)
            finally:
                self._record_sync_timing(f"{operation}/read", time.monotonic() - started)
        priority = 3 if operation == "codex_metrics_request" else (2 if operation == "codex_snapshot_request" else 0)
        if not self._queue_read(connection, f"{operation}:{request_id}", process, priority):
            await self._send_error(connection, "读取队列繁忙，请稍后重试", request_id, operation)

    def _schedule_catalog_refresh(self) -> None:
        if not callable(getattr(getattr(self, "codex", None), "refresh_catalog", None)):
            return
        task = getattr(self, "catalog_refresh_task", None)
        if task is not None and not task.done():
            return
        self.catalog_refresh_task = asyncio.create_task(self._refresh_catalog())

    def _schedule_list_reconciliation(self, snapshot: dict[str, object]) -> None:
        if not hasattr(self, "list_reconciled_at"):
            self.list_reconciled_at = {}
        now = time.monotonic()
        candidates = [str(item.get("id", "")) for item in snapshot.get("threads", [])[:20]
                      if item.get("status") in ("notLoaded", "active")]
        pending = [key for key in candidates if key and now - self.list_reconciled_at.get(key, -100) >= 30]
        if not pending:
            return

        async def reconcile() -> None:
            # Keep two read workers free for interactive pages, not one worker
            # per row in the initial snapshot.
            for key in pending:
                if not self.connections:
                    break
                if not self._rollout_watched(key):
                    await self._publish_rollout_change(key, list_sync=True)
                    self.list_reconciled_at[key] = time.monotonic()
        self._queue_read(self, "list-state", reconcile, 2)

    async def _refresh_catalog(self) -> None:
        try:
            self._ensure_sync_state()
            session = self.sync_session
            catalog = await self.codex.refresh_catalog()
            if session != self.sync_session:
                return
            # Do not let a cache hit undo the new quota/model data. Preserve
            # each list's age, revision, rows and any already queued frames.
            fields = {}
            for name in ("models", "quota"):
                flag = name + "Updated"
                if catalog.get(flag) is True and name in catalog:
                    fields.update({name: catalog[name], flag: True})
            cache = getattr(self, "codex_snapshot_cache", {})
            if fields:
                self.catalog_sequence = getattr(self, "catalog_sequence", 1) + 1
                fields["catalogSequence"] = self.catalog_sequence
                for scope, (stamp, view) in cache.items():
                    cache[scope] = (stamp, {**view, **fields})
            await self._broadcast({"type": "codex_catalog", **catalog, "syncSession": session,
                                   "catalogSequence": getattr(self, "catalog_sequence", 1)})
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    def _accept_phone_display_name(self, connection: object, reported_name: object) -> None:
        if not isinstance(reported_name, str) or not 0 < len(reported_name) <= MAX_PHONE_DISPLAY_NAME:
            return
        if isinstance(connection, GatewayRelayConnection):
            # Use the authenticated relay sender, never an ID from the payload.
            device_id = connection.target_device_id
            verified = self.config.gateway_verified_peer_keys.get(device_id, "")
            if not verified or self.config.gateway_peer_public_keys.get(device_id) != verified:
                return
        else:
            device_id = getattr(self, "lan_phone_connections", {}).get(connection, "")
            if PHONE_LAN_ID_PATTERN.fullmatch(device_id) is None:
                return
        if not device_id or device_id in self.config.revoked_phone_ids:
            return
        try:
            changed = self.config.set_phone_display_name(device_id, reported_name, reported=True)
        except (ValueError, OSError, RuntimeError):
            # A label is optional; a failed save must not block task sync.
            return
        if changed:
            self.event_queue.put(("phone_display_name_updated", "已更新手机自动名称"))

    async def _handle_message(self, connection: object, raw: str | bytes | dict) -> None:
        if not isinstance(raw, (str, dict)):
            await self._send_error(connection, "不支持二进制消息")
            return
        try:
            message = raw if isinstance(raw, dict) else json.loads(raw)
        except (ValueError, RecursionError):
            self._log_wire("手机→电脑", connection, raw)
            await self._send_error(connection, "消息格式错误")
            return
        if not isinstance(message, dict):
            self._log_wire("手机→电脑", connection, message)
            await self._send_error(connection, "消息必须是 JSON 对象")
            return
        message_type = message.get("type")
        message_id = str(message.get("id", ""))
        if message_type in ("codex_question_seen", "codex_question_control"):
            if self.native_questions and self._question_peer(connection):
                phone = self.native_questions.phone
                key = message.get("approvalId")
                if message_type == "codex_question_seen":
                    phone.acknowledge(key, message.get("waitMinutes"))
                elif (type(message.get("expiresAt")) is not int or message["expiresAt"] <= 0
                      or not self._interactive_request_is_fresh(message)
                      or not phone.control(key, message.get("waitToken"), message.get("decision"))):
                    # A second device may have already acted. Reconcile without resending an answer.
                    await self._send_json(connection, {"type": "codex_native_questions",
                                                       **self.native_questions.snapshot()})
            return
        if isinstance(message_type, str) and message_type in DSH_REQUESTS:
            await self._handle_deepseek(connection, message)
            return
        if message_type == "codex_file_stage":
            await self._stage_phone_file(connection, message, message_id)
            return
        self._log_wire("手机→电脑", connection, message)
        if message_type == "input":
            text = message.get("text")
            submit_mode = message.get("submitMode")
            if submit_mode is None:
                submit_mode = "enter" if message.get("submit", False) else "none"
            if not isinstance(text, str) or submit_mode not in ("enter", "ctrl_enter", "none"):
                await self._send_error(connection, "输入参数错误", message_id)
                return
            if not text.strip() or len(text) > MAX_TEXT_LENGTH:
                await self._send_error(connection, f"文字长度必须为 1–{MAX_TEXT_LENGTH}", message_id)
                return
            ok, result = await asyncio.to_thread(self.input.type_text, text, submit_mode)
        elif message_type == "enter":
            ok, result = await asyncio.to_thread(self.input.press_enter)
        elif message_type == "ping":
            ok, result = True, "pong"
        elif message_type == "codex_prediction_request":
            await self._request_codex_prediction(connection, message_id, message)
            return
        elif message_type in (GET_SETTINGS, APPLY_SETTINGS, GET_QUEUED, APPLY_QUEUED):
            await self._native_settings_request(connection, message)
            return
        elif message_type in ("codex_thread_read_cancel", "codex_resource_read_cancel"):
            # No response, queue mutation, writer interruption or cross-phone
            # cancellation. The id names only an outstanding read on this peer.
            target = message.get("originalRequestId")
            resource = message_type == "codex_resource_read_cancel"
            operation = "codex_resource_request" if resource else "codex_thread_request"
            dispatcher = getattr(self, "resource_dispatcher" if resource else "read_dispatcher", None)
            if dispatcher is not None and isinstance(target, str) and 0 < len(target) <= 256:
                owners = [connection]
                if isinstance(connection, GatewayRelayConnection):
                    device = connection.target_device_id
                    peer = getattr(self, "rtc_peers", {}).get(device)
                    if peer and self.gateway_connections.get(device) is connection:
                        owners.append(peer)
                for owner in owners:
                    if dispatcher.cancel(f"{id(owner)}:{operation}:{target}"):
                        performance.record(readCancels=1)
            return
        elif message_type == "codex_watch":
            self._ensure_sync_state()
            if (getattr(self, "native_settings", None) is not None and
                    self.connection_watches.get(connection) != message.get("threadId")):
                self.native_settings.detach(connection)
            if (getattr(self, "predictions", None) is not None and
                    self.connection_watches.get(connection) != message.get("threadId")):
                self.predictions.detach(connection)
            self.connection_watches[connection] = str(message.get("threadId", ""))
            if message.get("acceptInlineFrames") is True and self.connection_watches[connection]:
                self.inline_frame_connections.add(connection)
            else:
                self.inline_frame_connections.discard(connection)
            self.live_text_cache.pop(connection, None)
            if message.get("acceptTextDeltas") is True and self.connection_watches[connection]:
                self.live_text_connections.add(connection)
            else:
                self.live_text_connections.discard(connection)
            if not hasattr(self, "cdp_stream_connections"):
                self.cdp_stream_connections = set()
                self.cdp_stream_last = {}
            if message.get("desktopStreaming") is True and self.connection_watches[connection]:
                self.cdp_stream_connections.add(connection)
            else:
                self.cdp_stream_connections.discard(connection)
            self.cdp_stream_last.pop(connection, None)
            return
        elif message_type == "codex_webrtc_offer":
            await self._queue_webrtc_offer(connection, message)
            return
        elif message_type == "codex_snapshot_request":
            await self._send_codex_snapshot(
                connection, bool(message.get("includeArchived", False)), message_id)
            return
        elif message_type == "codex_metrics_request":
            thread = message.get("threadId")
            thread_id = thread if isinstance(thread, str) and THREAD_ID_PATTERN.fullmatch(thread) else ""
            if self.telemetry is not None:
                snapshot = await self.telemetry.snapshot(thread_id, message.get("queueSettings") is True)
                snapshot["bridge"] = performance.snapshot()
                await self._send_json(connection, {"type": "codex_metrics", "id": message_id, **snapshot})
            return
        elif message_type == "codex_queue_snapshot_request":
            self._accept_phone_display_name(connection, message.get("phoneDisplayName"))
            await self._send_codex_queue_snapshot(connection, message_id)
            return
        elif message_type == "codex_queue_receipt_request":
            await self._send_codex_queue_receipt(connection, message)
            return
        elif message_type in ("codex_queue_cancel", "codex_queue_retry"):
            queue_id = str(message.get("queueId", "")).strip()
            if not queue_id:
                await self._send_error(connection, "缺少排队任务编号", message_id, message_type)
                return
            # Legacy phones omit the field or use zero. A delayed relay
            # delivery must never retry an instruction after its UI timeout.
            expires_at = message.get("expiresAt", 0)
            if type(expires_at) is not int or not self._interactive_request_is_fresh(message):
                await self._send_error(connection, "排队操作已过期，请先刷新核对原指令",
                                       message_id, message_type)
                return
            if message_type == "codex_queue_cancel":
                await self._cancel_codex_queue_item(connection, queue_id, message_id, expires_at)
            else:
                await self._retry_codex_queue_item(connection, queue_id, message_id)
            return
        elif message_type == "codex_queue_continue":
            await self._continue_codex_queue_item(
                connection, str(message.get("queueId", "")).strip(),
                str(message.get("threadId", "")).strip(), message_id, message.get("expiresAt"),
                restore=message.get("restoreQueuedItem") is True)
            return
        elif message_type == "codex_queue_reorder":
            await self._reorder_codex_queue(connection, message)
            return
        elif message_type == "codex_queue_edit":
            await self._edit_codex_queue_item(connection, message)
            return
        elif message_type == "codex_queue_steer":
            await self._steer_codex_queue_item(
                connection, str(message.get("queueId", "")).strip(),
                str(message.get("threadId", "")).strip(), str(message.get("turnId", "")).strip(),
                message_id, message.get("expiresAt"))
            return
        elif message_type == "codex_thread_request":
            thread_id = str(message.get("threadId", ""))
            if connection not in self.connection_watches and connection in getattr(self, "connections", ()):
                self.implicit_watches[connection] = thread_id
            before_message_id = str(message.get("beforeMessageId", ""))
            text_history = message.get("historyMode") == "text"
            inline_frames = message.get("acceptInlineFrames") is True
            try:
                limit = max(1, min(int(message.get("limit", MAX_PHONE_DETAIL_MESSAGES)),
                                   MAX_PHONE_DETAIL_MESSAGES))
            except (TypeError, ValueError):
                limit = MAX_PHONE_DETAIL_MESSAGES
            if not thread_id:
                await self._send_error(connection, "缺少 Codex 任务编号", message_id)
                return
            resume_at = message.get("afterContentSequence")
            if (not before_message_id and type(resume_at) is int and resume_at > 0 and
                    message.get("contentSession") == self.sync_session):
                replay = self.thread_replay.after(thread_id, resume_at)
                if replay is not None:
                    if inline_frames:
                        replay = [self.inline_frames.project(event, self.config.token) for event in replay]
                    await self._send_json(connection, {"type": "codex_thread", "id": message_id,
                        "thread": {"id": thread_id, "updateMode": "replay", "syncSession": self.sync_session,
                                   "contentBase": resume_at,
                                   "contentSequence": replay[-1]["contentSequence"] if replay else resume_at},
                        "contentReplay": replay})
                    return
            await self._send_codex_thread(
                connection, thread_id, message_id, before_message_id, limit,
                **({"first_preview": True} if message.get("acceptFirstPreview") is True and
                   not before_message_id and text_history and message_id else {}),
                **({"inline_frames": True} if inline_frames else {}),
                **({"text_history": True} if text_history else {}))
            return
        elif message_type == "codex_resource_request":
            resource_id = str(message.get("resourceId", "")).strip()
            if not resource_id:
                await self._send_error(
                    connection, "缺少附件编号", message_id, "codex_resource_request")
                return
            await self._send_codex_resource(
                connection, resource_id, message_id, message.get("acceptResourceChunks") is True,
                message if message.get("previewMode") else None,
                expected_version=message.get("version", ""))
            return
        elif message_type == "codex_activity_detail_request":
            await self._send_codex_activity_detail(connection, message_id, message)
            return
        elif message_type == "codex_image_release":
            if hasattr(self, "image_staging"):
                self.image_staging.release(connection, str(message.get("transferId", "")))
            return
        elif message_type == "codex_image_stage":
            stage_id = str(message.get("transferId", ""))
            if not hasattr(self, "image_staging"):
                self.image_staging = ImageStagingCache()
            try:
                ready = self.image_staging.add(connection, message)
                if getattr(self, "_stage_expiry", None) is None:
                    self._stage_expiry = asyncio.get_running_loop().call_later(30, self._expire_staged_images)
                await self._send_json(connection, {
                    "type": "codex_image_ready" if ready else "codex_image_progress",
                    "id": stage_id, "operation": "codex_image_stage",
                    "chunkIndex": message.get("chunkIndex"), "chunkCount": message.get("chunkCount"),
                })
            except ValueError as error:
                await self._send_error(connection, str(error), stage_id[:256], "codex_image_stage")
            return
        elif message_type == "codex_image_chunk":
            original_id = str(message.get("originalRequestId", ""))
            operation = str(message.get("originalOperation", "codex_image_send"))
            if operation not in ("codex_image_send", "codex_create"):
                operation = "codex_image_send"
            try:
                if not hasattr(self, "image_chunks"):
                    self.image_chunks = ImageChunkReceiver()
                if self.image_chunks.add(connection, message):
                    await self._send_json(connection, {
                        "type": "codex_image_ready", "id": original_id,
                        "imageBatchCount": message.get("imageBatchCount", 1),
                        "operation": operation,
                    })
            except ValueError as error:
                await self._send_error(connection, str(error), original_id, operation)
            return
        elif message_type == "codex_image_send":
            thread_id = str(message.get("threadId", ""))
            text = str(message.get("text", "")).strip()
            submit_mode = str(message.get("submitMode", "enter"))
            try:
                message, text, image_data_url = await self._message_attachments(
                    connection, message, message_id, text, "codex_image_send")
            except ValueError as error:
                await self._send_error(connection, str(error), message_id, "codex_image_send")
                return
            if (not thread_id or len(text) > MAX_TEXT_LENGTH or
                    submit_mode not in ("enter", "ctrl_enter")):
                await self._send_error(connection, "Codex 任务或消息内容无效", message_id)
                return
            await self._codex_image_send(connection, thread_id, text, submit_mode,
                                         image_data_url, message_id,
                                         str(message.get("model", "")),
                                         str(message.get("effort", "")),
                                         str(message.get("permissionMode", "default")),
                                         str(message.get("serviceTier", "")),
                                         str(message.get("deliveryMode", "background")))
            return
        elif message_type == "codex_send":
            thread_id = str(message.get("threadId", ""))
            text = str(message.get("text", "")).strip()
            submit_mode = str(message.get("submitMode", "enter"))
            if (not thread_id or not text or len(text) > MAX_TEXT_LENGTH or
                    submit_mode not in ("enter", "ctrl_enter")):
                await self._send_error(connection, "Codex 任务或消息内容无效", message_id)
                return
            await self._codex_send(connection, thread_id, text, submit_mode, message_id,
                                   str(message.get("model", "")),
                                   str(message.get("effort", "")),
                                   str(message.get("permissionMode", "default")),
                                   str(message.get("serviceTier", "")),
                                   str(message.get("deliveryMode", "background")))
            return
        elif message_type == "codex_create":
            cwd = str(message.get("cwd", "")).strip()
            text = str(message.get("text", "")).strip()
            model = str(message.get("model", "")).strip()
            effort = str(message.get("effort", "")).strip()
            permission_mode = str(message.get("permissionMode", "default")).strip()
            service_tier = str(message.get("serviceTier", "")).strip()
            delivery_mode = str(message.get("deliveryMode", "background")).strip()
            if delivery_mode in ("desktop", "cdp", "native_queue"):
                await self._send_error(
                    connection,
                    "此发送模式暂不支持新建任务，请先在电脑端新建，或切换为默认模式",
                    message_id)
                return
            if not cwd or not text or len(text) > MAX_TEXT_LENGTH:
                await self._send_error(connection, "新任务的工作区或内容无效", message_id)
                return
            try:
                message, text, image_data_url = await self._message_attachments(
                    connection, message, message_id, text, "codex_create")
                resolved_cwd = Path(cwd).expanduser().resolve(strict=True)
                if not resolved_cwd.is_dir():
                    raise ValueError("工作区不是目录")
                assert self.codex is not None
                known_roots = {
                    Path(str(meta.get("cwd", ""))).resolve()
                    for meta in self.codex.thread_metadata.values()
                    if str(meta.get("cwd", "")).strip()
                }
                configured = os.environ.get("STARLY_WORKSPACE_ROOTS", "")
                for root in configured.split(os.pathsep):
                    if root.strip():
                        known_roots.add(Path(root).expanduser().resolve())
                if not any(resolved_cwd == root or root in resolved_cwd.parents
                           for root in known_roots):
                    raise ValueError(
                        "工作区未授权；请先在 Codex 中打开，或加入 STARLY_WORKSPACE_ROOTS")
                if "imageStageIds" in message:
                    self.image_staging.resolve(connection, message["imageStageIds"],
                                               message.get("imageBatchCount"), consume=True)
                elif message.get("imageTransferId"):
                    self.image_chunks.get(connection, str(message.get("imageTransferId")),
                                          message_id, "codex_create", claim_create=True,
                                          image_count=message.get("imageBatchCount", 1))
                created = await self.codex.create_thread(
                    str(resolved_cwd), text, model, effort, permission_mode, service_tier,
                    image_data_url, message_id)
                await self._send_json(connection, {
                    "type": "codex_created", "id": message_id, **created,
                    "operation": "codex_create",
                })
                await self._schedule_codex_refresh()
            except Exception as error:
                await self._send_error(connection, f"新建 Codex 任务失败：{error}", message_id)
            return
        elif message_type == "codex_goal_update":
            await self._codex_goal_update(connection, message, message_id)
            return
        elif message_type == "codex_interrupt":
            thread_id = str(message.get("threadId", ""))
            turn_id = str(message.get("turnId", ""))
            if not thread_id or not turn_id:
                await self._send_error(connection, "当前任务没有可停止的运行轮次", message_id)
                return
            await self._codex_interrupt(connection, thread_id, turn_id, message_id)
            return
        elif message_type == "codex_approval_decision":
            if not self._interactive_request_is_fresh(message):
                await self._send_error(connection, "请求已过期或手机电脑时间不一致，请重新核对",
                                       message_id, "codex_approval_decision")
                return
            approval_id = str(message.get("approvalId", ""))
            decision = str(message.get("decision", ""))
            permissions = message.get("permissions")
            if (not approval_id or decision not in
                    ("accept", "acceptForSession", "decline", "cancel") or
                    (permissions is not None and not isinstance(permissions, dict))):
                await self._send_error(connection, "审批决定参数无效", message_id)
                return
            try:
                assert self.codex is not None
                await self.codex.resolve_approval(
                    approval_id, decision,
                    permissions if isinstance(permissions, dict) else None)
                await self._broadcast({"type": "codex_approval_resolved", "approvalId": approval_id,
                                       "approvalEpoch": self.codex.approval_epoch,
                                       "approvalRevision": self.codex.approval_revision})
                await self._send_json(connection, {
                    "type": "ack", "id": message_id, "operation": "codex_approval_decision",
                    "message": "审批决定已提交到 Codex",
                })
            except Exception as error:
                await self._send_error(connection, f"提交审批决定失败：{error}", message_id,
                                       "codex_approval_decision")
            return
        elif message_type == "codex_user_input":
            if not self._interactive_request_is_fresh(message):
                await self._send_error(connection, "回答已过期或手机电脑时间不一致，请重新核对",
                                       message_id, "codex_user_input")
                return
            approval_id = str(message.get("approvalId", ""))
            answers = message.get("answers")
            if not approval_id or not isinstance(answers, list):
                await self._send_error(connection, "问题回答参数无效", message_id, "codex_user_input")
                return
            if approval_id.startswith(NATIVE_QUESTION_PREFIX):
                observer = getattr(self, "native_questions", None)
                try:
                    if (observer is None or not observer.enabled or not self._question_peer(connection) or
                            type(message.get("expiresAt")) is not int or not message["expiresAt"]):
                        raise ValueError("原生提问同步未开启或请求已失效")
                    if not await observer.answer(approval_id, answers):
                        raise NativeQueueError("已发送，无法核对原任务的回答结果；请查看电脑，不会重发")
                    await self._send_json(connection, {"type": "ack", "id": message_id,
                        "operation": "codex_user_input", "message": "原任务已收到回答"})
                except (ValueError, NativeQueueError) as error:
                    await self._send_error(connection, str(error), message_id, "codex_user_input")
                return
            try:
                assert self.codex is not None
                await self.codex.resolve_user_input(approval_id, answers)
                await self._broadcast({"type": "codex_approval_resolved", "approvalId": approval_id,
                                       "approvalEpoch": self.codex.approval_epoch,
                                       "approvalRevision": self.codex.approval_revision})
                await self._send_json(connection, {"type": "ack", "id": message_id,
                    "operation": "codex_user_input", "message": "回答已提交到 Codex"})
            except Exception as error:
                await self._send_error(connection, f"提交回答失败：{error}", message_id, "codex_user_input")
            return
        elif message_type == "codex_archive":
            thread_id = str(message.get("threadId", ""))
            archived = bool(message.get("archived", True))
            if not thread_id:
                await self._send_error(connection, "缺少 Codex 任务编号", message_id)
                return
            try:
                assert self.codex is not None
                await self.codex.set_archived(thread_id, archived)
                await self._send_json(connection, {
                    "type": "ack", "id": message_id,
                    "message": "任务已归档" if archived else "任务已恢复",
                })
                await self._broadcast({
                    "type": "codex_event",
                    "event": "thread/archived" if archived else "thread/unarchived",
                    "params": {"threadId": thread_id},
                })
            except Exception as error:
                await self._send_error(connection, f"更新任务归档状态失败：{error}", message_id)
            return
        elif message_type == "codex_rename":
            thread_id = str(message.get("threadId", "")).strip()
            name = str(message.get("name", "")).strip()
            if not thread_id:
                await self._send_error(connection, "缺少 Codex 任务编号", message_id)
                return
            if not name or len(name) > 80:
                await self._send_error(connection, "任务名称应为 1 到 80 个字符", message_id)
                return
            try:
                assert self.codex is not None
                await self.codex.rename_thread(thread_id, name)
                await self._send_json(connection, {
                    "type": "ack", "id": message_id, "message": "任务已重命名",
                })
                await self._broadcast({
                    "type": "codex_event",
                    "event": "thread/renamed",
                    "params": {"threadId": thread_id},
                })
            except Exception as error:
                await self._send_error(connection, f"重命名任务失败：{error}", message_id)
            return
        else:
            await self._send_error(connection, "未知操作", message_id)
            return
        self.event_queue.put(("action" if ok else "error", result))
        response_type = "ack" if ok else "error"
        await self._send_json(connection, {
            "type": response_type,
            "id": message_id,
            "operation": str(message_type or ""),
            "message": result,
        })

    @staticmethod
    def _decode_request(raw: str | bytes | dict) -> str | bytes | dict:
        # One decoded packet serves rate limiting, dispatch and the handler.
        # Preserve the existing correlated error path for malformed wire input.
        if not isinstance(raw, str):
            return raw
        try:
            message = json.loads(raw)
        except (ValueError, RecursionError):
            return raw
        return message if isinstance(message, dict) else raw

    @staticmethod
    def _wire_request_identity(message: object) -> tuple[str, str]:
        if not isinstance(message, dict):
            return "", ""
        return str(message.get("type", "")), str(message.get("id", ""))

    def _expire_staged_images(self) -> None:
        self._stage_expiry = None
        self.image_staging.expire()
        if self.image_staging.ready or self.image_staging.chunks.transfers:
            self._stage_expiry = asyncio.get_running_loop().call_later(30, self._expire_staged_images)

    def _file_owner(self, connection: object) -> str:
        if not self._paired_private_connection(connection):
            raise ValueError("文件上传需要已核验的配对连接")
        if isinstance(connection, GatewayRelayConnection):
            return connection.target_device_id
        return self.lan_phone_connections[connection]

    async def _stage_phone_file(self, connection: object, packet: dict, request_id: str) -> None:
        if not 0 < len(request_id) <= 160:
            return
        ack = {"type": "codex_file_ack", "id": request_id, "ok": False,
               "action": str(packet.get("action", ""))[:8],
               "transferId": str(packet.get("transferId", ""))[:96]}
        try:
            owner = self._file_owner(connection)
            keep = set()
            if packet.get("action") == "begin":
                for item in self.codex_queue.items:
                    if item.state not in TERMINAL_STATES or item.state in ("delivered", "unconfirmed"):
                        keep.update(re.findall(r"[0-9a-f]{20}-[0-9a-f]{32}", item.text))
            offset = await asyncio.to_thread(self.file_stages.handle, owner, packet,
                                             isinstance(connection, GatewayRelayConnection), keep)
            if owner != self._file_owner(connection):
                return
            ack.update(ok=True, offset=offset)
        except ValueError as exc:
            ack["error"] = str(exc)[:120]
        except OSError:
            ack["error"] = "电脑保存文件失败，请检查剩余空间后重试"
        await self._send_json(connection, ack)

    async def _message_attachments(self, connection: object, message: dict, request_id: str,
                                   text: str, operation: str) -> tuple[dict, str, str | list[str]]:
        # One ordered manifest, including file-only sends. Legacy receivers will
        # reject unknown references instead of silently sending text alone.
        refs = message.get("imageStageIds")
        if not isinstance(refs, list) or not any(isinstance(x, str) and x.startswith(FILE_PREFIX) for x in refs):
            return message, text, self._message_images(connection, message, request_id, operation)
        if (not 1 <= len(refs) <= MAX_IMAGES or not all(isinstance(x, str) for x in refs) or
                len(set(refs)) != len(refs) or type(message.get("imageBatchCount")) is not int or
                message["imageBatchCount"] != len(refs) or message.get("imageData") or message.get("imageTransferId")):
            raise ValueError("预上传文件清单不完整，请重试")
        files = [x for x in refs if x.startswith(FILE_PREFIX)]
        photos = [x for x in refs if not x.startswith(FILE_PREFIX)]
        try:
            owner = self._file_owner(connection)
            paths = await asyncio.to_thread(self.file_stages.resolve, owner, files,
                                            isinstance(connection, GatewayRelayConnection))
            if owner != self._file_owner(connection):
                raise ValueError("设备已切换")
        except (OSError, ValueError) as exc:
            raise ValueError("预上传文件不可用，请检查连接并重新上传") from exc
        text = (text + "\n\n" + paths).strip()
        if len(text) > MAX_TEXT_LENGTH:
            raise ValueError("加上附件路径后指令过长，请缩短正文")
        message = dict(message)
        if not photos:
            del message["imageStageIds"], message["imageBatchCount"]
            return message, text, ""
        message.update(imageStageIds=photos, imageBatchCount=len(photos))
        return message, text, self._message_images(connection, message, request_id, operation)

    def _message_images(self, connection: object, message: dict, request_id: str,
                        operation: str) -> str | list[str]:
        transfer = message.get("imageTransferId")
        inline = message.get("imageData", "")
        if not isinstance(inline, str) or (transfer and inline):
            raise ValueError("图片数据格式无法识别")
        if "imageStageIds" in message:
            if transfer or inline or not hasattr(self, "image_staging"):
                raise ValueError("预上传图片无效，请重新上传")
            return self.image_staging.resolve(connection, message["imageStageIds"], message.get("imageBatchCount"))
        if transfer:
            # Receiver already verified the length and SHA-256 of every part.
            return getattr(self, "image_chunks", ImageChunkReceiver()).get(
                connection, str(transfer), request_id, operation,
                image_count=message.get("imageBatchCount", 1))
        if "imageBatchCount" in message:
            raise ValueError("图片组尚未完成传输")
        if inline or operation == "codex_image_send":
            self._decode_image_data(inline)
        return inline.strip()

    @staticmethod
    def _decode_image_data(value: object) -> bytes:
        data = str(value or "").strip()
        if not data.startswith("data:image/") or "," not in data:
            raise ValueError("图片数据格式无法识别")
        _, encoded = data.split(",", 1)
        if len(encoded) > ((MAX_IMAGE_BYTES + 2) // 3) * 4 + 4:
            raise ValueError("图片数据超出大小限制")
        try:
            decoded = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("图片数据无法解码") from None
        if not decoded or len(decoded) > MAX_IMAGE_BYTES:
            raise ValueError(f"图片大小必须不超过 {MAX_IMAGE_BYTES // (1024 * 1024)} MB")
        return decoded

    async def _codex_image_send(self, connection: websockets.ServerConnection,
                                thread_id: str, text: str, submit_mode: str,
                                image_data_url: str | list[str], message_id: str,
                                model: str = "", effort: str = "",
                                permission_mode: str = "default",
                                service_tier: str = "",
                                delivery_mode: str = "background") -> None:
        try:
            await self._enqueue_codex_message(
                connection, message_id, thread_id, text, image_data_url,
                submit_mode, model, effort, permission_mode, service_tier,
                delivery_mode, "codex_image_send")
        except Exception as error:
            await self._send_error(connection, f"加入 Codex 队列失败：{error}", message_id)

    async def _read_codex_snapshot(self, include_archived: bool, *, refresh: bool = False) -> dict[str, object]:
        assert self.codex is not None
        if getattr(self, "codex_snapshot_lock", None) is None:
            self.codex_snapshot_lock = asyncio.Lock()
        if not hasattr(self, "codex_snapshot_cache"):
            self.codex_snapshot_cache = {}
        async with self.codex_snapshot_lock:
            now = time.monotonic()
            cached = self.codex_snapshot_cache.get(include_archived)
            if not refresh and cached is not None and now - cached[0] <= 3.0:
                return cached[1]
            fast = getattr(self.codex, "fast_snapshot", self.codex.snapshot)
            snapshot = await fast(True) if include_archived else await fast()
            self._stamp_snapshot(snapshot)
            # The two views overlap. A new active list invalidates the old full
            # list, while a new full list also gives us the active view for free.
            self.codex_snapshot_cache.clear()
            if snapshot.get("available") is True:
                stamp = time.monotonic()
                self.codex_snapshot_cache[include_archived] = (stamp, snapshot)
                if include_archived:
                    active = [t for t in snapshot["threads"] if not t.get("archived")]
                    self.codex_snapshot_cache[False] = (stamp, {**snapshot, "threads": active})
            return snapshot

    async def _send_codex_snapshot(self, connection: websockets.ServerConnection,
                                   include_archived: bool = False,
                                   message_id: str = "") -> None:
        snapshot = await self._read_codex_snapshot(include_archived)
        await self._send_json(connection, {
            "type": "codex_snapshot", "id": message_id, "syncProtocol": 2,
            "readLanes": 1,
            "threadReadControl": 1,
            "resourceReadControl": 1,
            "imageChunkUpload": True, "imageBatchLimit": MAX_IMAGES, "imagePreupload": True,
            "fileStage": 1 if self._paired_private_connection(connection) else 0,
            "nativeQueueImages": True, "nativeSettings": 1,
            "codexMetrics": True, "codexPrediction": True, "dshProtocol": DSH_PROTOCOL,
            "dshHost": getattr(getattr(self, "config", None), "gateway_device_id", ""), **snapshot})
        self._schedule_catalog_refresh()
        self._schedule_list_reconciliation(snapshot)

    async def _send_codex_activity_detail(self, connection: object, request_id: str,
                                          message: dict[str, object]) -> None:
        operation = "codex_activity_detail_request"
        if isinstance(connection, GatewayRelayConnection):
            peer = connection.target_device_id
            verified = self.config.gateway_verified_peer_keys.get(peer, "")
            crypto = getattr(connection.client, "crypto", None)
            authorized = bool(getattr(crypto, "private_key", None) and verified and
                              self.config.gateway_peer_public_keys.get(peer) == verified)
        else:
            peer = getattr(self, "lan_phone_connections", {}).get(connection, "")
            authorized = bool(peer)
        if not authorized or peer in self.config.revoked_phone_ids:
            await self._send_error(connection, "执行详情仅向已核验的公网手机或已配对的局域网手机开放",
                                   request_id, operation)
            return
        thread, turn, item = (message.get(key) for key in ("threadId", "turnId", "activityId"))
        if not 0 < len(request_id) <= 160 or not all(isinstance(value, str) and 0 < len(value) <= 160
                                                     for value in (thread, turn, item)):
            await self._send_error(connection, "执行记录编号无效", request_id, operation)
            return
        detail = activity_details.get(thread, turn, item)
        if detail is None:
            await self._send_error(connection, "电脑没有这条记录的执行详情，请刷新任务或重新加载这页历史",
                                   request_id, operation)
            return
        await self._send_json(connection, {"type": "codex_activity_detail", "operation": operation,
            "id": request_id, "threadId": thread, "turnId": turn, "activityId": item,
            "detail": detail})

    async def _send_local_preview(self, connection: object, message_id: str, page: dict,
                                  inline_frames: bool, files: _PageFiles) -> None:
        # A provisional page never advances the replay journal or claims the
        # request ID. The original read remains responsible for the final page.
        try:
            payload = self._phone_thread_detail(page, text_history=True, files=files)
            if inline_frames:
                payload = self.inline_frames.project(payload, self.config.token)
            await self._send_json(connection, {"type": "codex_thread_preview",
                "previewFor": message_id, "threadId": page["id"], "page": payload})
        except (OSError, RuntimeError, ValueError, websockets.ConnectionClosed):
            pass

    async def _send_codex_thread(self, connection: websockets.ServerConnection,
                                 thread_id: str, message_id: str = "",
                                 before_message_id: str = "",
                                 limit: int = MAX_PHONE_DETAIL_MESSAGES,
                                 *, text_history: bool = False, inline_frames: bool = False,
                                 first_preview: bool = False) -> None:
        assert self.codex is not None
        self._ensure_sync_state()
        session = self.sync_session
        revision = self.sync_revisions.get(thread_id, 0)
        content_sequence = self.thread_replay.snapshot_cursor(thread_id) if not before_message_id else 0
        try:
            # Reading history must stay read-only. Resuming here leaves a second
            # app-server owning the same thread and makes the desktop view stale.
            # Identical refreshes share the read, never the response ID. A
            # delta advancing either watermark requires a fresh view.
            key = (session, thread_id, before_message_id, limit, text_history,
                   revision, content_sequence)
            task = self.page_reads.get(key)
            if task is None:
                # A cancelled subscriber cannot kill a shared disk read. Bound
                # detached work too, even during a rapid sequence of task swaps.
                if len(self.page_reads) >= 8:
                    await self._send_error(connection, "正在读取其他任务，请稍后重试",
                                           message_id, "codex_thread_request")
                    return
                options: dict = {"text_history": True} if text_history else {}
                if (text_history and not before_message_id and isinstance(self.codex, CodexAppServerClient)
                        and thread_id in self.codex.subscribed_threads):
                    self.page_previews[key] = asyncio.get_running_loop().create_future()
                    options["local_preview"] = self.page_previews[key]
                client = self.codex

                async def read_page():
                    detail = dict(await client.thread_detail(thread_id, before_message_id, limit, **options))
                    if detail.get("historyCursorStale"):
                        latest = await client.thread_detail(
                            thread_id, "", MAX_PHONE_DETAIL_MESSAGES if text_history else limit,
                            **({"text_history": True} if text_history else {}))
                        detail["historyCursor"] = latest.get("historyCursor", "")
                    # Only in-flight readers of the exact same revision share
                    # this metadata. Project per peer and recheck every open.
                    return detail, await _PageFiles.for_read(detail)

                task = asyncio.create_task(read_page())
                self.page_reads[key] = task

                def finished(done):
                    if self.page_reads.get(key) is done:
                        self.page_reads.pop(key)
                        self.page_previews.pop(key, None)
                    if not done.cancelled():
                        done.exception()

                task.add_done_callback(finished)
            else:
                performance.record(coalesced=1)
            local = self.page_previews.get(key)
            preview_at = asyncio.get_running_loop().time() + 0.16
            if first_preview and not task.done():
                # When disk is also cold, retain the lightweight tail probe.
                # Do not probe again when the complete local page is ready.
                await asyncio.wait({task, local} if local is not None else {task},
                                   timeout=0.08, return_when=asyncio.FIRST_COMPLETED)
                if not task.done() and (local is None or not local.done()):
                    preview = None
                    probe = asyncio.create_task(asyncio.to_thread(recent_text_preview, thread_id))
                    try:
                        with performance.measure("thread/preview"):
                            done, _ = await asyncio.wait(
                                {task, probe}, timeout=0.08, return_when=asyncio.FIRST_COMPLETED)
                        if probe in done and probe.exception() is None:
                            preview = probe.result()
                    finally:
                        if not probe.done():
                            probe.cancel()
                        await asyncio.gather(probe, return_exceptions=True)
                    if (preview and not task.done() and self.sync_session == session and
                            self.sync_revisions.get(thread_id, 0) == revision and
                            self.thread_replay.cursor(thread_id) == content_sequence):
                        try:
                            await self._send_json(connection, {
                                "type": "codex_thread_preview", "previewFor": message_id,
                                "threadId": thread_id, **preview})
                        except (OSError, RuntimeError, ValueError):
                            # A best-effort preview must never consume a page
                            # request or prevent the canonical response.
                            pass
            if first_preview and local is not None and not task.done():
                await asyncio.wait({task}, timeout=max(0, preview_at - asyncio.get_running_loop().time()))
                if not task.done() and not local.done():
                    await asyncio.wait({task, local}, return_when=asyncio.FIRST_COMPLETED)
                if not task.done() and local.done() and not local.cancelled():
                    page = local.result()
                    if page and page.get("id") == thread_id and page.get("messages"):
                        # Optional previews may refer to slow or detached
                        # drives. Never let their file checks delay the answer.
                        preparing = asyncio.create_task(_PageFiles.for_read(page))
                        try:
                            done, _ = await asyncio.wait(
                                {task, preparing}, timeout=.12, return_when=asyncio.FIRST_COMPLETED)
                            if (preparing in done and not task.done() and self.sync_session == session and
                                    self.sync_revisions.get(thread_id, 0) == revision and
                                    self.thread_replay.cursor(thread_id) == content_sequence):
                                await self._send_local_preview(
                                    connection, message_id, page, inline_frames, preparing.result())
                        except (OSError, RuntimeError, ValueError):
                            pass  # Optional resource preparation cannot fail the canonical read.
                        finally:
                            if not preparing.done():
                                preparing.cancel()
                            await asyncio.gather(preparing, return_exceptions=True)
            detail, files = await asyncio.shield(task)
            if self.sync_session != session:
                await self._send_error(connection, "同步已重置，请重新读取任务", message_id, "codex_thread_request")
                return
            with performance.measure("thread/project"):
                payload = self._phone_thread_detail(detail, text_history=text_history, files=files)
                if inline_frames:
                    payload = self.inline_frames.project(payload, self.config.token)
            payload["revision"] = revision
            if content_sequence:
                payload["contentSequence"] = content_sequence
            await self._send_json(connection, {
                "type": "codex_thread", "id": message_id,
                "thread": payload,
            })
        except Exception as error:
            await self._send_error(connection, f"读取 Codex 任务失败：{error}", message_id, "codex_thread_request")

    async def _restore_inline_frame(self, connection: object, rid: str, request: dict) -> None:
        """Rebuild one evicted preview, without resuming a thread or reading arbitrary files."""
        thread = request.get("threadId")
        anchor = request.get("frameMessageId")
        if (not isinstance(thread, str) or not thread or not isinstance(anchor, str) or
                not 0 < len(anchor) <= 256 or self.connection_watches.get(connection) != thread or
                rid != request.get("version") or not re.fullmatch(r"[0-9a-f]{32}", rid)):
            return
        # Keep independent of the desktop app-server. Multiple images of the
        # same message share one bounded, read-only lookup.
        frames = self.inline_frames
        key = ("inline-frame", self.sync_session, thread, anchor)
        task = self.page_reads.get(key)
        if task is None:
            if sum(k[0] == "inline-frame" for k in self.page_reads) >= 2:
                return
            task = asyncio.create_task(asyncio.to_thread(
                read_rollout_thread_detail, thread, before_message_id=anchor, limit=1, include_anchor=True))
            self.page_reads[key] = task

            def finished(done):
                if self.page_reads.get(key) is done:
                    self.page_reads.pop(key)
                if not done.cancelled():
                    done.exception()

            task.add_done_callback(finished)
        try:
            page = await asyncio.wait_for(asyncio.shield(task), 12)
        except (OSError, ValueError, TimeoutError, RuntimeError):
            return
        if (frames is not self.inline_frames or self.connection_watches.get(connection) != thread or
                not page or page.get("id") != thread or page.get("historyCursorStale")):
            return
        rows = [m for m in page.get("messages", []) if m.get("id") == anchor]
        if rows:
            frames.project({"id": thread, "messages": rows}, self.config.token)

    @staticmethod
    async def _resource_work(function, *args):
        # Cancelling an asyncio wrapper cannot stop an OS file read or PDF
        # render. Keep its slot until the worker finishes; never send its
        # result after cancellation or flood the pool while rapidly scrolling.
        task = asyncio.create_task(asyncio.to_thread(function, *args))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            await asyncio.gather(task, return_exceptions=True)
            raise

    async def _send_codex_resource(self, connection: object, resource_id: str,
                                   message_id: str, chunked: bool = False, preview: dict | None = None,
                                   *, expected_version: str = "") -> None:
        if preview and preview.get("previewMode") == "inlineFrame":
            try:
                if resource_id not in self.inline_frames.frames and preview.get("frameMessageId"):
                    await self._restore_inline_frame(connection, resource_id, preview)
                # Re-check the thread, version and original content-derived
                # reference even after a successful rehydration.
                packet = self.inline_frames.read(resource_id, preview)
            except ValueError as error:
                await self._send_error(connection, str(error), message_id, "codex_resource_request")
                return
            await self._send_json(connection, {"type": "codex_resource", "id": message_id,
                "operation": "codex_resource_request", "resourceId": resource_id, **packet})
            return
        resource = self.codex_resources.get(resource_id)
        if resource is None:
            await self._send_error(
                connection, "附件已失效，请刷新任务后重试", message_id,
                "codex_resource_request")
            return
        if expected_version and expected_version != resource.get("version"):
            await self._send_error(connection, "原文件已更新，请刷新任务后重新打开",
                                   message_id, "codex_resource_request")
            return
        self._register_resource(resource_id, resource)
        if preview is not None:
            try:
                if resource.get("source") == "rollout-image" and preview.get("previewMode") == "thumbnail":
                    packet = await self._resource_work(self._rollout_thumbnail, resource, preview)
                elif resource.get("source") or not resource.get("version"):
                    raise ValueError("请刷新任务以读取附件")
                else:
                    assets = {v["path"]: v["version"] for v in self.codex_resources.values()
                              if v.get("threadId") == resource.get("threadId") and v.get("previewKind") == "image"
                              and v.get("version")} if preview.get("previewMode") == "document" and resource.get("previewKind") in ("markdown","html") else {}
                    packet = await self._resource_work(attachment_preview.reply, resource["path"], resource, preview, assets)
                await self._send_json(connection, {"type": "codex_resource", "id": message_id,
                    "operation": "codex_resource_request", "resourceId": resource_id,
                    "name": resource["name"], **packet})
            except Exception as error:
                detail = str(error) if type(error) is ValueError and re.fullmatch(r"[\u3400-\u9fff，。：；、 ·×\dA-Za-z]+", str(error)) else "格式损坏、已加密或超出预览限制"
                await self._send_error(connection, "附件预览失败：" + detail, message_id, "codex_resource_request")
            return
        if resource.get("source") == "rollout-image":
            try:
                raw = await self._resource_work(self._read_rollout_image, resource)
                await self._send_resource_bytes(
                    connection, resource_id, message_id, raw,
                    str(resource.get("name", "image.jpg")),
                    str(resource.get("mimeType", "image/jpeg")), chunked)
            except (OSError, ValueError, TypeError, json.JSONDecodeError, binascii.Error):
                await self._send_error(connection, "图片已失效、损坏或超过传输上限，请刷新任务后重试",
                                       message_id, "codex_resource_request")
            return
        path = resource.get("path")
        if not isinstance(path, Path):
            await self._send_error(
                connection, "附件地址无效", message_id, "codex_resource_request")
            return
        try:
            raw = await self._resource_work(self._read_original_file, path, resource)
        except (OSError, ValueError, OverflowError) as error:
            # Never forward OS exceptions containing a PC filename.
            detail = "附件不可用或已更新，请刷新任务后重试"
            if resource.get("source") == "visualization":
                detail = "可视化文件不可用，请刷新任务后重试"
            elif isinstance(error, OverflowError):
                detail = f"附件超过 {MAX_RESOURCE_DOWNLOAD_BYTES // (1024 * 1024)} MB，请在电脑端打开"
            await self._send_error(connection, detail, message_id, "codex_resource_request")
            return
        await self._send_resource_bytes(
            connection, resource_id, message_id, raw, str(resource.get("name", path.name)),
            str(resource.get("mimeType") or mimetypes.guess_type(path.name)[0] or
                "application/octet-stream"), chunked)

    @staticmethod
    def _read_original_file(path: Path, resource: dict) -> bytes:
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError("附件已移动")
        if resource.get("source") == "visualization":
            root = (Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) /
                    "visualizations").resolve()
            raw, version = _visualization_bytes(path, root, str(resource.get("threadId", "")))
            if resource.get("version") != version or b"\0" in raw:
                raise ValueError("可视化内容已更新或无效")
            raw.decode("utf-8", errors="strict")
            return raw
        with path.open("rb") as handle:
            info = os.fstat(handle.fileno())
            if info.st_size > MAX_RESOURCE_DOWNLOAD_BYTES:
                raise OverflowError("附件过大")
            version = attachment_preview.revision(info)
            if not info.st_size or resource.get("version", version) != version:
                raise ValueError("原文件已更新")
            raw = handle.read(info.st_size + 1)
            if len(raw) != info.st_size or attachment_preview.revision(os.fstat(handle.fileno())) != version:
                raise ValueError("读取时原文件已变化")
        return raw

    async def _send_resource_bytes(self, connection: object, resource_id: str,
                                   message_id: str, raw: bytes, name: str,
                                   mime_type: str, chunked: bool) -> None:
        # A whole multiple of three avoids padding in intermediate fragments.
        block = RESOURCE_CHUNK_BASE64_CHARS // 4 * 3
        metadata = {"id": message_id, "operation": "codex_resource_request",
                    "resourceId": resource_id, "name": name,
                    "mimeType": mime_type, "size": len(raw)}
        if not chunked or not mime_type.lower().startswith("image/") or \
                len(raw) <= block:
            encoded = base64.b64encode(raw).decode("ascii")
            await self._send_json(connection, {"type": "codex_resource", **metadata, "data": encoded})
            return
        count = (len(raw) + block - 1) // block
        digest = (await asyncio.to_thread(hashlib.sha256, raw)).hexdigest()
        data = memoryview(raw)
        for index in range(count):
            start = index * block
            await self._send_json(connection, {
                "type": "codex_resource_chunk", **metadata,
                "index": index, "count": count, "sha256": digest,
                "data": base64.b64encode(data[start:start + block]).decode("ascii"),
            })
            # Allow task updates and controls to run between image frames.
            await asyncio.sleep(0)

    @staticmethod
    def _rollout_thumbnail(resource: dict[str, object], request: dict) -> dict:
        # Use the same registered offset, image index and SHA-256 as the original.
        # Never accept a file, an offset or an image URL from the phone.
        if (not resource.get("hasThumbnail") or not request.get("threadId") or
                request["threadId"] != resource.get("threadId") or
                request.get("version") != resource.get("version")):
            raise ValueError("请刷新任务以读取图片")
        line = BridgeServer._verified_rollout_line(resource)
        def build():
            raw = BridgeServer._decode_rollout_image(resource, line)
            return attachment_preview.image_thumbnail(io.BytesIO(raw)), len(raw)
        data, total = attachment_preview.cached_thumbnail(
            ("rollout", resource["threadId"], resource["version"], resource["hash"],
             resource["imageIndex"], resource["mimeType"]), build)
        return {"previewMode": "thumbnail", "version": resource["version"], "offset": 0,
                "total": total, "mimeType": "image/jpeg", "size": len(data),
                "data": base64.b64encode(data).decode("ascii")}

    @staticmethod
    def _read_rollout_image(resource: dict[str, object]) -> bytes:
        return BridgeServer._decode_rollout_image(resource, BridgeServer._verified_rollout_line(resource))

    @staticmethod
    def _verified_rollout_line(resource: dict[str, object]) -> bytes:
        path = resource.get("path")
        if not isinstance(path, Path):
            raise ValueError("invalid image source")
        offset = int(resource.get("offset", -1))
        index = int(resource.get("imageIndex", -1))
        if offset < 0 or index < 0:
            raise ValueError("invalid image reference")
        with path.open("rb") as handle:
            handle.seek(offset)
            line = handle.readline(64 * 1024 * 1024 + 1)
        if len(line) > 64 * 1024 * 1024:
            raise ValueError("image record too large")
        line = line.rstrip(b"\r\n")
        if not hmac.compare_digest(hashlib.sha256(line).hexdigest(), str(resource.get("hash", ""))):
            raise ValueError("image record changed")
        return line

    @staticmethod
    def _decode_rollout_image(resource: dict[str, object], line: bytes) -> bytes:
        index = int(resource["imageIndex"])
        record = json.loads(line)
        payload = record.get("payload", {})
        output = payload.get("output") if isinstance(payload, dict) else None
        blocks = output if isinstance(output, list) else [output]
        if index >= len(blocks) or not isinstance(blocks[index], dict):
            raise ValueError("image not found")
        source = str(blocks[index].get("image_url", blocks[index].get("imageUrl", "")))
        match = re.match(r"^data:(image/(?:png|jpeg|webp|gif));base64,", source, re.IGNORECASE)
        if not match or match.group(1).lower() != resource.get("mimeType"):
            raise ValueError("unsupported image")
        encoded = source[match.end():]
        if len(encoded) > ((MAX_RESOURCE_DOWNLOAD_BYTES + 2) // 3) * 4:
            raise ValueError("image too large")
        raw = base64.b64decode(encoded, validate=True)
        if not raw or len(raw) > MAX_RESOURCE_DOWNLOAD_BYTES:
            raise ValueError("image too large or empty")
        return raw

    async def _codex_send(self, connection: websockets.ServerConnection, thread_id: str,
                          text: str, submit_mode: str, message_id: str,
                          model: str = "", effort: str = "",
                          permission_mode: str = "default",
                          service_tier: str = "",
                          delivery_mode: str = "background") -> None:
        try:
            await self._enqueue_codex_message(
                connection, message_id, thread_id, text, "", submit_mode,
                model, effort, permission_mode, service_tier, delivery_mode,
                "codex_send")
        except Exception as error:
            await self._send_error(connection, f"加入 Codex 队列失败：{error}", message_id)

    def _ensure_codex_queue_runtime(self) -> None:
        if not hasattr(self, "codex_queue"):
            self.codex_queue = CodexQueueStore(CONFIG_DIR / "codex_queue.json")
        if not hasattr(self, "codex_queue_tasks"):
            self.codex_queue_tasks = {}
        if not hasattr(self, "codex_queue_wake_events"):
            self.codex_queue_wake_events = {}
        if not hasattr(self, "codex_queue_terminal_events"):
            self.codex_queue_terminal_events = {}
        if not hasattr(self, "codex_queue_terminal_results"):
            self.codex_queue_terminal_results = {}
        if not hasattr(self, "codex_queue_turns"):
            self.codex_queue_turns: dict[str, str] = {}
        if not hasattr(self, "codex_native_queue") or self.codex_native_queue is None:
            self.codex_native_queue = CodexNativeQueueClient()
        if not hasattr(self, "native_daemon_guard"):
            self.native_daemon_guard = NativeDaemonGuard()
        if not hasattr(self, "codex_native_queue_locks"):
            self.codex_native_queue_locks = {}
        if not hasattr(self, "codex_native_missing_since"):
            self.codex_native_missing_since = {}
        if not hasattr(self, "codex_native_status_checked_at"):
            self.codex_native_status_checked_at = {}
        if not hasattr(self, "codex_native_status_notice"):
            self.codex_native_status_notice = {}
        if not hasattr(self, "codex_native_steer_turns"):
            self.codex_native_steer_turns: dict[str, str] = {}
        if not hasattr(self, "codex_native_fast_until"):
            self.codex_native_fast_until: dict[str, float] = {}
        if not hasattr(self, "codex_queue_epoch"):
            self.codex_queue_epoch = secrets.token_hex(8)
            self.codex_queue_revision = 0

    async def _enqueue_codex_message(
        self,
        connection: object,
        queue_id: str,
        thread_id: str,
        text: str,
        image_data: str | list[str],
        submit_mode: str,
        model: str,
        effort: str,
        permission_mode: str,
        service_tier: str,
        delivery_mode: str,
        operation: str,
    ) -> None:
        self._ensure_codex_queue_runtime()
        if not queue_id:
            raise ValueError("缺少消息编号，无法安全去重")
        if delivery_mode not in ("background", "desktop", "cdp", "native_queue"):
            raise ValueError("未知的发送方式")
        if delivery_mode == "native_queue" and image_data:
            # _message_images already verified the decoded bytes. Only pass inline
            # data to Codex, never an arbitrary URL or a local path from a client.
            images = image_data if isinstance(image_data, list) else [image_data]
            if len(images) > MAX_IMAGES or not all(
                    image.startswith(("data:image/jpeg;base64,", "data:image/png;base64,",
                                      "data:image/webp;base64,", "data:image/gif;base64,")) for image in images):
                raise ValueError("原生队列图片格式无效，请重新选图")
        if delivery_mode == "native_queue" and len(queue_id) > 256:
            raise ValueError("消息编号过长，无法安全关联原生队列")
        item, created = self.codex_queue.enqueue(CodexQueueItem(
            queue_id=queue_id,
            thread_id=thread_id,
            text=text,
            image_data=image_data,
            submit_mode=submit_mode,
            model=model,
            effort=effort,
            permission_mode=permission_mode,
            service_tier=service_tier,
            delivery_mode=delivery_mode,
            native_wake_allowed=delivery_mode == "native_queue",
        ))
        if image_data and hasattr(self, "image_chunks"):
            self.image_chunks.mark_queued(connection, queue_id)
        public_item = self.codex_queue.public_item(item)
        try:
            await self._send_json(connection, {
                "type": "ack",
                "id": queue_id,
                "operation": operation,
                "threadId": thread_id,
                "queueId": queue_id,
                "duplicate": not created,
                "queueItem": public_item,
                "message": "任务已加入执行队列" if created else "已恢复原排队任务",
            })
            if created:
                await self._broadcast_codex_queue_thread("enqueued", item)
        finally:
            # Delivery acknowledgement and execution are independent. A phone
            # can disconnect just after enqueueing without stranding the item.
            if item.state not in TERMINAL_STATES:
                self._start_codex_queue_worker(thread_id)

    async def _send_codex_queue_receipt(self, connection: object, request: dict) -> None:
        # A read is never a worker wake-up or a second Codex submission. The
        # existing worker is the sole owner of checks against the native queue.
        thread, key, request_id = request.get("threadId"), request.get("queueId"), request.get("id")
        if not (isinstance(thread, str) and THREAD_ID_PATTERN.fullmatch(thread) and
                isinstance(key, str) and 0 < len(key) <= 256 and key.strip() == key and
                isinstance(request_id, str) and 0 < len(request_id) <= 256 and request_id != key and
                self._paired_private_connection(connection)):
            await self._send_error(connection, "无法核对该指令", "", "codex_queue_receipt_request")
            return
        item = self.codex_queue.receipt(thread, key)
        await self._send_json(connection, {
            "type": "codex_queue_receipt", "id": request_id, "threadId": thread, "queueId": key,
            "queueEpoch": self.codex_queue_epoch, "queueRevision": self.codex_queue_revision,
            "status": "found" if item else "unknown", "item": item,
        })

    async def _send_codex_queue_snapshot(
        self, connection: object, message_id: str = "",
    ) -> None:
        self._ensure_codex_queue_runtime()
        codex = getattr(self, "codex", None)
        process = getattr(codex, "process", None)
        reader = getattr(codex, "reader_task", None)
        available = process is not None and process.returncode is None and (reader is None or not reader.done())
        details = getattr(codex, "approval_details", {})
        pending = getattr(codex, "approval_requests", {})
        approvals = [normalize_approval(method, params)
                     for approval_id, (method, params) in list(details.items())
                     if approval_id in pending] if available else []
        payload = {
            "type": "codex_queue_snapshot",
            "receiptLookup": 1,
            "id": message_id,
            "error": self.codex_queue.load_error,
            "items": self.codex_queue.snapshot(),
            "queueEpoch": self.codex_queue_epoch,
            "queueRevision": self.codex_queue_revision,
            "approvalsAvailable": available,
            "approvals": approvals,
            "approvalEpoch": getattr(codex, "approval_epoch", ""),
            "approvalRevision": getattr(codex, "approval_revision", 0),
        }
        observer = getattr(self, "native_questions", None)
        if observer is not None and self._question_peer(connection):
            payload["nativeQuestions"] = observer.snapshot()
        else:
            payload["nativeQuestions"] = {"epoch": "disabled-" + self.codex_queue_epoch, "revision": 0,
                                          "enabled": False, "available": False, "questions": []}
        await self._send_json(connection, payload)

    def apply_question_preference(self) -> None:
        # Tk owns the setting. Only the server thread may touch the observer's
        # asyncio state; a future server start reads the saved value itself.
        loop, observer = self.loop, self.native_questions
        if loop is not None and loop.is_running() and observer is not None:
            try:
                loop.call_soon_threadsafe(observer.set_enabled, self.config.native_questions_enabled)
            except RuntimeError:
                if not loop.is_closed():
                    raise

    def question_status(self) -> str:
        observer = self.native_questions
        if not self.config.native_questions_enabled:
            return "已关闭"
        if observer is None or not observer.enabled:
            return "正在开启"
        if self.native_question_task is not None and self.native_question_task.done():
            return "监听已停止"
        if getattr(getattr(observer, "phone", None), "pending", None):
            return "等手机回答"
        if not observer.peer_online:
            return "等待手机"
        if getattr(observer, "desktop_forms", None):
            return "有桌面提问"
        if not observer.available or not observer.synced:
            if getattr(observer, "desktop_synced", False):
                return "桌面监听中 · 等待共享服务"
            return "等待共享服务"
        return "等待回答" if observer.questions else "监听就绪"

    def _question_peer(self, connection: object) -> bool:
        if isinstance(connection, GatewayRelayConnection) and getattr(connection.client, "connection", None) is None:
            return False
        return self._paired_private_connection(connection)

    def _has_question_peer(self) -> bool:
        return any(self._question_peer(connection) for connection in self.connections)

    def _native_questions_changed(self) -> None:
        if self.stop_event and self.stop_event.is_set():
            return
        if self.native_question_publish_task is None or self.native_question_publish_task.done():
            self.native_question_publish_task = asyncio.create_task(self._publish_native_questions())

    async def _publish_native_questions(self) -> None:
        observer = self.native_questions
        while observer is not None and observer is self.native_questions:
            snapshot = observer.snapshot()
            await self._broadcast({"type": "codex_native_questions", **snapshot})
            if snapshot["revision"] == observer.revision:
                return

    async def _cancel_codex_queue_item(
        self, connection: object, queue_id: str, message_id: str, expires_at: int = 0,
    ) -> None:
        self._ensure_codex_queue_runtime()
        if self.codex_queue.load_error:
            await self._send_error(connection, self.codex_queue.load_error, message_id,
                                   "codex_queue_cancel")
            return
        item = self.codex_queue.get(queue_id)
        if item is not None and queue_id == getattr(self, "desktop_staging_id", None):
            await self._send_error(connection, "电脑正在操作输入框，无法撤回，请先核对桌面", message_id,
                                   "codex_queue_cancel")
            return
        if item is not None and item.delivery_mode == "native_queue" and \
                (item.state in ("native_submitting", "native_queued", "running") or
                 (item.state == "waiting_user" and (item.started_at or item.native_steer_phase))):
            await self._cancel_native_queue_item(connection, item, message_id, expires_at)
            return
        item, canceled = self.codex_queue.cancel(queue_id)
        if item is None:
            await self._send_error(connection, "排队任务不存在", message_id)
            return
        if not canceled:
            message = ("任务正在执行，请使用停止任务功能" if item.state == "running"
                       else "任务已结束，不能再次取消")
            await self._send_error(connection, message, message_id)
            return
        await self._send_json(connection, {
            "type": "ack", "id": message_id,
            "operation": "codex_queue_cancel", "queueId": queue_id,
            "threadId": item.thread_id, "queueItem": self.codex_queue.public_item(item),
            "message": "排队任务已取消",
        })
        await self._broadcast_codex_queue_thread("canceled", item)
        self._wake_codex_queue_worker(item.thread_id)

    async def _retry_codex_queue_item(
        self, connection: object, queue_id: str, message_id: str,
    ) -> None:
        self._ensure_codex_queue_runtime()
        if self.codex_queue.load_error:
            await self._send_error(connection, self.codex_queue.load_error, message_id,
                                   "codex_queue_retry")
            return
        existing = self.codex_queue.get(queue_id)
        if existing is not None and existing.delivery_mode == "native_queue" and \
                (existing.started_at or existing.native_steer_phase):
            await self._send_error(connection,
                                   "原生队列结果不确定，请先在电脑核对；不会自动重发",
                                   message_id, "codex_queue_retry")
            return
        item, retried = self.codex_queue.retry(queue_id)
        if item is None:
            await self._send_error(connection, "排队任务不存在", message_id)
            return
        if not retried:
            await self._send_error(connection, "任务当前不能重试", message_id)
            return
        await self._send_json(connection, {
            "type": "ack", "id": message_id,
            "operation": "codex_queue_retry", "queueId": queue_id,
            "threadId": item.thread_id, "queueItem": self.codex_queue.public_item(item),
            "message": "已请求重试原指令" if item.delivery_mode == "native_queue" else "已确认重试桌面发送",
        })
        await self._broadcast_codex_queue_thread("queued", item)
        self._start_codex_queue_worker(item.thread_id)

    def _start_codex_queue_workers(self) -> None:
        self._ensure_codex_queue_runtime()
        for thread_id in self.codex_queue.threads_with_pending():
            self._start_codex_queue_worker(thread_id)

    def _start_codex_queue_worker(self, thread_id: str) -> None:
        self._ensure_codex_queue_runtime()
        current = self.codex_queue_tasks.get(thread_id)
        if current is not None and not current.done():
            self._wake_codex_queue_worker(thread_id)
            return
        self.codex_queue_tasks[thread_id] = asyncio.create_task(
            self._codex_queue_worker(thread_id))

    def _wake_codex_queue_worker(self, thread_id: str) -> None:
        self._ensure_codex_queue_runtime()
        self.codex_queue_wake_events.setdefault(thread_id, asyncio.Event()).set()

    async def _wait_codex_queue_worker(self, thread_id: str, timeout: float = 1.5) -> None:
        event = self.codex_queue_wake_events.setdefault(thread_id, asyncio.Event())
        event.clear()
        try:
            await asyncio.wait_for(event.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            pass

    def _next_dispatchable_codex_queue_item(self, thread_id: str) -> CodexQueueItem | None:
        items = [item for item in self.codex_queue.items
                 if item.thread_id == thread_id and item.state not in TERMINAL_STATES]
        # Existing non-native executions retain their original ownership.
        for item in items:
            if item.delivery_mode != "native_queue" and item.state in ACTIVE_STATES:
                return item
        earlier_native = False
        for item in items:
            if item.delivery_mode == "native_queue":
                if item.state in ("queued", "waiting_user"):
                    return item
                if item.state == "native_submitting":
                    return None  # resolve the earlier uncertain send first
                earlier_native = True
                continue
            if earlier_native:
                return None  # do not overtake a native submission with another mode
            return item
        return None

    @staticmethod
    def _native_queue_match(entries: list[dict[str, object]], item: CodexQueueItem
                            ) -> tuple[dict[str, object] | None, int, bool]:
        matches = [(index, entry) for index, entry in enumerate(entries, 1)
                   if str(entry.get("clientUserMessageId", "")) == item.queue_id]
        if not matches:
            return None, 0, False
        if len(matches) != 1:
            return None, 0, True
        position, entry = matches[0]
        valid = bool(entry.get("id")) and native_input_matches(entry.get("input"), item.text, item.image_data)
        return (entry, position, False) if valid else (None, 0, True)

    def _native_fast_eligible(self, item: CodexQueueItem) -> bool:
        deadline = self.codex_native_fast_until.get(item.queue_id, 0.0)
        if deadline <= time.monotonic():
            self.codex_native_fast_until.pop(item.queue_id, None)
            return False
        return item.state == "native_queued" and not item.native_dispatch_pending

    @staticmethod
    def _native_continue_is_fresh(expires_at: object) -> bool:
        return (type(expires_at) is int and
                0 < expires_at - int(time.time() * 1000) <= NATIVE_QUEUE_CONTINUE_MAX_MS)

    @staticmethod
    async def _native_active_steer_turn(client: CodexNativeQueueClient, thread_id: str) -> str:
        if await client.thread_status(thread_id) != "active":
            return ""
        latest = await client.latest_turn(thread_id)
        target = latest.get("turnId", "") if latest and latest.get("state") == "inProgress" else ""
        return target if 0 < len(target) <= 256 else ""

    async def _reorder_codex_queue(self, connection: object, packet: dict) -> None:
        self._ensure_codex_queue_runtime()
        op = "codex_queue_reorder"
        request, thread = packet.get("id"), packet.get("threadId")
        before, after = packet.get("queueBefore"), packet.get("queueAfter")
        positions, versions = packet.get("queuePositions"), packet.get("queueVersions")
        if not isinstance(request, str) or not 0 < len(request) <= 160:
            return

        def fresh() -> bool:
            return (self._native_continue_is_fresh(packet.get("expiresAt")) and
                    packet.get("syncSession") == self.sync_session and
                    packet.get("queueEpoch") == self.codex_queue_epoch and
                    self.connection_watches.get(connection) == thread and self._question_peer(connection)
                    and not self.codex_queue.load_error)

        if (not isinstance(thread, str) or not THREAD_ID_PATTERN.fullmatch(thread) or
                not isinstance(before, list) or not 2 <= len(before) <= 256 or
                not all(isinstance(a, list) and len(a) == len(before) for a in (after, positions, versions)) or
                not all(isinstance(k, str) and 0 < len(k) <= 256 for k in before + after) or
                len(set(before)) != len(before) or set(before) != set(after) or before == after or
                not all(type(n) is int and n >= 0 for n in positions + versions) or
                not positions[0] or sorted(set(positions)) != positions or not fresh()):
            await self._send_error(connection, "排序无效或连接已变化，请刷新原队列", request, op)
            return

        changed = "队列已变化，未调整顺序，请刷新后重试"
        async with self.codex_native_queue_locks.setdefault(thread, asyncio.Lock()):
            first = self.codex_queue.get(before[0])
            if not first or first.state not in ("queued", "native_queued"):
                await self._send_error(connection, changed, request, op)
                return
            state = first.state

            def matches() -> bool:
                rows = [i for i in self.codex_queue.items if i.thread_id == thread and i.state == state]
                if state == "native_queued":
                    rows.sort(key=lambda i: i.native_position)
                return (fresh() and [i.queue_id for i in rows] == before and
                        all(i.editable_text() and self.codex_queue.position(i) == p and i.text_revision == v
                            for i, p, v in zip(rows, positions, versions)))

            if not matches():
                await self._send_error(connection, changed, request, op)
                return
            try:
                if state == "queued":
                    self.codex_queue.reorder_local(thread, before, after)
                else:
                    client = self.codex_native_queue
                    if not client:
                        raise RuntimeError("offline")
                    entries = await client.list(thread)
                    ids = [entry.get("id") for entry in entries]
                    if (not matches() or not all(isinstance(k, str) and 0 < len(k) <= 256 for k in ids)
                            or len(set(ids)) != len(ids)):
                        await self._send_error(connection, changed, request, op)
                        return
                    # Preserve every desktop-owned slot. Check client ID, position,
                    # text and attachments, never infer identity from the prompt.
                    native = {}
                    for key, pos in zip(before, positions):
                        entry, actual, conflict = self._native_queue_match(entries, self.codex_queue.get(key))
                        if conflict or not entry or actual != pos:
                            await self._send_error(connection, changed, request, op)
                            return
                        native[key] = entry["id"]
                    for key, pos in zip(after, positions):
                        ids[pos - 1] = native[key]
                    if not fresh():
                        await self._send_error(connection, changed, request, op)
                        return
                    await client.reorder(thread, ids)
                    observed = await client.list(thread, ids_only=True)
                    if [e.get("id") for e in observed] != ids or not matches():
                        raise RuntimeError("order changed")
                    for key, pos in zip(after, positions):
                        self.codex_queue.get(key).native_position = pos
            except (OSError, ValueError, RuntimeError):
                self._wake_codex_queue_worker(thread)
                await self._send_error(connection, "未确认队列顺序，正在核对；不会重发指令", request, op)
                return
            await self._broadcast_codex_queue_thread("position_changed", first)
        await self._send_json(connection, {"type": "ack", "id": request, "threadId": thread,
                                           "operation": op, "message": "已更新排队顺序"})

    async def _edit_codex_queue_item(self, connection: object, packet: dict) -> None:
        """Update only the exact revision displayed on the paired device."""
        self._ensure_codex_queue_runtime()
        op = "codex_queue_edit"
        request, thread, key = packet.get("id"), packet.get("threadId"), packet.get("queueId")
        revision, text = packet.get("textRevision"), packet.get("text")
        if not isinstance(request, str) or not 0 < len(request) <= 160:
            return

        def authorized() -> bool:
            return (self._native_continue_is_fresh(packet.get("expiresAt")) and
                    packet.get("syncSession") == self.sync_session and
                    self.connection_watches.get(connection) == thread and self._question_peer(connection)
                    and not self.codex_queue.load_error)

        if (not isinstance(thread, str) or not THREAD_ID_PATTERN.fullmatch(thread) or
                not isinstance(key, str) or not 0 < len(key) <= 256 or type(revision) is not int or
                not isinstance(text, str) or not 0 < len(text.strip()) <= MAX_TEXT_LENGTH or
                not authorized()):
            await self._send_error(connection, "修改无效或连接已变化，请刷新原队列", request, op)
            return
        item = self.codex_queue.get(key)
        if item is None or item.thread_id != thread:
            await self._send_error(connection, "原指令不在当前会话的队列中", request, op)
            return
        text = text.strip()
        async with self.codex_native_queue_locks.setdefault(thread, asyncio.Lock()):
            if (not authorized() or item is not self.codex_queue.get(key) or
                    not item.editable_text() or item.text_revision != revision):
                await self._send_error(connection, "指令已变更或开始执行，本次未修改", request, op)
                return
            marker = "[Starly 手机附件 · 本机路径，仅作资料]\n"
            if marker in text or any(0xD800 <= ord(ch) <= 0xDFFF for ch in text):
                await self._send_error(connection, "请只修改指令正文，原附件会自动保留", request, op)
                return
            if marker in item.text:
                text += "\n\n" + marker + item.text.partition(marker)[2]
            if len(text) > MAX_TEXT_LENGTH or text == item.text:
                await self._send_error(connection, "内容未变化或含附件后过长，请检查正文", request, op)
                return
            try:
                if item.state == "native_queued":
                    client = self.codex_native_queue
                    assert client is not None
                    entries = await client.list(thread)
                    entry, _, conflict = self._native_queue_match(entries, item)
                    if (not entry or conflict or not authorized() or not item.editable_text() or
                            not isinstance(entry.get("id"), str) or len(entry["id"]) > 256):
                        await self._send_error(connection, "原指令已变化或离开队列，未修改", request, op)
                        return
                    self.codex_queue.update_text(item, text, stage=True)
                    if not authorized():
                        self.codex_queue.update_text(item, item.text)
                        await self._send_error(connection, "修改已过期，请刷新队列", request, op)
                        return
                    await client.update(thread, entry["id"], key, text, item.image_data)
                self.codex_queue.update_text(item, text)
            except (OSError, ValueError, RuntimeError):
                if item.pending_text:
                    self._wake_codex_queue_worker(thread)
                await self._send_error(connection, "未确认修改，请刷新核对原指令，不会重新发送", request, op)
                return
            await self._broadcast_codex_queue_thread("edited", item)
        await self._send_json(connection, {
            "type": "ack", "id": request, "threadId": thread, "queueId": key,
            "operation": op, "message": "已更新原排队指令",
        })

    async def _steer_codex_queue_item(
        self, connection: object, queue_id: str, thread_id: str, expected_turn: str,
        message_id: str, expires_at: object,
    ) -> None:
        operation = "codex_queue_steer"
        self._ensure_codex_queue_runtime()
        if self.codex_queue.load_error:
            await self._send_error(connection, self.codex_queue.load_error, message_id, operation)
            return
        if not all(0 < len(value) <= 256 for value in (queue_id, thread_id, expected_turn, message_id)) or \
                not self._native_continue_is_fresh(expires_at):
            await self._send_error(connection, "引导请求无效或已过期，未发送指令", message_id, operation)
            return
        item = self.codex_queue.get(queue_id)
        if item is None or item.thread_id != thread_id:
            await self._send_error(connection, "这条指令不在当前会话队列中", message_id, operation)
            return
        async with self.codex_native_queue_locks.setdefault(thread_id, asyncio.Lock()):
            if item.steer_target() != expected_turn:
                accepted, message = False, NATIVE_STEER_STALE
            else:
                before = (item.state, item.error, item.native_steer_phase, item.native_steer_turn_id)
                try:
                    accepted, message = await self._steer_native_queue_item(item, expected_turn, expires_at)
                except (OSError, RuntimeError, ValueError):
                    # A durable phase, if already recorded, prevents automatic replay.
                    if not item.native_steer_phase:
                        item.native_steer_turn_id = ""
                        self.codex_native_steer_turns.pop(thread_id, None)
                        self.codex_native_status_checked_at.pop(thread_id, None)
                    accepted, message = False, item.error if item.native_steer_phase else NATIVE_STEER_STALE
                if (item.state, item.error, item.native_steer_phase, item.native_steer_turn_id) != before:
                    await self._broadcast_codex_queue_thread(item.state, item)
                self._start_codex_queue_worker(thread_id)
        if not accepted:
            await self._send_error(connection, message, message_id, operation)
            return
        await self._send_json(connection, {
            "type": "ack", "id": message_id, "operation": operation,
            "threadId": thread_id, "queueId": queue_id, "message": message,
        })

    async def _steer_native_queue_item(self, item: CodexQueueItem, expected_turn: str,
                                      expires_at: object) -> tuple[bool, str]:
        # Both protocols use the same existing app-server. No resume, turn/start,
        # desktop automation, or guess based on a separate writer's rollout.
        client = self.codex_native_queue
        assert client is not None
        if not self._native_continue_is_fresh(expires_at) or \
                await self._native_active_steer_turn(client, item.thread_id) != expected_turn:
            item.native_steer_turn_id = ""
            self.codex_native_steer_turns.pop(item.thread_id, None)
            self.codex_native_status_checked_at.pop(item.thread_id, None)
            return False, NATIVE_STEER_STALE
        evidence = await asyncio.to_thread(
            native_submission_status, item.thread_id, item.queue_id, item.enqueued_at)
        entries = await client.list(item.thread_id)
        entry, _position, conflict = self._native_queue_match(entries, item)
        if entry is None or conflict or evidence is not None or not self._native_continue_is_fresh(expires_at):
            item.native_steer_turn_id = ""
            return False, NATIVE_STEER_STALE

        self.codex_native_fast_until.pop(item.queue_id, None)
        self.codex_queue.transition(item.queue_id, "waiting_user", NATIVE_STEER_TAKING,
                                    native_steer_phase="taking", native_steer_turn_id=expected_turn)
        try:
            # A positive delete receipt is the only authority to move this
            # submission. Missing, raced, or lost replies never permit steer.
            await client.delete(item.thread_id, str(entry["id"]))
        except (NativeQueueUnavailable, NativeQueueRejected):
            self.codex_queue.transition(item.queue_id, "native_queued", NATIVE_QUEUE_RECOVERED_NOTICE,
                                        native_steer_phase="", native_steer_turn_id="")
            return False, "未确认移出原队列，引导未发送；请刷新核对"
        except NativeQueueError:
            return False, NATIVE_STEER_TAKING

        self.codex_queue.transition(item.queue_id, "waiting_user", NATIVE_STEER_DETACHED,
                                    native_steer_phase="detached")
        if not self._native_continue_is_fresh(expires_at):
            return False, NATIVE_STEER_DETACHED
        self.codex_queue.transition(item.queue_id, "waiting_user", NATIVE_STEER_SENDING,
                                    native_steer_phase="sending")
        try:
            await client.steer(item.thread_id, expected_turn, item.queue_id, item.text)
        except (NativeQueueRejected, NativeQueueUnavailable):
            self.codex_queue.transition(item.queue_id, "waiting_user", NATIVE_STEER_DETACHED,
                                        native_steer_phase="detached")
            return False, NATIVE_STEER_DETACHED
        except NativeQueueError:
            return False, NATIVE_STEER_SENDING
        self.codex_native_missing_since.pop(item.queue_id, None)
        self.codex_queue.transition(item.queue_id, "running", NATIVE_STEER_ACCEPTED,
                                    native_steer_phase="accepted")
        return True, "已引导当前轮；原指令不会再次排队执行"

    async def _restore_native_steer_item(self, item: CodexQueueItem, expires_at: object) -> tuple[bool, str]:
        client = self.codex_native_queue
        assert client is not None
        evidence = await asyncio.to_thread(
            native_submission_status, item.thread_id, item.queue_id, item.enqueued_at)
        entry, position, conflict = self._native_queue_match(await client.list(item.thread_id), item)
        if conflict or evidence is not None or not self._native_continue_is_fresh(expires_at):
            return False, "原指令状态已变化，未放回队列；请在电脑核对"
        if entry is not None:
            item.native_position = position
            await self._transition_codex_queue_item(item, "native_queued", NATIVE_QUEUE_RECOVERED_NOTICE,
                                                    "native_queued", native_steer_phase="", native_steer_turn_id="")
            return True, "原指令已在 Codex 队列，没有重复提交"
        await self._transition_codex_queue_item(item, "queued", "", "queued")
        return True, "已放回 Starly 队列，等待 Codex 入队确认"

    async def _continue_codex_queue_item(
        self, connection: object, queue_id: str, thread_id: str, message_id: str, expires_at: object,
        *, restore: bool = False,
    ) -> None:
        operation = "codex_queue_continue"
        self._ensure_codex_queue_runtime()
        if self.codex_queue.load_error:
            await self._send_error(connection, self.codex_queue.load_error, message_id, operation)
            return
        if not queue_id or len(queue_id) > 256 or not thread_id or not message_id or len(message_id) > 256:
            await self._send_error(connection, "缺少有效的会话或队列编号", message_id, operation)
            return
        if not self._native_continue_is_fresh(expires_at):
            await self._send_error(connection, NATIVE_QUEUE_CONTINUE_EXPIRED, message_id, operation)
            return
        item = self.codex_queue.get(queue_id)
        if item is None or item.thread_id != thread_id:
            await self._send_error(connection, "这条指令不在当前会话队列中", message_id, operation)
            return
        async with self.codex_native_queue_locks.setdefault(thread_id, asyncio.Lock()):
            if restore:
                if not item.can_restore_to_queue():
                    accepted, message = False, "这条指令目前不能放回队列，请刷新核对"
                else:
                    try:
                        accepted, message = await self._restore_native_steer_item(item, expires_at)
                    except (NativeQueueError, OSError, RuntimeError):
                        accepted, message = False, "无法核对原指令，未放回队列"
                    self._start_codex_queue_worker(thread_id)
            elif not item.can_continue():
                accepted = False
                message = ("原指令已在核对启动结果；不会再次启动" if item.native_dispatch_pending else
                           "原指令现在不能继续，请刷新队列核对")
            else:
                before = (item.error, item.native_dispatch_pending)
                try:
                    accepted, message = await self._continue_native_queue_head(item, expires_at)
                except (OSError, RuntimeError):
                    # The persistent latch, if set, still prohibits replay.
                    accepted, message = False, "继续执行状态未确认，请刷新原队列；不会重发"
                finally:
                    self._start_codex_queue_worker(thread_id)
                if (item.error, item.native_dispatch_pending) != before:
                    await self._broadcast_codex_queue_thread("native_queued", item)
        if not accepted:
            await self._send_error(connection, message, message_id, operation)
            return
        await self._send_json(connection, {
            "type": "ack", "id": message_id, "operation": operation,
            "threadId": thread_id, "queueId": item.queue_id, "message": message,
        })

    async def _continue_native_queue_head(self, item: CodexQueueItem, expires_at: object) -> tuple[bool, str]:
        """Process a user's explicit request, never add a new submission."""
        # thread/resume subscribes its connection. Use a short-lived proxy to
        # the same daemon so this action leaves no standing Bridge subscriber.
        client = CodexNativeQueueClient()
        prior_notice = item.error
        resumed = False
        try:
            if not self._native_continue_is_fresh(expires_at):
                return False, NATIVE_QUEUE_CONTINUE_EXPIRED
            entries = await client.list(item.thread_id)
            entry, position, conflict = self._native_queue_match(entries, item)
            if conflict or entry is None or position != 1:
                return False, "原指令已不在可核对的队首；不会启动另一条指令"
            native_id = str(entry["id"])
            status = await client.thread_status(item.thread_id)
            if status not in ("idle", "notLoaded"):
                return False, "Codex 当前不空闲或状态不可确认；原指令仍按队列处理"
            if status == "notLoaded" and len(entries) != 1:
                return False, NATIVE_QUEUE_OTHER_ITEMS
            latest = await client.latest_turn(item.thread_id)
            if latest is None or latest.get("state") != "completed":
                return False, "上一轮尚未确认正常完成；请在电脑核对"
            if await client.goal_status(item.thread_id) not in (None, "complete", "completed"):
                return False, "会话有未结束的目标；原指令未被再次启动"
            evidence = await asyncio.to_thread(
                native_submission_status, item.thread_id, item.queue_id, item.enqueued_at)
            if evidence is not None:
                return False, "已看到原指令的执行记录，正在核对；不会再次启动"
            entries = await client.list(item.thread_id)
            entry, position, conflict = self._native_queue_match(entries, item)
            if conflict or entry is None or position != 1 or entry.get("id") != native_id:
                return False, "队首已变化；不会启动另一条指令"
            if status == "notLoaded":
                if len(entries) != 1:
                    return False, NATIVE_QUEUE_OTHER_ITEMS
                writer = await asyncio.to_thread(rollout_writer_active, item.thread_id)
                if writer is not False:
                    return False, ("电脑正在使用此会话；不会抢占" if writer else
                                   "无法核验会话写入权；请在电脑核对")
            if not self._native_continue_is_fresh(expires_at):
                return False, NATIVE_QUEUE_CONTINUE_EXPIRED
            self.codex_queue.transition(
                item.queue_id, "native_queued", NATIVE_QUEUE_START_UNCERTAIN, native_dispatch_pending=True)
            self.codex_native_fast_until.pop(item.queue_id, None)
            if not self._native_continue_is_fresh(expires_at):
                self.codex_queue.transition(
                    item.queue_id, "native_queued", prior_notice, native_dispatch_pending=False)
                return False, NATIVE_QUEUE_CONTINUE_EXPIRED
            if status == "notLoaded":
                # Codex is the final arbiter of the writer lock if another
                # client tries to open the thread after our Windows probe.
                await client.resume_thread(item.thread_id)
                resumed = True
                self.codex_queue.transition(item.queue_id, "native_queued", NATIVE_QUEUE_RESUME_CHECKING)
                # Resume may itself let Codex take the queue entry. Never infer
                # that it is safe to send again from a successful resume alone.
                still_idle = (await client.thread_status(item.thread_id) == "idle" and
                              await client.latest_turn(item.thread_id) == latest and
                              await client.goal_status(item.thread_id) in (None, "complete", "completed"))
                if not still_idle:
                    return True, NATIVE_QUEUE_RESUME_CHECKING
                entry, position, conflict = self._native_queue_match(await client.list(item.thread_id), item)
                if conflict or entry is None or position != 1 or entry.get("id") != native_id:
                    return True, NATIVE_QUEUE_RESUME_CHECKING
                if not self._native_continue_is_fresh(expires_at):
                    return True, NATIVE_QUEUE_RESUME_CHECKING
            await client.start_queued(item.thread_id, native_id)
            self.codex_queue.transition(item.queue_id, "native_queued", NATIVE_QUEUE_START_ACCEPTED)
            return True, NATIVE_QUEUE_START_ACCEPTED
        except NativeQueueUnavailable:
            if item.native_dispatch_pending and not resumed:
                self.codex_queue.transition(
                    item.queue_id, "native_queued", prior_notice, native_dispatch_pending=False)
            return ((True, NATIVE_QUEUE_RESUME_CHECKING) if resumed else
                    (False, "Codex 后台未连接，原指令未重新提交"))
        except NativeQueueError:
            # Even an RPC error can occur after start (e.g. persisting deletion
            # of the consumed queue item). Do not clear the durable latch.
            if item.native_dispatch_pending:
                self.codex_queue.transition(item.queue_id, "native_queued", NATIVE_QUEUE_START_UNCERTAIN)
                return False, NATIVE_QUEUE_START_UNCERTAIN
            return False, "暂时无法核对 Codex 原队列；未请求启动"
        finally:
            await client.close()

    async def _start_native_queue_head(self, item: CodexQueueItem, native_id: str, fallback: str) -> str:
        """Offer one start of the exact existing queue entry, never a new send."""
        client = self.codex_native_queue
        assert client is not None
        if not self._native_fast_eligible(item):
            return fallback
        # Reload ordering after the readiness RPCs. Do not jump ahead of a
        # desktop item or execute edited/missing content with the same ID.
        entries = await client.list(item.thread_id)
        entry, position, conflict = self._native_queue_match(entries, item)
        if conflict or entry is None or position != 1 or entry.get("id") != native_id or \
                not self._native_fast_eligible(item):
            return fallback
        # Consume the one-shot before the RPC. Never retry after a lost reply,
        # and never create eligibility when loading old persisted items.
        self.codex_native_fast_until.pop(item.queue_id, None)
        self.codex_queue.transition(
            item.queue_id, "native_queued", NATIVE_QUEUE_START_UNCERTAIN, native_dispatch_pending=True)
        try:
            await client.start_queued(item.thread_id, native_id)
        except NativeQueueUnavailable:
            self.codex_queue.transition(
                item.queue_id, "native_queued", fallback, native_dispatch_pending=False)
            return fallback
        except NativeQueueError:
            return NATIVE_QUEUE_START_UNCERTAIN
        return NATIVE_QUEUE_START_ACCEPTED

    async def _native_queue_wait_notice(self, item: CodexQueueItem,
                                        entries: list[dict[str, object]] | None = None,
                                        *, fast_probe: bool = False) -> str:
        """Observe pending state and optionally start a fresh item on an idle, loaded thread.

        An accepted queue entry can start later when another client opens the
        thread. Never resume it here or infer execution from an acknowledgement.
        Caller holds the per-thread native queue lock.
        """
        client = self.codex_native_queue
        assert client is not None
        if item.native_dispatch_pending:
            return item.error or NATIVE_QUEUE_START_UNCERTAIN
        previous_target = self.codex_native_steer_turns.pop(item.thread_id, "")
        try:
            if entries is None:
                entries = await client.list(item.thread_id)
            entry, position, conflict = self._native_queue_match(entries, item)
            if conflict:
                return "已入队，队列编号冲突；请在电脑核对，不会自动重发"
            if entry is None:
                return "已入队，正在核对是否已开始执行"
            item.native_position = position
            status = await client.thread_status(item.thread_id)
            if status == "active":
                if fast_probe and previous_target:
                    target = previous_target
                else:
                    latest = await client.latest_turn(item.thread_id)
                    target = latest.get("turnId", "") if latest and latest.get("state") == "inProgress" else ""
                if 0 < len(target) <= 256:
                    self.codex_native_steer_turns[item.thread_id] = target
                    return NATIVE_QUEUE_WAIT_ACTIVE
                return "已入队，等待当前任务结束；是否执行以 Codex 回执为准"
            if status not in ("idle", "notLoaded"):
                return NATIVE_QUEUE_UNKNOWN_NOTICE
            if status == "notLoaded" and fast_probe and len(entries) == 1 and item.error == NATIVE_QUEUE_WAIT_UNLOADED:
                return item.error  # only refresh the detailed explanation at the slower cadence
            if status == "notLoaded":
                writer = await asyncio.to_thread(rollout_writer_active, item.thread_id)
                if writer is True:
                    return "已入队，电脑正在使用此任务；请等待或在电脑查看"
                if writer is not False:
                    return NATIVE_QUEUE_UNKNOWN_NOTICE
            latest = await client.latest_turn(item.thread_id)
            if latest is None:
                return NATIVE_QUEUE_UNKNOWN_NOTICE
            if latest.get("state") == "interrupted":
                return "已入队，任务此前已中断；请在电脑确认后手动处理"
            goal = await client.goal_status(item.thread_id)
            if goal not in (None, "complete", "completed"):
                return "已入队，任务有未结束的目标；可等待或取消"
            if latest.get("state") != "completed":
                return NATIVE_QUEUE_UNKNOWN_NOTICE
            if status == "notLoaded":
                return NATIVE_QUEUE_WAIT_UNLOADED if len(entries) == 1 else NATIVE_QUEUE_OTHER_ITEMS
            fallback = NATIVE_QUEUE_WAIT_IDLE
            if position == 1 and self._native_fast_eligible(item):
                return await self._start_native_queue_head(item, str(entry["id"]), fallback)
            return fallback
        except (NativeQueueError, OSError, ValueError, TypeError):
            return NATIVE_QUEUE_UNKNOWN_NOTICE

    async def _try_native_submission(self, item: CodexQueueItem) -> bool:
        """Only a failed connection *before* queue/add is safe to recover."""
        assert self.codex_native_queue is not None

        def pending() -> bool:
            stop = getattr(self, "stop_event", None)
            return (item.state == "queued" and self.codex_queue.get(item.queue_id) is item and
                    (stop is None or not stop.is_set()))

        if not pending():
            return False
        if item.error and not item.native_wake_allowed:
            await self._transition_codex_queue_item(
                item, "waiting_user", "上次未提交的指令已暂停，请重试或取消", "waiting_user", native_unsent=True)
            return False
        for attempt in range(2):
            # Persist intent before touching Codex. An interrupted write must be
            # reconciled by client identity; it is never replayed automatically.
            await self._transition_codex_queue_item(item, "native_submitting", "", "native_submitting")
            try:
                await self.codex_native_queue.add(item.thread_id, item.queue_id, item.text, item.image_data)
                return True
            except NativeQueueUnavailable:
                # No RPC was sent. Restore local cancelability during the wake.
                wake = item.native_wake_allowed and attempt == 0
                item.native_wake_allowed = False
                await self._transition_codex_queue_item(
                    item, "queued", "正在检查 Codex 共享后台，指令尚未提交" if wake else
                    "Codex 共享后台未连接，指令尚未提交", "queued")
                result = await self.native_daemon_guard.recover(pending) if wake else "disconnected"
                if not pending():
                    return False
                if result in ("online", "started"):
                    self.event_queue.put(("server", "Codex 共享后台已启动并通过检查" if result == "started"
                                          else "Codex 共享后台已在线，重新连接本机通道"))
                    continue
                reason = {
                    "missing": "未找到 Codex 共享后台程序",
                    "cooldown": "后台启动冷却中，请稍后再试",
                    "failed": "Codex 共享后台启动后仍无法连接",
                    "unknown": "无法确认 Codex 共享后台状态",
                }.get(result, "Codex 共享后台未连接")
                await self._transition_codex_queue_item(
                    item, "waiting_user", reason + "，指令尚未提交，已暂停自动重试", "waiting_user",
                    native_unsent=True)
                self.event_queue.put(("server", reason + "，已暂停自动重试"))
                return False
        return False

    async def _submit_native_queue_item(self, item: CodexQueueItem) -> None:
        self._ensure_codex_queue_runtime()
        async with self.codex_native_queue_locks.setdefault(item.thread_id, asyncio.Lock()):
            try:
                if not await self._try_native_submission(item):
                    return
            except NativeQueueRejected:
                await self._transition_codex_queue_item(
                    item, "failed", "Codex 不支持或拒绝原生队列请求，请检查 CLI 和后台服务版本", "failed")
                return
            except NativeQueueError:
                await self._transition_codex_queue_item(
                    item, "native_submitting", "提交结果待核对，恢复连接后不会自动重复发送",
                    "native_submitting")
                return
            # An accepted message is not necessarily running. Record it first.
            # Only the existing loaded session can receive the optional start.
            self.codex_native_fast_until[item.queue_id] = time.monotonic() + NATIVE_QUEUE_FAST_WINDOW
            await self._transition_codex_queue_item(
                item, "native_queued", "已入队，正在确认任务状态", "native_queued")
            notice = await self._native_queue_wait_notice(item)
            item.native_steer_turn_id = (self.codex_native_steer_turns.get(item.thread_id, "")
                                         if notice == NATIVE_QUEUE_WAIT_ACTIVE else "")
            if notice not in ("已入队，正在核对是否已开始执行",
                              "已入队，队列编号冲突；请在电脑核对，不会自动重发"):
                self.codex_native_status_checked_at[item.thread_id] = time.monotonic()
                if notice not in (NATIVE_QUEUE_START_ACCEPTED, NATIVE_QUEUE_START_UNCERTAIN):
                    self.codex_native_status_notice[item.thread_id] = notice
            await self._transition_codex_queue_item(item, "native_queued", notice, "native_queued")

    async def _apply_native_receipt(self, item: CodexQueueItem, evidence: dict[str, str]) -> None:
        """Pin the original turn in the same durable write as the receipt."""
        state = evidence["state"]
        turn = evidence.get("turnId", "")
        if item.native_receipt_turn_id and item.native_receipt_turn_id != turn:
            return
        self.codex_native_missing_since.pop(item.queue_id, None)
        notice = NATIVE_QUEUE_DELIVERED_NOTICE if state == "delivered" else ""
        if (item.state != state or item.error != notice or item.native_steer_phase or
                turn != item.native_receipt_turn_id):
            await self._transition_codex_queue_item(
                item, state, notice, state, native_receipt_turn_id=turn,
                native_steer_phase="", native_steer_turn_id="")

    async def _reconcile_native_queue(self, thread_id: str) -> bool:
        self._ensure_codex_queue_runtime()
        pending = [item for item in self.codex_queue.items
                   if item.thread_id == thread_id and item.delivery_mode == "native_queue" and
                   item.native_steer_phase != "detached" and
                   (item.state in ("native_submitting", "native_queued", "running") or
                    (item.state == "waiting_user" and (item.started_at > 0 or item.native_steer_phase)))]
        if not pending:
            self.codex_native_status_checked_at.pop(thread_id, None)
            self.codex_native_status_notice.pop(thread_id, None)
            self.codex_native_steer_turns.pop(thread_id, None)
            return False
        async with self.codex_native_queue_locks.setdefault(thread_id, asyncio.Lock()):
            # Once Codex consumed the exact ID the queue is no longer its
            # source of truth. This works even with the shared daemon offline.
            # Older builds persisted "running" without the associated turn.
            unresolved = []
            for item in pending:
                if item.state in TERMINAL_STATES:
                    continue
                if item.state == "running" and not item.native_steer_phase:
                    evidence = await asyncio.to_thread(
                        native_submission_status, item.thread_id, item.queue_id,
                        item.enqueued_at, item.native_receipt_turn_id)
                    if evidence is not None:
                        await self._apply_native_receipt(item, evidence)
                    # A rotated, locked or temporarily missing file cannot
                    # revoke a receipt or make the item eligible for dispatch.
                    continue
                unresolved.append(item)
            if not unresolved:
                return any(item.state == "running" for item in pending)
            pending = unresolved
            try:
                assert self.codex_native_queue is not None
                entries = await self.codex_native_queue.list(thread_id)
            except NativeQueueError:
                self.codex_native_steer_turns.pop(thread_id, None)
                self.codex_native_status_checked_at.pop(thread_id, None)
                for item in pending:
                    # The Bridge itself being up is not evidence that the
                    # shared Codex service was reachable during this gap.
                    item.receipt_sample = None
                    if not item.native_steer_phase and (
                            item.state in ("native_submitting", "native_queued") or
                            (item.state == "waiting_user" and item.error == NATIVE_QUEUE_MISSING_NOTICE)):
                        # Losing the shared daemon after a write need not hide
                        # an exact local receipt. Never resolve a conflict this way.
                        evidence = await asyncio.to_thread(
                            native_submission_status, item.thread_id, item.queue_id, item.enqueued_at)
                        if evidence is not None:
                            await self._apply_native_receipt(item, evidence)
                            continue
                        if item.state == "waiting_user":
                            continue
                    if not item.native_steer_phase:
                        item.native_steer_turn_id = ""
                    if item.state in ("native_submitting", "native_queued") and not item.native_dispatch_pending and \
                            item.error != "原生队列暂时断开，正在等待恢复":
                        await self._transition_codex_queue_item(
                            item, item.state, "原生队列暂时断开，正在等待恢复", item.state)
                return True
            for item in pending:
                if item.state not in ("native_submitting", "native_queued", "running", "waiting_user"):
                    continue
                if item.pending_text and item.state == "native_queued":
                    # A lost update ACK is resolved by a read, never by retrying
                    # the mutation or re-adding the instruction.
                    same = [e for e in entries if e.get("clientUserMessageId") == item.queue_id]
                    if len(same) == 1 and same[0].get("id"):
                        content = same[0].get("input")
                        for candidate in (item.pending_text, item.text):
                            if native_input_matches(content, candidate, item.image_data):
                                self.codex_queue.update_text(item, candidate)
                                await self._broadcast_codex_queue_thread("edit_checked", item)
                                break
                entry, position, conflict = self._native_queue_match(entries, item)
                if entry is not None or conflict or item.native_steer_phase:
                    item.clear_receipt_clock()
                if item.native_steer_phase:
                    await self._reconcile_native_steer(item, entry, position, conflict)
                    continue
                if conflict:
                    reason = "原生队列编号或内容冲突，请在电脑核对；不会自动重发"
                    if item.state != "waiting_user" or item.error != reason:
                        await self._transition_codex_queue_item(item, "waiting_user", reason, "waiting_user")
                    continue
                if entry is not None:
                    if item.state == "waiting_user":
                        evidence = await asyncio.to_thread(
                            native_submission_status, item.thread_id, item.queue_id, item.enqueued_at)
                        if evidence is not None:
                            reason = "原生队列与执行记录不一致，请在电脑核对；不会自动重发"
                            if item.state != "waiting_user" or item.error != reason:
                                await self._transition_codex_queue_item(item, "waiting_user", reason, "waiting_user")
                            continue
                    self.codex_native_missing_since.pop(item.queue_id, None)
                    previous_position = item.native_position
                    # Do not erase waiting/safety notices on each successful poll.
                    # Recovered uncertain sends are observed, never resent.
                    notice = item.error if item.state == "native_queued" and \
                        item.error != "原生队列暂时断开，正在等待恢复" else NATIVE_QUEUE_RECOVERED_NOTICE
                    last_check = self.codex_native_status_checked_at.get(thread_id, 0.0)
                    if not item.native_dispatch_pending and notice.startswith("已入队") and notice not in (
                            NATIVE_QUEUE_START_ACCEPTED, NATIVE_QUEUE_START_UNCERTAIN):
                        elapsed = time.monotonic() - last_check
                        fast_probe = position == 1 and self._native_fast_eligible(item)
                        if elapsed >= 10:
                            notice = await self._native_queue_wait_notice(item, entries)
                            self.codex_native_status_checked_at[thread_id] = time.monotonic()
                            if notice not in (NATIVE_QUEUE_START_ACCEPTED, NATIVE_QUEUE_START_UNCERTAIN):
                                self.codex_native_status_notice[thread_id] = notice
                        elif fast_probe:
                            notice = await self._native_queue_wait_notice(item, entries, fast_probe=True)
                        elif thread_id in self.codex_native_status_notice:
                            notice = self.codex_native_status_notice[thread_id]
                    changed = item.state != "native_queued" or item.error != notice
                    position_changed = previous_position != position
                    steer_target = (self.codex_native_steer_turns.get(thread_id, "")
                                    if notice == NATIVE_QUEUE_WAIT_ACTIVE else "")
                    steer_changed = item.native_steer_turn_id != steer_target
                    item.native_position = position
                    item.native_steer_turn_id = steer_target
                    if changed:
                        await self._transition_codex_queue_item(item, "native_queued", notice, "native_queued")
                    elif position_changed or steer_changed:
                        await self._broadcast_codex_queue_thread("position_changed", item)
                    continue
                item.native_steer_turn_id = ""
                item.native_position = 0
                evidence = await asyncio.to_thread(
                    native_submission_status, item.thread_id, item.queue_id, item.enqueued_at)
                if evidence is not None:
                    await self._apply_native_receipt(item, evidence)
                    continue
                # The desktop may remove a queue item immediately before its
                # matching history event is flushed. Do not guess in that gap.
                if item.state == "waiting_user":
                    continue
                first_sample = item.receipt_sample is None
                if item.observe_missing_receipt(time.monotonic()):
                    await self._transition_codex_queue_item(
                        item, "waiting_user", NATIVE_QUEUE_MISSING_NOTICE, "waiting_user")
                elif first_sample:
                    # Keep the durable add/dispatch marker intact. No disk
                    # write on each poll and no stale steer/continue button.
                    await self._broadcast_codex_queue_thread("checking_receipt", item)
            return True

    async def _reconcile_native_steer(self, item: CodexQueueItem, entry: dict[str, object] | None,
                                     position: int, conflict: bool) -> None:
        """Recover by identity and read-only evidence, never replay a steer."""
        if item.native_steer_phase == "detached":
            return
        evidence = await asyncio.to_thread(
            native_submission_status, item.thread_id, item.queue_id, item.enqueued_at)
        if not conflict and entry is None and evidence is not None:
            await self._apply_native_receipt(item, evidence)
            return
        if not conflict and entry is not None and evidence is None and item.native_steer_phase == "taking":
            # Taking never sent turn/steer. An original queue entry still
            # present after reconciliation is observed, not submitted again.
            item.native_position = position
            await self._transition_codex_queue_item(item, "native_queued", NATIVE_QUEUE_RECOVERED_NOTICE,
                                                    "native_queued", native_steer_phase="", native_steer_turn_id="")
            return
        if item.native_steer_phase != "accepted":
            return
        now = time.monotonic()
        checked_at = self.codex_native_missing_since.setdefault(item.queue_id, now)
        if now - checked_at < 8:
            return
        self.codex_native_missing_since[item.queue_id] = now
        client = self.codex_native_queue
        assert client is not None
        try:
            active = await self._native_active_steer_turn(client, item.thread_id)
        except NativeQueueError:
            return
        if active != item.native_steer_turn_id:
            await self._transition_codex_queue_item(item, "waiting_user", NATIVE_STEER_SENDING, "waiting_user",
                                                    native_steer_phase="sending")

    async def _cancel_native_queue_item(self, connection: object, item: CodexQueueItem,
                                        message_id: str, expires_at: int = 0) -> None:
        async with self.codex_native_queue_locks.setdefault(item.thread_id, asyncio.Lock()):
            if expires_at and int(time.time() * 1000) >= expires_at:
                await self._send_error(connection, "取消请求已过期，请刷新核对队列",
                                       message_id, "codex_queue_cancel")
                return
            if item.state == "running" or item.state in TERMINAL_STATES:
                await self._send_error(connection, "任务已开始或结束，不能取消排队；执行中请使用停止功能",
                                       message_id, "codex_queue_cancel")
                return
            if item.can_restore_to_queue():
                await self._transition_codex_queue_item(item, "canceled", "", "canceled")
                await self._send_json(connection, {
                    "type": "ack", "id": message_id, "operation": "codex_queue_cancel",
                    "queueId": item.queue_id, "threadId": item.thread_id,
                    "queueItem": self.codex_queue.public_item(item),
                    "message": "已取消未提交的指令",
                })
                return
            try:
                assert self.codex_native_queue is not None
                entries = await self.codex_native_queue.list(item.thread_id)
                entry, _position, conflict = self._native_queue_match(entries, item)
                if conflict:
                    raise NativeQueueError("原生队列编号冲突")
                evidence = await asyncio.to_thread(
                    native_submission_status, item.thread_id, item.queue_id, item.enqueued_at)
                if expires_at and int(time.time() * 1000) >= expires_at:
                    await self._send_error(connection, "核对队列期间取消请求已过期，未删除指令",
                                           message_id, "codex_queue_cancel")
                    return
                if entry is not None and evidence is not None:
                    await self._transition_codex_queue_item(
                        item, "waiting_user", "原生队列与执行记录不一致，请在电脑核对；不会自动重发",
                        "waiting_user")
                    await self._send_error(connection, "任务可能已开始，请在电脑核对",
                                           message_id, "codex_queue_cancel")
                    return
                if entry is None:
                    if evidence is not None:
                        await self._apply_native_receipt(item, evidence)
                    else:
                        await self._transition_codex_queue_item(
                            item, "unconfirmed", NATIVE_QUEUE_UNCONFIRMED_NOTICE, "unconfirmed")
                        self.codex_native_missing_since.pop(item.queue_id, None)
                        await self._send_json(connection, {
                            "type": "ack", "id": message_id, "operation": "codex_queue_cancel",
                            "queueId": item.queue_id, "threadId": item.thread_id,
                            "queueItem": self.codex_queue.public_item(item),
                            "message": NATIVE_QUEUE_UNCONFIRMED_NOTICE,
                        })
                        return
                    await self._send_error(connection, "未取消：已找到执行记录；执行中请使用停止功能",
                                           message_id, "codex_queue_cancel")
                    return
                await self.codex_native_queue.delete(item.thread_id, str(entry["id"]))
            except NativeQueueError:
                if item.state == "native_queued":
                    await self._transition_codex_queue_item(
                        item, "native_queued", "取消结果待核对，请勿重复发送", "native_queued")
                await self._send_error(connection, "Codex 未确认取消；请等队列刷新后再试，不要重复发送",
                                       message_id, "codex_queue_cancel")
                return
            await self._transition_codex_queue_item(item, "canceled", "", "canceled")
            await self._send_json(connection, {
                "type": "ack", "id": message_id, "operation": "codex_queue_cancel",
                "queueId": item.queue_id, "threadId": item.thread_id,
                "queueItem": self.codex_queue.public_item(item), "message": "排队任务已取消",
            })

    async def _codex_queue_worker(self, thread_id: str) -> None:
        try:
            while True:
                has_native = await self._reconcile_native_queue(thread_id)
                item = self._next_dispatchable_codex_queue_item(thread_id)
                if item is None:
                    if has_native:
                        await self._wait_codex_queue_worker(thread_id)
                        continue
                    return
                if item.delivery_mode == "native_queue":
                    if item.state == "waiting_user":
                        if has_native:
                            await self._wait_codex_queue_worker(thread_id)
                        else:
                            await self.codex_queue_wake_events.setdefault(thread_id, asyncio.Event()).wait()
                            self.codex_queue_wake_events[thread_id].clear()
                    elif item.state == "queued":
                        await self._submit_native_queue_item(item)
                    continue
                if item.state == "running":
                    await self._recover_running_codex_queue_item(item)
                    continue
                if item.state == "waiting_unlock":
                    await self._wait_codex_queue_worker(thread_id, 2.0)
                    if item.state != "waiting_unlock":
                        continue
                    if await asyncio.to_thread(is_workstation_locked) or item.state != "waiting_unlock":
                        continue
                    await self._transition_codex_queue_item(item, "queued", "", "queued")
                if item.state == "waiting_user":
                    await self.codex_queue_wake_events.setdefault(
                        thread_id, asyncio.Event()).wait()
                    self.codex_queue_wake_events[thread_id].clear()
                    continue

                try:
                    assert self.codex is not None
                    before = await self.codex.thread_detail(thread_id)
                except Exception:
                    await self._wait_codex_queue_worker(thread_id)
                    continue
                if not self._codex_thread_is_idle(before):
                    await self._wait_codex_queue_worker(thread_id)
                    continue
                await self._execute_codex_queue_item(item, before)
        except asyncio.CancelledError:
            raise
        finally:
            current = self.codex_queue_tasks.get(thread_id)
            if current is asyncio.current_task():
                self.codex_queue_tasks.pop(thread_id, None)

    async def _execute_codex_queue_item(
        self, item: CodexQueueItem, before: dict[str, object],
    ) -> None:
        assert self.codex is not None
        if item.state != "queued":
            return
        self._ensure_codex_queue_runtime()
        self.codex_queue_turns.pop(item.thread_id, None)
        terminal_event = self.codex_queue_terminal_events.setdefault(
            item.thread_id, asyncio.Event())
        terminal_event.clear()
        self.codex_queue_terminal_results.pop(item.thread_id, None)
        used_desktop = item.delivery_mode in ("desktop", "cdp")
        locked = used_desktop and await asyncio.to_thread(is_workstation_locked)
        if item.state != "queued":
            return
        if locked:
            await self._transition_codex_queue_item(
                item, "waiting_unlock", "电脑已锁屏，等待解锁", "waiting_unlock")
            return
        try:
            if used_desktop:
                item.dispatching = True
                if item.delivery_mode == "cdp":
                    sent, result = await self._send_codex_queue_item_to_cdp(item)
                else:
                    sent, result = await self._send_codex_queue_item_to_desktop(item, before)
                if item.state != "queued":
                    return
                if not sent:
                    # A paste or submit may have reached the editor before focus
                    # was lost. Only a lock detected *before* staging is retryable.
                    await self._transition_codex_queue_item(
                        item, "waiting_user", result, "waiting_user")
                    return
            else:
                try:
                    item.dispatching = True
                    model, effort, tier = item.effective_settings()
                    started = await self.codex.send_message(
                        item.thread_id, item.text, model, effort,
                        item.permission_mode, item.image_data, tier,
                        allow_steer=False,
                        client_user_message_id=item.queue_id)
                    if isinstance(started, dict):
                        turn_id = CodexAppServerClient._event_turn_id(started)
                        if turn_id:
                            self.codex_queue_turns[item.thread_id] = turn_id
                except Exception as error:
                    if self._is_queue_active_conflict(error):
                        await self._wait_codex_queue_worker(item.thread_id)
                        return
                    if not self._is_active_writer_conflict(error):
                        raise
                    await self._transition_codex_queue_item(
                        item, "waiting_user",
                        "桌面正在占用此任务；为避免自动切换，请取消本条后选择桌面发送模式",
                        "waiting_user")
                    return
            await self._transition_codex_queue_item(item, "running", "", "running")
            if used_desktop:
                await self._watch_desktop_submission(item.thread_id, before)
            else:
                await self._schedule_codex_refresh()
            result = await self._await_codex_queue_terminal(item, before)
            await self._finish_queue_submission(item, result)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            await self._transition_codex_queue_item(item, "failed", str(error), "failed")
        finally:
            item.dispatching = False
            self.codex_queue_turns.pop(item.thread_id, None)

    async def _send_codex_queue_item_to_desktop(
        self, item: CodexQueueItem, before: dict[str, object],
    ) -> tuple[bool, str]:
        # All task workers share one physical mouse, focus and composer.
        lock = getattr(self, "desktop_send_lock", None)
        if lock is None:
            lock = self.desktop_send_lock = asyncio.Lock()
        async with lock:
            if item.state != "queued":
                return False, "排队已取消"
            self.desktop_staging_id = item.queue_id
            try:
                return await self._send_codex_queue_item_to_desktop_locked(item, before)
            finally:
                self.desktop_staging_id = ""

    async def _send_codex_queue_item_to_cdp(
        self, item: CodexQueueItem,
    ) -> tuple[bool, str]:
        # Serialize with the existing desktop mode as both touch one composer.
        lock = getattr(self, "desktop_send_lock", None)
        if lock is None:
            lock = self.desktop_send_lock = asyncio.Lock()
        async with lock:
            release = getattr(self.codex, "release_idle_writers", None)
            if item.thread_id in getattr(self.codex, "owned_threads", set()) and release:
                if not await release():
                    return False, "后台任务仍占用会话，请等待其它后台任务结束后重试"
            if item.state != "queued":
                return False, "排队已取消"
            self.desktop_staging_id = item.queue_id
            try:
                result = await CodexDesktopCdp().send(
                    item.thread_id, item.text, item.image_data, model=item.model,
                    effort=item.effort, permission=item.permission_mode, tier=item.service_tier)
                return result.accepted, result.message
            finally:
                self.desktop_staging_id = ""

    async def _send_codex_queue_item_to_desktop_locked(
        self, item: CodexQueueItem, before: dict[str, object],
    ) -> tuple[bool, str]:
        release = getattr(self.codex, "release_idle_writers", None)
        if item.thread_id in getattr(self.codex, "owned_threads", set()) and release:
            if not await release():
                return False, "后台任务仍占用会话；请等待其它后台任务或目标结束后重试"
        thread_title = str(before.get("title", "")).strip()
        # No UI picker is needed when the requested settings already match the
        # authoritative task metadata. Avoid false trigger failures and changes
        # to unrelated menus. Explicit differences still require UI confirmation.
        model = item.model if item.model != str(before.get("model", "")) else ""
        effort = item.effort if item.effort != str(before.get("effort", "")) else ""
        permission = item.permission_mode if item.permission_mode != str(
            before.get("permissionMode", "")) else ""
        tier = item.service_tier if item.service_tier != str(before.get("serviceTier", "")) else ""
        if item.image_data:
            image_bytes = ([self._decode_image_data(url) for url in item.image_data]
                           if isinstance(item.image_data, list) else self._decode_image_data(item.image_data))
            return await asyncio.to_thread(
                self._send_image_to_codex_desktop, item.thread_id, thread_title,
                item.text, item.submit_mode, image_bytes, model, effort, permission, tier)
        return await asyncio.to_thread(
            self._send_to_codex_desktop, item.thread_id, thread_title, item.text,
            item.submit_mode, model, effort, permission, tier)

    async def _recover_running_codex_queue_item(self, item: CodexQueueItem) -> None:
        assert self.codex is not None
        try:
            detail = await self.codex.thread_detail(item.thread_id)
        except Exception:
            await self._wait_codex_queue_worker(item.thread_id)
            return
        if str(detail.get("status", "")) == "interrupted":
            await self._transition_codex_queue_item(item, "canceled", "", "canceled")
            return
        if str(detail.get("status", "")) == "systemError":
            await self._transition_codex_queue_item(
                item, "failed", "Codex 执行失败", "failed")
            return
        if self._codex_thread_is_idle(detail):
            if self._detail_contains_queue_submission(detail, item):
                await self._transition_codex_queue_item(
                    item, "completed", "", "completed")
            elif item.delivery_mode in ("desktop", "cdp"):
                await self._transition_codex_queue_item(
                    item, "waiting_user", "未确认此前的桌面发送，请在手机端决定是否重试",
                    "waiting_user")
            else:
                await self._transition_codex_queue_item(item, "queued", "", "queued")
            return
        result = await self._await_codex_queue_terminal(item, detail)
        await self._finish_queue_submission(item, result)

    async def _finish_queue_submission(self, item: CodexQueueItem, result: str) -> None:
        error = "Codex 执行失败" if result == "failed" else ""
        if result == "waiting_user":
            # No desktop turn was observed. Stop only our observer, never Codex.
            observer = getattr(self, "codex_poll_tasks", {}).get(item.thread_id)
            if observer and not observer.done():
                observer.cancel()
            error = "未确认桌面是否收到指令，已暂停自动发送，请先检查电脑"
        elif (result == "completed" and item.delivery_mode in ("desktop", "cdp") and item.image_count > 1):
            # A terminal event alone cannot confirm every paste arrived. Give
            # the desktop a short grace period to persist its user message.
            for attempt in range(3):
                if attempt:
                    await asyncio.sleep(0.75)
                try:
                    detail = await self.codex.thread_detail(item.thread_id)
                except Exception:
                    continue
                if self._detail_contains_queue_submission(detail, item):
                    break
            else:
                result = "waiting_user"
                error = f"未能核实桌面是否收齐 {item.image_count} 张图片，请先检查电脑，勿重复发送"
        await self._transition_codex_queue_item(
            item, result, error, result)

    async def _await_codex_queue_terminal(
        self, item: CodexQueueItem, before: dict[str, object],
    ) -> str:
        assert self.codex is not None
        event = self.codex_queue_terminal_events.setdefault(item.thread_id, asyncio.Event())
        baseline = self._latest_message_signature(before)
        saw_active = not self._codex_thread_is_idle(before)
        expected = getattr(self, "codex_queue_turns", {}).get(item.thread_id, "")
        deadline = time.monotonic() + DESKTOP_SUBMISSION_TIMEOUT
        desktop = item.delivery_mode in ("desktop", "cdp")
        while item.state == "running":
            try:
                await asyncio.wait_for(event.wait(), timeout=1.5)
            except asyncio.TimeoutError:
                pass
            if event.is_set():
                event.clear()
                result = self.codex_queue_terminal_results.pop(item.thread_id, "completed")
                return result if result in ("failed", "canceled") else "completed"
            try:
                detail = await self.codex.thread_detail(item.thread_id)
            except Exception:
                if desktop and not saw_active and time.monotonic() >= deadline:
                    return "waiting_user"
                continue
            status = str(detail.get("status", "idle"))
            observed = str(detail.get("activeTurnId") or detail.get("completedTurnId") or "")
            if expected and observed and observed != expected:
                continue  # A previous turn's disk snapshot is not this submission's receipt.
            if not expected and detail.get("activeTurnId"):
                expected = str(detail["activeTurnId"])
            if status == "interrupted":
                return "canceled"
            if status == "systemError":
                return "failed"
            if not self._codex_thread_is_idle(detail):
                saw_active = True
                continue
            changed = self._latest_message_signature(detail) != baseline
            if saw_active or changed or (expected and observed == expected):
                return "completed"
            if desktop and time.monotonic() >= deadline:
                return "waiting_user"
        return "canceled" if item.state == "canceled" else "failed"

    async def _transition_codex_queue_item(
        self, item: CodexQueueItem, state: str, error: str, event: str,
        *, native_steer_phase: str | None = None, native_steer_turn_id: str | None = None,
        native_unsent: bool = False, native_receipt_turn_id: str = "",
    ) -> None:
        self.codex_queue.transition(item.queue_id, state, error, native_unsent=native_unsent,
                                    native_receipt_turn_id=native_receipt_turn_id,
                                    native_steer_phase=native_steer_phase,
                                    native_steer_turn_id=native_steer_turn_id)
        if state not in ("native_queued", "native_submitting"):
            item.clear_receipt_clock()
        if state != "native_queued":
            self._ensure_codex_queue_runtime()
            self.codex_native_fast_until.pop(item.queue_id, None)
        await self._broadcast_codex_queue_thread(event, item)
        self._wake_codex_queue_worker(item.thread_id)

    async def _broadcast_codex_queue_thread(
        self, event: str, primary: CodexQueueItem,
    ) -> None:
        self._ensure_codex_queue_runtime()
        thread_items = [item for item in self.codex_queue.items
                        if item.thread_id == primary.thread_id and
                        (item is primary or item.state not in TERMINAL_STATES)]
        if primary.state in TERMINAL_STATES and not any(item is primary for item in thread_items):
            # Even a zero-retention queue owes the phone a definitive receipt.
            thread_items.insert(0, primary)
        for item in thread_items:
            self.codex_queue_revision += 1
            await self._broadcast({
                "type": "codex_queue_event",
                "event": event if item is primary else "position_changed",
                "queueEpoch": self.codex_queue_epoch,
                "queueRevision": self.codex_queue_revision,
                "item": self.codex_queue.public_item(item),
            })

    def _signal_codex_queue_terminal(self, thread_id: str, result: str, turn_id: str = "") -> None:
        if not thread_id:
            return
        self._ensure_codex_queue_runtime()
        # thread/resume may emit an idle status immediately before turn/start.
        # Treating that stale event as terminal would complete a newly queued
        # item before its turn has actually begun. Polling still reconciles a
        # very fast turn that finishes before we enter the running state.
        expected = self.codex_queue_turns.get(thread_id)
        if expected and expected != turn_id:
            return  # A generic idle event is not a receipt. Poll the thread instead.
        active_item = self.codex_queue.next_for_thread(thread_id)
        if active_item is None or active_item.state != "running":
            return
        self.codex_queue_terminal_results[thread_id] = result
        self.codex_queue_terminal_events.setdefault(thread_id, asyncio.Event()).set()
        self._wake_codex_queue_worker(thread_id)

    @staticmethod
    def _codex_thread_is_idle(detail: dict[str, object]) -> bool:
        return (str(detail.get("status", "idle")) not in ("active", "running") and
                not str(detail.get("activeTurnId", "")))

    @staticmethod
    def _detail_contains_queue_submission(
        detail: dict[str, object], item: CodexQueueItem,
    ) -> bool:
        messages = detail.get("messages")
        if not isinstance(messages, list):
            return False
        for message in reversed(messages):
            if not isinstance(message, dict) or str(message.get("role", "")) != "user":
                continue
            timestamp = int(message.get("timestamp", 0) or 0)
            if item.started_at and timestamp and timestamp + 2 < item.started_at:
                continue
            text_matches = not item.text or str(message.get("text", "")).strip() == item.text.strip()
            images = message.get("images")
            image_matches = not item.has_image or (isinstance(images, list) and len(images) == item.image_count)
            if text_matches and image_matches:
                return True
        return False

    @staticmethod
    def _is_queue_active_conflict(error: Exception) -> bool:
        value = str(error).lower()
        return "queue must wait" in value or "active turn" in value

    @staticmethod
    def _is_active_writer_conflict(error: Exception) -> bool:
        error_text = str(error).lower()
        return "active writer" in error_text or "已有活动写入" in error_text

    async def _watch_desktop_submission(self, thread_id: str,
                                        before: dict[str, object]) -> None:
        await self._broadcast({
            "type": "codex_event", "event": "turn/started",
            "params": {"threadId": thread_id},
        })
        previous_poll = self.codex_poll_tasks.get(thread_id)
        if previous_poll and not previous_poll.done():
            previous_poll.cancel()
        if self.rollout_observer is None:
            self.codex_poll_tasks[thread_id] = asyncio.create_task(
                self._poll_desktop_codex_thread(thread_id, before))
        await self._schedule_codex_refresh()

    def _send_to_codex_desktop(self, thread_id: str, thread_title: str,
                               text: str, submit_mode: str, model: str = "",
                               effort: str = "", permission_mode: str = "default",
                               service_tier: str = "") -> tuple[bool, str]:
        if not thread_title:
            return False, "无法确认 Codex 任务标题"
        if not open_codex_thread(thread_id):
            return False, "无法打开电脑端 Codex 任务"
        configured, setting_result = configure_codex_composer(
            model, effort, permission_mode, service_tier)
        if not configured:
            return False, setting_result
        focused, focus_result = focus_codex_composer(thread_title)
        if not focused:
            return False, focus_result
        ok, input_result = self.input.type_text(text, submit_mode, focus_result)
        if not ok:
            return False, input_result
        return True, input_result

    def _send_image_to_codex_desktop(self, thread_id: str, thread_title: str,
                                     text: str, submit_mode: str,
                                     image_bytes: bytes | list[bytes], model: str = "",
                                     effort: str = "", permission_mode: str = "default",
                                     service_tier: str = "") -> tuple[bool, str]:
        if not thread_title:
            return False, "无法确认 Codex 任务标题"
        if not open_codex_thread(thread_id):
            return False, "无法打开电脑端 Codex 任务"
        configured, setting_result = configure_codex_composer(
            model, effort, permission_mode, service_tier)
        if not configured:
            return False, setting_result
        focused, focus_result = focus_codex_composer(thread_title)
        if not focused:
            return False, focus_result
        ok, input_result = self.input.paste_image(image_bytes, text, submit_mode, focus_result)
        if not ok:
            return False, input_result
        return True, input_result

    async def _poll_desktop_codex_thread(self, thread_id: str,
                                         baseline_detail: dict[str, object]) -> None:
        assert self.codex is not None
        saw_active_turn = False
        saw_new_message = False
        baseline_message = self._latest_message_signature(baseline_detail)
        known_messages = self._message_signatures(baseline_detail)
        known_activities = self._activity_signatures(baseline_detail)
        last_status = str(baseline_detail.get("status", ""))
        last_active_turn_id = str(baseline_detail.get("activeTurnId", ""))
        consecutive_read_errors = 0
        try:
            # Keep following the desktop-owned turn until it reaches a terminal
            # state. Long Codex tasks can legitimately run for more than five
            # minutes; the task is cancelled when a newer poll replaces it or
            # when StarlyBridge shuts down.
            while True:
                retry_delay = min(10, 2 ** min(consecutive_read_errors, 4))
                await asyncio.sleep(retry_delay)
                try:
                    detail = await self.codex.thread_detail(thread_id)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    # Codex Desktop can briefly rotate or lock its rollout while
                    # persisting a turn. Keep following the same task instead of
                    # abandoning completion detection after one failed read.
                    consecutive_read_errors += 1
                    await self._schedule_codex_refresh()
                    continue
                consecutive_read_errors = 0
                active_turn_id = str(detail.get("activeTurnId", ""))
                completed_turn_id = str(detail.get("completedTurnId") or "")
                if (not active_turn_id and completed_turn_id and last_active_turn_id and
                        completed_turn_id != last_active_turn_id):
                    continue
                status = str(detail.get("status", "idle"))
                latest_message = self._latest_message_signature(detail)
                if active_turn_id:
                    saw_active_turn = True
                _, changed_messages = self._diff_rows(detail, known_messages, accumulate=True)
                _, changed_activities = self._diff_rows(
                    detail, known_activities, activities=True, accumulate=True)
                if changed_messages or (latest_message and latest_message != baseline_message):
                    saw_new_message = True
                status_changed = status != last_status or active_turn_id != last_active_turn_id
                if changed_messages or changed_activities or status_changed:
                    changed_detail = dict(detail)
                    changed_detail["messages"] = changed_messages
                    changed_detail["activities"] = changed_activities
                    delta = self._phone_thread_detail(changed_detail)
                    delta["updateMode"] = "delta"
                    await self._broadcast({"type": "codex_thread", "thread": delta})
                baseline_message = latest_message or baseline_message
                last_status = status
                event_turn_id = completed_turn_id or last_active_turn_id
                last_active_turn_id = active_turn_id
                # Local history is intentionally capped, so its length can stay at 15
                # throughout a whole turn. Detect the active -> idle transition or a
                # changed newest visible message instead of waiting for the list to grow.
                terminal_event = self._terminal_poll_event(
                    status, saw_active_turn or saw_new_message)
                if not active_turn_id and terminal_event:
                    self._signal_codex_queue_terminal(
                        thread_id, "canceled" if terminal_event == "turn/interrupted" else
                        ("failed" if terminal_event == "turn/failed" else "completed"))
                    await self._broadcast({
                        "type": "codex_event", "event": terminal_event,
                        "params": {"threadId": thread_id,
                                   **({"turnId": event_turn_id} if event_turn_id else {})},
                    })
                    await self._schedule_codex_refresh()
                    return
        except asyncio.CancelledError:
            raise
        finally:
            current = self.codex_poll_tasks.get(thread_id)
            if current is asyncio.current_task():
                self.codex_poll_tasks.pop(thread_id, None)

    @staticmethod
    def _latest_message_signature(detail: dict[str, object]) -> str:
        messages = detail.get("messages")
        if not isinstance(messages, list):
            return ""
        for message in reversed(messages):
            if not isinstance(message, dict):
                continue
            return json.dumps({
                "role": str(message.get("role", "")),
                "text": str(message.get("text", "")),
                "timestamp": int(message.get("timestamp", 0) or 0),
                "turnId": str(message.get("turnId", "")),
                "images": message.get("images") if isinstance(message.get("images"), list) else [],
                "resources": message.get("resources")
                if isinstance(message.get("resources"), list) else [],
            }, ensure_ascii=False, sort_keys=True)
        return ""

    @staticmethod
    def _message_id(message: dict[str, object]) -> str:
        message_id = str(message.get("id", ""))
        return message_id or BridgeServer._message_signature(message)

    @staticmethod
    def _message_signature(message: dict[str, object]) -> str:
        # Timestamps are not authoritative across sources. Turn metadata is
        # presentation data: late boundaries must merge into the existing row.
        turn_state = str(message.get("turnState", ""))
        if message.get("role") == "user" and turn_state in ("active", "inProgress", "completed"):
            # Successful completion is conveyed by the reply/activities; no
            # need to resend the prompt (which may carry uploaded images).
            turn_state = ""
        return json.dumps({
            "id": str(message.get("id", "")),
            "role": str(message.get("role", "")),
            "phase": str(message.get("phase", "")),
            "text": str(message.get("text", "")),
            "images": message.get("images") if isinstance(message.get("images"), list) else [],
            "resources": message.get("resources")
            if isinstance(message.get("resources"), list) else [],
            "activityKind": str(message.get("activityKind", "")),
            "activityStatus": str(message.get("activityStatus", "")),
            "activityDetail": str(message.get("activityDetail", "")),
            "turnId": str(message.get("turnId", "")),
            "turnState": turn_state,
            "activityDetailVersion": message.get("activityDetailVersion", 0),
            "imageCount": int(message.get("imageCount", 0) or 0),
            "aliases": message.get("aliases", []),
        }, ensure_ascii=False, sort_keys=True)

    @classmethod
    def _diff_rows(cls, detail: dict[str, object], known: dict[str, str] | None = None,
                   *, activities: bool = False, accumulate: bool = False
                   ) -> tuple[dict[str, str], list[dict[str, object]]]:
        """Sign once per row. Watchers replace a window; pollers remember older pages."""
        current = known if accumulate and known is not None else {}
        changed = []
        rows = detail.get("activities" if activities else "messages")
        sign = cls._activity_signature if activities else cls._message_signature
        if isinstance(rows, list):
            for row in rows:
                if not isinstance(row, dict):
                    continue
                key = str(row.get("id", ""))
                if activities and not key and accumulate:
                    continue
                signature = sign(row)
                if not activities and not key:
                    key = signature
                if known is not None and known.get(key) != signature:
                    changed.append(row)
                if key:
                    current[key] = signature
        return current, changed

    @classmethod
    def _message_signatures(cls, detail: dict[str, object]) -> dict[str, str]:
        return cls._diff_rows(detail)[0]

    @staticmethod
    def _activity_signature(activity: dict[str, object]) -> str:
        return json.dumps({
            "id": str(activity.get("id", "")),
            "kind": str(activity.get("kind", "")),
            "title": str(activity.get("title", "")),
            "text": str(activity.get("text", "")),
            "status": str(activity.get("status", "")),
            "timestamp": int(activity.get("timestamp", 0) or 0),
            "turnId": str(activity.get("turnId", "")),
        }, ensure_ascii=False, sort_keys=True)

    @classmethod
    def _activity_signatures(cls, detail: dict[str, object]) -> dict[str, str]:
        return cls._diff_rows(detail, activities=True)[0]

    @staticmethod
    def _terminal_poll_event(status: str, saw_activity: bool) -> str:
        if not saw_activity:
            return ""
        if status == "idle":
            return "turn/completed"
        if status == "systemError":
            return "turn/failed"
        if status == "interrupted":
            return "turn/interrupted"
        return ""

    @staticmethod
    def _attach_inline_ranges(source: dict[str, object], result: dict[str, object]) -> dict[str, object]:
        ranges = source.get("inlineRanges")
        clean: list[dict[str, object]] = []
        if isinstance(ranges, list):
            for item in ranges[:128]:
                if not isinstance(item, dict):
                    continue
                try:
                    start = int(item.get("start", -1))
                    length = int(item.get("length", 0))
                    image_index = int(item.get("imageIndex", -1))
                except (TypeError, ValueError):
                    continue
                kind = str(item.get("kind", ""))
                if start < 0 or length <= 0 or start + length > 1_000_000 or kind not in ("link", "image"):
                    continue
                if kind == "image" and not 0 <= image_index < 10_000:
                    continue
                entry: dict[str, object] = {"start": start, "length": length, "kind": kind}
                if kind == "image":
                    entry["imageIndex"] = image_index
                clean.append(entry)
        if clean:
            result["inlineRanges"] = clean
        return result

    def _register_resource(self, key: str, value: dict) -> None:
        self.codex_resources.pop(key, None)
        self.codex_resources[key] = value
        while len(self.codex_resources) > 1024:
            self.codex_resources.pop(next(iter(self.codex_resources)))

    def _phone_resource(self, value: object, thread_id: str = "",
                        files: _PageFiles | None = None) -> dict[str, object] | None:
        if not isinstance(value, dict):
            return None
        kind = str(value.get("kind", "file"))
        title = str(value.get("title", "")).strip()
        reason = str(value.get("unavailableReason", ""))
        if kind in ("image", "file", "visualization") and reason in (
                "missing", "unsupported", "outsideScope", "visualizationTooLarge", "empty"):
            return self._attach_inline_ranges(value, {
                "kind": kind, "title": title or "附件", "unavailableReason": reason,
                "downloadable": False,
            })
        if kind == "inlineImage":
            result = self._attach_inline_ranges(value, {"kind": "inlineImage", "title": title or "图片"})
            return result if result.get("inlineRanges") else None
        if kind == "web":
            url = str(value.get("url", "")).strip()
            parsed = urllib.parse.urlsplit(url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                return None
            return self._attach_inline_ranges(value, {"kind": "web", "title": title or url, "url": url})
        files = files or _PageFiles()
        if value.get("rolloutPath"):
            try:
                resolved = files.lookup(str(value["rolloutPath"]))
                if not resolved:
                    return None
                path, _ = resolved
                allowed = any(path.is_relative_to(files.root(name)) for name in ("sessions", "archived_sessions"))
                offset = int(value.get("rolloutOffset", -1))
                index = int(value.get("imageIndex", -1))
                size = int(value.get("size", -1))
                digest = str(value.get("rolloutHash", ""))
                mime_type = str(value.get("mimeType", "")).lower()
                if not allowed or offset < 0 or index < 0 or size < 0 or \
                        not re.fullmatch(r"[a-f0-9]{64}", digest) or mime_type not in \
                        ("image/png", "image/jpeg", "image/webp", "image/gif"):
                    return None
            except (OSError, ValueError, TypeError):
                return None
            identity = f"rollout-image\0{thread_id}\0{path}\0{offset}\0{index}\0{digest}"
            resource_id = hmac.new(self.config.token.encode("utf-8"), identity.encode("utf-8"),
                                   hashlib.sha256).hexdigest()[:32]
            name = str(value.get("name", "image.jpg"))[:100]
            thumb = ({"version": resource_id, "hasThumbnail": True}
                     if thread_id and 0 < size <= MAX_RESOURCE_DOWNLOAD_BYTES else {})
            self._register_resource(resource_id, {"source": "rollout-image", "path": path,
                "offset": offset, "imageIndex": index, "hash": digest,
                "name": name, "mimeType": mime_type, "threadId": thread_id, **thumb})
            return self._attach_inline_ranges(value, {"kind": "image", "title": title or "图片", "resourceId": resource_id,
                    "name": name, "mimeType": mime_type, "size": size, **thumb,
                    "downloadable": 0 < size <= MAX_RESOURCE_DOWNLOAD_BYTES,
                    "unavailableReason": "empty" if size == 0 else
                    ("tooLarge" if size > MAX_RESOURCE_DOWNLOAD_BYTES else "")})
        raw_path = str(value.get("localPath", "")).strip()
        if not raw_path:
            return None
        resolved = files.lookup(raw_path)
        if not resolved:
            return None
        path, file_stat = resolved
        size = file_stat.st_size
        if kind == "visualization":
            version = files.visualization_version(path, thread_id)
            if not version:
                return None
        else:
            version = attachment_preview.revision(file_stat) if thread_id else ""
        try:
            line = max(0, min(int(value.get("line", 0) or 0), 999_999_999))
        except (TypeError, ValueError):
            line = 0
        # Legacy clients may omit the version on open. Never recycle a live
        # HTML card's ID for different contents at the same path.
        identity = (f"visualization\0{thread_id}\0{path}\0{version}" if kind == "visualization" else
                    f"file\0{thread_id}\0{path}\0{line}")
        resource_id = hmac.new(
            self.config.token.encode("utf-8"), identity.encode("utf-8"),
            hashlib.sha256).hexdigest()[:32]
        name = str(value.get("name", path.name)).strip() or path.name
        mime_type = str(value.get("mimeType", "")).strip() or \
            mimetypes.guess_type(name)[0] or "application/octet-stream"
        # The filesystem name determines the reader (not arbitrary Markdown labels).
        mime_type = attachment_preview.MIMES.get(path.suffix.lower(), mime_type)
        preview_meta = ({"previewProtocol": 1, "previewKind": attachment_preview.family(path.name),
                         "version": version}
                        if thread_id and kind != "visualization" else ({"version": version} if version else {}))
        # Cached history may still classify ![clip](movie.mp4) as a broken
        # image. Trust only the registered file, not the Markdown label.
        is_media = preview_meta.get("previewKind") in ("video", "audio")
        if preview_meta.get("previewKind") == "image" and 0 < size <= MAX_RESOURCE_DOWNLOAD_BYTES:
            preview_meta["hasThumbnail"] = True
        if is_media:
            kind = "file"
            line = 0
        self._register_resource(resource_id, {
            "path": path,
            "name": path.name,
            "mimeType": mime_type,
            "threadId": thread_id, **preview_meta,
            **({"source": "visualization", "threadId": thread_id} if kind == "visualization" else {}),
        })
        result: dict[str, object] = {
            "kind": kind if kind in ("image", "visualization") else "file",
            "title": title or name,
            "resourceId": resource_id,
            "name": name,
            "mimeType": mime_type,
            "size": size,
            "downloadable": 0 < size <= MAX_RESOURCE_DOWNLOAD_BYTES,
            **preview_meta,
        }
        if size == 0 or size > MAX_RESOURCE_DOWNLOAD_BYTES:
            result["unavailableReason"] = "empty" if size == 0 else "tooLarge"
        elif not is_media and value.get("previewUnavailableReason") == "unsupported":
            result["previewUnavailableReason"] = "unsupported"
        if line:
            result["line"] = line
        return self._attach_inline_ranges(value, result)

    def _phone_thread_detail(self, detail: dict[str, object], *, text_history: bool = False,
                             files: _PageFiles | None = None) -> dict[str, object]:
        """Trim only the phone payload; keep the full detail for bridge logic."""
        files = files or _PageFiles()
        messages = detail.get("messages")
        payload = dict(detail)
        self._ensure_sync_state()
        payload["syncSession"] = self.sync_session
        payload["revision"] = self.sync_revisions.get(str(detail.get("id", "")), 0)
        if detail.get("summaryOnly"):
            # The task list never consumes goals. Do not open a database
            # for every background status change or send goal text to it.
            payload.pop("goal", None)
        else:
            payload["goal"] = files.goal if files.goal is not None else read_thread_goal(str(payload.get("id", "")))
        payload.setdefault("updateMode", "latest")
        payload.setdefault("hasMoreBefore", False)
        wire_limit = MAX_PHONE_DETAIL_MESSAGES * (2 if detail.get("mergedHistory") else 1)
        # Text history is already bounded by message bodies plus its own
        # row/byte limits. Trimming again would lose rows behind its cursor.
        if not (text_history and payload["updateMode"] in ("latest", "older")) and \
                isinstance(messages, list) and len(messages) > wire_limit:
            payload["messages"] = messages[-wire_limit:]
            payload["hasMoreBefore"] = True
        phone_messages = payload.get("messages")
        if isinstance(phone_messages, list):
            sanitized_messages: list[object] = []
            for item in phone_messages:
                if not isinstance(item, dict):
                    sanitized_messages.append(item)
                    continue
                message = dict(item)
                raw_resources = item.get("resources")
                resources: list[dict[str, object]] = []
                text_size = len(str(item.get("text", "")).encode("utf-16-le", errors="surrogatepass")) // 2
                image_count = len(item.get("images", [])) if isinstance(item.get("images"), list) else 0
                if isinstance(raw_resources, list):
                    for value in raw_resources:
                        resource = self._phone_resource(value, str(detail.get("id", "")), files)
                        if resource is None and isinstance(value, dict) and value.get("localPath"):
                            resource = self._attach_inline_ranges(value, {
                                "kind": str(value.get("kind", "file")),
                                "title": str(value.get("title", "附件")),
                                "unavailableReason": "outsideScope" if value.get("kind") == "visualization"
                                else "missing",
                                "downloadable": False,
                            })
                        if resource is not None:
                            ranges = resource.get("inlineRanges")
                            if isinstance(ranges, list):
                                valid = [entry for entry in ranges if isinstance(entry, dict) and
                                         int(entry["start"]) + int(entry["length"]) <= text_size and
                                         (entry["kind"] != "image" or int(entry["imageIndex"]) < image_count)]
                                if valid:
                                    resource["inlineRanges"] = valid
                                else:
                                    resource.pop("inlineRanges", None)
                            if resource.get("kind") == "inlineImage" and not resource.get("inlineRanges"):
                                continue
                            resources.append(resource)
                message["resources"] = resources
                message["renderKey"] = hashlib.sha256(
                    self._message_signature(message).encode("utf-8")).hexdigest()[:16]
                sanitized_messages.append(message)
            payload["messages"] = sanitized_messages
        activities = detail.get("activities")
        if isinstance(activities, list) and len(activities) > MAX_PHONE_ACTIVITIES:
            payload["activities"] = activities[-MAX_PHONE_ACTIVITIES:]
        return payload

    async def _codex_goal_update(self, connection: object, message: dict[str, object],
                                 message_id: str) -> None:
        action = str(message.get("action", ""))
        thread_id = str(message.get("threadId", ""))
        try:
            if not message_id or len(message_id) > 160:
                raise ValueError("缺少有效的目标请求编号")
            signature = hashlib.sha256(json.dumps(message, sort_keys=True).encode()).hexdigest()
            if not hasattr(self, "goal_request_results"):
                self.goal_request_results = {}
            cached = self.goal_request_results.get(message_id)
            if cached:
                if cached[0] != signature:
                    raise ValueError("目标请求编号冲突，请重试")
                await self._send_json(connection, cached[1])
                return
            assert self.codex is not None
            goal = await self.codex.change_goal(
                thread_id, action,
                expected_goal_id=str(message.get("goalId", "")),
                expected_objective=str(message.get("expectedObjective", "")),
                objective=str(message.get("objective", "")),
                token_budget=message.get("tokenBudget"))
            payload = {"type": "codex_goal", "id": message_id,
                       "operation": "codex_goal_update", "threadId": thread_id,
                       "goal": goal, "message": {"pause": "目标已暂停", "resume": "目标已继续",
                                                    "edit": "目标已修改"}[action]}
            self.goal_request_results[message_id] = (signature, payload)
            while len(self.goal_request_results) > 256:
                self.goal_request_results.pop(next(iter(self.goal_request_results)))
            await self._send_json(connection, payload)
            await self._broadcast({**payload, "id": ""})
        except Exception as error:
            await self._send_error(connection, f"目标操作失败：{error}", message_id, "codex_goal_update")

    async def _codex_interrupt(self, connection: websockets.ServerConnection, thread_id: str,
                               turn_id: str, message_id: str) -> None:
        assert self.codex is not None
        try:
            await self.codex.interrupt(thread_id, turn_id)
            await self._send_json(connection, {
                "type": "ack", "id": message_id, "operation": "codex_interrupt",
                "threadId": thread_id, "message": "已请求停止 Codex 任务",
            })
            await self._schedule_codex_refresh()
        except Exception as error:
            await self._send_error(connection, f"停止 Codex 任务失败：{error}", message_id)

    async def _handle_codex_event(self, method: str, params: dict[str, object]) -> None:
        if method == "codex/listReaderRecovered":
            if self.stop_event and self.stop_event.is_set():
                return
            self.codex_snapshot_cache.clear()
            self.event_queue.put(("server", "Bridge 专用 Codex 列表服务已恢复"))
            self._schedule_catalog_refresh()
            await self._schedule_codex_refresh()
            return
        consume = getattr(getattr(self, "codex", None), "consume_native_event", None)
        if consume and consume(method, params) is False:
            if method == "thread/status/changed":
                thread_id = str(params.get("threadId", ""))
                active = self.codex._wire_turns.get(thread_id) or self.codex.native_details.get(
                    thread_id, {}).get("activeTurnId")
                hinted = CodexAppServerClient._event_turn_id(params)
                if active and (not hinted or active == hinted) and thread_id in self.codex.subscribed_threads:
                    self._queue_native_calibration(thread_id, active)
            return
        if method == "codex/approvalsUnavailable":
            await self._broadcast({"type": "codex_approval_unavailable", **params})
            return
        if method == "codex/approvalClosed":
            await self._broadcast({"type": "codex_approval_resolved", **params})
            return
        if method in ("item/commandExecution/requestApproval",
                      "item/fileChange/requestApproval",
                      "item/permissions/requestApproval",
                      "item/tool/requestUserInput"):
            approval_id = str(params.get("approvalId", ""))
            pending = getattr(getattr(self, "codex", None), "approval_requests", {})
            if not approval_id or approval_id not in pending:
                return
            await self._broadcast({
                "type": "codex_approval",
                "approval": normalize_approval(method, params),
            })
            return
        thread_id = str(params.get("threadId", ""))
        if method in ("thread/goal/updated", "thread/goal/cleared") and thread_id:
            goal = params.get("goal")
            durable = read_thread_goal(thread_id)
            normalized = self.codex._normalize_api_goal(
                goal, str(durable.get("goalId") or thread_id), durable) \
                if isinstance(goal, dict) else {"updatedAt": int(time.time() * 1000)}
            await self._broadcast({"type": "codex_goal", "id": "", "threadId": thread_id,
                                   "goal": normalized})
            return
        if method == "turn/completed" and thread_id:
            turn_id = CodexAppServerClient._event_turn_id(params)
            if turn_id:
                terminal_turns = getattr(self, "codex_native_terminal_turns", None)
                if terminal_turns is None:
                    terminal_turns = {}
                    self.codex_native_terminal_turns = terminal_turns
                terminal_turns[thread_id] = turn_id
        if thread_id and (method.startswith("item/") or method in (
                "turn/started", "turn/completed", "turn/diff/updated",
                "turn/plan/updated", "thread/status/changed", "thread/name/updated")):
            self._schedule_native_thread_push(
                thread_id, immediate=method == "turn/completed")
        if method in ("thread/status/changed", "turn/started", "turn/completed",
                      "account/rateLimits/updated"):
            if thread_id:
                self._ensure_sync_state()
                self.sync_revisions[thread_id] = self.sync_revisions.get(thread_id, 0) + 1
                params = {**params, "revision": self.sync_revisions[thread_id],
                          "syncSession": self.sync_session}
            phone_event = method
            if method == "turn/completed":
                params = {**params, "liveTurn": True}
                turn = params.get("turn")
                turn_status = str(turn.get("status", "")) if isinstance(turn, dict) else ""
                if turn_status == "failed":
                    phone_event = "turn/failed"
                elif turn_status == "interrupted":
                    phone_event = "turn/interrupted"
                self._signal_codex_queue_terminal(
                    str(params.get("threadId", "")),
                    "canceled" if turn_status == "interrupted" else
                    ("failed" if turn_status == "failed" else "completed"),
                    CodexAppServerClient._event_turn_id(params))
            elif method == "thread/status/changed":
                raw_status = params.get("status", "")
                status = str(raw_status.get("type", "")) if isinstance(raw_status, dict) else str(raw_status)
                if status.lower() in ("idle", "notloaded", "systemerror", "interrupted"):
                    self._signal_codex_queue_terminal(
                        str(params.get("threadId", "")),
                        "canceled" if status.lower() == "interrupted" else
                        ("failed" if status.lower() == "systemerror" else "completed"))
            await self._broadcast({"type": "codex_event", "event": phone_event, "params": params})
            if method == "turn/completed":
                self._schedule_idle_writer_release()
                thread_id = str(params.get("threadId", ""))
                if thread_id in self.pending_desktop_open:
                    self.pending_desktop_open.discard(thread_id)
                    asyncio.create_task(self._open_completed_codex_thread(thread_id))
                    return
            if method == "account/rateLimits/updated":
                getattr(self.codex, "catalog_cache", {}).pop("account/rateLimits/read", None)
                self._schedule_catalog_refresh()

    def _schedule_idle_writer_release(self) -> None:
        if not getattr(getattr(self, "codex", None), "release_idle_writers", None):
            return
        previous = getattr(self, "codex_writer_release_task", None)
        if previous and not previous.done():
            return
        async def release() -> None:
            # Let final native items and snapshots settle before the idle-only
            # handoff. No UI navigation is performed by synchronization.
            for _ in range(30):
                await asyncio.sleep(0.5)
                try:
                    if await self.codex.release_idle_writers():
                        return
                except Exception:
                    # Leave ownership intact on uncertainty; never force it.
                    return
        self.codex_writer_release_task = asyncio.create_task(release())

    def _schedule_native_thread_push(self, thread_id: str,
                                     immediate: bool = False) -> None:
        """Coalesce high-frequency native deltas into small task updates."""
        if not thread_id:
            return
        debounce = getattr(self, "codex_native_debounce", None)
        if debounce is None:
            debounce = {}
            self.codex_native_debounce = debounce
        previous = debounce.pop(thread_id, None)
        if previous is not None and not immediate:
            debounce[thread_id] = previous
            return
        if previous is not None:
            previous.cancel()
        loop = asyncio.get_running_loop()
        delay = 0.0 if immediate else 0.08
        debounce[thread_id] = loop.call_later(
            delay, lambda: asyncio.create_task(
                self._publish_native_thread_change(thread_id)))

    async def _publish_native_thread_change(self, thread_id: str) -> None:
        self.codex_native_debounce.pop(thread_id, None)
        if getattr(self, "codex", None) is None:
            return
        locks = getattr(self, "codex_native_push_locks", None)
        if locks is None:
            locks = {}
            self.codex_native_push_locks = locks
        lock = locks.setdefault(thread_id, asyncio.Lock())
        async with lock:
            try:
                cached = getattr(self.codex, "cached_native_detail", lambda _id: None)(thread_id)
                detail = cached if cached is not None else await self.codex.native_thread_detail(thread_id)
            except Exception:
                # The durable history observer covers process reconnects and
                # turns owned by Codex Desktop.
                await self._publish_rollout_change(thread_id)
                return
            await self._publish_rollout_detail(thread_id, detail, source="app-server")
            if cached is not None and str(detail.get("status", "active")) != "active":
                self._queue_native_calibration(thread_id)

    def _queue_native_calibration(self, thread_id: str, expected: str = "") -> None:
        client = self.codex

        async def calibrate() -> None:
            if expected:
                # Normally a definitive turn/completed follows the hint in
                # the same batch. Avoid a read if that notification arrived.
                await asyncio.sleep(0.08)
                active = client._wire_turns.get(thread_id) or client.native_details.get(
                    thread_id, {}).get("activeTurnId")
                if active != expected or thread_id not in client.subscribed_threads:
                    return
            if self.codex is not client:
                return
            final = await client.native_thread_detail(thread_id)
            if self.codex is client:
                await self._publish_rollout_detail(thread_id, final, source="app-server")

        self._queue_read(self, f"native-final-{thread_id}", calibrate)

    async def _open_completed_codex_thread(self, thread_id: str) -> None:
        # Release only this Thread's writer. Keep Starly's single App Server
        # process alive so other tasks, model discovery and phone subscriptions
        # retain one stable event source.
        if self.codex_refresh_task and not self.codex_refresh_task.done():
            self.codex_refresh_task.cancel()
            await asyncio.gather(self.codex_refresh_task, return_exceptions=True)
        self.codex_refresh_task = None
        if self.codex:
            await self.codex.release_thread(thread_id)
        await asyncio.sleep(0.2)
        opened = await asyncio.to_thread(open_codex_thread, thread_id)
        await self._broadcast({
            "type": "codex_event",
            "event": "desktop/opened" if opened else "desktop/openFailed",
            "params": {"threadId": thread_id},
        })
        await asyncio.sleep(0.2)
        await self._schedule_codex_refresh()

    async def _schedule_codex_refresh(self) -> None:
        if self.codex_refresh_task and not self.codex_refresh_task.done():
            return
        self.codex_refresh_task = asyncio.create_task(self._delayed_codex_refresh())

    async def _delayed_codex_refresh(self) -> None:
        await asyncio.sleep(0.45)
        if not self.codex or not self.connections:
            return
        snapshot = await self._read_codex_snapshot(False, refresh=True)
        await self._broadcast({"type": "codex_snapshot", "syncProtocol": 2, "readLanes": 1, "codexMetrics": True,
                               "codexPrediction": True, "nativeSettings": 1, **snapshot})
        if bool(snapshot.get("available", False)):
            await self._broadcast({
                "type": "codex_event",
                "event": "codex/refreshReady",
                "params": {},
            })

    async def _broadcast(self, message: dict[str, object]) -> None:
        self._ensure_sync_state()
        detail = message.get("thread")
        if (message.get("type") == "codex_thread" and isinstance(detail, dict) and
                detail.get("updateMode") == "delta" and detail.get("id") and
                (detail.get("messages") or detail.get("activities"))):
            message = {**message, "thread": self.thread_replay.append(str(detail["id"]), detail)}
        connections = getattr(self, "connections", set())
        if not connections:
            return
        # Thread events are encoded by BroadcastStream after per-peer projection.
        raw = None
        if (message.get("type") not in ("codex_thread", "codex_task_delta", "codex_event")
                and any(not isinstance(peer, GatewayRelayConnection) for peer in connections)):
            raw = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
        async def send_one(connection: websockets.ServerConnection) -> None:
            try:
                if connection not in self.connections:
                    return
                if message.get("type") == "codex_native_questions" and not self._question_peer(connection):
                    return
                outgoing = message
                watches = getattr(self, "connection_watches", {})
                if message.get("type") == "codex_thread" and connection in watches:
                    detail = message.get("thread", {})
                    if isinstance(detail, dict) and watches[connection] != detail.get("id"):
                        outgoing = {"type": "codex_task_delta", "thread": {
                            key: detail[key] for key in ("id", "title", "preview", "cwd", "status",
                            "archived", "updatedAt", "revision", "syncSession", "activeTurnId",
                            "statusSource", "statusObservedAt", "statusEvent") if key in detail}}
                        outgoing["thread"]["updateMode"] = "summary"
                if (outgoing is message and connection in self.live_text_connections and
                        message.get("type") == "codex_thread"):
                    outgoing = self._compress_live_text(connection, message)
                if connection in self.inline_frame_connections and outgoing.get("type") == "codex_thread":
                    outgoing = {**outgoing, "thread": self.inline_frames.project(outgoing["thread"], self.config.token)}
                self._log_wire("电脑→手机", connection, outgoing)
                if outgoing.get("type") in ("codex_thread", "codex_task_delta", "codex_event"):
                    stream = self.sync_streams.get(connection)
                    if stream is None:
                        stream = BroadcastStream()
                        self.sync_streams[connection] = stream
                    await stream.send(connection, outgoing)
                else:
                    await asyncio.wait_for(send_packet(
                        connection, outgoing, encoded=raw if outgoing is message else None), timeout=2)
            except (websockets.ConnectionClosed, asyncio.TimeoutError, OSError, RuntimeError):
                # GatewayRelayConnection is a logical per-phone route and can
                # survive the underlying public socket reconnect.  Real LAN
                # sockets, however, must be removed once their send fails.
                if connection in self.connections and not isinstance(connection, GatewayRelayConnection):
                    self.connections.discard(connection)
                    self.sync_streams.pop(connection, None)
                    self.live_text_connections.discard(connection)
                    self.inline_frame_connections.discard(connection)
                    self.live_text_cache.pop(connection, None)
                    # Do not leave a healthy-looking socket that still responds
                    # to reads but will never receive another push. The handler's
                    # finally block owns the remaining per-phone cleanup.
                    if callable(getattr(connection, "close", None)) and not isinstance(
                            getattr(connection, "close_code", None), int):
                        task = asyncio.create_task(self._close_failed_lan_push(connection))
                        self.lan_close_tasks.add(task)
                        task.add_done_callback(self.lan_close_tasks.discard)
        await asyncio.gather(*(send_one(connection) for connection in list(connections)))

    @staticmethod
    async def _close_failed_lan_push(connection: websockets.ServerConnection) -> None:
        try:
            await asyncio.wait_for(connection.close(code=1011, reason="push interrupted"), timeout=2)
        except (websockets.ConnectionClosed, asyncio.TimeoutError, OSError, RuntimeError):
            transport = getattr(connection, "transport", None)
            if transport is not None:
                transport.abort()

    def _compress_live_text(self, connection: object,
                            message: dict[str, object]) -> dict[str, object]:
        detail = message.get("thread")
        if not isinstance(detail, dict) or detail.get("updateMode") != "delta":
            return message
        thread_id = str(detail.get("id", ""))
        if not thread_id or self.connection_watches.get(connection) != thread_id:
            return message
        messages = detail.get("messages")
        if not isinstance(messages, list):
            return message
        cache = self.live_text_cache.setdefault(connection, {})
        changed = False
        result = []
        for value in messages:
            if not isinstance(value, dict) or value.get("role") != "assistant":
                result.append(value)
                continue
            item_id = str(value.get("id", ""))
            text = value.get("text")
            if not item_id or not isinstance(text, str):
                result.append(value)
                continue
            key = f"{thread_id}\0{item_id}"
            previous, previous_key = cache.get(key, ("", ""))
            if len(text) <= 65536:
                if len(cache) >= 64 and key not in cache:
                    cache.pop(next(iter(cache)))
                cache[key] = (text, str(value.get("renderKey") or ""))
            else:
                cache.pop(key, None)
            if 256 <= len(previous) < len(text) <= 65536 and text.startswith(previous):
                copied = dict(value)
                copied["text"] = ""
                copied["textAppend"] = text[len(previous):]
                copied["textBaseLength"] = len(previous.encode("utf-16-le", "surrogatepass")) // 2
                copied["textBaseTail"] = previous[-24:]
                if previous_key:
                    copied["textBaseRenderKey"] = previous_key
                result.append(copied)
                changed = True
            else:
                result.append(value)
        if not changed:
            return message
        return {**message, "thread": {**detail, "messages": result}}

    async def _send_json(self, connection: websockets.ServerConnection,
                         message: dict[str, object]) -> None:
        started = time.monotonic()
        if message.get("type") != "codex_file_ack":
            self._log_wire("电脑→手机", connection, message)
        size = await send_packet(connection, message, measure=True)
        self._record_sync_timing(f"{message.get('type', 'message')}/send",
                                 time.monotonic() - started, size)

    def _paired_private_connection(self, connection: object) -> bool:
        if isinstance(connection, GatewayRelayConnection):
            peer = connection.target_device_id
            verified = self.config.gateway_verified_peer_keys.get(peer, "")
            return bool(verified and self.config.gateway_peer_public_keys.get(peer) == verified and
                        self.gateway_connections.get(peer) is connection and
                        peer not in self.config.revoked_phone_ids and
                        getattr(getattr(connection.client, "crypto", None), "private_key", None))
        peer = getattr(self, "lan_phone_connections", {}).get(connection, "")
        return bool(peer and peer not in self.config.revoked_phone_ids and connection in self.connections)

    async def _native_settings_request(self, connection: object, packet: dict) -> None:
        thread, request_id, expiry = packet.get("threadId"), packet.get("id"), packet.get("expiresAt")
        if (not isinstance(thread, str) or not THREAD_ID_PATTERN.fullmatch(thread) or
                not isinstance(request_id, str) or not 0 < len(request_id) <= 160):
            return

        def watching() -> bool:
            return self.connection_watches.get(connection) == thread and self._question_peer(connection)

        def authorized() -> bool:
            return (watching() and self._native_continue_is_fresh(expiry) and
                    packet.get("syncSession") == self.sync_session and not self.codex_queue.load_error)

        def local_queue() -> tuple:
            return tuple(item.queue_id for item in self.codex_queue.items
                         if item.thread_id == thread and item.state not in TERMINAL_STATES and
                         item.state != "running")

        async def send(result: dict) -> None:
            if watching():
                await self._send_json(connection, {
                    "type": "codex_native_settings", "operation": packet["type"],
                    "threadId": thread, "id": request_id, "syncSession": self.sync_session, **result,
                })

        if not authorized():
            if self._paired_private_connection(connection):
                await self._send_error(connection, "任务或连接已变化，请重新打开原生设置",
                                       request_id, packet["type"])
            return

        async def execute() -> dict:
            if packet["type"] in (GET_QUEUED, APPLY_QUEUED):
                result = await self.native_settings.execute_queued(connection, packet, authorized, self.codex_queue)
                if result.get("applied"):
                    item = self.codex_queue.get(result["queueId"])
                    if item:
                        await self._broadcast_codex_queue_thread("settings_changed", item)
                return result
            lock = self.codex_native_queue_locks.setdefault(thread, asyncio.Lock())
            result = await self.native_settings.execute(connection, packet, lock, authorized, local_queue)
            if result.get("applied") is True and getattr(self, "telemetry", None) is not None:
                self.telemetry.settings_applied(thread, result)
            return result

        if not self.native_settings.start(connection, execute, send):
            await send({"error": "正在处理设置，请稍后刷新核对"})

    async def _request_codex_prediction(self, connection: object, request_id: str, message: dict) -> None:
        def trace(detail: str) -> None:
            events = getattr(self, "event_queue", None)
            if events is not None:
                events.put(("server", f"智能预测 {detail}"))

        thread, turn, expiry = message.get("threadId"), message.get("turnId"), message.get("expiresAt")
        if (not 0 < len(request_id) <= 160 or not isinstance(thread, str) or not THREAD_ID_PATTERN.fullmatch(thread)
                or not isinstance(turn, str) or not 0 < len(turn) <= 160 or not isinstance(expiry, int)
                or not 0 < expiry - int(time.time() * 1000) <= 45000):
            trace("result=invalid_or_expired")
            return

        def authorized() -> bool:
            return (int(time.time() * 1000) < expiry and self.connection_watches.get(connection) == thread
                    and self._paired_private_connection(connection))

        def current() -> bool:
            return authorized() and (self.codex_queue is None or thread not in self.codex_queue.threads_with_pending())

        async def send(text: str, status: str, mode: str) -> None:
            if authorized() and (not text or current()):
                await self._send_json(connection, {"type": "codex_prediction", "id": request_id,
                                                   "threadId": thread, "turnId": turn, "text": text,
                                                   "status": status, "mode": mode})

        if not authorized():
            trace("result=not_watched_or_unpaired")
            return
        status = (self.predictions.submit(connection, thread, turn, current, send, trace, request_id)
                  if current() else "queued")
        if status not in ("accepted", "replay"):
            trace(f"result={status}")
            await send("", status, "check")

    async def _handle_deepseek(self, connection: object, message: dict) -> None:
        def permitted() -> bool:
            return self._paired_private_connection(connection)

        async def send(payload: dict) -> None:
            # Checked for every stream frame, so revocation cannot leave a live reader behind.
            if not permitted():
                self.deepseek.detach(connection)
                return
            # No DSH text, titles, authorization material, or per-delta chatter in the production log.
            await send_packet(connection, payload)

        service = getattr(self, "deepseek", None)
        if service is None or not permitted():
            await send_packet(connection, {"type": "dsh_error", "id": str(message.get("id", ""))[:120],
                                           "code": "pairing-required", "operation": message.get("type")})
            return
        await service.handle(connection, message, send)

    def _log_wire(self, direction: str, connection: object, payload: object) -> None:
        """Send a readable, secret-safe wire record to the desktop log UI."""
        peer = "未知设备"
        try:
            remote = getattr(connection, "remote_address", None)
            if remote:
                peer = str(remote[0]) if isinstance(remote, tuple) else str(remote)
        except (AttributeError, IndexError, TypeError):
            pass
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except (TypeError, ValueError, RecursionError):
                payload = {"type": "invalid_json", "length": len(payload)}
        try:
            safe_payload = self._wire_log_summary(payload)
            detail = json.dumps(safe_payload, ensure_ascii=False, separators=(",", ":")) \
                if not isinstance(safe_payload, str) else safe_payload
        except (TypeError, ValueError, RecursionError):
            detail = '{"type":"unserializable"}'
        self.event_queue.put(("wire", f"{direction} [{peer}] {detail}"))

    @classmethod
    def _wire_log_summary(cls, payload: object) -> object:
        """Summarize hot paths *before* walking or re-encoding the wire body."""
        if not isinstance(payload, dict) or payload.get("type") not in (
                "codex_snapshot", "codex_queue_snapshot", "codex_thread", "codex_task_delta",
                "codex_event", "codex_catalog", "codex_thread_request", "codex_watch",
                "codex_snapshot_request", "codex_metrics_request", "codex_queue_snapshot_request",
                "codex_queue_receipt_request", "codex_queue_receipt"):
            return cls._safe_log_value(payload)

        def fields(source: dict, names: tuple[str, ...]) -> dict:
            result = {}
            for name in names:
                value = source.get(name)
                if isinstance(value, int) or (isinstance(value, str) and len(value) <= 160):
                    result[name] = value
            return result

        summary = fields(payload, (
            "type", "id", "threadId", "event", "syncProtocol", "available", "listSource", "queueRevision",
            "approvalsAvailable", "approvalRevision", "revision", "seq", "code", "catalogSequence",
            "quotaUpdated", "modelsUpdated", "includeArchived", "historyMode", "limit", "queueSettings",
            "acceptInlineFrames", "afterContentSequence", "contentSequence"))
        if payload.get("beforeMessageId"):
            summary["historyPage"] = True
        if payload.get("error"):
            summary["hasError"] = True
        for key in ("threads", "workspaces", "projects", "items", "approvals", "models"):
            if isinstance(payload.get(key), list):
                summary[key + "Count"] = len(payload[key])
        thread = payload.get("thread")
        if isinstance(thread, dict):
            info = fields(thread, ("id", "status", "updateMode", "hasMore", "revision"))
            for key in ("messages", "activities"):
                if isinstance(thread.get(key), list):
                    info[key + "Count"] = len(thread[key])
            summary["thread"] = info
        return cls._safe_log_value(summary)

    @classmethod
    def _safe_log_value(cls, value: object, key: str = "") -> object:
        key_lower = key.lower()
        if key_lower in ("token", "ticket", "authorization", "pairingtoken",
                          "devicecredential", "secret", "sessiontoken", "sdp", "candidate", "credential", "username",
                          "text", "textappend", "textbasetail", "imagedata", "objective", "expectedobjective", "preview",
                          "messages", "activities", "images", "resources", "content",
                          "data", "localpath", "rolloutpath", "rollouthash", "rolloutoffset", "url",
                          "command", "cwd", "path", "title", "name", "message", "reason", "phonedisplayname",
                          "detail", "details", "permissions", "permissionssummary", "requestedpermissions",
                          "answers", "question", "questions", "label", "description"):
            return "[已隐藏]"
        if isinstance(value, dict):
            return {str(item_key): cls._safe_log_value(item_value, str(item_key))
                    for item_key, item_value in value.items()}
        if isinstance(value, list):
            return [cls._safe_log_value(item, key) for item in value]
        if isinstance(value, str) and value.startswith("data:image/"):
            return f"[图片数据已省略，长度={len(value)}]"
        return value

    async def _send_error(
        self,
        connection: websockets.ServerConnection,
        message: str,
        message_id: str = "",
        operation: str = "",
    ) -> None:
        payload = {"type": "error", "id": message_id, "message": message}
        if operation:
            payload["operation"] = operation
        await self._send_json(connection, payload)

    @staticmethod
    def _interactive_request_is_fresh(message: dict[str, object]) -> bool:
        # Old clients didn't send an expiry; keep those clients compatible.
        # New clients use a short window to prevent an offline approval or
        # answer from being executed long after its user-facing timeout.
        try:
            expires_at = int(message.get("expiresAt", 0) or 0)
        except (TypeError, ValueError):
            return False
        if expires_at == 0:
            return True
        remaining = expires_at - int(time.time() * 1000)
        return 0 < remaining <= 20000

    @staticmethod
    def _is_allowed_address(value: str) -> bool:
        try:
            address = ipaddress.ip_address(value)
            return address.is_private or address.is_loopback or address.is_link_local
        except ValueError:
            return False


def get_lan_ip() -> str:
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("8.8.8.8", 80))
        return str(probe.getsockname()[0])
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"
    finally:
        probe.close()


def create_tray_image() -> Image.Image:
    return render_bridge_icon(64)


def paired_device_rows(lan_devices: set[str], gateway_devices: dict[str, dict[str, object]],
                       phone_display_names: dict[str, str] | None = None,
                       reported_phone_names: dict[str, str] | None = None,
                       ) -> list[tuple[str, str, str]]:
    rows = []
    local_names = phone_display_names or {}
    reported_names = reported_phone_names or {}
    for device_id in sorted(set(lan_devices) | set(gateway_devices)):
        device = gateway_devices.get(device_id, {})
        display_name = (local_names.get(device_id) or reported_names.get(device_id) or
                        str(device.get("displayName", "")).strip() or device_id)
        states: list[str] = []
        if device_id in lan_devices:
            states.append("局域网在线")
        if device_id in gateway_devices:
            states.append("公网在线" if bool(device.get("online", False))
                          else "公网已配对（离线）")
            if "identityVerified" in device:
                states.append("身份已核验" if bool(device["identityVerified"]) else "身份待核验")
        rows.append((device_id, display_name, " · ".join(states)))
    return rows


def format_paired_devices(lan_devices: set[str],
                          gateway_devices: dict[str, dict[str, object]],
                          phone_display_names: dict[str, str] | None = None,
                          reported_phone_names: dict[str, str] | None = None) -> str:
    """Render paired phones without confusing Gateway pairing with LAN sockets."""
    rows = paired_device_rows(lan_devices, gateway_devices, phone_display_names, reported_phone_names)
    if not rows:
        return "暂无已配对手机"
    online = lan_devices | {key for key, device in gateway_devices.items() if device.get("online")}
    lines = [f"已配对 {len(rows)} 部手机 · 在线 {len(online)} 部"]
    lines.extend(f"• {name} · {state}" for _, name, state in rows)
    return "\n".join(lines)


class BridgeApp:
    def __init__(self) -> None:
        if bridge_migration.packaged():
            bridge_migration.verify_launch(sys.modules[__name__])
        self.config = BridgeConfig.load()
        if not is_port_available(self.config.port):
            if bridge_migration.packaged():
                raise OSError("原局域网端口被占用，未更改端口")
            self.config.port = find_available_port(self.config.port)
            self.config.save()
        self.events: queue.Queue[tuple[str, str]] = queue.Queue()
        self.server = BridgeServer(self.config, self.events)
        if bridge_migration.packaged():
            bridge_migration.verify_launch(sys.modules[__name__])
        self.last_server_health_check = 0.0
        self.root = tk.Tk()
        self.root.title(APP_TITLE)
        if bridge_migration.packaged():
            engine = "Rust 核心" if bridge_migration.runtime.core is not None else "兼容模式"
            self.root.title(APP_TITLE + " · " + engine)
        self.window_icons = [ImageTk.PhotoImage(render_bridge_icon(size), master=self.root)
                             for size in (16, 32, 48)]
        self.root.iconphoto(True, *self.window_icons)
        self.root.geometry("540x860")
        self.root.minsize(500, 720)
        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)
        self.status_var = tk.StringVar(value="正在启动…")
        self.native_questions_var = tk.BooleanVar(value=self.config.native_questions_enabled)
        self.question_status_var = tk.StringVar(value=self.server.question_status())
        self.performance_var = tk.StringVar(value="Bridge 性能采样中…")
        self.address_var = tk.StringVar()
        self.pairing_code_var = tk.StringVar()
        self.public_pairing_code_var = tk.StringVar(value="点击下方按钮生成")
        self.public_pairing_expiry_var = tk.StringVar(value="一次性配对码有效期 2 分钟")
        self.gateway_config_var = tk.StringVar(value=self._gateway_config_summary())
        self.paired_devices_var = tk.StringVar(value="暂无已配对手机")
        self.connected_devices: set[str] = set()
        self.gateway_devices: dict[str, dict[str, object]] = {}
        self.gateway_online = False
        self.removing_phone_id = ""
        self.lan_pairing_collapsed = False
        self.public_pairing_collapsed = False
        self.qr_collapsed = True
        self.log_collapsed = False
        self.log_text: tk.Text
        self.qr_photo: ImageTk.PhotoImage | None = None
        self.public_qr_photo: ImageTk.PhotoImage | None = None
        self.gateway_settings_window: tk.Toplevel | None = None
        self.tray: pystray.Icon | None = None
        self._build_ui()
        self._apply_autostart_preference()
        self._refresh_pairing_view()
        self.server.start()
        self._start_tray()
        self.root.after(120, self._poll_events)

    def run(self) -> None:
        self.root.mainloop()

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=20)
        outer.pack(fill=tk.BOTH, expand=True)
        ttk.Label(outer, text="Starly 电脑端", font=("Microsoft YaHei UI", 22, "bold")).pack(anchor=tk.W)
        ttk.Label(outer, text="手机说话，文字出现在电脑当前输入框", foreground="#667085").pack(anchor=tk.W, pady=(4, 14))
        status = ttk.Frame(outer, padding=12)
        status.pack(fill=tk.X, pady=(0, 14))
        ttk.Label(status, textvariable=self.status_var, font=("Microsoft YaHei UI", 10, "bold")).pack(anchor=tk.W)
        services = ttk.Frame(status)
        services.pack(fill=tk.X, pady=(7, 0))
        ttk.Checkbutton(services, text="Codex 桌面提问监听", variable=self.native_questions_var,
                        command=self._toggle_native_questions).pack(side=tk.LEFT)
        ttk.Label(services, textvariable=self.question_status_var, foreground="#475467").pack(side=tk.LEFT, padx=8)
        ttk.Button(services, text="手机优先…", command=self._configure_phone_questions).pack(side=tk.RIGHT)
        ttk.Button(services, text="DeepSeek 接入…", command=self._configure_deepseek).pack(side=tk.RIGHT, padx=3)
        qr_frame = ttk.LabelFrame(outer, text="局域网自动配对", padding=14)
        qr_frame.pack(fill=tk.X)
        qr_header = ttk.Frame(qr_frame)
        qr_header.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(qr_header, text="手机会自动发现本机，请输入下方 6 位码").pack(side=tk.LEFT)
        self.lan_pairing_toggle_button = ttk.Button(
            qr_header, text="收起", command=self.toggle_lan_pairing, width=8)
        self.lan_pairing_toggle_button.pack(side=tk.RIGHT)
        self.lan_pairing_body = ttk.Frame(qr_frame)
        self.lan_pairing_body.pack(fill=tk.X)
        ttk.Label(
            self.lan_pairing_body,
            textvariable=self.pairing_code_var,
            font=("Consolas", 34, "bold"),
            foreground="#175CD3",
        ).pack(pady=(3, 2))
        ttk.Label(self.lan_pairing_body, textvariable=self.address_var, foreground="#475467").pack()
        ttk.Button(
            self.lan_pairing_body, text="换一个六位配对码",
            command=self.regenerate_pairing_code).pack(pady=(10, 2))
        self.qr_toggle_button = ttk.Button(
            self.lan_pairing_body, text="展开二维码和密钥选项", command=self.toggle_qr)
        self.qr_toggle_button.pack(pady=(6, 0))
        self.qr_body = ttk.Frame(self.lan_pairing_body)
        self.qr_label = ttk.Label(self.qr_body)
        self.qr_label.pack(pady=(10, 8))
        button_row = ttk.Frame(self.qr_body)
        button_row.pack(fill=tk.X, pady=(12, 0))
        ttk.Button(button_row, text="复制配对信息", command=self.copy_pairing).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 6))
        ttk.Button(button_row, text="更换长期密钥", command=self.regenerate_token).pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(6, 0))
        public_frame = ttk.LabelFrame(outer, text="公网安全配对", padding=12)
        public_frame.pack(fill=tk.X, pady=(10, 0))
        public_header = ttk.Frame(public_frame)
        public_header.pack(fill=tk.X, pady=(0, 7))
        ttk.Label(public_header, text="手机扫码或输入 8 位短码，电脑端确认后才会授权",
                  foreground="#475467").pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.public_pairing_toggle_button = ttk.Button(
            public_header, text="收起", command=self.toggle_public_pairing, width=8)
        self.public_pairing_toggle_button.pack(side=tk.RIGHT, padx=(8, 0))
        self.public_pairing_body = ttk.Frame(public_frame)
        self.public_pairing_body.pack(fill=tk.X)
        gateway_header = ttk.Frame(self.public_pairing_body)
        gateway_header.pack(fill=tk.X, pady=(0, 7))
        ttk.Label(gateway_header, textvariable=self.gateway_config_var,
                  foreground="#175CD3", wraplength=330).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(gateway_header, text="配置服务器",
                   command=self._open_gateway_settings).pack(side=tk.RIGHT, padx=(8, 0))
        public_row = ttk.Frame(self.public_pairing_body)
        public_row.pack(fill=tk.X, pady=(8, 0))
        self.public_qr_label = ttk.Label(public_row)
        self.public_qr_label.pack(side=tk.LEFT, padx=(0, 12))
        public_info = ttk.Frame(public_row)
        public_info.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ttk.Label(public_info, textvariable=self.public_pairing_code_var,
                  font=("Consolas", 21, "bold"), foreground="#175CD3").pack(anchor=tk.W)
        ttk.Label(public_info, textvariable=self.public_pairing_expiry_var,
                  foreground="#667085", wraplength=250).pack(anchor=tk.W, pady=(3, 8))
        ttk.Button(public_info, text="生成公网配对码",
                   command=self.server.create_public_pairing).pack(anchor=tk.W)
        paired_frame = ttk.LabelFrame(outer, text="已配对手机", padding=12)
        paired_frame.pack(fill=tk.X, pady=(10, 0))
        paired_header = ttk.Frame(paired_frame)
        paired_header.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(paired_header, textvariable=self.paired_devices_var,
                  foreground="#175CD3").pack(side=tk.LEFT)
        self.remove_phone_button = ttk.Button(paired_header, text="移除配对",
                                              command=self._remove_selected_phone, state="disabled")
        self.remove_phone_button.pack(side=tk.RIGHT)
        self.rename_phone_button = ttk.Button(paired_header, text="重命名",
                                              command=self._rename_selected_phone, state="disabled")
        self.rename_phone_button.pack(side=tk.RIGHT, padx=(0, 6))
        paired_list = ttk.Frame(paired_frame)
        paired_list.pack(fill=tk.X)
        self.paired_devices_tree = ttk.Treeview(paired_list, columns=("phone", "state"),
                                               show="headings", height=4, selectmode="browse")
        self.paired_devices_tree.heading("phone", text="手机")
        self.paired_devices_tree.heading("state", text="状态")
        self.paired_devices_tree.column("phone", width=190, minwidth=90)
        self.paired_devices_tree.column("state", width=235, minwidth=120)
        paired_scroll = ttk.Scrollbar(paired_list, orient=tk.VERTICAL, command=self.paired_devices_tree.yview)
        self.paired_devices_tree.configure(yscrollcommand=paired_scroll.set)
        paired_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.paired_devices_tree.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.paired_devices_tree.bind("<<TreeviewSelect>>", self._update_paired_phone_buttons)
        options = ttk.Frame(outer)
        options.pack(fill=tk.X, pady=14)
        ttk.Button(options, text="最小化到托盘", command=self.hide_to_tray).pack(side=tk.LEFT)
        ttk.Button(options, text="设置开机启动", command=self.enable_autostart).pack(side=tk.LEFT, padx=8)
        ttk.Button(options, text="取消开机启动", command=self.disable_autostart).pack(side=tk.LEFT)
        log_frame = ttk.LabelFrame(outer, text="运行记录", padding=10)
        log_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 8))
        log_header = ttk.Frame(log_frame)
        log_header.pack(fill=tk.X, pady=(0, 6))
        self.log_toggle_button = ttk.Button(log_header, text="收起日志", command=self.toggle_log)
        self.log_toggle_button.pack(side=tk.RIGHT)
        ttk.Button(log_header, text="打开日志位置", command=self.open_log_location).pack(
            side=tk.RIGHT, padx=(0, 8))
        ttk.Label(log_header, textvariable=self.performance_var, foreground="#536078").pack(side=tk.LEFT)
        self.log_body = ttk.Frame(log_frame)
        self.log_body.pack(fill=tk.BOTH, expand=True)
        self.log_text = tk.Text(self.log_body, height=8, state=tk.DISABLED, wrap=tk.WORD,
                                relief=tk.FLAT, background="#F2F4F7")
        log_scrollbar = ttk.Scrollbar(self.log_body, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scrollbar.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self._load_existing_log()
        ttk.Label(
            outer,
            text="使用时先最小化本窗口，再点击电脑上的目标输入框。为安全起见，仅接受局域网设备和正确配对密钥。",
            foreground="#667085",
            wraplength=460,
        ).pack(anchor=tk.W)

    def _toggle_native_questions(self) -> None:
        enabled = self.native_questions_var.get()
        try:
            self.config.set_native_questions_enabled(enabled)
        except Exception:
            self.native_questions_var.set(self.config.native_questions_enabled)
            messagebox.showerror("桌面提问监听", "无法保存设置，已保留原来的监听状态。请检查配置文件权限。",
                                 parent=self.root)
            return
        self.server.apply_question_preference()
        self.question_status_var.set(self.server.question_status())
        self._append_log("Codex 桌面提问监听已开启" if enabled else "Codex 桌面提问监听已关闭")

    def _configure_phone_questions(self) -> None:
        path = phone_question_setup.hook_file()
        action = messagebox.askyesnocancel("Codex 手机优先提问",
            "普通提问优先发给已配对且在线的手机。由首台确认收到的设备设置等待时长（默认 2 分钟）。\n"
            "手机可延长或转到电脑。始终等待仅在保持连接时有效。离线、审批和敏感问题由电脑处理。\n\n"
            f"仅配置 request_user_input_async，先备份再更新：\n{path}\n\n"
            "是：安装或更新 Starly 提问扩展\n否：移除该扩展\n取消：保持不变",
            parent=self.root, default=messagebox.CANCEL)
        if action is None:
            return
        try:
            helper = phone_question_setup.bundled_helper()
            phone_question_setup.configure(path, helper, action)
        except (OSError, ValueError, RecursionError):
            messagebox.showerror("手机优先提问", "无法更新，请检查 hooks.json 格式、目录权限及同目录的 "
                                 "StarlyQuestion.exe。原有配置已保留。", parent=self.root)
            return
        text = ("已配置。请在 Codex 的 /hooks 中核对并信任下面的扩展，再用新会话测试。"
                "请保持「Codex 桌面提问监听」开启。\n\n" + str(helper)
                if action else "已移除 Starly 提问扩展。已加载的会话可能仍保留原配置。")
        messagebox.showinfo("手机优先提问", text, parent=self.root)

    def _configure_deepseek(self) -> None:
        loop = self.server.loop
        service = getattr(self.server, "deepseek", None)
        if loop is None or service is None or not loop.is_running():
            messagebox.showinfo("DeepSeek 接入", "请等待 PC Bridge 服务启动。", parent=self.root)
            return
        value = simpledialog.askstring(
            "DeepSeek Harness", "粘贴当前 dsh web 启动终端打印的完整本机链接。\n"
            "授权后，已配对设备可查看和继续现有 DeepSeek 会话。\n"
            "链接只用于本次本机鉴权；不会保存、写入日志或发送给设备。\n"
            "输入「断开」可撤销本次 Bridge 接入。", show="●", parent=self.root)
        if value is None or not value.strip():
            return
        disconnect = value.strip() == "断开"
        future = asyncio.run_coroutine_threadsafe(service.close() if disconnect else service.authorize(value), loop)

        def report() -> None:
            if not future.done():
                self.root.after(120, report)
                return
            try:
                future.result()
                text = "已断开 DeepSeek Harness。" if disconnect else "已接入 DeepSeek Harness，可以从 Starly 刷新会话。"
                messagebox.showinfo("DeepSeek 接入", text, parent=self.root)
            except HarnessError as exc:
                label = {"invalid-local-link": "请粘贴带授权参数的本机 dsh web 启动链接。",
                         "authorization-required": "授权已失效，请使用当前启动终端的链接。",
                         "harness-offline": "无法连接本机 Harness，请确认 dsh web 正在运行。"}
                messagebox.showerror("DeepSeek 接入", label.get(exc.code, "Harness 接口版本不兼容或连接失败。"),
                                     parent=self.root)
            except Exception:
                messagebox.showerror("DeepSeek 接入", "连接失败。请核对本机 Harness 是否运行。", parent=self.root)

        self.root.after(120, report)

    def _gateway_config_summary(self) -> str:
        if not self.config.gateway_enabled:
            return "尚未配置公网服务器"
        credential_state = ("设备凭据已保护" if self.config.gateway_device_credential
                            else "等待首次安全登记")
        return f"{self.config.gateway_url} · {credential_state}"

    def _open_gateway_settings(self) -> None:
        existing = self.gateway_settings_window
        if existing is not None and existing.winfo_exists():
            existing.deiconify()
            existing.lift()
            existing.focus_force()
            return
        dialog = tk.Toplevel(self.root)
        self.gateway_settings_window = dialog
        dialog.title("公网服务器设置")
        dialog.geometry("570x390")
        dialog.minsize(530, 360)
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)

        body = ttk.Frame(dialog, padding=20)
        body.pack(fill=tk.BOTH, expand=True)
        ttk.Label(body, text="连接自建 Starly Gateway",
                  font=("Microsoft YaHei UI", 16, "bold")).grid(
                      row=0, column=0, columnspan=2, sticky=tk.W, pady=(0, 6))
        ttk.Label(
            body,
            text="公网只允许 WSS。Pairing ID 和首次接入 Token 位于服务器的 "
                 "/root/starly-gateway-credentials.txt。",
            foreground="#667085", wraplength=510,
        ).grid(row=1, column=0, columnspan=2, sticky=tk.W, pady=(0, 16))

        url_var = tk.StringVar(master=dialog, value=self.config.gateway_url)
        pairing_var = tk.StringVar(master=dialog, value=self.config.gateway_pairing_id)
        token_var = tk.StringVar(master=dialog, value="")
        ttk.Label(body, text="服务器地址").grid(row=2, column=0, sticky=tk.W, pady=6)
        url_entry = ttk.Entry(body, textvariable=url_var, width=48)
        url_entry.grid(row=2, column=1, sticky=tk.EW, pady=6)
        ttk.Label(body, text="Pairing ID").grid(row=3, column=0, sticky=tk.W, pady=6)
        ttk.Entry(body, textvariable=pairing_var, width=48).grid(
            row=3, column=1, sticky=tk.EW, pady=6)
        ttk.Label(body, text="首次接入 Token").grid(row=4, column=0, sticky=tk.W, pady=6)
        ttk.Entry(body, textvariable=token_var, width=48, show="●").grid(
            row=4, column=1, sticky=tk.EW, pady=6)
        ttk.Label(
            body,
            text="Token 留空会保留当前凭据。输入新 Token 会重新登记设备；密钥只会经 "
                 "Windows DPAPI 加密保存，不写入日志或二维码。",
            foreground="#667085", wraplength=510,
        ).grid(row=5, column=0, columnspan=2, sticky=tk.W, pady=(10, 18))

        buttons = ttk.Frame(body)
        buttons.grid(row=6, column=0, columnspan=2, sticky=tk.EW)
        ttk.Button(buttons, text="停用公网连接",
                   command=lambda: self._disable_gateway(dialog)).pack(side=tk.LEFT)
        ttk.Button(buttons, text="取消", command=dialog.destroy).pack(side=tk.RIGHT)
        ttk.Button(
            buttons, text="保存并重新连接",
            command=lambda: self._save_gateway_settings(
                dialog, url_var.get(), pairing_var.get(), token_var.get()),
        ).pack(side=tk.RIGHT, padx=(0, 8))
        body.columnconfigure(1, weight=1)
        url_entry.focus_set()

    def _save_gateway_settings(self, dialog: tk.Toplevel, raw_url: str,
                               raw_pairing_id: str, raw_token: str) -> None:
        try:
            gateway_url = normalize_gateway_url(raw_url)
        except ValueError as error:
            messagebox.showerror("服务器地址无效", str(error), parent=dialog)
            return
        pairing_id = raw_pairing_id.strip()
        token = raw_token.strip()
        if not re.fullmatch(r"[A-Za-z0-9._-]{8,128}", pairing_id):
            messagebox.showerror(
                "Pairing ID 无效", "Pairing ID 应为 8–128 位字母、数字、点、下划线或短横线。",
                parent=dialog)
            return
        if token and not 32 <= len(token) <= 512:
            messagebox.showerror(
                "Token 无效", "首次接入 Token 长度应为 32–512 个字符。", parent=dialog)
            return
        pairing_changed = pairing_id != self.config.gateway_pairing_id
        url_changed = gateway_url != self.config.gateway_url
        if pairing_changed and not token:
            messagebox.showerror(
                "需要首次接入 Token", "更换 Pairing ID 时必须输入新服务器生成的 Token。",
                parent=dialog)
            return
        if not token and not self.config.gateway_token:
            messagebox.showerror(
                "需要首次接入 Token", "首次配置服务器时必须输入 Token。", parent=dialog)
            return
        if (pairing_changed or (url_changed and token)) and not messagebox.askyesno(
                "重新登记公网设备",
                "将清除旧服务器签发的会话和设备凭据，并生成新的 PC 设备身份。是否继续？",
                parent=dialog):
            return

        self.server.stop()
        reset_identity = pairing_changed or (url_changed and bool(token))
        if pairing_changed or url_changed or token:
            self.config.gateway_migration_from = ""
        self.config.gateway_url = gateway_url
        self.config.gateway_pairing_id = pairing_id
        if token:
            self.config.gateway_token = token
            self.config.gateway_session_token = ""
            self.config.gateway_device_credential = ""
        if reset_identity:
            self.config.gateway_device_id = f"bridge-{secrets.token_hex(12)}"
            private_key, public_key = generate_device_identity()
            self.config.gateway_private_key = private_key
            self.config.gateway_public_key = public_key
            self.config.gateway_last_seq = 0
            self.config.gateway_send_counter = 0
            self.config.gateway_received_counters = {}
            self.config.gateway_peer_public_keys = {}
            self.config.gateway_peer_trust_initialized = False
            self.config.gateway_verified_peer_keys = {}
            self.config.gateway_session_token = ""
            self.config.gateway_device_credential = ""
        self.config.save()
        self.server = BridgeServer(self.config, self.events)
        self.server.start()
        self.gateway_config_var.set(self._gateway_config_summary())
        self.public_pairing_code_var.set("连接成功后可生成")
        self.public_pairing_expiry_var.set("公网地址和凭据已安全保存")
        self.public_qr_label.configure(image="")
        dialog.destroy()
        self.status_var.set("正在连接自建公网服务器…")
        self._append_log("公网 Gateway 配置已更新，正在重新连接")

    def _disable_gateway(self, dialog: tk.Toplevel) -> None:
        if self.config.gateway_enabled and not messagebox.askyesno(
                "停用公网连接", "停用后仍可继续使用局域网连接。是否继续？", parent=dialog):
            return
        self.server.stop()
        self.config.gateway_url = ""
        self.config.gateway_migration_from = ""
        self.config.gateway_pairing_id = secrets.token_hex(16)
        self.config.gateway_token = secrets.token_urlsafe(32)
        self.config.gateway_session_token = ""
        self.config.gateway_device_credential = ""
        self.config.gateway_device_id = f"bridge-{secrets.token_hex(12)}"
        private_key, public_key = generate_device_identity()
        self.config.gateway_private_key = private_key
        self.config.gateway_public_key = public_key
        self.config.gateway_last_seq = 0
        self.config.gateway_send_counter = 0
        self.config.gateway_received_counters = {}
        self.config.gateway_peer_public_keys = {}
        self.config.gateway_peer_trust_initialized = False
        self.config.gateway_verified_peer_keys = {}
        self.config.save()
        self.server = BridgeServer(self.config, self.events)
        self.server.start()
        self.gateway_config_var.set(self._gateway_config_summary())
        self.public_pairing_code_var.set("请先配置公网服务器")
        self.public_pairing_expiry_var.set("局域网连接不受影响")
        self.public_qr_label.configure(image="")
        dialog.destroy()
        self.status_var.set("已停用公网连接")
        self._append_log("公网 Gateway 已停用")

    def _pairing_uri(self) -> str:
        return "starly://pair?" + urllib.parse.urlencode({
            "host": get_lan_ip(),
            "port": self.config.port,
            "token": self.config.token,
        })

    def _refresh_pairing_view(self) -> None:
        uri = self._pairing_uri()
        qr = qrcode.QRCode(version=None, box_size=6, border=3)
        qr.add_data(uri)
        qr.make(fit=True)
        image = qr.make_image(fill_color="#101828", back_color="white").convert("RGB")
        image.thumbnail((260, 260), Image.Resampling.LANCZOS)
        self.qr_photo = ImageTk.PhotoImage(image)
        self.qr_label.configure(image=self.qr_photo)
        code = self.config.pairing_code
        self.pairing_code_var.set(f"{code[:3]} {code[3:]}")
        self.address_var.set(
            f"{socket.gethostname()} · {get_lan_ip()}:{self.config.port} · 自动发现 {DEFAULT_DISCOVERY_PORT}"
        )

    def _poll_events(self) -> None:
        batch: list[tuple[str, str]] = []
        try:
            self._drain_events(batch)
        finally:
            self._write_log_batch(batch)
        self._ensure_server_health()
        question_status = self.server.question_status()
        if self.question_status_var.get() != question_status:
            self.question_status_var.set(question_status)
        self.root.after(120, self._poll_events)

    def _drain_events(self, batch: list[tuple[str, str]]) -> None:
        while True:
            try:
                event_type, message = self.events.get_nowait()
            except queue.Empty:
                break
            if event_type == "pairing_code_changed":
                self._refresh_pairing_view()
                display_message = "六位配对码已自动更新"
            elif event_type == "client_connected":
                self.connected_devices.add(message)
                self._refresh_paired_devices()
                display_message = f"手机已配对：{message}"
            elif event_type == "client_disconnected":
                self.connected_devices.discard(message)
                self._refresh_paired_devices()
                display_message = f"手机已断开：{message}"
            elif event_type == "gateway_phone_snapshot":
                try:
                    snapshot = json.loads(message)
                    online_ids = {str(value) for value in snapshot.get("peerDevices", [])
                                  if str(value)}
                    devices: dict[str, dict[str, object]] = {}
                    for value in snapshot.get("knownPeerDevices", []):
                        if not isinstance(value, dict):
                            continue
                        device_id = str(value.get("deviceId", "")).strip()
                        if not device_id:
                            continue
                        devices[device_id] = {
                            "displayName": str(value.get("displayName", "")).strip(),
                            "online": device_id in online_ids,
                        }
                    for device_id in online_ids:
                        devices.setdefault(device_id, {
                            "displayName": "", "online": True,
                        })
                    self.gateway_devices = devices
                    self._refresh_paired_devices()
                    display_message = "公网手机列表已同步"
                except (TypeError, ValueError, json.JSONDecodeError):
                    display_message = "公网手机列表无法识别"
            elif event_type == "gateway_phone_presence":
                try:
                    presence = json.loads(message)
                    device_id = str(presence.get("deviceId", "")).strip()
                    if (device_id and device_id not in self.config.revoked_phone_ids and
                            (device_id in self.gateway_devices or bool(presence.get("online", False)))):
                        device = self.gateway_devices.setdefault(device_id, {
                            "displayName": "", "online": False,
                        })
                        device["online"] = bool(presence.get("online", False))
                        self._refresh_paired_devices()
                    display_message = ("公网手机已上线" if presence.get("online", False)
                                       else "公网手机已离线")
                except (TypeError, ValueError, json.JSONDecodeError):
                    display_message = "公网手机状态无法识别"
            elif event_type == "gateway_phone_seen":
                if message in self.config.revoked_phone_ids:
                    continue
                device = self.gateway_devices.setdefault(message, {"displayName": "", "online": False})
                device["online"] = True
                self._refresh_paired_devices()
                display_message = f"收到公网手机消息：{message}"
            elif event_type == "gateway_phone_devices":
                devices = json.loads(message)
                self.gateway_devices = {
                    item["deviceId"]: {
                        "displayName": str(item.get("displayName", "")).strip(),
                        "online": bool(self.gateway_devices.get(item["deviceId"], {}).get("online", False)),
                    } for item in devices}
                self._refresh_paired_devices()
                display_message = "公网手机列表已更新"
            elif event_type == "phone_display_name_updated":
                self._refresh_paired_devices()
                display_message = message
            elif event_type in ("gateway_phone_removed", "lan_phone_closed", "phone_remove_failed"):
                self.removing_phone_id = ""
                if event_type == "gateway_phone_removed":
                    self.gateway_devices.pop(message, None)
                    self.connected_devices.discard(message)
                    display_message = "已移除所选手机的公网配对"
                elif event_type == "lan_phone_closed":
                    display_message = "已断开所选手机的局域网连接"
                else:
                    display_message = message
                    messagebox.showwarning("无法移除配对", message, parent=self.root)
                self._refresh_paired_devices()
            elif event_type == "gateway_pairing_created":
                try:
                    pairing = json.loads(message)
                    self._show_public_pairing(pairing)
                    display_message = "公网一次性配对码已生成，2 分钟内有效"
                except (TypeError, ValueError, json.JSONDecodeError):
                    display_message = "公网配对信息无效"
            elif event_type == "gateway_pairing_request":
                try:
                    pairing = json.loads(message)
                    request_id = str(pairing.get("requestId", ""))
                    phone_name = str(pairing.get("phoneName", "Starly Phone"))
                    phone_id = str(pairing.get("phoneDeviceId", ""))
                    phone_key = str(pairing.get("phonePublicKey", ""))
                    if pairing.get("pairingProtocol") != 2 or not request_id or not phone_id:
                        self.server.decide_public_pairing(request_id, False)
                        raise ValueError("需要新版手机和网关")
                    pc_fingerprint = device_key_fingerprint(self.config.gateway_public_key)
                    phone_fingerprint = device_key_fingerprint(phone_key)
                    approved = messagebox.askyesno(
                        "公网配对请求",
                        f"是否允许手机“{phone_name}”连接？\n\n"
                        f"电脑指纹：{pc_fingerprint}\n手机指纹：{phone_fingerprint}\n\n"
                        "请逐项确认手机显示的两个指纹完全一致，再允许配对。")
                    accepted = self.server.decide_public_pairing(
                        request_id, approved, phone_id, phone_key)
                    display_message = ("已允许公网配对" if approved and accepted else
                                       "已拒绝或无法完成公网配对")
                except (TypeError, ValueError, json.JSONDecodeError):
                    display_message = "无法安全配对：请更新手机和网关，检查设备公钥"
            elif event_type == "gateway_pairing_approved":
                self.public_pairing_code_var.set("配对已完成")
                self.public_pairing_expiry_var.set("一次性信息已作废")
                self.public_qr_label.configure(image="")
                display_message = "手机已通过公网安全配对"
            elif event_type in ("gateway_connected", "gateway_disconnected"):
                self.gateway_online = event_type == "gateway_connected"
                self.gateway_config_var.set(self._gateway_config_summary())
                if event_type == "gateway_disconnected":
                    for device in self.gateway_devices.values():
                        device["online"] = False
                self._refresh_paired_devices()
                display_message = message
            elif event_type == "wire":
                display_message = self._compact_wire_message(message)
            else:
                display_message = message
            self.status_var.set(display_message)
            stamp = time.strftime("%Y-%m-%d %H:%M:%S  ")
            batch.append((stamp + display_message, stamp + (message if event_type == "wire" else display_message)))
            if len(batch) >= 64:
                self._write_log_batch(batch)
                batch.clear()
            if event_type == "action":
                try:
                    import winsound
                    winsound.MessageBeep(winsound.MB_OK)
                except OSError:
                    pass

    def _ensure_server_health(self) -> None:
        now = time.monotonic()
        if now - self.last_server_health_check < 5.0:
            return
        self.last_server_health_check = now
        metrics = performance.snapshot()
        self.performance_var.set(
            f"Bridge CPU {metrics.get('cpuPercent', '--')}% · {metrics.get('workingSetMB', '--')} MB"
            f" · 读取 {metrics.get('readMs', '--')} ms")
        report = performance.report()
        if report:
            self._append_log(report)
        thread = self.server.thread
        if thread is not None and thread.is_alive():
            return
        self._append_log("检测到桥接服务已停止，正在自动恢复")
        self.server = BridgeServer(self.config, self.events)
        self.server.start()

    def _show_public_pairing(self, pairing: dict[str, object]) -> None:
        gateway_url = self.config.gateway_url.split("?", 1)[0] + "?pair=1"
        uri = "starly://public-pair?" + urllib.parse.urlencode({
            "v": "2",
            "url": gateway_url,
            "session": str(pairing.get("sessionId", "")),
            "secret": str(pairing.get("secret", "")),
            "expires": str(pairing.get("expiresAt", "")),
        })
        qr = qrcode.QRCode(version=None, box_size=4, border=2)
        qr.add_data(uri)
        qr.make(fit=True)
        image = qr.make_image(fill_color="#101828", back_color="white").convert("RGB")
        image.thumbnail((145, 145), Image.Resampling.LANCZOS)
        self.public_qr_photo = ImageTk.PhotoImage(image)
        self.public_qr_label.configure(image=self.public_qr_photo)
        self.public_pairing_code_var.set(str(pairing.get("code", "")))
        self.public_pairing_expiry_var.set("二维码和短码只能使用一次，2 分钟后失效")

    def _refresh_paired_devices(self) -> None:
        annotated: dict[str, dict[str, object]] = {}
        lan_devices = self.connected_devices - self.config.revoked_phone_ids
        for device_id, device in self.gateway_devices.items():
            if device_id in self.config.revoked_phone_ids:
                continue
            known = self.config.gateway_peer_public_keys.get(device_id, "")
            verified = self.config.gateway_verified_peer_keys.get(device_id, "")
            annotated[device_id] = {**device, "identityVerified":
                                    bool(known and verified and hmac.compare_digest(known, verified))}
        names = self.config.phone_display_names
        reported_names = self.config.reported_phone_names
        self.paired_devices_var.set(format_paired_devices(lan_devices, annotated, names, reported_names).split("\n", 1)[0])
        tree = self.paired_devices_tree
        rows = paired_device_rows(lan_devices, annotated, names, reported_names)
        current = set(tree.get_children())
        removed = current - {device_id for device_id, _, _ in rows}
        if removed:
            tree.delete(*removed)
        for device_id, name, state in rows:
            if tree.exists(device_id):
                tree.item(device_id, values=(name, state))
            else:
                tree.insert("", "end", iid=device_id, values=(name, state))
        self._update_paired_phone_buttons()

    def _can_rename_paired_phone(self, device_id: str) -> bool:
        # An older LAN client without a stable ID is only known by its
        # transient socket address. Never attach a persistent name to it.
        return 0 < len(device_id) <= 128 and (device_id in self.gateway_devices or
                                              (device_id in self.connected_devices and
                                               PHONE_LAN_ID_PATTERN.fullmatch(device_id) is not None))

    def _update_paired_phone_buttons(self, _event=None) -> None:
        selected = self.paired_devices_tree.selection()
        device_id = selected[0] if selected else ""
        public = device_id in self.gateway_devices
        self.rename_phone_button.configure(
            state="normal" if not self.removing_phone_id and self._can_rename_paired_phone(device_id) else "disabled")
        if self.removing_phone_id:
            self.remove_phone_button.configure(text="处理中…", state="disabled")
        else:
            self.remove_phone_button.configure(
                text="移除配对" if public or not device_id else "断开局域网",
                state="normal" if device_id else "disabled")

    def _rename_selected_phone(self) -> None:
        selected = self.paired_devices_tree.selection()
        if not selected or self.removing_phone_id or not self._can_rename_paired_phone(selected[0]):
            return
        device_id = selected[0]
        current_name = self.config.phone_display_names.get(device_id, "")
        automatic_name = (self.config.reported_phone_names.get(device_id) or
                          str(self.gateway_devices.get(device_id, {}).get("displayName", "")).strip() or
                          "等待手机上报")
        value = simpledialog.askstring(
            "重命名手机",
            f"设备编号：{device_id}\n自动名称：{automatic_name}\n留空则使用自动名称，备注仅保存在本机。",
            initialvalue=current_name, parent=self.root)
        if value is None:
            return
        try:
            self.config.set_phone_display_name(device_id, value)
        except ValueError as error:
            messagebox.showwarning("无法重命名", str(error), parent=self.root)
            return
        except (OSError, RuntimeError):
            messagebox.showwarning("无法重命名", "未能保存名称，原有名称不变。", parent=self.root)
            return
        self._refresh_paired_devices()
        self.status_var.set("已保存手机备注" if value.strip() else "手机已恢复自动名称")

    def _remove_selected_phone(self) -> None:
        selected = self.paired_devices_tree.selection()
        if not selected or self.removing_phone_id:
            return
        device_id = selected[0]
        public = device_id in self.gateway_devices
        if public and not self.gateway_online:
            messagebox.showinfo("公网网关未连接", "请等网关重新连接后再移除配对。当前记录未更改。",
                                parent=self.root)
            return
        name = self.paired_devices_tree.set(device_id, "phone")
        if public:
            title = "移除手机配对"
            prompt = (f"确定移除「{name}」吗？\n设备编号：{device_id}\n\n"
                      "这会撤销该手机的公网授权，并断开同一设备身份的局域网连接。"
                      "\n再次使用公网需重新配对。不会影响其他手机。")
        else:
            title = "断开局域网连接"
            prompt = (f"确定断开「{name}」吗？\n\n"
                      "仅断开当前连接；仅局域网连接使用共享密钥，手机仍可能自动重连。")
        if not messagebox.askyesno(title, prompt, parent=self.root):
            return
        self.removing_phone_id = device_id
        self._update_paired_phone_buttons()
        if not self.server.remove_paired_phone(device_id, public=public):
            self.removing_phone_id = ""
            self._update_paired_phone_buttons()
            messagebox.showwarning(title, "桥接尚未就绪，请稍后重试。", parent=self.root)

    def toggle_qr(self) -> None:
        self.qr_collapsed = not self.qr_collapsed
        if self.qr_collapsed:
            self.qr_body.pack_forget()
            self.qr_toggle_button.configure(text="展开二维码和密钥选项")
        else:
            self.qr_body.pack(fill=tk.X)
            self.qr_toggle_button.configure(text="收起二维码和密钥选项")

    def toggle_lan_pairing(self) -> None:
        self.lan_pairing_collapsed = not self.lan_pairing_collapsed
        if self.lan_pairing_collapsed:
            self.lan_pairing_body.pack_forget()
            self.lan_pairing_toggle_button.configure(text="展开")
        else:
            self.lan_pairing_body.pack(fill=tk.X)
            self.lan_pairing_toggle_button.configure(text="收起")

    def toggle_public_pairing(self) -> None:
        self.public_pairing_collapsed = not self.public_pairing_collapsed
        if self.public_pairing_collapsed:
            self.public_pairing_body.pack_forget()
            self.public_pairing_toggle_button.configure(text="展开")
        else:
            self.public_pairing_body.pack(fill=tk.X)
            self.public_pairing_toggle_button.configure(text="收起")

    def toggle_log(self) -> None:
        self.log_collapsed = not self.log_collapsed
        if self.log_collapsed:
            self.log_body.pack_forget()
            self.log_toggle_button.configure(text="展开日志")
        else:
            self.log_body.pack(fill=tk.BOTH, expand=True)
            self.log_toggle_button.configure(text="收起日志")

    def open_log_location(self) -> None:
        try:
            CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            os.startfile(str(CONFIG_DIR))
        except OSError as error:
            messagebox.showerror(
                "无法打开日志位置", f"资源管理器无法打开日志目录：{error}",
                parent=self.root)

    @staticmethod
    def _compact_wire_message(message: str) -> str:
        """Render the diagnostic summary without task bodies or titles."""
        brace = message.find("{")
        if brace < 0:
            return message[:280] + ("…" if len(message) > 280 else "")
        prefix = message[:brace].strip()
        try:
            payload = json.loads(message[brace:])
        except (TypeError, ValueError):
            return message[:280] + ("…" if len(message) > 280 else "")
        if not isinstance(payload, dict):
            return f"{prefix} 消息"
        message_type = str(payload.get("type", "消息"))
        if message_type == "codex_snapshot":
            tasks = payload.get("threads")
            task_count = len(tasks) if isinstance(tasks, list) else payload.get("threadsCount", 0)
            return f"{prefix} {message_type}（任务 {task_count} 个）"
        if message_type == "codex_thread":
            thread = payload.get("thread")
            if isinstance(thread, dict):
                title = str(thread.get("title", "任务"))[:36]
                messages = thread.get("messages")
                count = len(messages) if isinstance(messages, list) else thread.get("messagesCount", 0)
                return f"{prefix} {message_type}（{title}，对话 {count} 条）"
        if message_type == "codex_event":
            return f"{prefix} codex_event（{payload.get('event', '状态更新')}）"
        if message_type in ("ack", "error"):
            return f"{prefix} {message_type}：{str(payload.get('message', ''))[:100]}"
        if message_type in ("input", "codex_send"):
            text = str(payload.get("text", "")).replace("\r", " ").replace("\n", " ")
            return f"{prefix} {message_type}：{text[:100]}"
        return f"{prefix} {message_type}"

    def _append_log(self, message: str, file_message: str | None = None) -> None:
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S  ")
        self._write_log_batch([(timestamp + message, timestamp + (file_message if file_message is not None else message))])

    def _write_log_batch(self, lines: list[tuple[str, str]]) -> None:
        """One UI insert and file append per burst. Never buffer past this UI tick."""
        if not lines:
            return
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, "".join(display + "\n" for display, _ in lines))
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)
        data = "".join(line + os.linesep for _, line in lines).encode("utf-8", errors="replace")
        try:
            self._rotate_log_if_needed(len(data))
            with LOG_PATH.open("ab") as handle:
                handle.write(data)
        except OSError:
            # The live UI line remains available even if the disk log cannot be written.
            pass

    @staticmethod
    def _rotate_log_if_needed(incoming_bytes: int) -> None:
        try:
            try:
                current_size = LOG_PATH.stat().st_size
            except FileNotFoundError:
                LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
                return
            if current_size + incoming_bytes <= MAX_LOG_BYTES:
                return
            # Very old builds wrote full task bodies and could grow without a
            # bound.  Do not preserve an oversized legacy file as a backup.
            if current_size > MAX_LOG_BYTES * 4:
                LOG_PATH.unlink()
                for index in range(1, MAX_LOG_BACKUPS + 1):
                    backup = Path(f"{LOG_PATH}.{index}")
                    if backup.exists():
                        backup.unlink()
                return
            for index in range(MAX_LOG_BACKUPS, 0, -1):
                destination = Path(f"{LOG_PATH}.{index}")
                source = LOG_PATH if index == 1 else Path(f"{LOG_PATH}.{index - 1}")
                if destination.exists():
                    destination.unlink()
                if source.exists():
                    source.replace(destination)
        except OSError:
            # Logging must never stop the bridge from relaying task events.
            pass

    def _load_existing_log(self) -> None:
        try:
            self._rotate_log_if_needed(0)
            with LOG_PATH.open("rb") as handle:
                size = handle.seek(0, os.SEEK_END)
                handle.seek(max(0, size - LOG_TAIL_READ_BYTES), os.SEEK_SET)
                raw = handle.read()
            lines = raw.decode("utf-8", errors="replace").splitlines()[-300:]
        except (OSError, UnicodeError):
            return
        if not lines:
            return
        compact_lines = [self._compact_wire_message(line) if "手机→电脑" in line or
                         "电脑→手机" in line else line for line in lines]
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, "—— 已加载最近运行记录 ——\n" +
                             "\n".join(compact_lines) + "\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def copy_pairing(self) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(self._pairing_uri())
        self.status_var.set("配对信息已复制")

    def regenerate_pairing_code(self) -> None:
        self.config.rotate_pairing_code()
        self.config.save()
        self._refresh_pairing_view()
        self.status_var.set("六位配对码已更新")
        self._append_log("六位配对码已手动更新")

    def regenerate_token(self) -> None:
        if not messagebox.askyesno(
                "更换局域网密钥",
                "现有局域网直连会失效，需要重新配对；公网 Gateway 不受影响。是否继续？"):
            return
        self.server.stop()
        self.config.token = secrets.token_urlsafe(32)
        self.config.save()
        self.server = BridgeServer(self.config, self.events)
        self.server.start()
        self._refresh_pairing_view()
        self._append_log("局域网配对密钥已更换")

    def _autostart_command(self) -> str:
        executable = Path(sys.executable).resolve()
        if getattr(sys, "frozen", False):
            return f'"{executable}" --background'
        return f'"{executable}" "{Path(__file__).resolve()}" --background'

    def _write_autostart(self, enabled: bool) -> None:
        with winreg.CreateKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ,
                                  self._autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass

    def _apply_autostart_preference(self) -> None:
        # A temporary diagnostic build must not silently replace the user's
        # already configured startup executable.
        if os.environ.get("STARLY_PRESERVE_AUTOSTART") == "1" or bridge_migration.packaged():
            return
        try:
            self._write_autostart(self.config.autostart_enabled)
        except OSError as error:
            self.events.put(("error", f"开机启动设置失败：{error}"))

    def enable_autostart(self) -> None:
        try:
            self._write_autostart(True)
            self.config.autostart_enabled = True
            self.config.save()
            self.status_var.set("已设置开机启动")
        except OSError as error:
            self.status_var.set(f"设置开机启动失败：{error}")

    def disable_autostart(self) -> None:
        try:
            self._write_autostart(False)
            self.config.autostart_enabled = False
            self.config.save()
            self.status_var.set("已取消开机启动")
        except OSError as error:
            self.status_var.set(f"取消开机启动失败：{error}")

    def _start_tray(self) -> None:
        menu = pystray.Menu(
            pystray.MenuItem("显示 Starly", lambda _icon, _item: self.root.after(0, self.show_window), default=True),
            pystray.MenuItem("退出", lambda _icon, _item: self.root.after(0, self.exit_app)),
        )
        self.tray = pystray.Icon(APP_NAME, create_tray_image(), APP_TITLE, menu)
        threading.Thread(target=self.tray.run, name="StarlyTray", daemon=True).start()

    def hide_to_tray(self) -> None:
        self.root.withdraw()

    def show_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def exit_app(self) -> None:
        self.server.stop()
        if self.tray:
            self.tray.stop()
        self.root.destroy()


def main() -> None:
    host = sys.modules[__name__]
    result = bridge_migration.command(host, sys.argv[1:])
    if result is not None:
        raise SystemExit(result)
    background = "--background" in sys.argv
    if bridge_migration.packaged() and any(
            arg not in ("--background", "--compat") for arg in sys.argv[1:]):
        # In particular, a misspelt check flag must never start the service.
        raise SystemExit(5)
    if not acquire_single_instance():
        if bridge_migration.packaged() and not background:
            messagebox.showinfo(APP_TITLE, "已有 Starly Bridge 在运行，本次没有接管。")
        return
    if bridge_migration.packaged() and not bridge_migration.prepare(host, background=background):
        return
    if bridge_migration.packaged() and "--compat" in sys.argv[1:]:
        bridge_migration.runtime.core = None
    try:
        app = BridgeApp()
    except (OSError, RuntimeError, KeyError, ValueError):
        if not bridge_migration.packaged():
            raise
        if not background:
            messagebox.showwarning(APP_TITLE, "启动检查未通过。请保留原配置，重新执行迁移检查。")
        raise SystemExit(3) from None
    if background:
        app.root.after(300, app.hide_to_tray)
    app.run()


if __name__ == "__main__":
    main()
