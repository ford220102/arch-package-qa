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

def archive_path(member):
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
    return PurePosixPath(name)


def expect_type(condition, message):
    if not condition:
        raise ValueError(message)


def application_plan(member, path):
    if APP not in path.parents or CLI in path.parents:
        raise ValueError(f"unexpected archive path: {path}")
    if path == CLI:
        expect_type(member.issym() and member.linkname == "zerotier-one",
                    "unexpected ZeroTier CLI link")
        return path, "symlink", None
    if member.isdir():
        expect_type(path not in EXE, f"expected executable file: {path}")
        return path, "directory", 0o755
    expect_type(member.isreg(), f"unexpected archive member type: {path}")
    return path, "file", 0o755 if path in EXE else 0o644


def member_plan(member):
    path = archive_path(member)
    if path is None:
        return None
    if str(path) in META:
        expect_type(member.isreg(), f"non-regular package metadata: {path}")
        return path, "metadata", None
    if path == APP or path in ANCESTORS:
        expect_type(member.isdir(), f"expected directory: {path}")
        return path, "directory", 0o755
    if path in (DESKTOP, ICON):
        expect_type(member.isreg(), f"expected regular file: {path}")
        return path, "file", 0o644
    return application_plan(member, path)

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

def write_member(archive, root, member, rel, kind, mode):
    if kind == "metadata":
        return
    target = root.joinpath(*rel.parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    if kind == "directory":
        target.mkdir(exist_ok=True)
        target.chmod(0o755)
    elif kind == "symlink":
        target.symlink_to("zerotier-one")
    else:
        with archive.extractfile(member) as source, target.open("xb") as output:
            shutil.copyfileobj(source, output, length=1024*1024)
        if mode == 0o755:
            target.chmod(0o755)
        else:
            target.chmod(0o644)


def normalize_ownership(root):
    for current, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(current, name)
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode):
                path.chmod(0o755)
            elif not stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(info.st_mode):
                raise ValueError(f"unexpected staging type: {path}")
            os.lchown(path, 0, 0)  # makepkg runs package() under fakeroot.
    root.chmod(0o755)
    os.lchown(root, 0, 0)


def stage():
    # The package() caller deliberately enters its empty pkgdir. Never accept
    # filesystem destinations (or archive filenames) from command-line arguments.
    if len(sys.argv) != 1:
        raise ValueError("stage expects the archive on stdin and an empty working directory")
    root = Path.cwd()
    if any(root.iterdir()):
        raise ValueError("destination must be an empty real directory")
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|*") as archive:
        for member, rel, kind, mode in plans(archive):
            write_member(archive, root, member, rel, kind, mode)
    normalize_ownership(root)


if __name__ == "__main__":
    stage()
