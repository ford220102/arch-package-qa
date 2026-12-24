#!/usr/bin/env python3
"""Stage the pinned Zima archive without trusting its metadata."""
import os
import shutil
import stat
import sys
import tarfile
from pathlib import Path, PurePosixPath

APP = PurePosixPath("opt/ZimaOS Client")
DESKTOP = PurePosixPath("usr/share/applications/zima-linux-client.desktop")
ICON = PurePosixPath("usr/share/icons/hicolor/256x256/apps/zima-linux-client.png")
ZT = APP / "resources/zerotier/x64/zerotier-one"
CLI = ZT.with_name("zerotier-cli")
EXE = {APP / n for n in ("chrome-sandbox", "chrome_crashpad_handler",
                        "libEGL.so", "libGLESv2.so", "libffmpeg.so",
                        "libvk_swiftshader.so", "libvulkan.so.1",
                        "zima-linux-client")} | {ZT}
META = {".PKGINFO", ".MTREE", ".INSTALL", ".BUILDINFO"}
ANCESTORS = {q for p in (APP, DESKTOP, ICON) for q in p.parents
             if q != PurePosixPath(".")}

def member_plan(member):
    name = member.name
    if name.startswith("./"):
        name = name[2:]
    if name in ("", "."):
        if not member.isdir():
            raise ValueError("archive root is not a directory")
        return None
    if name.endswith("/"):
        name = name[:-1]
    if name.startswith("/") or "\\" in name or any(x in ("", ".", "..") for x in name.split("/")):
        raise ValueError(f"unsafe archive path: {member.name!r}")
    path = PurePosixPath(name)
    if name in META:
        if not member.isreg():
            raise ValueError(f"non-regular package metadata: {name}")
        return path, "metadata", None
    if path == APP or path in ANCESTORS:
        if not member.isdir():
            raise ValueError(f"expected directory: {name}")
        return path, "directory", 0o755
    if path in (DESKTOP, ICON):
        if not member.isreg():
            raise ValueError(f"expected regular file: {name}")
        return path, "file", 0o644
    if APP not in path.parents or CLI in path.parents:
        raise ValueError(f"unexpected archive path: {name}")
    if path == CLI:
        if not member.issym() or member.linkname != "zerotier-one":
            raise ValueError("unexpected ZeroTier CLI link")
        return path, "symlink", None
    if member.isdir():
        if path in EXE:
            raise ValueError(f"expected executable file: {name}")
        return path, "directory", 0o755
    if not member.isreg():
        raise ValueError(f"unexpected archive member type: {name}")
    return path, "file", 0o755 if path in EXE else 0o644

def plans(archive):
    seen = set()
    required = EXE | {DESKTOP, ICON, CLI}
    for member in archive:
        plan = member_plan(member)
        if plan is None:
            continue
        path, kind, mode = plan
        if path in seen:
            raise ValueError(f"duplicate archive member: {path}")
        seen.add(path)
        # No script is executed and metadata/xattrs are not applied.
        yield member, path, kind, mode
    if required - seen:
        raise ValueError(f"missing expected files: {required-seen}")

def stage(src, dst):
    root = Path(dst)
    if root.is_symlink() or not root.is_dir() or any(root.iterdir()):
        raise ValueError("destination must be an empty real directory")
    with tarfile.open(src, mode="r|*") as archive:
        for member, rel, kind, mode in plans(archive):
            if kind == "metadata":
                continue
            target = root.joinpath(*rel.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            if kind == "directory":
                target.mkdir(exist_ok=True)
            elif kind == "symlink":
                target.symlink_to("zerotier-one")
            else:
                with archive.extractfile(member) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output, length=1024*1024)
            if kind != "symlink":
                target.chmod(mode)
    for current, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(current, name)
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode):
                path.chmod(0o755)
            elif not stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(info.st_mode):
                raise ValueError(f"unexpected staging type: {path}")
            os.lchown(path, 0, 0)  # makepkg runs package() under fakeroot.
    os.chmod(root, 0o755)
    os.lchown(root, 0, 0)

if __name__ == "__main__":
    stage(sys.argv[1], sys.argv[2])
