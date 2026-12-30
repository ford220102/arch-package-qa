#!/usr/bin/env bash
set -euo pipefail
[[ $(id -u) == 0 && ${ARCH_QA_DISPOSABLE_CONTAINER:-} == yes ]]
cd /qa/input
sha256sum -c SHA256SUMS
install -d /qa/out /qa/packages
trap 'rc=$?; set +e; find /qa/work -maxdepth 1 -type f -name "*.log" -exec cp -- "{}" /qa/out/ \; 2>/dev/null; echo "$rc" > /qa/out/build-exit-code; exit "$rc"' EXIT
bash setup.sh 2>&1 | tee /qa/out/build-setup.log
# The source is built only by an ordinary user, no sudo privilege.
useradd --create-home --shell /bin/bash qabuilder
install -d -o qabuilder -g qabuilder -m755 /qa/work
install -m644 -o qabuilder -g qabuilder PKGBUILD EXTERNALLY-MANAGED /qa/work/
# Explicitly enable the locale requested by the reviewed upstream recipe.
sed -i 's/^#en_US.UTF-8 UTF-8/en_US.UTF-8 UTF-8/' /etc/locale.gen
locale-gen
locale -a | grep -ix 'en_US.utf8'
runuser -u qabuilder -- bash -euo pipefail -c 'cd /qa/work; export HOME=/home/qabuilder; makepkg --printsrcinfo' > /qa/out/SRCINFO
runuser -u qabuilder -- bash -euo pipefail -c 'cd /qa/work; export HOME=/home/qabuilder; makepkg --verifysource' 2>&1 | tee /qa/out/verify-source.log
runuser -u qabuilder -- bash -euo pipefail -c 'cd /qa/work; export HOME=/home/qabuilder; shopt -s extglob; source PKGBUILD; startdir=$PWD; SRCDEST=$PWD; verify' 2>&1 | tee /qa/out/sigstore-explicit.log
# Bounded invocation includes PGO/LTO and the unchanged official check() exclusions.
# Retain the full original suite result; diagnose a known upstream intermittent
# test only on failure, without changing PKGBUILD or accepting a failed run.
set +e
runuser -u qabuilder -- bash -euo pipefail -c 'cd /qa/work; export HOME=/home/qabuilder MAKEFLAGS=-j2; timeout --signal=TERM --kill-after=60s 150m makepkg --cleanbuild --check --log' 2>&1 | tee /qa/out/makepkg.log
qa_build_status=("${PIPESTATUS[@]}")
set -e
printf '%s\n' "${qa_build_status[*]}" > /qa/out/makepkg-pipeline-status
if (( qa_build_status[0] != 0 || qa_build_status[1] != 0 )); then
  if grep -Fq 'FAIL: test_basic_multiple_interpreters_deleted_no_reset (test.test_import.SinglephaseInitTests.test_basic_multiple_interpreters_deleted_no_reset)' /qa/out/makepkg.log && [[ -x /qa/work/src/Python-3.14.11/python && ! -L /qa/work/src/Python-3.14.11/python ]]; then
    # CPython issue #131229. These observations cannot turn the build green.
    for attempt in 1 2 3; do
      set +e
      runuser -u qabuilder -- bash -euo pipefail -c 'cd /qa/work/src/Python-3.14.11; export HOME=/home/qabuilder; export LD_LIBRARY_PATH="$PWD"; export LC_CTYPE=en_US.UTF-8; timeout --signal=TERM --kill-after=5s 45s ./python -m unittest -v test.test_import.SinglephaseInitTests.test_basic_multiple_interpreters_deleted_no_reset' > "/qa/out/test-import-diagnostic-${attempt}.log" 2>&1
      diagnostic_rc=$?
      set -e
      printf '%s\n' "$diagnostic_rc" > "/qa/out/test-import-diagnostic-${attempt}.rc"
    done
  fi
  if (( qa_build_status[0] != 0 )); then exit "${qa_build_status[0]}"; fi
  exit "${qa_build_status[1]}"
fi
cd /qa/work
for name in python python-tests; do
  p="$name-3.14.11-1-x86_64.pkg.tar.zst"
  test -s "$p" && test ! -L "$p"
  pacman -Qip "$p" > "/qa/out/$name-candidate-Qip.txt"
  bsdtar -xOf "$p" .BUILDINFO > "/qa/out/$name-candidate-BUILDINFO"
  cp -- "$p" /qa/packages/
done
find /qa/work -maxdepth 1 -type f -name '*.pkg.tar.zst' -printf '%f\n' | sort > /qa/out/all-output-package-names.txt
(cd /qa/packages && sha256sum *.pkg.tar.zst > SHA256SUMS)
cp /qa/packages/SHA256SUMS /qa/out/candidate-SHA256SUMS
python3 -B /qa/input/qualify_packages.py \
  /qa/official/python-3.14.10-1-x86_64.pkg.tar.zst /qa/official/python-tests-3.14.10-1-x86_64.pkg.tar.zst \
  --candidate-runtime /qa/packages/python-3.14.11-1-x86_64.pkg.tar.zst \
  --candidate-tests /qa/packages/python-tests-3.14.11-1-x86_64.pkg.tar.zst > /qa/out/static-qualification.json
printf 'PASS: signed source, build, upstream check(), static archive gate\n' > /qa/out/build-result.txt
