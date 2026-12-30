"""Run the normal PC suite with synthetic state. Never needs a production Bridge."""
import argparse
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--runtime", type=Path, help="Directory of starly_bridge_core.dll")
    mode.add_argument("--compat", action="store_true", help="Use the original Python implementations")
    parser.add_argument("--browser", type=Path, help="Headless test Chromium (no real browser profile)")
    parser.add_argument("--scanner", type=Path)
    parser.add_argument("tests", nargs="*")
    args = parser.parse_args()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT))
    with tempfile.TemporaryDirectory(prefix="starly-pc-suite-") as tmp:
        root = Path(tmp)
        for name in tuple(os.environ):
            if name.startswith("STARLY_"):
                del os.environ[name]
        for key in ("APPDATA", "LOCALAPPDATA", "HOME", "USERPROFILE", "CODEX_HOME"):
            folder = root / key.lower()
            folder.mkdir()
            os.environ[key] = str(folder)
        if args.browser:
            os.environ["STARLY_TEST_BROWSER"] = str(args.browser.resolve(strict=True))
        sample = Path(os.environ["CODEX_HOME"]) / "visualizations" / "2026" / "12" / "26" / "test-thread" / "sample.html"
        sample.parent.mkdir(parents=True)
        sample.write_text('<!doctype html><meta charset="utf-8"><button onclick="this.hidden=true">测试</button>',
                          encoding="utf-8")
        os.environ["STARLY_VISUALIZATION_SAMPLE"] = str(sample)
        from pc import rollout_native_index as scanner, bridge_runtime as runtime
        scan_dll = (args.scanner or scanner.development_dll()).resolve(strict=True)
        os.environ["STARLY_TEST_ROLLOUT_DLL"] = str(scan_dll)
        scanner.development_dll = lambda: scan_dll
        scanner._bundled_scanner.cache_clear()
        if scanner._bundled_scanner() is None:
            raise RuntimeError("selected scanner could not be loaded")
        if args.runtime:
            runtime.core = runtime.Library(args.runtime.resolve(strict=True) / runtime.DLL)
        elif runtime.core is not None:
            raise RuntimeError("unexpected DLL loaded in the compatibility test")
        logging.getLogger("asyncio").setLevel(logging.ERROR)
        loader = unittest.defaultTestLoader
        suite = (loader.loadTestsFromNames(args.tests) if args.tests else
                 loader.discover(str(ROOT / "pc"), top_level_dir=str(ROOT)))
        result = unittest.TextTestRunner(verbosity=0).run(suite)
        skips = [t.id() for t, _ in result.skipped]
        failed = [t.id() for t, _ in result.failures + result.errors]
        print(json.dumps({"engine": "compat" if args.compat else "native", "tests": result.testsRun,
                          "skips": skips, "failed": failed, "counters": runtime.metrics}, sort_keys=True))
        if not args.tests and args.runtime:
            for key in ("page", "replay_push", "replay_read", "queue_state", "queue_transport",
                        "wire_encode", "wire_decode", "ws_client", "ws_server", "relay_wire"):
                if not runtime.metrics[key]:
                    raise RuntimeError("native path not exercised: " + key)
        if not result.wasSuccessful() or any(not args.compat or not name.endswith(
                ".test_gateway_identical_wire_after_single_seal") for name in skips):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
