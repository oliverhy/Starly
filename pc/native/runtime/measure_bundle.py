"""Measure the local packaged preflight, including bootstrapper and all children.

The isolated APPDATA intentionally has no profile. Exit code 3 with 'profile'
is the only permitted outcome. Windows process I/O counts include pipes and
cached writes: do not equate them with physical SSD wear.
"""
import argparse
import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import tempfile
import time


class Accounting(c.Structure):
    _fields_ = [(key, c.c_uint64) for key in ("user", "kernel", "u", "k")] + [
        (key, w.DWORD) for key in ("faults", "total", "active", "ended")] + [
        (key, c.c_uint64) for key in ("reads", "writes", "other", "read_b", "written_b", "other_b")]


def main(args):
    api = c.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.restype = w.HANDLE
    api.GetCurrentProcess.restype = w.HANDLE
    api.AssignProcessToJobObject.argtypes = (w.HANDLE, w.HANDLE)
    api.QueryInformationJobObject.argtypes = (w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.c_void_p)
    api.CloseHandle.argtypes = (w.HANDLE,)
    job = api.CreateJobObjectW(None, None)
    if not job or not api.AssignProcessToJobObject(job, api.GetCurrentProcess()):
        raise c.WinError(c.get_last_error())

    def snapshot():
        info = Accounting()
        if not api.QueryInformationJobObject(job, 8, c.byref(info), c.sizeof(info), None):
            raise c.WinError(c.get_last_error())
        return info

    counts = {"onefile": [], "directory": []}
    with tempfile.TemporaryDirectory(prefix="starly-io-") as folder:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("STARLY_", "PYTHON"))}
        for key in ("HOME", "APPDATA", "CODEX_HOME", "USERPROFILE", "LOCALAPPDATA", "TMP", "TEMP"):
            env[key] = folder
        for i in range(args.rounds):
            pair = [("onefile", args.single), ("directory", args.directory)]
            for label, path in pair[::(-1 if i%2 else 1)]:
                exe = path.resolve(strict=True)
                report = Path(folder) / f"{i}-{label}.json"
                a = snapshot()
                t = time.perf_counter()
                code = subprocess.run([exe, "--check-migration", "--report=" + str(report)],
                                      cwd=folder, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                                      timeout=60, check=False).returncode
                duration = (time.perf_counter() - t)*1000
                b = snapshot()
                data = json.loads(report.read_bytes())
                if (code != 3 or data["ready"] or data["profileValid"] or "profile" not in data["issues"]
                        or "package" in data["issues"] or b.total <= a.total or b.active != a.active):
                    raise RuntimeError("unexpected preflight outcome")
                counts[label].append([round(duration, 2), b.written_b - a.written_b, b.writes - a.writes])
    api.CloseHandle(job)
    for label, values in counts.items():
        print(label, "ms / write bytes / write calls", values, "median:", list(map(median, zip(*values))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("single", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--rounds", type=int, default=3, choices=range(1, 11))
    main(parser.parse_args())
