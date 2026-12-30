"""Inspect the final transportable Windows folder & archive, without running them.
Uses PE import directories and archive byte comparisons, not a size heuristic.
"""
from __future__ import annotations
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path,PurePosixPath
import re
import struct
import zipfile

def pe_imports(buf):
    def read(fmt,off):
        return struct.unpack_from('<'+fmt,buf,off)
    assert buf[:2]==b'MZ'
    nt,=read("I",60)
    assert buf[nt:nt+4]==b'PE\0\0'
    arch,nsec,_,_,_,size,flags=read("HHIIIHH",nt+4)
    assert arch==0x8664 and 0<nsec<110 and flags & 2 and not flags & 0x2000
    opt=nt+24
    assert read("H",opt)==(0x20b,) and size>=224
    subsystem,=read("H",opt+68)
    directory_count,=read("I",opt+108)
    assert directory_count>=14
    sections=[read("IIII",opt+size+i*40+8) for i in range(nsec)]
    def at(rva):
        for vsize,start,rawsize,raw in sections:
            if start<=rva<start+max(vsize,rawsize):
                assert rva-start<rawsize
                return raw+rva-start
        raise AssertionError("unexpected PE directory")
    dlls=[]
    for entry,length,nameno in ((1,20,3),(13,32,1)):
        rva,nbytes=read("II",opt+112+entry*8)
        if rva==0: continue
        for k in range(0,nbytes,length):
            desc=read("I"*(length//4),at(rva+k))
            if not any(desc): break
            assert entry!=13 or desc[0]&1
            off=at(desc[nameno])
            end=buf.index(0,off,off+256)
            name=buf[off:end].decode("ascii").lower()
            assert re.match(r"^[a-z0-9_.-]+\.dll$",name)
            dlls.append(name)
    assert dlls
    return subsystem,sorted(set(dlls))

BAD=re.compile(rb"python[0-9.]*\.dll|pythonw?\.exe|_tkinter\.pyd|pyi-runtime|starly_bridge\.py|"
               rb"starly-acceptance\.exe|starly_core\.exe|pyinstaller|python[0-9.]+\.zip",re.I)
NAMES={'starlybridge.exe','starly_channel.exe','starlyquestion.exe'}
DOC={'.md','.txt','.ico','.sha256','.json','.png'}

def sha(data):
    return sha256(data).hexdigest()

def inspect_folder(root):
    files={}
    seen=set()
    duplicates=Counter()
    details={}
    total=0
    for path in sorted(root.rglob("*")):
        assert not path.is_symlink() and not path.stat().st_file_attributes & 0x400
        if path.is_dir(): continue
        key=path.relative_to(root).as_posix()
        duplicates[key.casefold()]+=1
        assert path.name.lower() not in {"config.json","codex_queue.json","gateway-outbox.json"}
        assert path.suffix.lower() in DOC or key.lower() in NAMES,key
        data=path.read_bytes()
        assert data
        assert not re.search(rb"token_protected\s*[\x22']?\s*:\s*[\x22'][A-Za-z0-9+/=]{22,}",data)
        if key.lower() in NAMES:
            assert data[:2]==b"MZ"
            for sample in (data,data[::2],data[1::2]):
                hit=BAD.search(sample)
                assert not hit,(key,hit.group().decode("ascii","replace") if hit else "")
            style,dlls=pe_imports(data)
            if key.lower()=='starlybridge.exe': assert style==2,"GUI subsystem required"
            assert all(not re.search(r"^(python|mscoree|tcl|tk|starly|vcruntime|msvcp\d+|msvcr\d+)",d) for d in dlls)
            assert not any(b"\x00.venv\\" in item or b"\\AppData\\Roaming\\StarlyBridge\\config.json" in item
                           for item in (data,data[::2],data[1::2]))
            details[key]={'bytes':len(data),'sha256':sha(data),'imports':dlls}
            seen.add(key.lower())
        else:
            assert data[:2]!=b'MZ'
        files[key]=sha(data)
        total+=len(data)
    assert duplicates and max(duplicates.values())==1
    assert seen==NAMES,seen^NAMES
    assert set(x.lower() for x in files)==NAMES|{"sha256sums.txt","third-party-notices.txt","readme.md"}
    expected={v+"  "+k for k,v in files.items() if k.lower()!="sha256sums.txt"}
    listed=(root/"SHA256SUMS.txt").read_text(encoding="utf-8-sig").splitlines()
    assert set(listed)==expected and len(listed)==len(expected),"bundle digest list differs"
    assert (root/"THIRD-PARTY-NOTICES.txt").stat().st_size>1000
    return files,details,total

def verify(folder,archive):
    files,details,total=inspect_folder(folder)
    with zipfile.ZipFile(archive) as package:
        assert package.testzip() is None
        packed={}
        for item in package.infolist():
            name=item.filename.replace("\\","/")
            assert not name.startswith("/") and ".." not in PurePosixPath(name).parts
            assert ":" not in name and not item.flag_bits&1
            if item.is_dir(): continue
            assert name not in packed
            packed[name]=sha(package.read(item))
        if packed!=files and all('/' in name for name in packed):
            assert len({n.split('/')[0] for n in packed})==1
            packed={k.split('/',1)[1]:v for k,v in packed.items()}
        assert files==packed,"folder and archive differ"
    return {"files":len(files),"unpackedBytes":total,
            "zipBytes":archive.stat().st_size,"zipSha256":sha(archive.read_bytes()),"PE":details}

if __name__=="__main__":
    if not __debug__: raise SystemExit("requires assertions enabled")
    cli=argparse.ArgumentParser()
    cli.add_argument("folder",type=Path)
    cli.add_argument("archive",type=Path)
    args=cli.parse_args()
    print(json.dumps(verify(args.folder.resolve(strict=True),args.archive.resolve(strict=True)),indent=2))
