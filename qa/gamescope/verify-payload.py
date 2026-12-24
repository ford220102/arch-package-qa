import hashlib
import os
import stat
import sys
from pathlib import Path

manifest, root = map(Path, sys.argv[1:])
expected = {}
for line in manifest.read_text(encoding='utf-8').splitlines():
    if line.startswith('symlink '):
        path, target = line[len('symlink '):].split(' -> ', 1)
        expected[path] = ('symlink', target)
    else:
        digest, path, _, _ = line.split()
        expected[path] = ('file', digest)
actual = {}
for path in (root / 'usr').rglob('*'):
    info = path.lstat()
    name = str(path.relative_to(root / 'usr'))
    assert not info.st_mode & (stat.S_ISUID | stat.S_ISGID), name
    assert 'security.capability' not in os.listxattr(path, follow_symlinks=False), name
    if path.is_symlink():
        actual[name] = ('symlink', os.readlink(path))
    elif stat.S_ISREG(info.st_mode):
        actual[name] = ('file', hashlib.sha256(path.read_bytes()).hexdigest())
    elif not stat.S_ISDIR(info.st_mode):
        raise AssertionError(f'Unexpected file type: {name}')
assert actual == expected, (actual.keys() ^ expected.keys(), [k for k in actual.keys() & expected.keys() if actual[k] != expected[k]])
assert not (root / '.INSTALL').exists(), 'Unexpected installation script'
assert not (root / 'usr/share/polkit-1/actions/org.chimeraos.update.policy').exists()
assert not (root / 'usr/bin/steamos-polkit-helpers').exists()
print(f'PASS: exact {len(actual)} payload entries; no privileged modes, capability xattrs, policy, helper directory or install hook')
