"""In-place handoff to the native data plane. No service access in preflight.

A report contains only counts and fixed issue codes. Never echo an exception,
queue id, file path, task text, phone identity, endpoint or credential.
"""
from __future__ import annotations

import base64
from collections import Counter
import ctypes
from ctypes import wintypes
from datetime import datetime
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey

if __package__:
    from . import bridge_runtime as runtime
    from .codex_queue import CodexQueueStore, TERMINAL_STATES
    from .gateway_crypto import GatewayCrypto
    from .secret_store import unprotect_secret
else:
    import bridge_runtime as runtime
    from codex_queue import CodexQueueStore, TERMINAL_STATES
    from gateway_crypto import GatewayCrypto
    from secret_store import unprotect_secret


CONFIG = "config.json"
QUEUE = "codex_queue.json"
PROFILE_FILES = (CONFIG, QUEUE)
FORMAT = "starly-handoff-v1"
BACKUPS = "migration-backups"
_COUNTER = ("gateway_last_seq", "gateway_send_counter")
_SECRET = ("token", "gateway_token", "gateway_private_key",
           "gateway_session_token", "gateway_device_credential")
_ID_FIELDS = ("gateway_device_id", "gateway_pairing_id", "gateway_public_key")


def busy(name: str) -> bool:
    """Open an existing mutex for observation only. Do not create one."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenMutexW(0x00100000, False, name)  # SYNCHRONIZE
    if not handle:
        return ctypes.get_last_error() != 2  # unknown state != free
    kernel.CloseHandle(handle)
    return True


def _regular(p: Path, *, directory=False):
    entry = p.lstat()
    if ((getattr(entry, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
            or not (stat.S_ISDIR if directory else stat.S_ISREG)(entry.st_mode)
            or (not directory and entry.st_nlink != 1)):
        raise ValueError("unsafe path")
    return entry


def _mark(root):
    _regular(root, directory=True)
    result = {}
    for name in PROFILE_FILES:
        try:
            s = _regular(root / name)
        except FileNotFoundError:
            if name != QUEUE:
                raise
            result[name] = None
            continue
        result[name] = (s.st_dev, s.st_ino, s.st_mtime_ns, s.st_size)
    return result


def _unique(entries):
    data = dict(entries)
    if len(data) != len(entries):
        raise ValueError("duplicate field")
    return data


def _read_config(root):
    if _regular(root / CONFIG).st_size > 4 << 20:
        raise ValueError("config size")
    obj = json.loads((root / CONFIG).read_text("utf-8"),object_pairs_hook=_unique)
    if not isinstance(obj, dict):
        raise ValueError("config shape")
    return obj


def _config(doc, result):
    # Reuse exactly the key encoding and DPAPI boundary, without calling
    # BridgeConfig.load (it can regenerate missing keys or perform upgrades).
    if any(doc.get(name) for name in _SECRET):
        raise ValueError("plaintext credential")
    if any(not isinstance(doc.get(k), str) or not doc[k].strip() for k in _ID_FIELDS):
        raise ValueError("identity missing")
    if type(doc.get("port")) is not int or not 1 <= doc["port"] <= 65535:
        raise ValueError("port")
    if not re.fullmatch(r"[0-9]{6}", doc.get("pairing_code", "")):
        raise ValueError("pairing code")
    for name in ("autostart_enabled", "gateway_peer_trust_initialized", "native_questions_enabled"):
        if name in doc and type(doc[name]) is not bool:
            raise ValueError("invalid preference")
    protected = {}
    for name in _SECRET:
        value = doc.get(name + "_protected", "")
        if not isinstance(value, str):
            raise ValueError("invalid secret")
        protected[name] = unprotect_secret(value) if value else ""
    if len(protected["token"]) < 32 or len(protected["gateway_token"]) < 32:
        raise ValueError("invalid credential")
    private = GatewayCrypto._load_private_key(protected["gateway_private_key"])
    public = private.public_key().public_bytes(serialization.Encoding.DER,
                                               serialization.PublicFormat.SubjectPublicKeyInfo)
    if not hmac.compare_digest(public, base64.b64decode(doc["gateway_public_key"],validate=True)):
        raise ValueError("identity changed")
    peers = doc.get("gateway_peer_public_keys", {})
    verified = doc.get("gateway_verified_peer_keys", {})
    revoked = doc.get("revoked_phone_ids", [])
    if not isinstance(revoked,list) or any(not isinstance(p,str) or not 0<len(p)<=128 for p in revoked):
        raise ValueError("revocation entries")
    for mapping in (peers,verified):
        if not isinstance(mapping,dict):
            raise ValueError("pairing map")
        for identifier, encoded in mapping.items():
            if not identifier or not isinstance(encoded,str) or not isinstance(
                    serialization.load_der_public_key(base64.b64decode(encoded,validate=True)),X25519PublicKey):
                raise ValueError("peer")
    for identifier, encoded in verified.items():
        if identifier not in revoked and peers.get(identifier,encoded)!=encoded:
            raise ValueError("pin mismatch")
    received = doc.get("gateway_received_counters", {})
    if not isinstance(received,dict) or any(type(v) is not int or v < 0 for v in
            [*(doc.get(k,0) for k in _COUNTER), *received.values()]):
        raise ValueError("counter")
    endpoint=doc.get("gateway_url","")
    if endpoint:
        parsed = urlsplit(endpoint)
        if (not parsed.hostname or parsed.username is not None or parsed.password is not None
                or parsed.scheme != "wss" or parsed.port == 0):
            raise ValueError("gateway")
    result["gatewayConfigured"] = bool(endpoint)
    result["verifiedPins"] = len(verified)
    result["revoked"] = len(set(revoked))
    result["knownPeers"] = len(peers)
    result["questions"] = doc.get("native_questions_enabled",True)
    result["port"] = doc["port"]


def _queue(root, result):
    store = CodexQueueStore(root / QUEUE,read_only=True)
    if store.load_error:
        raise ValueError("queue")
    for row in store.tombstones.values():
        if not re.fullmatch(r"[0-9a-f]{64}",store.unprotect(row["signatureProtected"])):
            raise ValueError("dedup")
    result["queue"] = dict(Counter(item.state for item in store.items))
    result["dedup"] = len(store.tombstones)
    result["pending"] = sum(1 for item in store.items if item.state not in TERMINAL_STATES
                            or item.state == "unconfirmed"
                            or item.pending_text or item.native_steer_phase or item.native_dispatch_pending)
    result["unconfirmed"] = sum(1 for item in store.items if item.state == "unconfirmed")


def inspect(root: Path, *, occupied: bool, require_core: bool = True) -> dict:
    issues = []
    report = {"format":FORMAT,"coreAbi":runtime.ABI if runtime.core is not None else 0,
              "profileValid":False,"occupied":occupied,"issues":issues,"ready":False}
    if require_core and runtime.core is None:
        issues.append("core")
    if any(os.environ.get(n) for n in ("STARLY_GATEWAY_TOKEN","STARLY_GATEWAY_URL","STARLY_GATEWAY_PAIRING_ID")):
        issues.append("override")
    if occupied:
        issues.append("occupied")
    step = "profile"
    try:
        before = _mark(root)
        step = "config"
        _config(_read_config(root),report)
        step = "queue"
        _queue(root,report)
        step = "attachments"
        folder = root / "phone_attachments"
        if os.path.lexists(folder):
            _regular(folder,directory=True)
        step = "changing"
        if _mark(root) != before:
            raise ValueError("changed")
        report["profileValid"] = True
        if report["pending"]:
            issues.append("pending")
    except Exception:
        issues.append(step)
    report["ready"] = not issues
    return report


def save_point(root: Path, *, require_core: bool = True) -> Path:
    """Called only inside the original single-instance lock on explicit takeover.
    Encrypted blobs are copied unchanged. Normal rollback always uses *live*
    files, never this snapshot (old counters and queues cannot be replayed).
    """
    initial = _mark(root)
    if not inspect(root,occupied=False,require_core=require_core)["ready"]:
        raise RuntimeError("blocked")
    parent = root / BACKUPS
    parent.mkdir(exist_ok=True)
    _regular(parent,directory=True)
    tag = datetime.now().strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(5)
    dest = parent / tag
    staging = parent / ("partial-" + tag)
    staging.mkdir()
    hashes = {}
    try:
        for name, source in initial.items():
            if source is None:
                continue
            p = root / name
            out = staging / name
            with p.open("rb") as src, out.open("xb") as f:
                shutil.copyfileobj(src,f,1024*1024)
                f.flush()
                os.fsync(f.fileno())
            with p.open("rb") as src, out.open("rb") as f:
                digest = hashlib.file_digest(src,"sha256").hexdigest()
                if digest != hashlib.file_digest(f,"sha256").hexdigest():
                    raise RuntimeError("copy mismatch")
            hashes[name] = digest
        with (staging / "manifest.json").open("x",encoding="utf-8") as f:
            json.dump({"format":FORMAT,"sha256":hashes},f)
            f.flush()
            os.fsync(f.fileno())
        if _mark(root) != initial:
            raise RuntimeError("changed during check")
        staging.rename(dest)
        return dest
    except BaseException:
        # Only our just-created private staging files, never the live queue.
        for name in (*PROFILE_FILES, "manifest.json"):
            (staging / name).unlink(missing_ok=True)
        staging.rmdir()
        raise


def packaged() -> bool:
    root = getattr(sys,"_MEIPASS",None)
    if not getattr(sys, "frozen", False):
        return False
    return bool(getattr(sys, "_starly_handoff", False) or
                (root and (Path(root)/"starly_native"/"handoff-v1.json").is_file()))


def marker(root: Path) -> Path:
    # Per release so the next upgrade is gated too. Not an authorization token:
    # it only distinguishes an ordinary restart from a first handoff.
    return root / BACKUPS / "native-1-started.json"


def accepted(root: Path) -> bool:
    path = marker(root)
    try:
        _regular(root,directory=True)
        _regular(path.parent,directory=True)
        if _regular(path).st_size>512:
            return False
        row = json.loads(path.read_bytes())
        return (row["format"]==FORMAT and row["build"]==build_id()
                and row["profile"]==profile_id(root))
    except Exception:
        return False


def profile_id(root: Path) -> str:
    doc = _read_config(root)
    values = [doc[k] for k in _ID_FIELDS]
    return hashlib.sha256(runtime.pack(values)).hexdigest()


def build_id() -> str:
    path = Path(sys._MEIPASS) / "starly_native" / "handoff-v1.json"
    return hashlib.sha256(path.read_bytes()).hexdigest()


def mark_started(root: Path) -> None:
    path = marker(root)
    _regular(path.parent,directory=True)
    payload = {"format":FORMAT, "build":build_id(), "profile":profile_id(root)}
    tmp = path.with_name("pending-" + secrets.token_hex(8) + ".tmp")
    with tmp.open("x",encoding="utf-8") as file:
        json.dump(payload,file)
        file.flush()
        os.fsync(file.fileno())
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


_NOTES = {
    "core":"没有载入匹配的 Rust 核心，请使用完整迁移包。",
    "override":"检测到临时网关环境变量，未覆盖既有配对。",
    "occupied":"旧版仍在运行，请等待任务结束，在托盘正常退出旧版。",
    "pending":"发送队列仍有未结束记录。请保留旧版，先核对完成状态；不要重发。",
    "profile":"找不到原配置或数据目录不可用，请在原 Windows 用户下启动。",
    "config":"配对配置、计数或设备身份校验未通过，未重新配对。",
    "queue":"队列或防重发记录校验未通过，未重置队列。",
    "attachments":"附件目录异常，未移动文件。",
    "changing":"检查时文件发生变化，请稍后再试。",
    "port":"原局域网端口被占用，未改用其他端口。",
    "package":"安装包自检失败，请保留旧版。",
    "backup":"无法生成一致的恢复副本，未接管。",
}


def describe(report):
    lines = [_NOTES.get(k, "检查未完成") for k in report["issues"]]
    if not lines:
        lines.append("可接手，尚未切换。")
    if report.get("profileValid"):
        lines += ["", f"原端口 {report['port']} · 已核验设备 {report['verifiedPins']} 台",
                  f"未结束 {report['pending']} 条（其中待确认 {report['unconfirmed']} 条）"
                  f" · 防重发记录 {report['dedup']} 条"]
    return "\n".join(lines)


def report_result(report, argv, notify):
    """Windowed EXEs may lack stdout. Report creation is explicit and exclusive."""
    paths = [p.removeprefix("--report=") for p in argv if p.startswith("--report=")]
    if paths:
        path = Path(paths[0])
        if len(paths)!=1 or not path.is_absolute() or path.suffix.lower()!=".json":
            return 5
        try:
            with path.open("x",encoding="utf-8") as out:
                json.dump(report,out,ensure_ascii=False,indent=2)
        except OSError:
            return 5
    elif sys.stdout is not None:
        print(json.dumps(report,ensure_ascii=False))
    else:
        if report.get("ready") and "checks" in report:
            notify("Starly 离线自检", "程序自检通过。尚未检查现有配对和队列，也未启动服务。")
        else:
            notify("Starly 只读检查", describe(report))
    return 0 if report["ready"] else (2 if report.get("profileValid") else 3)


def check_bundle():
    if not packaged():
        raise ValueError("not packaged")
    root = Path(sys._MEIPASS) / "starly_native"
    manifest = json.loads((root / "handoff-v1.json").read_bytes())
    if manifest["format"]!=FORMAT or runtime.core is None:
        raise ValueError("bundle")
    for name in (runtime.DLL,"starly_rollout_index.dll","starly_channel.exe","StarlyQuestion.exe"):
        path = (Path(sys.executable).parent if name=="StarlyQuestion.exe" else root) / name
        _regular(path)
        with path.open("rb") as f:
            if hashlib.file_digest(f,"sha256").hexdigest()!=manifest["hashes"][name]:
                raise ValueError("package digest")
    return manifest["release"]


def command(host, argv):
    """No mutex creation, start-up changes, profile upgrades or writes on checks."""
    if not ("--self-test" in argv or "--check-migration" in argv):
        return None
    if sum(arg in ("--self-test", "--check-migration") for arg in argv) != 1:
        return 5
    if any(arg not in ("--self-test", "--check-migration") and
           not arg.startswith("--report=") for arg in argv):
        return 5
    try:
        release = check_bundle()
        if "--self-test" in argv:
            if __package__:
                from .bridge_selftest import check
            else:
                from bridge_selftest import check
            info = check(host)
            report = {"ready":True,"issues":[],"checks":info,"coreAbi":runtime.ABI}
        else:
            report = inspect(host.CONFIG_DIR, occupied=busy(host.SINGLE_INSTANCE_MUTEX))
            if report["ready"] and not host.is_port_available(report["port"]):
                report["ready"] = False
                report["issues"].append("port")
        report["release"] = release
    except Exception:
        report = {"ready":False, "issues":["package"]}
    return report_result(report,argv,host.messagebox.showinfo)


def prepare(host, *, background):
    """Run inside the existing Bridge mutex. Never generate new user data.

    This bundle is for an existing installation, not a silent fresh install.
    Restarts after handoff retain the normal recovery rules. No automatic
    registry, hook or helper-path changes, even for an accepted migration.
    """
    def blocked(message):
        if not background:
            host.messagebox.showwarning("Starly 暂不接管",message)
        return False
    try:
        check_bundle()
        root = host.CONFIG_DIR
        restarting = accepted(root)
        if not restarting and background:
            return False
    except Exception:
        return blocked(_NOTES["package"])
    try:
        before = _mark(root)
    except Exception:
        return blocked(_NOTES["profile"])
    report = inspect(root,occupied=False)
    # A previously accepted release may recover its own queue on restart.
    # Do not skip the rest of preflight: damaged state or a second port owner
    # must not lead to a regenerated identity, a new queue or a different port.
    if not report["ready"] and not (restarting and report["issues"] == ["pending"]):
        return blocked(describe(report))
    if not host.is_port_available(report["port"]):
        return blocked(_NOTES["port"])
    try:
        if before != _mark(root):
            return blocked(_NOTES["changing"])
    except Exception:
        return blocked(_NOTES["changing"])
    if restarting:
        host._handoff_profile = before
        return True
    if not host.messagebox.askokcancel(
            "Starly · 切换到 Rust 核心",
            f"已核对原有配对和 {report['dedup']} 条防重发记录，队列空闲。\n\n"
            "继续将先备份原配置和队列，再使用原设备、网关、端口和附件目录。"
            "不改开机启动或 Codex 的提问设置。\n\n"
            "如需回退，请先退出本版，再用 --compat 启动本版或退回旧版。不要还原旧队列。"):
        return False
    try:
        if before != _mark(root):
            return blocked(_NOTES["changing"])
        if not host.is_port_available(report["port"]):
            return blocked(_NOTES["port"])
        save_point(root)
        if before != _mark(root):
            return blocked(_NOTES["changing"])
        host._handoff_profile = before
    except Exception:
        return blocked(_NOTES["backup"])
    return True


def verify_launch(host):
    """Recheck just before and after opening both original data files."""
    wanted = getattr(host, "_handoff_profile", None)
    if wanted is None or wanted != _mark(host.CONFIG_DIR):
        raise RuntimeError(_NOTES["changing"])
