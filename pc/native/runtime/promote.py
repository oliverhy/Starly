"""Promote an isolated, tested directory build without overwriting any existing release."""
import argparse
import hashlib
import json
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
PC = HERE.parents[1]


def preflight(exe, folder, name):
    # Neither a real profile nor a running Codex instance is required here.
    env = {k:v for k,v in os.environ.items() if not k.startswith(("STARLY_", "PYTHON"))}
    for key in ("HOME", "APPDATA", "CODEX_HOME", "USERPROFILE", "LOCALAPPDATA", "TMP", "TEMP"):
        env[key] = str(folder)
    path = folder / (name + ".json")
    code = subprocess.run([exe, "--" + name, "--report=" + str(path)], cwd=folder, env=env,
                          creationflags=subprocess.CREATE_NO_WINDOW, timeout=90, check=False).returncode
    info = json.loads(path.read_bytes())
    if name == "self-test":
        required = {"queue", "handoff", "history", "relay", "mp4-poster", "mp4-sampling", "desktop-window",
                    "pairing-qr", "no-autostart-write", "websocket", "loopback-login", "stream-resume"}
        if code or not info["ready"] or not required.issubset(info["checks"]):
            raise RuntimeError("packaged offline smoke test failed")
    elif code != 3 or info["profileValid"] or "profile" not in info["issues"]:
        raise RuntimeError("did not reject missing profile")
    return info


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def promote(source, tag):
    root = PC / ("dist-" + tag)
    archive = root.with_suffix(root.suffix + ".zip")
    if not source.is_relative_to(PC) or root.exists() or archive.exists() or root.is_relative_to(source):
        raise ValueError("need a local source and an unused release name")
    if not (source / "_internal" / "starly_native" / "handoff-v1.json").is_file():
        raise ValueError("expected installed-layout bridge build")
    with tempfile.TemporaryDirectory(dir=source.parent, prefix="verified-") as scratch:
        stage = Path(scratch) / "StarlyBridge"
        shutil.copytree(source, stage)
        for name in ("Check.cmd", "SelfTest.cmd", "Compat.cmd", "README.txt"):
            original = HERE / "launchers" / name
            encoding = "ascii" if name.endswith(".cmd") else "utf-8-sig"
            with (stage / name).open("x", encoding=encoding, newline="\r\n") as f:
                f.write(original.read_text(encoding="utf-8"))
        contents = {p.relative_to(stage):digest(p) for p in sorted(stage.rglob("*")) if p.is_file()}
        with (stage / "SHA256SUMS.txt").open("x", encoding="utf-8") as out:
            for name, value in contents.items():
                out.write(f"{value}  {name.as_posix()}\n")
        contents[Path("SHA256SUMS.txt")] = digest(stage / "SHA256SUMS.txt")
        with tempfile.TemporaryDirectory(prefix="offline-package-") as offline:
            report = preflight(stage / "StarlyBridge.exe", Path(offline), "self-test")
            preflight(stage / "StarlyBridge.exe", Path(offline), "check-migration")
        temp = Path(scratch) / "offline.zip"
        with ZipFile(temp, mode="x", compression=ZIP_DEFLATED, compresslevel=6) as package:
            for name in contents:
                package.write(stage / name, "StarlyBridge/" + name.as_posix())
        with ZipFile(temp) as package:
            if len(contents) != len(package.infolist()):
                raise ValueError("package count")
            for name, checksum in contents.items():
                with package.open("StarlyBridge/" + name.as_posix()) as f:
                    if hashlib.file_digest(f, "sha256").hexdigest() != checksum:
                        raise ValueError("package mismatch")
        if root.exists() or archive.exists():
            raise FileExistsError("refuse to replace existing distribution")
        # Windows rename will not overwrite an existing file or directory.
        stage.rename(root)
        temp.rename(archive)
        print(json.dumps({"directory": str(root), "bytes":sum((root/p).stat().st_size for p in contents),
                          "files":len(contents), "exeSha256":contents[Path("StarlyBridge.exe")],
                          "archive":str(archive), "archiveBytes":archive.stat().st_size,
                          "archiveSha256":digest(archive), "test":report}, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("tag", help="fresh release; no paths")
    args = parser.parse_args()
    if (os.name != "nt" or not 1 <= len(args.tag) <= 72
            or not all(c.isascii() and (c.isalnum() or c in "_-") for c in args.tag)):
        parser.error("requires Windows and a short alphanumeric release tag")
    promote(args.input.resolve(strict=True), args.tag)
