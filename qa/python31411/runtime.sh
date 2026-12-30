#!/usr/bin/env bash
set -euo pipefail
[[ $(id -u) == 0 && ${ARCH_QA_DISPOSABLE_CONTAINER:-} == yes ]]
cd /qa/input
sha256sum -c SHA256SUMS
install -d /qa/out
trap 'rc=$?; echo "$rc" > /qa/out/runtime-exit-code; exit "$rc"' EXIT
# The signed minimal Arch image excludes documentation and may omit the
# /usr/share/man directory. Qualify the entire package, not the minified
# container: remove only active NoExtract directives in this disposable
# runtime container BEFORE the normal signed installation. Never weaken or
# skip pacman -Qkk; record exact policy before and after.
pacman-conf NoExtract > /qa/out/runtime-noextract-before.txt
cp -- /etc/pacman.conf /qa/pacman.conf.before
sed -i -E '/^[[:space:]]*NoExtract[[:space:]]*=/d' /etc/pacman.conf
pacman-conf NoExtract > /qa/out/runtime-noextract-after.txt
test ! -s /qa/out/runtime-noextract-after.txt
# Signature policy must remain unchanged, and setup verifies it again.
diff -u <(grep -E '^[[:space:]]*(SigLevel|LocalFileSigLevel|RemoteFileSigLevel)' /qa/pacman.conf.before) <(grep -E '^[[:space:]]*(SigLevel|LocalFileSigLevel|RemoteFileSigLevel)' /etc/pacman.conf)
bash setup.sh 2>&1 | tee /qa/out/runtime-setup.log
(cd /qa/packages && sha256sum -c SHA256SUMS)
# A distinct container simulates the requested starting state (python-tests absent).
cd /qa/official
pacman -U --noconfirm python-3.14.10-1-x86_64.pkg.tar.zst | tee /qa/out/baseline-transaction.log
if pacman -Q python-tests >/dev/null 2>&1; then echo 'Unexpected baseline python-tests installed'; exit 65; fi
# Prove the baseline package itself created/restored its man payload.
[[ -d /usr/share/man && -d /usr/share/man/man1 && -f /usr/share/man/man1/python3.14.1.gz && ! -L /usr/share/man/man1/python3.14.1.gz ]]
mkdir -p /qa/abi/base /qa/abi/new
cat > /qa/abi/abi_probe.c <<'C'
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject *check(PyObject *self, PyObject *args) {return PyLong_FromLong(31411);}
static PyMethodDef methods[] = {{"check", check, METH_NOARGS, "ABI smoke"}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef module = {PyModuleDef_HEAD_INIT, "abi_probe", NULL, -1, methods};
PyMODINIT_FUNC PyInit_abi_probe(void) {return PyModule_Create(&module);}
C
build_extension() {
  local target=$1
  gcc -shared -fPIC $(python3-config --cflags) /qa/abi/abi_probe.c $(python3-config --ldflags) -o "$target/abi_probe$(python3-config --extension-suffix)"
}
smoke() {
  local tag=$1 version=$2 paths=$3
  pacman -Q python | tee "/qa/out/$tag-version.txt"
  pacman -Qkk python 2>&1 | tee "/qa/out/$tag-integrity.txt"
  python -I -B /qa/input/runtime_probe.py "$version" "$paths" > "/qa/out/$tag-smoke.json"
  python -I -m venv --without-pip "/qa/abi/venv-$tag"
  "/qa/abi/venv-$tag/bin/python" -I -c 'import sys; assert sys.prefix != sys.base_prefix; import ssl, sqlite3, compression.zstd'
  pacman -T bzip2 expat gdbm libffi libnsl libxcrypt openssl-3 zlib tzdata mpdecimal zstd
  readelf -dW /usr/lib/libpython3.14.so.1.0 | grep -F 'libpython3.14.so.1.0'
}
build_extension /qa/abi/base
smoke baseline 3.14.10 /qa/abi/base
# Use an ephemeral local signing key ONLY for QA artifacts, never trust it outside this runner.
keyhome=$(mktemp -d)
chmod 700 "$keyhome"
gpg --homedir "$keyhome" --batch --pinentry-mode loopback --passphrase '' --quick-generate-key 'Disposable Python package QA' ed25519 sign 1d
fingerprint=$(gpg --homedir "$keyhome" --batch --with-colons --list-secret-keys | awk -F: '$1=="fpr"{print $10;exit}')
[[ "$fingerprint" =~ ^[0-9A-F]{40}$ ]]
gpg --homedir "$keyhome" --batch --armor --export "$fingerprint" > /qa/abi/qa-public.asc
pacman-key --add /qa/abi/qa-public.asc
pacman-key --lsign-key "$fingerprint"
cd /qa/packages
for pkg in python-3.14.11-1-x86_64.pkg.tar.zst python-tests-3.14.11-1-x86_64.pkg.tar.zst; do
  gpg --homedir "$keyhome" --batch --pinentry-mode loopback --passphrase '' --local-user "$fingerprint" --detach-sign "$pkg"
  pacman-key --verify "$pkg.sig" "$pkg"
done
pacman -U --noconfirm python-3.14.11-1-x86_64.pkg.tar.zst python-tests-3.14.11-1-x86_64.pkg.tar.zst | tee /qa/out/candidate-transaction.log
pacman -Qkk python-tests 2>&1 | tee /qa/out/candidate-tests-integrity.txt
build_extension /qa/abi/new
smoke candidate 3.14.11 /qa/abi/base:/qa/abi/new
# Restore the original absent state of the tests package and the exact trusted official Python.
pacman -R --noconfirm python-tests | tee /qa/out/rollback-tests.log
cd /qa/official
pacman-key --verify python-3.14.10-1-x86_64.pkg.tar.zst.sig python-3.14.10-1-x86_64.pkg.tar.zst
pacman -U --noconfirm python-3.14.10-1-x86_64.pkg.tar.zst | tee /qa/out/rollback-transaction.log
if pacman -Q python-tests >/dev/null 2>&1; then echo 'Rollback failed to restore package absence'; exit 65; fi
smoke rollback 3.14.10 /qa/abi/base:/qa/abi/new
printf 'PASS: actual disposable install, runtime ABI, extensions, resolver, rollback and old package integrity\n' > /qa/out/runtime-result.txt
