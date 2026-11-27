#!/usr/bin/env bash
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive
SRC="/src"
OUT="/out"
PROFILE_PATH="${PROFILE_PATH:-rootfs/debian13-trixie-base.json}"
DEBIAN_MIRROR="${DEBIAN_MIRROR:-https://deb.debian.org/debian}"

mkdir -p "$OUT"
apt-get update
apt-get install -y --no-install-recommends \
  ca-certificates debian-archive-keyring jq mmdebstrap python3 zstd

suite="$(jq -r '.suite' "$SRC/$PROFILE_PATH")"
variant="$(jq -r '.variant' "$SRC/$PROFILE_PATH")"
components="$(jq -r '.components | join(",")' "$SRC/$PROFILE_PATH")"
include_pkgs="$(jq -r '.packages | join(",")' "$SRC/$PROFILE_PATH")"

mmdebstrap \
  --mode=root \
  --arch=arm64 \
  --variant="$variant" \
  --components="$components" \
  --include="$include_pkgs" \
  --dpkgopt='force-unsafe-io' \
  --customize-hook='chroot "$1" dpkg-query -W -f='\''${Package}\t${Version}\t${Architecture}\n'\'' | LC_ALL=C sort > /out/dpkg-query.tsv' \
  --customize-hook='rm -rf "$1/var/cache/apt/archives/"*.deb "$1/var/lib/apt/lists/"*' \
  --customize-hook='truncate -s 0 "$1/etc/machine-id"' \
  "$suite" \
  "$OUT/debian13-trixie-arm64-base.tar.zst" \
  "deb $DEBIAN_MIRROR $suite main" \
  "deb $DEBIAN_MIRROR $suite-updates main" \
  "deb https://security.debian.org/debian-security $suite-security main"

pkg_count="$(wc -l < "$OUT/dpkg-query.tsv")"
tar_sha="$(sha256sum "$OUT/debian13-trixie-arm64-base.tar.zst" | awk '{print $1}')"
tar_size="$(stat -c %s "$OUT/debian13-trixie-arm64-base.tar.zst")"

python3 - "${BUILD_COMMIT:-}" "${BUILD_IMAGE:-}" "$PROFILE_PATH" "$suite" "$pkg_count" "$tar_sha" "$tar_size" > "$OUT/manifest.json" <<'PY'
import json, sys, time
print(json.dumps({
    "schema": 1,
    "build_commit": sys.argv[1],
    "build_image": sys.argv[2],
    "profile": sys.argv[3],
    "suite": sys.argv[4],
    "arch": "arm64",
    "package_count": int(sys.argv[5]),
    "archive": "debian13-trixie-arm64-base.tar.zst",
    "archive_sha256": sys.argv[6],
    "archive_bytes": int(sys.argv[7]),
    "built_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
}, indent=2))
PY

(
  cd "$OUT"
  sha256sum debian13-trixie-arm64-base.tar.zst dpkg-query.tsv manifest.json > SHA256SUMS.txt
)

if [[ -n "${BUILD_UID:-}" ]]; then
  chown -R "${BUILD_UID}:${BUILD_UID}" "$OUT" || true
fi
