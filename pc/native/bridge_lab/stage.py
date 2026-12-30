"""Stage a side-by-side candidate. Never modify or execute a production program."""
from pathlib import Path
from argparse import ArgumentParser
import hashlib
import shutil
import subprocess
import sys

HERE=Path(__file__).resolve().parent


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def main():
    p=ArgumentParser()
    p.add_argument("--previous",required=True,type=Path)
    p.add_argument("--release",required=True,type=Path)
    p.add_argument("--output",required=True,type=Path)
    args=p.parse_args()
    previous=args.previous.resolve(strict=True)
    release=args.release.resolve(strict=True)
    output=args.output.resolve()
    if output.exists() or output.is_relative_to(previous) or output.is_relative_to(release):
        p.error("expected a new, separate output directory")
    main=previous/"StarlyBridge.exe"
    helper=release/"StarlyQuestion.exe"
    if any(not f.is_file() or f.is_symlink() for f in (main,helper)):
        p.error("expected the desktop bridge and the compiled Rust helper")
    hashes={f.name:digest(f) for f in (main,helper)}
    subprocess.run([sys.executable,"-B","-X","utf8",str(HERE/"check_question.py"),str(helper)],
                   check=True,timeout=120)
    output.mkdir(parents=True,exist_ok=False)
    for src in (helper,main):
        dst=output/src.name
        with src.open("rb") as inp,dst.open("xb") as out:
            shutil.copyfileobj(inp,out)
        if digest(dst)!=hashes[src.name]:
            raise RuntimeError("build changed during staging")
        print(dst.name, dst.stat().st_size, hashes[src.name])


if __name__=="__main__":
    main()
