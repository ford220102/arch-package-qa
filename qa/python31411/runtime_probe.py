"""Synthetic runtime qualification against the installed Arch interpreter only."""
import importlib
import json
from pathlib import Path
import subprocess
import sys
import sysconfig

version, probe_paths = sys.argv[1:]
assert sys.version.split()[0] == version
assert Path(sys.executable).resolve() == Path('/usr/bin/python3.14')
assert sysconfig.get_config_var('SOABI') == 'cpython-314-x86_64-linux-gnu'
assert Path('/usr/lib/python3.14/EXTERNALLY-MANAGED').is_file()
modules = ('_ssl', '_sqlite3', '_ctypes', '_dbm', '_gdbm', '_bz2', '_lzma', '_decimal', '_zstd', 'tkinter', 'zoneinfo')
imports = {name: importlib.import_module(name).__file__ for name in modules}
from compression import zstd
import sqlite3
import ssl
from zoneinfo import ZoneInfo
assert zstd.decompress(zstd.compress(b'qa')) == b'qa'
with sqlite3.connect(':memory:') as con:
    assert con.execute('select 42').fetchone() == (42,)
assert ssl.create_default_context().verify_mode == ssl.CERT_REQUIRED
assert ZoneInfo('Europe/Warsaw').key == 'Europe/Warsaw'
results = []
for path in probe_paths.split(':'):
    file = Path(path) / ('abi_probe' + sysconfig.get_config_var('EXT_SUFFIX'))
    p = subprocess.run([sys.executable, '-I', '-B', '-c', 'import importlib.util,sys; s=importlib.util.spec_from_file_location("abi_probe",sys.argv[1]); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); assert m.check()==31411', str(file)], check=True)
    results.append(str(file))
libmaps = [x for x in Path('/proc/self/maps').read_text().splitlines() if 'libpython3.14.so' in x]
assert libmaps and all('/usr/lib/libpython3.14.so.1.0' in x and '(deleted)' not in x for x in libmaps)
# Resolve every dynamic ELF shipped in the runtime package. Never run on a host.
paths = subprocess.check_output(['pacman', '-Qlq', 'python'], text=True).splitlines()
validated = []
for raw in paths:
    p = Path(raw)
    if p.is_symlink() or not p.is_file():
        continue
    with p.open('rb') as f:
        if f.read(4) != b'\x7fELF':
            continue
    dynamic = subprocess.check_output(['readelf', '-dW', raw], text=True)
    if '(NEEDED)' not in dynamic:
        continue
    result = subprocess.run(['ldd', raw], text=True, capture_output=True, check=True)
    assert 'not found' not in result.stdout, raw
    validated.append({'path': raw, 'ldd': result.stdout})
assert len(validated) > 60, len(validated)
print(json.dumps({'version': version, 'soabi':sysconfig.get_config_var('SOABI'), 'imports':imports,'extensions':results,'libpython_maps':libmaps,'dynamic_elf':validated}, indent=2))
