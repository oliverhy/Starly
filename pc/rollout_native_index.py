"""Optional, bundled native scanner. No DLL search by PATH or user input."""
from __future__ import annotations

import ctypes as c
from functools import lru_cache
import os
from pathlib import Path
import sys
from typing import Callable


ABI = 1
DLL_NAME = "starly_rollout_index.dll"
BUNDLE_DIRECTORY = "starly_native"
MIN_NATIVE_BYTES = 16 * 1024 * 1024
CATEGORIES = ("detailOffsets", "activityOffsets", "settingsOffsets")
Offsets = dict[str, list[int]]
PrefixScanner = Callable[[Path, int], tuple[Offsets, int] | None]


class _Array(c.Structure):
    _fields_ = [("data", c.POINTER(c.c_uint64)), ("len", c.c_size_t)]


class _View(c.Structure):
    _fields_ = [("end", c.c_uint64), ("detail", _Array), ("activity", _Array),
                ("settings", _Array)]


def development_dll() -> Path:
    return Path(__file__).resolve().parent / "native" / "rollout_index" / "target" / "release" / DLL_NAME


def load_scanner(dll: Path) -> PrefixScanner:
    """Bind our exact library; callers choose a trusted, absolute build/package path."""
    library = c.CDLL(str(dll.resolve(strict=True)))
    version = library.starly_rollout_index_abi
    version.argtypes = []
    version.restype = c.c_uint32
    if version() != ABI:
        raise ValueError("rollout index ABI mismatch")
    scan = library.starly_rollout_index_scan
    scan.argtypes = [c.POINTER(c.c_uint16), c.c_size_t, c.c_uint64]
    scan.restype = c.POINTER(_View)
    free = library.starly_rollout_index_free
    free.argtypes = [c.POINTER(_View)]
    free.restype = None

    def read(path: Path, size: int) -> tuple[Offsets, int] | None:
        if not 0 < size <= 0xFFFF_FFFF_FFFF_FFFF:
            return None
        encoded = os.fspath(path).encode("utf-16-le", "surrogatepass")
        if not encoded or len(encoded) > 2 * 32767:
            return None
        units = len(encoded) // 2
        argv = (c.c_uint16 * units).from_buffer_copy(encoded)
        result = scan(argv, units, size)
        if not result:
            return None
        try:
            view = result.contents
            end = int(view.end)
            if end > size:
                return None
            found: Offsets = {}
            for key, group in zip(CATEGORIES, (view.detail, view.activity, view.settings)):
                if group.len > end or (group.len and not group.data):
                    return None
                offsets = group.data[:group.len] if group.len else []
                if offsets and (offsets[-1] >= end or any(a >= b for a, b in zip(offsets, offsets[1:]))):
                    return None
                found[key] = offsets
            return found, end
        finally:
            free(result)

    return read


@lru_cache(maxsize=1)
def _bundled_scanner() -> PrefixScanner | None:
    if os.name != "nt":
        return None
    package = getattr(sys, "_MEIPASS", None)
    path = (Path(package) / BUNDLE_DIRECTORY / DLL_NAME) if package else development_dll()
    try:
        return load_scanner(path)
    except (OSError, AttributeError, ValueError):
        # Python-only builds, OS/architecture mismatch, or a stale library.
        return None


def scan_cold_prefix(path: Path, size: int) -> tuple[Offsets, int] | None:
    if size < MIN_NATIVE_BYTES:
        return None
    scanner = _bundled_scanner()
    if scanner is None:
        return None
    try:
        return scanner(path, size)
    except (OSError, ValueError, OverflowError, c.ArgumentError):
        return None
