"""Exercise the actual Bridge entrypoint, not just the standalone Rust engine."""
import argparse
from pathlib import Path
import sys
import tempfile
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "offline_core"))
import adapter
import regression


def run(root, dll):
    code = adapter.isolated(root)
    from pc import bridge_runtime as native, rollout_native_index as scanner
    candidate = dll.with_name(scanner.DLL_NAME)
    if candidate.exists():
        scanner.development_dll = lambda: candidate
        scanner._bundled_scanner.cache_clear()
    core = native.Library(dll)
    assert native.core is None

    class ShippingReader(adapter.Reference):
        def __init__(self, lib, path, host):
            super().__init__(path, host)
            self.lib = lib

        def page(self, *args, **kw):
            count = native.metrics["page"]
            with mock.patch.object(native, "core", self.lib):
                value = super().page(*args, **kw)
            if native.metrics["page"] != count + 1:
                raise AssertionError("native path not reached")
            return value

        def run(self, op):
            # Both readers intentionally share the host offset index.
            if op != "index":
                raise ValueError("unexpected operation")
            return self.index()

    with mock.patch.object(regression, "Core", ShippingReader):
        regression.run_suite(root, code, core)
        regression.appends(root / "appends.jsonl", code, core)
        regression.attachment_changes(root / "images.jsonl", code, core)
    print("shipping pages", native.metrics["page"], "fallbacks", native.metrics["page_fallback"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("runtime", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="starly-timeline-") as folder:
        run(Path(folder), (args.runtime / "starly_bridge_core.dll").resolve(strict=True))
