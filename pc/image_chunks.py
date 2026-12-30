from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import time
from dataclasses import dataclass, field

CHUNK_CHARS = 256 * 1024
MAX_BYTES = 6 * 1024 * 1024
MAX_IMAGES = 9
MAX_BATCH_BYTES = 12 * 1024 * 1024
MAX_TRANSFERS = 4
MAX_PER_OWNER = 2
TTL_SECONDS = 60.0
_BASE64 = re.compile(r"^[A-Za-z0-9+/]*={0,2}$")
_MIMES = {"image/jpeg", "image/png", "image/webp", "image/gif"}


@dataclass
class _ImageTransfer:
    mime_type: str
    size: int
    count: int
    digest: str
    parts: list[str] = field(default_factory=list)
    data_url: str = ""


@dataclass
class _ImageBatch:
    operation: str
    total: int
    updated_at: float
    images: list[_ImageTransfer] = field(default_factory=list)
    create_claimed: bool = False
    queued: bool = False


class ImageChunkReceiver:
    """Bounded in-memory reassembly for authenticated, ordered image chunks."""

    def __init__(self) -> None:
        self.transfers: dict[tuple[object, str], _ImageBatch] = {}

    def clear_owner(self, owner: object) -> None:
        self.transfers = {key: value for key, value in self.transfers.items() if key[0] is not owner}

    def mark_queued(self, owner: object, request_id: str) -> None:
        batch = self.transfers.get((owner, request_id))
        if batch and batch.operation == "codex_image_send":
            batch.queued = True

    def _expire(self, now: float) -> None:
        self.transfers = {key: value for key, value in self.transfers.items()
                          if now - value.updated_at <= TTL_SECONDS}

    def add(self, owner: object, message: dict[str, object], *, staged: bool = False) -> bool:
        transfer_id = str(message.get("transferId", ""))
        request_id = str(message.get("originalRequestId", ""))
        mime = str(message.get("imageMimeType", "")).lower()
        digest = str(message.get("sha256", "")).lower()
        operation = str(message.get("originalOperation", "codex_image_send"))
        data = str(message.get("data", ""))
        try:
            size = int(message.get("imageBytes", 0))
            index = int(message.get("chunkIndex", -1))
            count = int(message.get("chunkCount", 0))
        except (TypeError, ValueError, OverflowError):
            raise ValueError("图片分块信息无效") from None
        chars = ((size + 2) // 3) * 4
        expected_count = (chars + CHUNK_CHARS - 1) // CHUNK_CHARS
        key = (owner, transfer_id)
        total = message.get("imageBatchCount", 1)
        position = message.get("imageBatchIndex", 0)
        if (not transfer_id or len(transfer_id) > 256 or request_id != transfer_id or
                type(total) is not int or not 1 <= total <= MAX_IMAGES or
                type(position) is not int or not 0 <= position < total or
                mime not in _MIMES or operation not in ("codex_image_send", "codex_create") or
                size <= 0 or size > MAX_BYTES or
                (not staged and total == 1 and count < 2) or count != expected_count or index < 0 or index >= count or
                not re.fullmatch(r"[a-f0-9]{64}", digest)):
            self.transfers.pop(key, None)
            raise ValueError("图片分块信息无效")
        expected = chars - CHUNK_CHARS * index if index == count - 1 else CHUNK_CHARS
        if len(data) != expected or not _BASE64.fullmatch(data) or (index < count - 1 and "=" in data):
            self.transfers.pop(key, None)
            raise ValueError("图片分块长度或编码无效")
        now = time.monotonic()
        self._expire(now)
        batch = self.transfers.get(key)
        if batch is None:
            # Keep successful uploads briefly for identical commit retries, but
            # never let them block subsequent messages behind the inflight cap.
            if not index and not position:
                self.transfers = {k: b for k, b in self.transfers.items()
                                  if not (b.queued and (k[0] is owner or len(self.transfers) >= MAX_TRANSFERS))}
            if (position != 0 or index != 0 or len(self.transfers) >= MAX_TRANSFERS or
                    sum(1 for candidate in self.transfers if candidate[0] is owner) >= MAX_PER_OWNER):
                raise ValueError("图片分块缺失或队列已满")
            batch = _ImageBatch(operation, total, now)
            self.transfers[key] = batch
        if batch.create_claimed:
            raise ValueError("新任务已提交或状态待确认，请先检查任务列表")
        if batch.operation != operation or batch.total != total:
            raise ValueError("图片组信息不一致")
        if position >= len(batch.images):
            if position != len(batch.images) or index or (position and not batch.images[-1].data_url):
                raise ValueError("图片分块缺失，请重试")
            if sum(image.size for image in batch.images) + size > MAX_BATCH_BYTES:
                self.transfers.pop(key, None)
                raise ValueError("图片合计不能超过 12 MB")
            batch.images.append(_ImageTransfer(mime, size, count, digest))
        transfer = batch.images[position]
        if (transfer.mime_type != mime or transfer.size != size or transfer.count != count or
                not hmac.compare_digest(transfer.digest, digest)):
            self.transfers.pop(key, None)
            raise ValueError("图片分块信息不一致")
        last = position == total - 1 and index == count - 1
        if transfer.data_url or index < len(transfer.parts):
            offset = transfer.data_url.find(",") + 1 + index * CHUNK_CHARS
            previous = transfer.data_url[offset:offset + expected] if transfer.data_url else transfer.parts[index]
            if hmac.compare_digest(previous, data):
                batch.updated_at = now
                return last and bool(transfer.data_url)
            self.transfers.pop(key, None)
            raise ValueError("图片分块重复且内容不一致")
        if index != len(transfer.parts):
            self.transfers.pop(key, None)
            raise ValueError("图片分块缺失，请重试")
        transfer.parts.append(data)
        batch.updated_at = now
        if len(transfer.parts) == count:
            encoded = "".join(transfer.parts)
            try:
                raw = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError):
                self.transfers.pop(key, None)
                raise ValueError("图片编码无效") from None
            if len(raw) != size or not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), digest):
                self.transfers.pop(key, None)
                raise ValueError("图片完整性校验失败")
            transfer.data_url = f"data:{mime};base64,{encoded}"
            transfer.parts.clear()
        return last and bool(transfer.data_url)

    def get(self, owner: object, transfer_id: str, request_id: str,
            operation: str = "codex_image_send", claim_create: bool = False,
            image_count: object = 1) -> str | list[str]:
        self._expire(time.monotonic())
        if not transfer_id or transfer_id != request_id:
            raise ValueError("图片传输编号不匹配")
        transfer = self.transfers.get((owner, transfer_id))
        if transfer is None or len(transfer.images) != transfer.total or not transfer.images[-1].data_url:
            raise ValueError("图片传输尚未完成，请重新选择并发送")
        if type(image_count) is not int or image_count != transfer.total:
            raise ValueError("图片数量不匹配，请重新发送")
        if transfer.operation != operation:
            raise ValueError("图片传输用途不匹配")
        if claim_create:
            if operation != "codex_create" or transfer.create_claimed:
                raise ValueError("新任务已提交或状态待确认，请先检查任务列表")
            # Claim before invoking Codex; never replay an uncertain create.
            transfer.create_claimed = True
        transfer.updated_at = time.monotonic()
        return (transfer.images[0].data_url if transfer.total == 1 else
                [image.data_url for image in transfer.images])


STAGE_TTL_SECONDS = 600


@dataclass(frozen=True)
class _StagedImage:
    url: str
    size: int
    digest: str
    expires: float


class ImageStagingCache:
    """Connection-local scratch space. Uploads never enqueue or invoke Codex."""

    def __init__(self) -> None:
        self.chunks = ImageChunkReceiver()
        self.ready: dict[tuple[object, str], _StagedImage] = {}

    def expire(self) -> None:
        now = time.monotonic()
        self.chunks._expire(now)
        self.ready = {k: v for k, v in self.ready.items() if v.expires > now}

    def clear_owner(self, owner: object) -> None:
        self.chunks.clear_owner(owner)
        self.ready = {k: v for k, v in self.ready.items() if k[0] is not owner}

    def release(self, owner: object, stage_id: str) -> None:
        self.ready.pop((owner, stage_id), None)
        self.chunks.transfers.pop((owner, stage_id), None)

    def add(self, owner: object, frame: dict[str, object]) -> bool:
        self.expire()
        stage_id = str(frame.get("transferId", ""))
        key = (owner, stage_id)
        if (not isinstance(frame.get("transferId"), str) or not stage_id or
                frame.get("originalRequestId") != stage_id or
                frame.get("originalOperation", "codex_image_stage") != "codex_image_stage" or
                any(type(frame.get(field)) is not int for field in ("chunkIndex", "chunkCount", "imageBytes")) or
                "imageBatchCount" in frame or "imageBatchIndex" in frame):
            raise ValueError("预上传图片编号无效")
        previous = self.ready.get(key)
        if previous:
            if (previous.digest != frame.get("sha256") or previous.size != frame.get("imageBytes") or
                    not previous.url.startswith(f'data:{frame.get("imageMimeType")};base64,')):
                raise ValueError("请重新上传图片")
            return True
        if not self.chunks.add(owner, {**frame, "originalOperation": "codex_image_send"}, staged=True):
            return False
        image = self.chunks.transfers.pop(key).images[0]
        own = [v for k, v in self.ready.items() if k[0] is owner]
        if (len(own) >= MAX_IMAGES * 3 or len(self.ready) >= MAX_IMAGES * 8 or
                sum(v.size for v in own) + image.size > MAX_BATCH_BYTES * 2 or
                sum(v.size for v in self.ready.values()) + image.size > MAX_BATCH_BYTES * 5):
            raise ValueError("电脑暂存空间不足，请移除未使用的图片再重试")
        self.ready[key] = _StagedImage(image.data_url, image.size, image.digest,
                                       time.monotonic() + STAGE_TTL_SECONDS)
        return True

    def resolve(self, owner: object, ids: object, total: object, *, consume: bool = False) -> str | list[str]:
        self.expire()
        if (not isinstance(ids, list) or type(total) is not int or not 1 <= total <= MAX_IMAGES or
                len(ids) != total or not all(isinstance(i, str) and 0 < len(i) <= 256 for i in ids) or
                len(set(ids)) != total):
            raise ValueError("预上传图片列表无效")
        images = [self.ready[(owner, i)] for i in ids if (owner, i) in self.ready]
        if len(images) != total:
            raise ValueError("预上传图片已过期，请重新上传")
        if sum(image.size for image in images) > MAX_BATCH_BYTES:
            raise ValueError("图片合计不能超过 12 MB")
        if consume:
            for i in ids:
                self.release(owner, i)
        return images[0].url if total == 1 else [image.url for image in images]
