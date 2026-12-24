#!/usr/bin/env python3
"""Verify a freshly built Arch package against the pinned public vendor release.
No package contents or install hooks are executed.
"""
import gzip
import hashlib
import pathlib
import re
import subprocess
import sys
import tarfile
from collections import Counter

import repack

META = {".PKGINFO", ".BUILDINFO", ".MTREE", ".INSTALL"}
LICENSE = pathlib.PurePosixPath("usr/share/licenses/zima-linux-client-bin/LICENSE")
LAUNCH = pathlib.PurePosixPath("usr/bin/zima-linux-client")
DEPS = {"c-ares", "ffmpeg", "gtk3", "libevent", "libvpx", "libxslt", "libxss",
        "minizip", "nss", "re2", "snappy", "libnotify", "libappindicator-gtk3", "libcap"}
def digest(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()
def members_from_vendor(path):
    expected = {}
    with tarfile.open(path, "r|*") as archive:
        for member, rel, kind, mode in repack.plans(archive):
            if kind == "metadata":
                continue
            value = digest(archive.extractfile(member)) if kind == "file" else member.linkname if kind == "symlink" else None
            expected[str(rel)] = (kind, mode if kind != "symlink" else 0o777, value)
    assert sum(v[0] == "file" for v in expected.values()) == 80
    expected[str(LICENSE)] = ("file", 0o644, "50ee43661d3be912106e92012f77ad22b6fb7aea73dc0fe7d6eb4e3b64a43a30")
    expected[str(LAUNCH)] = ("symlink", 0o777, "../../opt/ZimaOS Client/zima-linux-client")
    for path in list(expected):
        for parent in pathlib.PurePosixPath(path).parents:
            if str(parent) != ".":
                expected.setdefault(str(parent), ("directory", 0o755, None))
    return expected
def mtree_unescape(value):
    return re.sub(r"\\([0-7]{3})",lambda m:chr(int(m.group(1),8)),value)
def parse_mtree(data):
    defaults = {}
    entries = {}
    for line in gzip.decompress(data).decode("utf-8").splitlines():
        bits = line.split()
        if not bits or bits[0].startswith("#"):
            continue
        if bits[0] == "/set":
            defaults.update(x.split("=",1) for x in bits[1:])
            continue
        if bits[0] == "/unset":
            for key in bits[1:]:
                if key == "all": defaults.clear()
                else: defaults.pop(key,None)
            continue
        name=mtree_unescape(bits[0]).removeprefix("./").rstrip("/")
        values=defaults | dict(x.split("=",1) for x in bits[1:] if "=" in x)
        assert name not in entries, name
        entries[name]=values
    return entries
def main():
    vendor,path=map(pathlib.Path,sys.argv[1:3])
    expected=members_from_vendor(vendor)
    actual={}
    metadata={}
    proc=subprocess.Popen(["zstd","-qdc","--",str(path)],stdout=subprocess.PIPE)
    assert proc.stdout is not None
    with tarfile.open(fileobj=proc.stdout,mode="r|") as archive:
        for m in archive:
            name=m.name.removeprefix("./").rstrip("/")
            assert (m.uid,m.gid)==(0,0), name
            assert not (m.mode&0o7000),name
            if name in ("","."):
                assert m.isdir() and m.mode==0o755
                continue
            if name in META:
                assert m.isfile() and not (m.mode&0o022) and name not in metadata
                metadata[name]=archive.extractfile(m).read()
                continue
            assert name not in actual,name
            if m.isfile(): record=("file",m.mode,digest(archive.extractfile(m)))
            elif m.isdir(): record=("directory",m.mode,None)
            elif m.issym(): record=("symlink",m.mode,m.linkname)
            else: raise ValueError(f"Unexpected member type: {name}")
            actual[name]=record
    # Drain final tar padding before waiting on the decompressor.
    proc.stdout.read()
    proc.stdout.close()
    assert proc.wait()==0
    assert set(metadata)==META, set(metadata)
    assert actual==expected, sorted(k for k in actual.keys()|expected.keys() if actual.get(k)!=expected.get(k))
    pinfo={}
    for line in metadata[".PKGINFO"].decode().splitlines():
        if line.startswith("#") or " = " not in line: continue
        key,value=line.split(" = ",1)
        pinfo.setdefault(key,[]).append(value)
    for k,v in {"pkgname":["zima-linux-client-bin"],"pkgver":["2.0.7-1"],
                "arch":["x86_64"],"license":["MIT"],
                "provides":["zima-linux-client=2.0.7"],"conflict":["zima-linux-client"]}.items():
        assert pinfo[k]==v,(k,pinfo[k])
    assert set(pinfo["depend"])==DEPS
    assert hashlib.sha256(metadata[".INSTALL"]).hexdigest()=="21fdb816dab63b25be3bf6bccd3c0f279263c73231077788d5e55fe5eb94ed70"
    mtree=parse_mtree(metadata[".MTREE"])
    for name,(kind,mode,value) in expected.items():
        fields=mtree[name]
        assert int(fields["uid"])==int(fields["gid"])==0,name
        assert int(fields["mode"],8)==mode,name
        assert fields["type"]=={"file":"file","directory":"dir","symlink":"link"}[kind],name
        if kind=="file": assert fields["sha256digest"]==value,name
        elif kind=="symlink": assert mtree_unescape(fields["link"])==value,name
    assert set(mtree)-set(expected)<=META|{"","."}
    with path.open("rb") as stream: print("Built package SHA256:",digest(stream))
    print("PASS genuine makepkg output metadata, payload identity, owner/modes and MTREE:",dict(Counter(v[0] for v in actual.values())))
    print("No package installation or hook execution.")
if __name__=="__main__":
    main()
