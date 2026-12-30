"""Create a private, consistent backup without stopping the gateway."""
from __future__ import annotations

import argparse
import os
import secrets
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
import zipfile


def backup_gateway(database: Path, pairings: Path, output_dir: Path) -> Path:
    database = database.resolve(strict=True)
    pairings = pairings.resolve(strict=True)
    output_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    output_dir = output_dir.resolve(strict=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    destination = output_dir / f"starly-gateway-{stamp}-{secrets.token_hex(4)}.zip"
    with tempfile.TemporaryDirectory(prefix="starly-backup-", dir=output_dir) as work:
        snapshot = Path(work) / "gateway.sqlite3"
        source = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
        target = sqlite3.connect(snapshot)
        try:
            source.backup(target)
            if target.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise RuntimeError("SQLite backup integrity check failed")
        finally:
            target.close()
            source.close()
        descriptor, name = tempfile.mkstemp(prefix=".starly-backup-", suffix=".tmp", dir=output_dir)
        temporary_archive = Path(name)
        try:
            with os.fdopen(descriptor, "w+b") as output:
                with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                    archive.write(snapshot, "gateway.sqlite3")
                    archive.write(pairings, "pairings.json")
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary_archive, destination)
        finally:
            if temporary_archive.exists():
                temporary_archive.unlink()
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description="Back up Starly Gateway data to a private archive")
    parser.add_argument("--data-dir", type=Path, default=Path("/var/lib/starly-gateway"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--pairings", type=Path, help="Override the pairings.json location")
    args = parser.parse_args()
    archive = backup_gateway(args.data_dir / "gateway.sqlite3",
                             args.pairings or args.data_dir / "pairings.json", args.output_dir)
    print(f"Backup created: {archive}")


if __name__ == "__main__":
    main()
