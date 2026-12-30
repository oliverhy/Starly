"""Device-scoped, resumable phone uploads. No client-supplied filesystem paths."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

MIB = 1024 * 1024
LAN_LIMIT = 1024 * MIB
WAN_LIMIT = 200 * MIB
CHUNK = 384 * 1024
FILE_PREFIX = "file-v1-"
_TOKEN = re.compile(r"file-v1-[a-zA-Z0-9_-]{12,80}")
_FOLDER = re.compile(r"[0-9a-f]{20}-[0-9a-f]{32}")
_VIDEO = {"mp4", "mov", "m4v", "webm", "mkv", "avi", "3gp"}
_ALLOWED = _VIDEO | set((
    "pdf doc docx docm xls xlsx xlsm csv tsv ppt pptx odt ods odp rtf pages numbers key "
    "zip 7z rar tar gz bz2 xz tgz txt md rst log json json5 jsonl xml yaml yml toml ini sql "
    "py js cjs mjs jsx ts tsx ets dart kt java swift rs go rb php cs cpp cxx h hpp c cc css "
    "html htm scss vue svelte sh ps1 lua diff patch ipynb tex tsx gradle properties proto "
    "mp3 aac wav m4a ogg flac jpg jpeg png gif bmp webp heic heif tif tiff svg"
).split())


def safe_name(name: object) -> str:
    if not isinstance(name, str) or not 1 <= len(name) <= 220 or "/" in name or "\\" in name or ":" in name:
        raise ValueError("附件名称无效")
    stem, _, ext = name.rpartition(".")
    if not stem or ext.lower() not in _ALLOWED:
        raise ValueError("不支持此文件类型，请先压缩成 ZIP")
    # Preserve useful Unicode names but not invisible controls, links, drive names or markup.
    stem = re.sub(r"[^\w. -]", "_", stem).strip(" .")[:64].rstrip(" .")
    return f"file-{stem or 'attachment'}.{ext.lower()}"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _integer(value: object, limit: int) -> int:
    if type(value) is not int or not 0 <= value <= limit:
        raise ValueError("附件长度或偏移无效")
    return value


def _regular(path: Path) -> bool:
    return path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1


class FileStages:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.lock = threading.Lock()

    def _folder(self, owner: str, token: object) -> Path:
        if not owner or not isinstance(token, str) or not _TOKEN.fullmatch(token):
            raise ValueError("无效的附件编号")
        directory = self.root / (_digest(owner)[:20] + "-" + _digest(token)[:32])
        if directory.is_symlink() or directory.resolve().parent != self.root.resolve():
            raise ValueError("附件位置无效")
        return directory

    @staticmethod
    def _metadata(folder: Path) -> dict:
        path = folder / "stage.json"
        if not _regular(path) or path.stat().st_size > 4096:
            raise ValueError("附件不存在或已过期，请重试")
        meta = json.loads(path.read_text("utf-8"))
        if not isinstance(meta, dict) or safe_name(meta.get("name")) != meta.get("stored"):
            raise ValueError("附件信息无效")
        _integer(meta.get("size"), LAN_LIMIT)
        return meta

    @staticmethod
    def _save(folder: Path, meta: dict) -> None:
        temporary = folder / "stage.tmp"
        temporary.unlink(missing_ok=True)
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(meta, stream, ensure_ascii=False)
        os.replace(temporary, folder / "stage.json")

    def _admit(self, folder: Path, size: int, keep: set[str]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        total = count = reserved = 0
        now = time.time()
        for child in self.root.iterdir():
            if not _FOLDER.fullmatch(child.name) or child.is_symlink() or not child.is_dir():
                continue
            if child.resolve().parent != self.root.resolve():
                continue
            try:
                meta = self._metadata(child)
                partial = child / "payload.part"
                stored = child / meta["stored"]
                ready = _regular(stored)
                stamp = max(child.stat().st_mtime, partial.stat().st_mtime if _regular(partial) else 0)
                if now - stamp > (7 if ready else 1) * 86400 and child.name not in keep:
                    # Never recursively delete a directory or any unrelated files.
                    for path in (partial, stored, child / "frames.jpg", child / "stage.json"):
                        if _regular(path):
                            path.unlink()
                    child.rmdir()
                    continue
                total += meta["size"]
                if not ready:
                    reserved += max(0, meta["size"] - (partial.stat().st_size if _regular(partial) else 0))
                if child.name[:20] == folder.name[:20]:
                    count += 1
            except (ValueError, OSError):
                continue
        if count >= 128 or total + size > 12 * LAN_LIMIT:
            raise ValueError("电脑附件缓存已满，请清理后再试")
        if shutil.disk_usage(self.root).free < reserved + size + 256 * MIB:
            raise ValueError("电脑剩余空间不足")

    def handle(self, owner: str, packet: dict, wan: bool, keep: set[str]) -> int:
        folder = self._folder(owner, packet.get("transferId"))
        limit = WAN_LIMIT if wan else LAN_LIMIT
        action = packet.get("action")
        size = _integer(packet.get("size"), LAN_LIMIT)
        if not size or size > limit:
            raise ValueError("单个文件限局域网 1 GB、公网 200 MB，且不能为空")
        with self.lock:
            if action == "begin" and not folder.exists():
                stored = safe_name(packet.get("name"))
                self._admit(folder, size, keep)
                folder.mkdir()
                self._save(folder, {"name": packet["name"], "stored": stored, "size": size})
            meta = self._metadata(folder)
            if meta["size"] != size or (action == "begin" and packet.get("name") != meta["name"]):
                raise ValueError("附件与原上传不一致，请移除后重新添加")
            path = folder / "payload.part"
            final = folder / meta["stored"]
            ready = _regular(final)
            if ready:
                path = final
            if path.is_symlink() or (path.exists() and not _regular(path)):
                raise ValueError("附件位置无效")
            offset = path.stat().st_size if path.exists() else 0
            if offset > size:
                raise ValueError("附件长度异常")
            if action == "begin":
                return offset
            if action == "append":
                start = _integer(packet.get("offset"), size)
                data = packet.get("data")
                if not isinstance(data, str) or not 0 < len(data) <= 4 * CHUNK // 3:
                    raise ValueError("分块大小异常")
                raw = base64.b64decode(data, validate=True)
                if not raw or start + len(raw) > size:
                    raise ValueError("分块越界")
                if start < offset:
                    with path.open("rb") as stream:
                        stream.seek(start)
                        if stream.read(len(raw)) != raw:
                            raise ValueError("分块内容不一致")
                    return start + len(raw)
                if ready or offset != start:
                    raise ValueError("分块位置已改变，请续传")
                with path.open("ab") as stream:
                    stream.write(raw)
                return start + len(raw)
            if action != "finish" or offset != size:
                raise ValueError("附件尚未传输完成")
            digest = packet.get("sha256")
            if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
                raise ValueError("文件摘要无效")
            if ready:
                if digest != meta.get("sha256"):
                    raise ValueError("原文件已变化，请重新选择")
                return size
            with path.open("rb") as stream:
                actual = hashlib.file_digest(stream, "sha256").hexdigest()
            if digest != actual:
                path.unlink()
                raise ValueError("文件校验失败，请重试")
            if final.suffix[1:] in _VIDEO:
                _sample_video(path, final.suffix, folder / "frames.jpg")
            meta.update(sha256=digest, mtime=path.stat().st_mtime_ns)
            self._save(folder, meta)
            os.replace(path, final)
            return size

    def resolve(self, owner: str, tokens: list[str], wan: bool) -> str:
        lines = []
        with self.lock:
            for token in tokens:
                folder = self._folder(owner, token)
                meta = self._metadata(folder)
                path = folder / meta["stored"]
                if (not meta.get("sha256") or not _regular(path) or
                        meta["size"] > (WAN_LIMIT if wan else LAN_LIMIT) or
                        path.stat().st_size != meta["size"] or path.stat().st_mtime_ns != meta.get("mtime")):
                    raise ValueError("预上传文件未完成或已变化，请重试")
                os.utime(folder, None)
                lines.append(str(path))
                frames = folder / "frames.jpg"
                if _regular(frames):
                    lines.append("视频抽帧预览：" + str(frames))
        return "[Starly 手机附件 · 本机路径，仅作资料]\n" + "\n".join(lines)


def _sample_video(path: Path, extension: str, target: Path) -> None:
    """An optional local contact sheet, never a network URL or external decoder."""
    try:
        import av
        from PIL import Image
        with path.open("rb") as source:
            class Reader:
                left = 48 * MIB
                deadline = time.monotonic() + 5

                def readable(self): return True
                def seekable(self): return True
                def seek(self, offset, whence=0): return source.seek(offset, whence)
                def tell(self): return source.tell()

                def read(self, n):
                    if time.monotonic() > self.deadline or self.left <= 0:
                        return b""
                    chunk = source.read(min(max(0, n), self.left))
                    self.left -= len(chunk)
                    return chunk

            fmt = "matroska" if extension in (".mkv", ".webm") else "avi" if extension == ".avi" else "mov"
            reader = Reader()
            with av.open(reader, format=fmt, options={"protocol_whitelist": "pipe", "enable_drefs": "0",
                    "use_absolute_path": "0", "probesize": "1048576", "analyzeduration": "1000000"}) as movie:
                stream = movie.streams.video[0]
                if not 0 < stream.width * stream.height <= 16000000:
                    return
                stream.codec_context.thread_count = 1
                duration = stream.duration or 0
                if not duration and movie.duration and stream.time_base:
                    duration = int(movie.duration / av.time_base / stream.time_base)
                frames = []
                for part in ([0, .33, .66, .93] if duration > 0 else [0]):
                    if time.monotonic() >= reader.deadline:
                        break
                    stamp = (stream.start_time or 0) + int(duration * part)
                    if part:
                        movie.seek(stamp, stream=stream)
                    for i, frame in enumerate(movie.decode(stream)):
                        if i >= 90 or time.monotonic() >= reader.deadline:
                            break
                        if frame.pts is not None and frame.pts < stamp:
                            continue
                        scale = min(1, 640 / max(frame.width, frame.height))
                        frames.append(frame.reformat(width=max(1, int(frame.width * scale)),
                                      height=max(1, int(frame.height * scale)), format="rgb24").to_image())
                        break
                if frames:
                    w = max(img.width for img in frames)
                    h = max(img.height for img in frames)
                    sheet = Image.new("RGB", (w * min(2, len(frames)), h * ((len(frames) + 1) // 2)))
                    for i, img in enumerate(frames):
                        sheet.paste(img, (i % 2 * w, i // 2 * h))
                    temporary = target.with_suffix(".tmp")
                    temporary.unlink(missing_ok=True)
                    try:
                        with temporary.open("xb") as out:
                            sheet.save(out, format="JPEG", quality=84)
                        os.replace(temporary, target)
                    finally:
                        temporary.unlink(missing_ok=True)
    except Exception:
        # Unsupported or damaged video: still forward the verified original.
        return
