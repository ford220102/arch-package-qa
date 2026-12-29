#!/usr/bin/env bash
# This script is solely for the approved ephemeral GitHub-hosted Arch QA container.
set -euo pipefail
[[ ${ARCH_QA_DISPOSABLE_CONTAINER:-} == yes && -f /.dockerenv && $(id -u) == 0 ]]
grep -qx 'ID=arch' /etc/os-release
[[ ! -e /dev/dri && ! -S /var/run/docker.sock ]]
cd "$(dirname "$0")"
bundle="$PWD"
grep -Eq '^SigLevel[[:space:]]*=[[:space:]]*Required([[:space:]]|$)' /etc/pacman.conf
pacman-key --init
pacman-key --populate archlinux
# Normal signed full-system upgrade in the disposable container. No custom repository or signature-policy change.
pacman -Syu --noconfirm git gamescope bash dbus systemd util-linux pciutils python ttf-dejavu gnupg
for pkg in git gamescope bash dbus systemd util-linux pciutils python ttf-dejavu gnupg; do
  pacman -Q "$pkg"
  pacman -Qii "$pkg" | grep -Eq '^Validated By[[:space:]]*:[[:space:]]*.*Signature'
done
pacman -Qkk ttf-dejavu
[[ -r /usr/share/fonts/TTF/DejaVuSans.ttf ]]
pacman -Qo /usr/share/fonts/TTF/DejaVuSans.ttf
! command -v steam >/dev/null
! command -v steamosctl >/dev/null
! [[ -e /usr/lib/os-session-select ]]
! [[ -e /usr/libexec/os-session-select ]]
useradd --create-home --shell /bin/bash qabuilder
work=/home/qabuilder/gamescope-qa
install -d -o qabuilder -g qabuilder -m755 "$work"
cp -r "$bundle"/gamescope-session-git "$bundle"/gamescope-session-steam-git "$work"/
cp "$bundle"/verify-payload.py "$bundle"/common-manifest.txt "$bundle"/steam-manifest.txt "$work"/
chown -R qabuilder:qabuilder "$work"
# No pacman --nodeps, no makepkg skipdeps/check/sig flags. Build once per package as a non-root user.
build() {
  local name=$1 source=$2 commit=$3 tree=$4 count=$5 manifest=$6 version=$7
  runuser -u qabuilder -- env HOME=/home/qabuilder LC_ALL=C.UTF-8 \
    bash -seuo pipefail -s -- "$work" "$name" "$source" "$commit" "$tree" "$count" "$manifest" "$version" <<'NONROOT'
    [[ "$(id -u)" != 0 ]]
    cd "$1/$2"
    makepkg --verifysource --noconfirm
    makepkg --cleanbuild --noconfirm
    [[ "$(git -C "src/$3" rev-parse HEAD)" = "$4" ]]
    [[ "$(git -C "src/$3" rev-parse HEAD^{tree})" = "$5" ]]
    [[ "$(git -C "src/$3" rev-list --count HEAD)" = "$6" ]]
    git -C "src/$3" fsck --full
    shopt -s nullglob
    files=("$2-$8-any.pkg.tar.zst")
    [[ "${#files[@]}" = 1 ]]
    pkg=${files[0]}
    [[ -f "$pkg" ]]
    pacman -Qip "$pkg"
    sha256sum "$pkg"
    mkdir extract
    bsdtar -xf "$pkg" -C extract --no-same-owner
    python "$1/verify-payload.py" "$1/$7" extract
NONROOT
}
# CI-only disposable signing identity. No external keys, trust changes on a real host,
# persisted private key, or signature-policy modifications. Fail closed if GPG/pacman trust setup fails.
qa_keyring=$(mktemp -d)
qa_signed=$(mktemp -d)
chmod 700 "$qa_keyring" "$qa_signed"
trap 'rm -rf -- "$qa_keyring" "$qa_signed"' EXIT
qa_fingerprint() {
  gpg --homedir "$qa_keyring" --batch --with-colons --list-keys |
    awk -F: '$1=="fpr" { print $10 }'
}
gpg --homedir "$qa_keyring" --batch --pinentry-mode loopback --passphrase '' \
  --quick-generate-key 'Disposable Public Arch QA <qa@example.invalid>' ed25519 sign 1d
fingerprint=$(qa_fingerprint)
[[ $fingerprint =~ ^[0-9A-F]{40}$ ]]
gpg --homedir "$qa_keyring" --batch --export "$fingerprint" > "$qa_signed/public-key.gpg"
pacman-key --add "$qa_signed/public-key.gpg"
pacman-key --lsign-key "$fingerprint"
# Require a validated signature from this exact ephemeral key with FULLY/ULTIMATE trust in pacman's own keyring.
# Sign a root-owned copy of each already validated, locally built archive, not an upstream release artifact.
sign_and_install() {
  local source=$1 name=$2 pkg status
  pkg="$qa_signed/$(basename "$source")"
  install -m644 -- "$source" "$pkg"
  cmp -- "$source" "$pkg"
  gpg --homedir "$qa_keyring" --batch --local-user "$fingerprint" --detach-sign "$pkg"
  [[ -s "$pkg.sig" ]]
  status=$(gpg --homedir /etc/pacman.d/gnupg --batch --status-fd 1 --verify "$pkg.sig" "$pkg")
  printf '%s\n' "$status" | grep -Eq "^\\[GNUPG:\\] VALIDSIG $fingerprint( |$)"
  printf '%s\n' "$status" | grep -Eq '^\[GNUPG:\] TRUST_(FULLY|ULTIMATE)( |$)'
  pacman-key --verify "$pkg.sig" "$pkg"
  sha256sum "$pkg" "$pkg.sig"
  pacman -U --noconfirm "$pkg"
  pacman -Qii "$name" | grep -Eq '^Validated By[[:space:]]*:[[:space:]]*.*Signature'
  pacman -Qkk "$name"
}
pacman -T gamescope bash dbus systemd util-linux pciutils git
build gamescope-session-git gamescope-session c285a78040e3cc4ec8bbd8b45d497379f664628c \
  6ba127a7566d1b8d90f3358d336ae38b9be0e7c4 393 common-manifest.txt r393.c285a78-1.2
# Standard local-file package transaction in disposable container, required by Steam package dependency.
# No change to LocalFileSigLevel; if default policy blocks the locally built file, fail rather than bypass it.
common="$work/gamescope-session-git/gamescope-session-git-r393.c285a78-1.2-any.pkg.tar.zst"
sign_and_install "$common" gamescope-session-git
pacman -T gamescope gamescope-session-git ttf-dejavu python git
build gamescope-session-steam-git gamescope-session-steam 82c45fc112775e3fa927d5c326c39b21f1761cc1 \
  9d1b1fea22c5d470bac3aea5971176d1542745fa 23 steam-manifest.txt r23.82c45fc-1.2
steam_pkg="$work/gamescope-session-steam-git/gamescope-session-steam-git-r23.82c45fc-1.2-any.pkg.tar.zst"
sign_and_install "$steam_pkg" gamescope-session-steam-git
[[ $(readlink /usr/share/fonts/truetype/ttf-dejavu/DejaVuSans.ttf) == /usr/share/fonts/TTF/DejaVuSans.ttf ]]
[[ -r /usr/share/fonts/truetype/ttf-dejavu/DejaVuSans.ttf ]]
pacman -Qo /usr/share/fonts/TTF/DejaVuSans.ttf
! [[ -e /usr/share/polkit-1/actions/org.chimeraos.update.policy ]]
! [[ -d /usr/bin/steamos-polkit-helpers ]]
# Do not run any of the session, update, BIOS, GPU-routing or privilege helpers, no service activation.
echo 'PASS: actual non-root Arch package builds, pinned trees, exact payloads, dependencies and cryptographically verified CI-only local package transactions.'
echo 'BLOCKED: actual Steam/GPU/desktop-provider runtime; no Steam login, hardware, provider or session activation performed.'
