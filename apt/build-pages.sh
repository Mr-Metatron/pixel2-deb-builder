#!/usr/bin/env bash
set -euo pipefail

artifacts="$(realpath "$1")"
pages="$(realpath -m "$2")"
keyring="$(realpath "$3")"
dist="$pages/dists/trixie"
index="$dist/main/binary-arm64"

(cd "$artifacts" && sha256sum --strict --check SHA256SUMS.txt)
mkdir -p "$pages"
if [[ -n "$(find "$pages" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
  echo "Use an empty output directory for the public repository" >&2
  exit 1
fi
mkdir -p "$pages/pool/main" "$index"
while read -r _ filename; do
  [[ "$filename" == *.deb ]] || continue
  [[ "$filename" != */* ]] || { echo "Expected a flat package filename" >&2; exit 1; }
  deb="$artifacts/$filename"
  identity=$(dpkg-deb --show --showformat="\${Package}_\${Version}_\${Architecture}.deb" "$deb")
  [[ "$filename" == "$identity" ]] || { echo "Package filename and control fields disagree" >&2; exit 1; }
  case "${identity%%_*}" in
    qbootctl|diag-router|tqftpserv|swclock-offset|wvkbd|gtklock-virtkb-module) ;;
    pixel2-control-centerd|fonts-jetbrains-mono-nerd|mihomo|sing-box|zashboard-static) ;;
    *) continue ;;
  esac
  [[ "$identity" == *_arm64.deb || "$identity" == *_all.deb ]] || { echo "Unexpected architecture" >&2; exit 1; }
  install -m 0644 "$deb" "$pages/pool/main/"
done < "$artifacts/SHA256SUMS.txt"

(
  cd "$pages"
  dpkg-scanpackages --arch arm64 --multiversion pool/main > "$index/Packages"
)
test -s "$index/Packages"
gzip -n -9 -c "$index/Packages" > "$index/Packages.gz"
apt-ftparchive \
  -o APT::FTPArchive::Release::Origin="Pixel 2 Debian Builder" \
  -o APT::FTPArchive::Release::Label="Pixel 2 Debian Builder" \
  -o APT::FTPArchive::Release::Suite=trixie \
  -o APT::FTPArchive::Release::Codename=trixie \
  -o APT::FTPArchive::Release::Architectures=arm64 \
  -o APT::FTPArchive::Release::Components=main \
  release "$dist" > "$pages/Release.tmp"
mv "$pages/Release.tmp" "$dist/Release"

fingerprint="$(gpg --batch --with-colons --show-keys "$keyring" | awk -F: '$1=="fpr" && !fpr {fpr=$10} END {print fpr}')"
[[ "$fingerprint" =~ ^[A-F0-9]{40}$ ]]
gpg --batch --yes --digest-algo SHA256 --local-user "$fingerprint!" \
  --armor --detach-sign --output "$dist/Release.gpg" "$dist/Release"
gpg --batch --yes --digest-algo SHA256 --local-user "$fingerprint!" \
  --clearsign --output "$dist/InRelease" "$dist/Release"
gpg --batch --yes --dearmor --output "$GNUPGHOME/repo-public.gpg" "$keyring"
gpgv --keyring "$GNUPGHOME/repo-public.gpg" "$dist/Release.gpg" "$dist/Release"
gpgv --keyring "$GNUPGHOME/repo-public.gpg" "$dist/InRelease"

install -m 0644 "$keyring" "$pages/pixel2-deb-builder.asc"
install -m 0644 "$(dirname "$0")/index.html" "$pages/index.html"
