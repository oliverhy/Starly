from pathlib import Path
import argparse
import os
import hashlib
import json
import shutil
import secrets

import PyInstaller.__main__
from PyInstaller.utils.win32 import winutils

try:
    from .bridge_icon import render_bridge_icon, write_bridge_ico
    from .rollout_native_index import BUNDLE_DIRECTORY, DLL_NAME, development_dll, load_scanner
except ImportError:
    from bridge_icon import render_bridge_icon, write_bridge_ico
    from rollout_native_index import BUNDLE_DIRECTORY, DLL_NAME, development_dll, load_scanner


ROOT = Path(__file__).resolve().parent.parent
cli = argparse.ArgumentParser(description="Build the Windows Starly Bridge")
cli.add_argument("--webrtc", action="store_true", help="bundle the optional WebRTC transport")
cli.add_argument("--migration", type=Path, help="directory of the verified x64 Rust components")
cli.add_argument("--installed-layout", action="store_true",
                 help="use a permanent runtime directory, with no onefile extraction per start")
cli.add_argument("--question-helper", type=Path, help="matching Rust StarlyQuestion.exe")
cli.add_argument("--channel-helper", type=Path, help="separately built data-only WebRTC helper")
cli.add_argument("--rust-rollout-index", type=Path, metavar="DLL",
                 help="bundle this build of the optional Rust rollout index scanner")
options = cli.parse_args()
if (options.channel_helper or options.installed_layout) and not options.migration:
    cli.error("--channel-helper and --installed-layout require --migration")
if options.migration:
    if options.webrtc or not options.question_helper:
        cli.error("use --migration DIR with --question-helper EXE, not --webrtc")
    if Path("dist").exists() or Path("build").exists() or Path.cwd().resolve() in (ROOT,ROOT/"pc"):
        cli.error("a new, empty packaging directory is required")

# PE checksums are optional for Windows user-mode executables. Some endpoint
# protection tools briefly lock a newly created EXE at this final rewrite,
# even though packaging has completed, so leave the checksum unset.
winutils.update_exe_pe_checksum = lambda _path: None

icon_output = Path.cwd() / "build" / "bridge-icon"
icon_output.mkdir(parents=True, exist_ok=True)
icon_path = icon_output / "StarlyBridge.ico"
write_bridge_ico(icon_path)
render_bridge_icon(256).save(icon_output / "StarlyBridge.png")

args = [
    "--noconfirm",
    "--clean",
    "--onedir" if options.installed_layout else "--onefile",
    "--windowed",
    "--collect-all", "pypdfium2_raw",
    "--name",
    "StarlyBridge",
    "--icon",
    str(icon_path),
]
native_dll = options.rust_rollout_index
if native_dll is None and development_dll().is_file():
    native_dll = development_dll()
if native_dll is not None:
    try:
        native_dll = native_dll.resolve(strict=True)
        if native_dll.name.lower() != DLL_NAME:
            raise ValueError(f"expected filename {DLL_NAME}")
        load_scanner(native_dll)
    except (OSError, AttributeError, ValueError) as error:
        cli.error(f"cannot bundle the Rust rollout index scanner: {error}")
    args += ["--add-binary", f"{native_dll}{os.pathsep}{BUNDLE_DIRECTORY}"]
if options.migration:
    from pc import bridge_runtime
    if native_dll is None:
        cli.error("the matching Rust rollout index is required")
    runtime = (options.migration / bridge_runtime.DLL).resolve(strict=True)
    channel = (options.channel_helper or options.migration / "starly_channel.exe").resolve(strict=True)
    if channel.name != "starly_channel.exe":
        cli.error("invalid channel helper")
    helper = options.question_helper.resolve(strict=True)
    if helper.name != "StarlyQuestion.exe":
        cli.error("invalid question helper")
    bridge_runtime.Library(runtime)
    manifest = icon_output / "handoff-v1.json"
    hashes = {}
    for binary in (native_dll, runtime, channel, helper):
        with binary.open("rb") as entry:
            hashes[binary.name] = hashlib.file_digest(entry, "sha256").hexdigest()
    manifest.write_text(json.dumps({"format":"starly-handoff-v1","release":secrets.token_hex(8),
                                    "hashes":hashes}),encoding="utf-8")
    for binary in (runtime, channel):
        args += ["--add-binary", f"{binary}{os.pathsep}{BUNDLE_DIRECTORY}"]
    args += ["--add-data", f"{manifest}{os.pathsep}{BUNDLE_DIRECTORY}"]
    # A missing resource must never turn a migration bundle into an
    # ordinary installer that skips the preflight and creates a new profile.
    boot = icon_output / "migration_boot.py"
    boot.write_text("import sys\nsys._starly_handoff = True\n", encoding="utf-8")
    args += ["--runtime-hook", str(boot.resolve())]
    # A data-only WebRTC peer doesn't use media tracks, but attachment
    # previews and uploads *do* still need the existing local video codecs.
    args += ["--collect-all", "av"]
    for module in ("aiortc","pylibsrtp"):
        args += ["--exclude-module",module]
elif options.webrtc:
    # Optional dependency is intentionally absent from normal builds.
    args += ["--collect-all", "aiortc", "--collect-all", "av",
             "--collect-all", "pylibsrtp", "--hidden-import", "pc.webrtc_transport"]
args.append(str(ROOT / "pc" / "starly_bridge.py"))
PyInstaller.__main__.run(args)

if options.migration:
    delivery = Path("dist", "StarlyBridge") if options.installed_layout else Path("dist")
    shutil.copyfile(helper, delivery / helper.name)
    raise SystemExit(0)

# The trusted hook is an independent stdin/stdout program. No GUI, model
# client or network relay dependencies are needed just to answer a question.
PyInstaller.__main__.run([
    "--noconfirm", "--clean", "--onefile", "--console", "--name", "StarlyQuestion",
    "--icon", str(icon_path), str(ROOT / "pc" / "phone_question_hook.py"),
])
