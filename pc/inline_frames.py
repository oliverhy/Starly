"""Opt-in, bounded references to existing chat previews, never to arbitrary files."""

import base64
import binascii
import hashlib
import hmac
import io
from collections import OrderedDict

from PIL import Image


class InlineFrames:
    # Shared across paired recipients. A page must not evict its own references.
    MAX_CHARS = 24 * 1024 * 1024
    MAX_ENTRIES = 512
    MAX_FRAME = 256 * 1024
    JPEG = "data:image/jpeg;base64,"

    def __init__(self):
        self.frames = OrderedDict()
        self.chars = 0

    def _reference(self, thread, source, key):
        if (not isinstance(source, str) or not source.startswith(self.JPEG) or
                not 4096 <= len(source) <= len(self.JPEG) + 4 * ((self.MAX_FRAME + 2) // 3)):
            return source
        digest = hmac.new(key, ("starly-frame\0" + thread + "\0" + source).encode(), hashlib.sha256)
        rid = digest.hexdigest()[:32]
        if rid in self.frames:
            self.frames.move_to_end(rid)
            return self.frames[rid][1]
        encoded = source[len(self.JPEG):]
        try:
            raw = base64.b64decode(encoded, validate=True)
            if len(raw) > self.MAX_FRAME or not raw.startswith(b"\xff\xd8\xff"):
                return source
            # Read dimensions only. The actual JPEG is already the Bridge's
            # resized preview, including for user uploads without a local file.
            with Image.open(io.BytesIO(raw), formats=("JPEG",)) as image:
                w, h = image.size
                if not (0 < w <= 720 and 0 < h <= 720):
                    return source
        except (ValueError, OSError, binascii.Error, Image.DecompressionBombError):
            return source
        ref = f"starly-frame:{rid}:{len(raw)}:{w}:{h}"
        self.frames[rid] = (thread, ref, len(raw), encoded)
        self.chars += len(encoded)
        while len(self.frames) > self.MAX_ENTRIES or self.chars > self.MAX_CHARS:
            self.chars -= len(self.frames.popitem(last=False)[1][3])
        return ref

    def project(self, detail, token):
        """Project per recipient, leaving the shared read and replay journal intact."""
        thread = detail.get("id")
        messages = detail.get("messages")
        if not thread or not token or not isinstance(messages, list):
            return detail
        key = token.encode()
        result = None
        remaining_chars, remaining_entries = self.MAX_CHARS, self.MAX_ENTRIES
        references = {}
        # Prioritize the latest answer. Exceptional oversized pages keep the
        # original format for excess images rather than shipping expired IDs.
        for index in range(len(messages) - 1, -1, -1):
            message = messages[index]
            if not isinstance(message, dict) or message.get("role") not in ("assistant", "user"):
                continue
            images = message.get("images")
            if not images or not isinstance(images, list):
                continue
            projected = []
            for source in images:
                if isinstance(source, str) and source in references:
                    projected.append(references[source])
                    continue
                ref = source
                if remaining_entries and isinstance(source, str) and len(source) - len(self.JPEG) <= remaining_chars:
                    ref = self._reference(str(thread), source, key)
                if ref != source:
                    references[source] = ref
                    remaining_chars -= len(source) - len(self.JPEG)
                    remaining_entries -= 1
                projected.append(ref)
            if projected != images:
                if result is None:
                    result = list(messages)
                result[index] = {**message, "images": projected}
        return {**detail, "messages": result} if result is not None else detail

    def read(self, rid, request):
        frame = self.frames.get(rid)
        if (not frame or request.get("threadId") != frame[0] or request.get("version") != rid or
                request.get("previewMode") != "inlineFrame"):
            raise ValueError("图片预览已失效，请刷新任务")
        self.frames.move_to_end(rid)
        return {"previewMode": "inlineFrame", "version": rid, "offset": 0, "total": frame[2],
                "size": frame[2], "mimeType": "image/jpeg", "data": frame[3]}
