from __future__ import annotations

import json
import hashlib
import hmac
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

try:
    from pc import bridge_runtime
    from pc.secret_store import protect_secret, unprotect_secret
except ImportError:
    import bridge_runtime
    from secret_store import protect_secret, unprotect_secret


QUEUE_STATES = {
    "queued", "running", "waiting_unlock", "waiting_user",
    "native_submitting", "native_queued",
    "completed", "failed", "canceled", "unconfirmed", "delivered",
}
TERMINAL_STATES = {"completed", "failed", "canceled", "unconfirmed", "delivered"}
ACTIVE_STATES = {"running", "waiting_unlock", "waiting_user"}
NATIVE_QUEUE_WAIT_UNLOADED = "已入队，Codex 后台任务未加载；桌面打开不代表已就绪，可等待或取消"
NATIVE_QUEUE_WAIT_IDLE = "已入队，等待 Codex 开始；可取消"
NATIVE_QUEUE_WAIT_ACTIVE = "已入队，等待当前轮结束；可引导正在执行的轮次"
NATIVE_QUEUE_START_ACCEPTED = "已入队，Codex 已接受启动，正在同步执行记录"
NATIVE_QUEUE_START_UNCERTAIN = "已入队，启动结果待核对；不会重发或再次启动"
NATIVE_STEER_PHASES = {"", "taking", "detached", "sending", "accepted"}
NATIVE_RECEIPT_GRACE = 20.0


def _now_seconds() -> int:
    return int(time.time())


def _unique_queue_fields(entries):
    row = dict(entries)
    if len(row) != len(entries):
        raise ValueError("ambiguous queue fields")
    return row


def _queue_version(path: Path | str) -> tuple[int, int, int, int] | None:
    try:
        stat = os.stat(path)
        return (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size) if stat.st_ino else None
    except OSError:
        return None


@dataclass
class CodexQueueItem:
    queue_id: str
    thread_id: str
    text: str
    image_data: str | list[str] = ""
    submit_mode: str = "enter"
    model: str = ""
    effort: str = ""
    permission_mode: str = "default"
    service_tier: str = ""
    delivery_mode: str = "background"
    state: str = "queued"
    enqueued_at: int = field(default_factory=_now_seconds)
    started_at: int = 0
    completed_at: int = 0
    error: str = ""
    protected_payload: str = field(default="", repr=False)
    native_position: int = field(default=0, repr=False)
    native_dispatch_pending: bool = field(default=False, repr=False)
    native_steer_phase: str = field(default="", repr=False)
    native_steer_turn_id: str = field(default="", repr=False)
    # One wake opportunity per new phone request or explicit safe retry. Never
    # restore it from disk, from a duplicate request, or on a passive refresh.
    native_wake_allowed: bool = field(default=False, repr=False)
    native_unsent: bool = field(default=False, repr=False)
    # Set only from an exact Codex UserMessage.client_id receipt, never from
    # queue/add, a suggested steer target, or the currently active thread.
    native_receipt_turn_id: str = field(default="", repr=False)
    # Process-local sampling: never count daemon outages, suspended machines
    # or time spent shutting down. The actual submission intent is durable.
    receipt_sample: float | None = field(default=None, repr=False)
    receipt_elapsed: float = field(default=0.0, repr=False)
    # Keep the original submission and its deduplication signature immutable.
    # This override belongs only to the background worker, never to Codex's
    # native queue or to the thread settings.
    queued_settings: tuple[str, str, str] | None = field(default=None, repr=False)
    settings_revision: int = field(default=0, repr=False)
    dispatching: bool = field(default=False, repr=False)
    # Only the protected payload stores text. The original is the identity
    # of the submit request, even after several explicit edits and pruning.
    original_text: str | None = field(default=None, repr=False)
    text_revision: int = 0
    pending_text: str = field(default="", repr=False)

    def editable_text(self) -> bool:
        if (self.dispatching or self.native_dispatch_pending or self.native_steer_phase or
                self.native_receipt_turn_id or self.pending_text or self.receipt_sample is not None):
            return False
        if self.state == "queued":
            return not self.started_at
        return (self.delivery_mode == "native_queue" and self.state == "native_queued" and
                self.native_position > 0)

    def observe_missing_receipt(self, now: float) -> bool:
        if self.receipt_sample is not None:
            gap = now - self.receipt_sample
            # Normal worker cadence is 1.5s. Two far-apart successful reads
            # don't establish that the service was online between them.
            if 0 < gap <= 5:
                self.receipt_elapsed += gap
        self.receipt_sample = now
        return self.receipt_elapsed >= NATIVE_RECEIPT_GRACE

    def clear_receipt_clock(self) -> None:
        self.receipt_sample = None
        self.receipt_elapsed = 0.0

    def editable_settings(self) -> bool:
        return (self.delivery_mode == "background" and self.state == "queued" and
                not self.started_at and not self.dispatching)

    def effective_settings(self) -> tuple[str, str, str]:
        return self.queued_settings or (self.model, self.effort, self.service_tier)

    @property
    def has_image(self) -> bool:
        return bool(self.image_data)

    @property
    def image_count(self) -> int:
        return len(self.image_data) if isinstance(self.image_data, list) else int(self.has_image)

    def can_continue(self) -> bool:
        return (not self.pending_text and self.delivery_mode == "native_queue" and self.state == "native_queued" and
                self.native_position == 1 and not self.native_dispatch_pending and not self.native_steer_phase and
                self.error in (NATIVE_QUEUE_WAIT_UNLOADED, NATIVE_QUEUE_WAIT_IDLE))

    def steer_target(self) -> str:
        if (self.delivery_mode != "native_queue" or self.state != "native_queued" or
                self.native_dispatch_pending or self.native_steer_phase or self.native_position < 1 or
                self.has_image or self.pending_text):
            return ""
        return self.native_steer_turn_id

    def can_restore_to_queue(self) -> bool:
        return (self.delivery_mode == "native_queue" and self.state == "waiting_user" and
                self.native_steer_phase == "detached")

    def can_retry_native(self) -> bool:
        return (self.native_unsent and self.delivery_mode == "native_queue" and self.state == "waiting_user" and
                not self.started_at and not self.native_receipt_turn_id and not self.native_steer_phase and
                not self.native_steer_turn_id and not self.native_dispatch_pending)

    def public(self, position: int = 0) -> dict[str, object]:
        return {
            "queueId": self.queue_id,
            "threadId": self.thread_id,
            "text": self.text,
            "textRevision": self.text_revision,
            **({"canEditText": True} if self.editable_text() else {}),
            **({"canReorder": True} if self.editable_text() and position > 0 else {}),
            "hasImage": self.has_image,
            "imageCount": self.image_count,
            "deliveryMode": self.delivery_mode,
            **({"verifying": True} if (self.receipt_sample is not None or self.pending_text) and
               self.state in ("native_submitting", "native_queued") else {}),
            **({"canEditSettings": True} if self.editable_settings() else {}),
            # Older phones close the local echo on "unconfirmed". A separate
            # delivery bit distinguishes a known receipt from a manual close;
            # neither means the turn completed successfully.
            "state": "unconfirmed" if self.state == "delivered" else self.state,
            "deliveryConfirmed": bool(self.native_receipt_turn_id),
            # Only an observed UserMessage.client_id binds a phone send to
            # a turn. Never substitute the current thread's active turn.
            **({"receiptTurnId": self.native_receipt_turn_id} if self.native_receipt_turn_id else {}),
            "position": position,
            "canContinue": self.can_continue(),
            "steerTurnId": self.steer_target(),
            "canRestoreToQueue": self.can_restore_to_queue(),
            "canRetryNative": self.can_retry_native(),
            "enqueuedAt": self.enqueued_at,
            "startedAt": self.started_at,
            "completedAt": self.completed_at,
            "error": ("图片已入队，等待当前轮结束；可取消"
                      if self.has_image and self.error == NATIVE_QUEUE_WAIT_ACTIVE else self.error),
        }

    def sensitive_payload(self) -> dict[str, object]:
        return {
            "text": self.text if self.original_text is None else self.original_text,
            "imageData": self.image_data,
            "submitMode": self.submit_mode,
            "model": self.model,
            "effort": self.effort,
            "permissionMode": self.permission_mode,
            "serviceTier": self.service_tier,
            "deliveryMode": self.delivery_mode,
        }


class CodexQueueStore:
    """Persistent FIFO state; task bodies are encrypted by Windows DPAPI."""

    VERSION = 1
    DEDUP_RETENTION_SECONDS = 7 * 24 * 60 * 60

    def __init__(
        self,
        path: Path,
        protect: Callable[[str], str] = protect_secret,
        unprotect: Callable[[str], str] = unprotect_secret,
        terminal_limit: int = 100,
        *, read_only: bool = False, defer_prune: bool = False,
    ) -> None:
        self.path = path
        self.read_only = read_only
        self.defer_prune = defer_prune
        self.protect = protect
        self.unprotect = unprotect
        self.terminal_limit = max(0, terminal_limit)
        self.items: list[CodexQueueItem] = []
        self.tombstones: dict[str, dict[str, object]] = {}
        self.load_error = ""
        self.load()

    def load(self) -> None:
        self.items = []
        self.tombstones = {}
        self.load_error = ""
        self._committed_version = _queue_version(self.path)
        try:
            document = json.loads(self.path.read_text(encoding="utf-8"),
                                  object_pairs_hook=_unique_queue_fields)
        except FileNotFoundError:
            return
        except (OSError, ValueError, RecursionError):
            self.load_error = "发送队列无法读取，原文件已保留；请检查电脑端后重试"
            return
        records = document.get("items") if isinstance(document, dict) else None
        tombstones = document.get("tombstones", []) if isinstance(document, dict) else None
        if (not isinstance(records, list) or not isinstance(tombstones, list) or
                document.get("version", self.VERSION) != self.VERSION):
            self.load_error = "发送队列格式不兼容，原文件已保留；请检查电脑端"
            return
        seen: set[str] = set()
        try:
            for record in records:
                if not isinstance(record, dict):
                    raise ValueError("invalid queue record")
                queue_id = str(record.get("queueId", "")).strip()
                thread_id = str(record.get("threadId", "")).strip()
                protected_payload = str(record.get("payloadProtected", ""))
                state = str(record.get("state", "queued"))
                receipt = record.get("nativeReceiptTurnId", "")
                if not isinstance(receipt, str) or len(receipt) > 256:
                    raise ValueError("invalid native receipt")
                if state == "unconfirmed" and receipt:
                    state = "delivered"
                steer_phase = str(record.get("nativeSteerPhase", ""))
                steer_turn_id = str(record.get("nativeSteerTurnId", ""))
                if (not queue_id or not thread_id or queue_id in seen or
                        not protected_payload or state not in QUEUE_STATES or
                        steer_phase not in NATIVE_STEER_PHASES or
                        (steer_phase and (state not in ("waiting_user", "running") or
                                          not steer_turn_id or len(steer_turn_id) > 256))):
                    raise ValueError("invalid queue record")
                payload = json.loads(self.unprotect(protected_payload),
                                     object_pairs_hook=_unique_queue_fields)
                if not isinstance(payload, dict):
                    raise ValueError("invalid protected payload")
                if (state == "delivered" and not receipt) or (receipt and (
                        payload.get("deliveryMode") != "native_queue" or
                        state not in TERMINAL_STATES | {"running"} or steer_phase)):
                    raise ValueError("inconsistent native receipt")
                images = payload.get("imageData", "")
                if not isinstance(images, str) and not (
                        isinstance(images, list) and images and all(isinstance(url, str) and url for url in images)):
                    raise ValueError("invalid protected images")
                override = payload.get("queuedSettings")
                if override is not None and (
                        payload.get("deliveryMode") != "background" or
                        not isinstance(override, list) or len(override) != 3 or
                        not all(isinstance(v, str) and len(v) <= 96 for v in override)):
                    raise ValueError("invalid queued settings")
                original = payload.get("originalText")
                revision = payload.get("textRevision", 0)
                pending = payload.get("pendingText", "")
                if (type(revision) is not int or revision < 0 or
                        (revision > 0 and not isinstance(original, str)) or (revision == 0 and original is not None) or
                        not isinstance(pending, str) or (pending and payload.get("deliveryMode") != "native_queue")):
                    raise ValueError("invalid queue text edit")
                item = CodexQueueItem(
                    queue_id=queue_id, thread_id=thread_id,
                    original_text=original, text_revision=revision, pending_text=pending,
                    queued_settings=tuple(override) if override is not None else None,
                    text=str(payload.get("text", "")),
                    image_data=images,
                    submit_mode=str(payload.get("submitMode", "enter")),
                    model=str(payload.get("model", "")),
                    effort=str(payload.get("effort", "")),
                    permission_mode=str(payload.get("permissionMode", "default")),
                    service_tier=str(payload.get("serviceTier", "")),
                    delivery_mode=str(payload.get("deliveryMode", "background")),
                    state=state,
                    enqueued_at=int(record.get("enqueuedAt", 0) or 0) or _now_seconds(),
                    started_at=int(record.get("startedAt", 0) or 0),
                    completed_at=int(record.get("completedAt", 0) or 0),
                    error=str(record.get("error", "")), protected_payload=protected_payload,
                    native_dispatch_pending=(bool(record.get("nativeDispatchPending", False)) or
                                             record.get("error") in (NATIVE_QUEUE_START_ACCEPTED,
                                                                     NATIVE_QUEUE_START_UNCERTAIN)),
                    native_steer_phase=steer_phase,
                    native_unsent=record.get("nativeUnsent") is True and state == "waiting_user",
                    native_steer_turn_id=steer_turn_id if steer_phase else "",
                    native_receipt_turn_id=receipt,
                )
                self.items.append(item)
                seen.add(queue_id)
            for record in tombstones:
                if not isinstance(record, dict):
                    raise ValueError("invalid dedup record")
                queue_id = str(record.get("queueId", "")).strip()
                if (not queue_id or queue_id in seen or not str(record.get("threadId", "")) or
                        str(record.get("state", "")) not in TERMINAL_STATES or
                        not str(record.get("signatureProtected", "")) or
                        int(record.get("completedAt", 0) or 0) <= 0):
                    raise ValueError("invalid dedup record")
                self.tombstones[queue_id] = dict(record)
                seen.add(queue_id)
        except (OSError, UnicodeError, ValueError, TypeError, RuntimeError, OverflowError):
            self.items = []
            self.tombstones = {}
            self.load_error = "发送队列损坏或解密失败，原文件已保留；请检查电脑端"
            return
        if not self.read_only and not self.defer_prune and self._prune_terminal_items():
            self.save()

    def _ensure_writable(self) -> None:
        if self.read_only:
            raise RuntimeError("迁移检查不允许写入发送队列")
        if self.load_error:
            raise RuntimeError(self.load_error)

    @staticmethod
    def _signature(item: CodexQueueItem) -> str:
        raw = json.dumps({"threadId": item.thread_id, "payload": item.sensitive_payload()},
                         ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def save(self, *, just_finished: CodexQueueItem | None = None) -> None:
        self._ensure_writable()
        before_items, before_tombstones = list(self.items), dict(self.tombstones)
        try:
            self._save_atomic(just_finished=just_finished)
        except Exception:
            self.items, self.tombstones = before_items, before_tombstones
            raise

    def _save_atomic(self, *, just_finished: CodexQueueItem | None = None) -> None:
        self._prune_terminal_items(just_finished=just_finished)
        records: list[dict[str, object]] = []
        for item in self.items:
            if not item.protected_payload:
                payload = item.sensitive_payload()
                if item.original_text is not None:
                    payload.update(text=item.text, originalText=item.original_text, textRevision=item.text_revision)
                if item.pending_text:
                    payload["pendingText"] = item.pending_text
                if item.queued_settings is not None:
                    payload["queuedSettings"] = item.queued_settings
                raw_payload = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                item.protected_payload = self.protect(raw_payload)
            records.append({
                "queueId": item.queue_id,
                "threadId": item.thread_id,
                # Version 1 readers must also treat a delivered-only receipt
                # as closed, never as permission to repeat this submission.
                "state": "unconfirmed" if item.state == "delivered" else item.state,
                "nativeReceiptTurnId": item.native_receipt_turn_id,
                "enqueuedAt": item.enqueued_at,
                "startedAt": item.started_at,
                "completedAt": item.completed_at,
                "error": item.error,
                "nativeDispatchPending": item.native_dispatch_pending,
                "nativeUnsent": item.native_unsent,
                "nativeSteerPhase": item.native_steer_phase,
                "nativeSteerTurnId": item.native_steer_turn_id if item.native_steer_phase else "",
                "payloadProtected": item.protected_payload,
            })
        self.path.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps({
            "version": self.VERSION,
            "items": records,
            "tombstones": list(self.tombstones.values()),
        }, ensure_ascii=False, separators=(",", ":"))
        descriptor, temporary = tempfile.mkstemp(prefix=f".{self.path.name}.",
                                                  suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(serialized)
                stream.flush()
                os.fsync(stream.fileno())
            version = _queue_version(temporary)
            os.replace(temporary, self.path)
            self._committed_version = version
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def enqueue(self, item: CodexQueueItem) -> tuple[CodexQueueItem, bool]:
        self._ensure_writable()
        existing = self.get(item.queue_id)
        if existing is not None:
            if (existing.thread_id != item.thread_id or
                    existing.sensitive_payload() != item.sensitive_payload()):
                raise ValueError("任务请求编号冲突，请重新发送")
            return existing, False
        if not item.queue_id or not item.thread_id:
            raise ValueError("queueId and threadId are required")
        if item.state not in QUEUE_STATES:
            raise ValueError("invalid queue state")
        tombstone = self.tombstones.get(item.queue_id)
        if tombstone is not None:
            try:
                old_signature = self.unprotect(str(tombstone["signatureProtected"]))
            except (OSError, ValueError, TypeError, RuntimeError) as error:
                self.load_error = "发送队列去重记录无法解密，原文件已保留；请检查电脑端"
                raise RuntimeError(self.load_error) from error
            if (str(tombstone["threadId"]) != item.thread_id or
                    not hmac.compare_digest(old_signature, self._signature(item))):
                raise ValueError("任务请求编号冲突，请重新发送")
            item.state = str(tombstone["state"])
            item.native_receipt_turn_id = str(tombstone.get("nativeReceiptTurnId", ""))
            if item.state == "unconfirmed" and item.native_receipt_turn_id:
                item.state = "delivered"
            item.completed_at = int(tombstone["completedAt"])
            return item, False
        before = list(self.items)
        self.items.append(item)
        try:
            self.save()
        except Exception:
            self.items = before
            raise
        return item, True

    def update_text(self, item: CodexQueueItem, text: str, *, stage: bool = False) -> None:
        """Record an edit intent or commit a verified value, atomically with its version."""
        self._ensure_writable()
        if self.get(item.queue_id) is not item or (not item.pending_text and not item.editable_text()):
            raise ValueError("这条指令已开始处理，不能再编辑")
        if stage and (item.pending_text or item.state != "native_queued" or not text.strip()):
            raise ValueError("这条指令不能修改")
        if item.pending_text and text not in (item.text, item.pending_text):
            raise ValueError("修改结果待核对")
        before = item.text, item.original_text, item.text_revision, item.pending_text, item.protected_payload
        item.pending_text = text if stage else ""
        if not stage and text != item.text:
            if item.original_text is None:
                item.original_text = item.text
            item.text = text
            item.text_revision += 1
        item.protected_payload = ""
        try:
            self.save()
        except Exception:
            item.text, item.original_text, item.text_revision, item.pending_text, item.protected_payload = before
            raise

    def update_settings(self, item: CodexQueueItem, settings: tuple[str, str, str]) -> None:
        self._ensure_writable()
        if self.get(item.queue_id) is not item or not item.editable_settings():
            raise ValueError("queue item is no longer editable")
        before = item.queued_settings, item.protected_payload
        item.queued_settings, item.protected_payload = settings, ""
        try:
            self.save()
        except Exception:
            item.queued_settings, item.protected_payload = before
            raise
        item.settings_revision += 1

    def get(self, queue_id: str) -> CodexQueueItem | None:
        return next((item for item in self.items if item.queue_id == queue_id), None)

    def threads_with_pending(self) -> list[str]:
        return list(dict.fromkeys(
            item.thread_id for item in self.items if item.state not in TERMINAL_STATES))

    def next_for_thread(self, thread_id: str) -> CodexQueueItem | None:
        for item in self.items:
            if item.thread_id == thread_id and item.state in ACTIVE_STATES:
                return item
        return next((item for item in self.items
                     if item.thread_id == thread_id and item.state == "queued"), None)

    def transition(self, queue_id: str, state: str, error: str = "", *,
                   native_unsent: bool = False,
                   native_dispatch_pending: bool | None = None,
                   native_receipt_turn_id: str = "",
                   native_steer_phase: str | None = None, native_steer_turn_id: str | None = None
                   ) -> CodexQueueItem:
        self._ensure_writable()
        if state not in QUEUE_STATES or (native_steer_phase is not None and
                                         native_steer_phase not in NATIVE_STEER_PHASES):
            raise ValueError("invalid queue state")
        item = self.get(queue_id)
        if item is None:
            raise KeyError(queue_id)
        receipt = native_receipt_turn_id or item.native_receipt_turn_id
        if (state == "delivered" and not receipt) or (receipt and (
                not isinstance(receipt, str) or len(receipt) > 256 or item.delivery_mode != "native_queue" or
                state not in {"running", "delivered", "completed", "canceled", "failed"} or
                (item.native_receipt_turn_id and item.native_receipt_turn_id != receipt) or
                (item.state in TERMINAL_STATES and state != item.state))):
            raise ValueError("invalid native receipt transition")
        now = _now_seconds()
        old = (item.state, item.error, item.started_at, item.completed_at, item.native_dispatch_pending,
               item.native_steer_phase, item.native_steer_turn_id, item.native_unsent, item.native_receipt_turn_id)
        reduced = False
        if bridge_runtime.core is not None:
            reduced, plan = bridge_runtime.reduce_queue({
                "old": item.state, "to": state, "now": now, "start": item.started_at,
                "end": item.completed_at, "native": item.delivery_mode == "native_queue",
                "pending": item.native_dispatch_pending if native_dispatch_pending is None else native_dispatch_pending,
                "phase": item.native_steer_phase if native_steer_phase is None else native_steer_phase,
                "target": item.native_steer_turn_id if native_steer_turn_id is None else native_steer_turn_id,
                "unsent": native_unsent, "existing": item.native_receipt_turn_id, "receipt": receipt,
            })
        if reduced:
            if not isinstance(plan, list) or len(plan) != 6:
                raise ValueError("invalid queue transition")
            (item.started_at, item.completed_at, item.native_dispatch_pending, item.native_steer_phase,
             item.native_steer_turn_id, item.native_unsent) = plan
            item.native_receipt_turn_id = receipt
            item.state, item.error = state, error
        else:
            item.native_receipt_turn_id = receipt
            item.native_unsent = native_unsent and item.state == "queued" and state == "waiting_user"
            item.state = state
            item.error = error
            if native_dispatch_pending is not None:
                item.native_dispatch_pending = native_dispatch_pending
            if native_steer_phase is not None:
                item.native_steer_phase = native_steer_phase
            if native_steer_turn_id is not None:
                item.native_steer_turn_id = native_steer_turn_id
            if state == "queued" or state in TERMINAL_STATES or receipt:
                item.native_dispatch_pending = False
                item.native_steer_phase = ""
                item.native_steer_turn_id = ""
            if state == "queued":
                item.started_at = 0
                item.completed_at = 0
            elif state in ("running", "native_submitting"):
                item.started_at = item.started_at or now
                item.completed_at = 0
            elif state in TERMINAL_STATES:
                # A replay of the same receipt isn't a new completion. In
                # particular, don't keep extending its dedup retention window.
                item.completed_at = item.completed_at if old[0] == state and item.completed_at else now
        current = (item.state, item.error, item.started_at, item.completed_at, item.native_dispatch_pending,
                   item.native_steer_phase, item.native_steer_turn_id, item.native_unsent, item.native_receipt_turn_id)
        # Never debounce a real transition: receipt IDs, unsent markers and
        # steering phases must reach durable storage before the next action.
        if (current == old and item.protected_payload and self._committed_version is not None
                and self._committed_version == _queue_version(self.path)):
            return item
        try:
            self.save(just_finished=item if state in TERMINAL_STATES else None)
        except Exception:
            (item.state, item.error, item.started_at, item.completed_at, item.native_dispatch_pending,
             item.native_steer_phase, item.native_steer_turn_id, item.native_unsent, item.native_receipt_turn_id) = old
            raise
        return item

    def pause_desktop_items_on_startup(self) -> list[CodexQueueItem]:
        """Do not replay a previous process's desktop UI work on launch."""
        if self.load_error:
            return []
        paused: list[CodexQueueItem] = []
        before: list[tuple[CodexQueueItem, str, str]] = []
        for item in self.items:
            if item.delivery_mode not in ("desktop", "cdp"):
                continue
            if item.state == "queued":
                before.append((item, item.state, item.error))
                item.state = "waiting_user"
                item.error = "Bridge 已重新启动，未确认此前发送；请先检查电脑，确认未发送后再重试"
            elif item.state == "waiting_unlock" and item.error != "电脑已锁屏，等待解锁":
                before.append((item, item.state, item.error))
                item.state = "waiting_user"
            else:
                continue
            paused.append(item)
        if paused:
            try:
                self.save()
            except Exception:
                for item, state, error in before:
                    item.state, item.error = state, error
                raise
        return paused

    def retry(self, queue_id: str) -> tuple[CodexQueueItem | None, bool]:
        item = self.get(queue_id)
        if item is None or item.state != "waiting_user" or (
                item.delivery_mode == "native_queue" and not item.can_retry_native()):
            return item, False
        self.transition(queue_id, "queued")
        item.native_wake_allowed = item.delivery_mode == "native_queue"
        return item, True

    def cancel(self, queue_id: str) -> tuple[CodexQueueItem | None, bool]:
        item = self.get(queue_id)
        if item is None:
            return None, False
        if item.state not in ("queued", "waiting_unlock", "waiting_user"):
            return item, False
        return self.transition(queue_id, "canceled"), True

    def reorder_local(self, thread_id: str, before: list[str], after: list[str]) -> None:
        slots = [i for i, item in enumerate(self.items) if item.thread_id == thread_id and item.state == "queued"]
        rows = {self.items[i].queue_id: self.items[i] for i in slots}
        if (len(before) < 2 or list(rows) != before or len(after) != len(before) or set(rows) != set(after)
                or not all(row.editable_text() for row in rows.values())):
            raise ValueError("排队指令已变化")
        original = list(self.items)
        for slot, key in zip(slots, after):
            self.items[slot] = rows[key]
        try:
            self.save()
        except Exception:
            self.items = original
            raise

    def position(self, target: CodexQueueItem) -> int:
        if target.state == "native_queued":
            return target.native_position
        if target.state in ACTIVE_STATES:
            return 0
        if target.state != "queued":
            return 0
        position = 0
        for item in self.items:
            if item.thread_id != target.thread_id or item.state != "queued":
                continue
            position += 1
            if item is target:
                return position
        return 0

    def public_item(self, item: CodexQueueItem) -> dict[str, object]:
        return item.public(self.position(item))

    def receipt(self, thread_id: str, queue_id: str) -> dict[str, object] | None:
        """Only consult the existing ledger. A miss never grants permission to send."""
        if self.load_error:
            return None
        item = self.get(queue_id)
        if item is not None:
            return self.public_item(item) if item.thread_id == thread_id else None
        record = self.tombstones.get(queue_id)
        if not record or record["threadId"] != thread_id:
            return None
        # Compaction deliberately drops the prompt and images. Older compact
        # receipts may not include a delivery mode; only a pinned turn proves it.
        turn = str(record.get("nativeReceiptTurnId", ""))
        return CodexQueueItem(
            queue_id, thread_id, "", state=str(record["state"]),
            delivery_mode=str(record.get("deliveryMode", "native_queue" if turn else "")),
            native_receipt_turn_id=turn, enqueued_at=int(record.get("enqueuedAt", 0)),
            completed_at=int(record["completedAt"])).public()

    def snapshot(self) -> list[dict[str, object]]:
        # Count only local FIFO entries. The native queue supplies its own
        # positions; running, paused and terminal records never occupy a slot.
        positions: dict[str, int] = {}
        result = []
        for item in self.items:
            if item.state == "queued":
                position = positions.get(item.thread_id, 0) + 1
                positions[item.thread_id] = position
            else:
                position = item.native_position if item.state == "native_queued" else 0
            result.append(item.public(position))
        return result

    def _prune_terminal_items(self, *, just_finished: CodexQueueItem | None = None) -> bool:
        cutoff = _now_seconds() - self.DEDUP_RETENTION_SECONDS
        retained = {key: value for key, value in self.tombstones.items()
                    if int(value.get("completedAt", 0) or 0) >= cutoff}
        changed = len(retained) != len(self.tombstones)
        self.tombstones = retained
        terminal = [item for item in self.items if item.state in TERMINAL_STATES]
        excess = len(terminal) - self.terminal_limit
        if excess <= 0:
            return changed
        # FIFO insertion order is not completion order across threads. Keep
        # the new receipt even if the clock has only one-second resolution.
        terminal.sort(key=lambda item: (item is just_finished, item.completed_at or item.enqueued_at))
        for item in terminal[:excess]:
            completed = item.completed_at or item.enqueued_at
            if completed >= cutoff:
                self.tombstones[item.queue_id] = {
                    "queueId": item.queue_id, "threadId": item.thread_id,
                    "deliveryMode": item.delivery_mode, "enqueuedAt": item.enqueued_at,
                    "state": "unconfirmed" if item.state == "delivered" else item.state,
                    "nativeReceiptTurnId": item.native_receipt_turn_id, "completedAt": completed,
                    "signatureProtected": self.protect(self._signature(item)),
                }
        remove_ids = {id(item) for item in terminal[:excess]}
        self.items = [item for item in self.items if id(item) not in remove_ids]
        return True
