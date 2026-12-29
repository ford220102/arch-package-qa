#!/usr/bin/env bash
set -euo pipefail
[[ $(id -u) == 0 && ${ARCH_QA_DISPOSABLE_CONTAINER:-} == yes ]]
install -d -m755 /qa/out /qa/official
# Freeze the official package repository for both isolated environments.
printf '%s\n' 'Server = https://archive.archlinux.org/repos/2026/12/29/$repo/os/$arch' > /etc/pacman.d/mirrorlist
grep -Eq '^SigLevel[[:space:]]*=[[:space:]]*Required([[:space:]]|$)' /etc/pacman.conf
sed -i -E 's/^#?[[:space:]]*LocalFileSigLevel[[:space:]]*=.*/LocalFileSigLevel = Required/' /etc/pacman.conf
grep -Fx "LocalFileSigLevel = Required" /etc/pacman.conf
pacman-conf LocalFileSigLevel
pacman-key --init
pacman-key --populate archlinux
# Normal signed full transaction. A concrete provider for ttf-font prevents prompts.
pkgs=(base-devel bzip2 expat gdbm libffi libnsl libxcrypt openssl-3 zlib tzdata mpdecimal zstd tk sqlite bluez-libs llvm gdb xorg-server-xvfb xorg-xauth ttf-dejavu cosign curl binutils python)
pacman -Syu --noconfirm --needed "${pkgs[@]}"
pacman -Q > /qa/out/installed-dependencies.txt
pacman -Q "${pkgs[@]}" archlinux-keyring
locale-gen
# Fetch and authenticate exactly the previously inspected official rollback pair.
cd /qa/official
for pkg in python python-tests; do
  name="$pkg-3.14.10-1-x86_64.pkg.tar.zst"
  for file in "$name" "$name.sig"; do
    curl --fail --silent --show-error --location --proto '=https' --tlsv1.2 --connect-timeout 15 --max-time 180 \
      -o "$file" "https://archive.archlinux.org/packages/p/$pkg/$file"
  done
done
sha256sum --check <<'SUMS'
1e40927a3a91c0684e2dfe390eea5368d02cbc43371d6ac220e18dafbf6ec2a6  python-3.14.10-1-x86_64.pkg.tar.zst
da82145cb6d34f2bf521feae3cbe6ca38145f7205ffaac4066cf13366466d3ff  python-3.14.10-1-x86_64.pkg.tar.zst.sig
5902ecd7b7326895ff77250c8dab9813d1b3f8c883a5c226b9f33141c6b07d74  python-tests-3.14.10-1-x86_64.pkg.tar.zst
7e41a314cd84275c9189c3e3b8965c0fec0848fc49c9649b6e9fb59040ecb135  python-tests-3.14.10-1-x86_64.pkg.tar.zst.sig
SUMS
for pkg in python python-tests; do
  file="$pkg-3.14.10-1-x86_64.pkg.tar.zst"
  pacman-key --verify "$file.sig" "$file"
  gpg --homedir /etc/pacman.d/gnupg --batch --status-fd 1 --verify "$file.sig" "$file" > "/qa/out/$pkg-stock-signature.txt"
  awk '$1=="[GNUPG:]" && $2=="VALIDSIG" && ($3=="E499C79F53C96A54E572FEE1C06086337C50773E" || $NF=="E499C79F53C96A54E572FEE1C06086337C50773E"){ok=1} END{exit !ok}' "/qa/out/$pkg-stock-signature.txt"
  grep -Eq '^\[GNUPG:\] TRUST_(FULLY|ULTIMATE)([[:space:]]|$)' "/qa/out/$pkg-stock-signature.txt"
done
sha256sum *.pkg.tar.zst* > /qa/out/stock-SHA256SUMS
