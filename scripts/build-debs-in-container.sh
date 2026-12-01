#!/usr/bin/env bash
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive
SRC="/src"
OUT="/out"
WORK="$(mktemp -d /tmp/deb-work.XXXXXXXX)"
BUILD_PACKAGES="${BUILD_PACKAGES:-all}"
SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-$(date +%s)}"
export SOURCE_DATE_EPOCH

ALL_PACKAGES=(
  qbootctl
  diag-router
  tqftpserv
  swclock-offset
  wvkbd
  gtklock-virtkb-module
  pixel2-control-centerd
  fonts-jetbrains-mono-nerd
  mihomo
  sing-box
  zashboard
)

if [[ "$BUILD_PACKAGES" == "all" ]]; then
  SELECTED=("${ALL_PACKAGES[@]}")
else
  IFS=, read -ra SELECTED <<< "$BUILD_PACKAGES"
fi

mkdir -p "$OUT" "$WORK" /ccache
export CCACHE_DIR=/ccache
export PATH="/usr/lib/ccache:$PATH"

apt-get update
apt-get install -y --no-install-recommends \
  build-essential ccache ca-certificates curl dpkg-dev file gettext git gzip \
  libcairo2-dev libgtk-3-dev libjson-c-dev liblzma-dev libnl-genl-3-dev libnl-route-3-dev \
  libpango1.0-dev libqrtr-dev libsystemd-dev licensecheck \
  libudev-dev libwayland-bin libwayland-dev libwebkit2gtk-4.1-dev libxkbcommon-dev \
  libxml2-dev libzstd-dev linux-libc-dev meson ninja-build patch pkg-config \
  python3 scdoc systemd-dev unzip wayland-protocols xz-utils

# badwolf's configure looks for samu or ninja; provide a shim if only ninja is installed
if ! command -v samu >/dev/null 2>&1 && command -v ninja >/dev/null 2>&1; then
  ln -sf "$(command -v ninja)" /usr/local/bin/samu
fi

MANIFEST_RECORDS="$WORK/records.jsonl"
: > "$MANIFEST_RECORDS"

record_pkg() {
  local name="$1" version="$2" arch="$3" deb_file="$4" source_ref="$5"
  local sha
  sha="$(sha256sum "$deb_file" | awk '{print $1}')"
  python3 - "$name" "$version" "$arch" "$(basename "$deb_file")" "$sha" "$source_ref" >> "$MANIFEST_RECORDS" <<'PY'
import json, sys
print(json.dumps({
    "package": sys.argv[1],
    "version": sys.argv[2],
    "arch": sys.argv[3],
    "file": sys.argv[4],
    "sha256": sys.argv[5],
    "source": sys.argv[6],
}))
PY
}

# Keep the pinned source's own license terms, attribution and bundled notices.
install_source_copyright() (
  local pkg="$1" name="$2" source="$3" dir="$4"
  shift 4
  local dest="$pkg/usr/share/doc/$name/copyright" f
  mkdir -p "$(dirname "$dest")"
  cd "$dir"
  shopt -s nullglob
  local licenses=() notices=()
  for f in LICENSE LICENCE COPYING LICENSE.* LICENCE.* COPYING.* LICENSES/* COPYING/*; do
    if [[ -f "$f" ]]; then licenses+=("$f"); fi
  done
  if (( ${#licenses[@]} == 0 )); then
    echo "Missing upstream license text for $name" >&2
    exit 1
  fi
  for f in NOTICE NOTICE.* AUTHORS AUTHORS.* .reuse/dep5 REUSE.toml; do
    if [[ -f "$f" ]]; then notices+=("$f"); fi
  done
  {
    printf 'Upstream source: %s\n\n' "$source"
    licensecheck --copyright --recursive .
    # REUSE sidecars carry separate notices for binary assets such as icons.
    find . -name '*.license' -type f -exec cat {} +
    for f in "${licenses[@]}" "${notices[@]}" "$@"; do
      test -s "$f"
      printf '\n---- %s ----\n' "${f##*/}"
      cat "$f"
    done
  } > "$dest"
)

# Release binaries and web assets use the license from the matching source tag.
install_release_copyright() {
  local pkg="$1" name="$2" repo="$3" tag="$4"
  shift 4
  local source="https://github.com/$repo/archive/refs/tags/$tag.tar.gz"
  local dir="$WORK/$name-source"
  mkdir "$dir"
  curl -fsSL "$source" | tar -xz -C "$dir" --strip-components=1
  install_source_copyright "$pkg" "$name" "$source" "$dir" "$@"
}

pack_deb() {
  local pkg_name="$1" version="$2" arch="$3" pkgdir="$4" depends="$5" extra_control="$6" desc="$7" source_ref="$8"
  if [[ ! -s "$pkgdir/usr/share/doc/$pkg_name/copyright" ]]; then
    echo "Missing copyright for $pkg_name" >&2
    return 1
  fi
  mkdir -p "$pkgdir/DEBIAN"
  local installed_kb
  installed_kb="$(du -sk "$pkgdir" | awk '{print $1}')"
  {
    printf 'Package: %s\n' "$pkg_name"
    printf 'Version: %s\n' "$version"
    printf 'Section: utils\n'
    printf 'Priority: optional\n'
    printf 'Architecture: %s\n' "$arch"
    printf 'Installed-Size: %s\n' "$installed_kb"
    printf 'Maintainer: pixel2-deb-builder <noreply@github.com>\n'
    if [[ -n "$depends" ]]; then
      printf 'Depends: %s\n' "$depends"
    fi
    if [[ -n "$extra_control" ]]; then
      printf '%s\n' "$extra_control"
    fi
    printf 'Description: %s\n' "$desc"
  } > "$pkgdir/DEBIAN/control"

  local out_deb="$OUT/${pkg_name}_${version}_${arch}.deb"
  dpkg-deb --root-owner-group --build "$pkgdir" "$out_deb"
  record_pkg "$pkg_name" "$version" "$arch" "$out_deb" "$source_ref"
}

clone_pinned() {
  local repo="$1" commit="$2" dest="$3"
  git clone --filter=blob:none "$repo" "$dest"
  git -C "$dest" checkout --detach "$commit"
}

build_qbootctl() {
  local commit="39a6e6daaf029fb0a083777679a15ea2c18f72de"
  local ver="0.2.2-1"
  local dir="$WORK/qbootctl"
  local pkg="$WORK/pkg-qbootctl"
  clone_pinned "https://github.com/linux-msm/qbootctl.git" "$commit" "$dir"
  # Retain the original BSD variants and the permission notice on the CRC table.
  local file
  for file in bootctrl_impl.c gpt-utils.c ufs-bsg.c crc32.c; do
    printf '\n%s\n' "$file"
    sed '/^#include/,$d' "$dir/$file"
  done > "$WORK/qbootctl-notices.txt"
  install_source_copyright "$pkg" qbootctl "https://github.com/linux-msm/qbootctl/tree/$commit" \
    "$dir" "$WORK/qbootctl-notices.txt" /usr/share/common-licenses/Apache-2.0 /usr/share/common-licenses/GPL-2
  meson setup "$dir/build" "$dir" --prefix=/usr --buildtype=release
  ninja -C "$dir/build"
  DESTDIR="$pkg" ninja -C "$dir/build" install
  pack_deb "qbootctl" "$ver" "arm64" "$pkg" "libc6" "" \
    "Qualcomm A/B slot boot control CLI" \
    "https://github.com/linux-msm/qbootctl@${commit}"
}

build_diag_router() {
  local commit="23c12c167e93215853af4e59c021551767f6fec8"
  local ver="0.4.0+git.${commit:0:7}-2"
  local dir="$WORK/diag"
  local pkg="$WORK/pkg-diag-router"
  clone_pinned "https://github.com/linux-msm/diag.git" "$commit" "$dir"
  install_source_copyright "$pkg" diag-router "https://github.com/linux-msm/diag/tree/$commit" "$dir"
  make -C "$dir" -j"$(nproc)" prefix=/usr
  make -C "$dir" prefix=/usr DESTDIR="$pkg" install
  pack_deb "diag-router" "$ver" "arm64" "$pkg" "libc6, libudev1, libqrtr1" "" \
    "Qualcomm DIAG router daemon and utilities" \
    "https://github.com/linux-msm/diag@${commit}"
}

build_tqftpserv() {
  local commit="0bf5b98c24229b0042554d99bb1509d813219f36"
  local ver="1.1.1+walleye1-2"
  local dir="$WORK/tqftpserv"
  local pkg="$WORK/pkg-tqftpserv"
  clone_pinned "https://github.com/linux-msm/tqftpserv.git" "$commit" "$dir"
  patch -d "$dir" -p1 < "$SRC/patches/tqftpserv-readonly-mcfg.patch"
  install_source_copyright "$pkg" tqftpserv "https://github.com/linux-msm/tqftpserv/tree/$commit" "$dir"
  printf '\nPackaging patch: https://github.com/Mr-Metatron/pixel2-deb-builder/blob/%s/patches/tqftpserv-readonly-mcfg.patch\n' \
    "${BUILD_COMMIT:-main}" >> "$pkg/usr/share/doc/tqftpserv/copyright"
  meson setup "$dir/build" "$dir" --prefix=/usr --buildtype=release -Dsystemd-unit-prefix=/usr/lib/systemd/system
  ninja -C "$dir/build"
  DESTDIR="$pkg" ninja -C "$dir/build" install
  pack_deb "tqftpserv" "$ver" "arm64" "$pkg" "libc6, libqrtr1, liblzma5, libzstd1" \
    $'Provides: tqftpserv\nReplaces: tqftpserv' \
    "Qualcomm TFTP firmware server with read-only MCFG path mapping" \
    "https://github.com/linux-msm/tqftpserv@${commit}+readonly-mcfg.patch"
}

build_swclock_offset() {
  local ver="0.3.0"
  local url="https://gitlab.postmarketos.org/postmarketOS/swclock-offset/-/archive/${ver}/swclock-offset-${ver}.tar.gz"
  local dir="$WORK/swclock-offset"
  local pkg="$WORK/pkg-swclock-offset"
  mkdir -p "$dir"
  curl -fsSL "$url" -o "$WORK/swclock-offset.tar.gz"
  tar -xzf "$WORK/swclock-offset.tar.gz" -C "$dir" --strip-components=1
  make -C "$dir" bin systemd DESTDIR="$pkg"
  mkdir -p "$pkg/var/cache/swclock-offset"
  mkdir -p "$pkg/usr/share/doc/swclock-offset"
  {
    printf 'Upstream source: %s\n\n' "$url"
    grep -h '^# SPDX-' "$pkg/usr/bin/swclock-offset-"{boot,shutdown} | LC_ALL=C sort -u
    printf '\n'
    cat /usr/share/common-licenses/GPL-3
  } > "$pkg/usr/share/doc/swclock-offset/copyright"
  pack_deb "swclock-offset" "${ver}-2" "all" "$pkg" "systemd" "" \
    "Software RTC offset persistence for read-only hardware RTCs" \
    "$url"
}

build_badwolf() {
  local ver="1.4.0"
  local url="https://hacktivis.me/releases/badwolf/badwolf-${ver}.tar.gz"
  local expected_sha512="5528572fab02b36727b90dce5ec758862c684777bef291c70b99bae0941debd20f717a7d50942152e3f7017c900a5c8fec8e825c86a18f499e7f35bb37c02d0c"
  local dir="$WORK/badwolf"
  local pkg="$WORK/pkg-badwolf"
  mkdir -p "$dir"
  curl -fsSL "$url" -o "$WORK/badwolf.tar.gz"
  printf '%s  %s\n' "$expected_sha512" "$WORK/badwolf.tar.gz" | sha512sum -c -
  tar -xzf "$WORK/badwolf.tar.gz" -C "$dir" --strip-components=1
  install_source_copyright "$pkg" badwolf "$url" "$dir"
  (
    cd "$dir"
    PREFIX=/usr WITH_WEBKITGTK=4.1 ./configure
    ninja
    DESTDIR="$pkg" ninja install
  )
  pack_deb "badwolf" "${ver}-2" "arm64" "$pkg" \
    "libc6, libgtk-3-0t64 | libgtk-3-0, libwebkit2gtk-4.1-0, libxml2, libglib2.0-0t64 | libglib2.0-0" "" \
    "Minimalist and privacy-oriented WebKitGTK browser" \
    "$url"
}

build_wvkbd() {
  local tag="v0.21"
  local ver="0.21-3"
  local url="https://github.com/jjsullivan5196/wvkbd/archive/refs/tags/${tag}.tar.gz"
  local dir="$WORK/wvkbd"
  local pkg="$WORK/pkg-wvkbd"
  mkdir -p "$dir"
  curl -fsSL "$url" -o "$WORK/wvkbd.tar.gz"
  tar -xzf "$WORK/wvkbd.tar.gz" -C "$dir" --strip-components=1
  install -m 0644 "$SRC"/wvkbd/{config.pixel2.h,layout.pixel2.h,login-keys.h} "$dir/"
  # The desktop Latin keymap uses standard US shifted punctuation.
  cp "$dir/keymap.deskintl.h" "$dir/keymap.pixel2.h"
  patch -d "$dir" -p1 < "$SRC/patches/wvkbd-pixel2.patch"
  make -C "$dir" -j"$(nproc)" LAYOUT=mobintl PREFIX=/usr
  make -C "$dir" LAYOUT=mobintl PREFIX=/usr DESTDIR="$pkg" install
  make -C "$dir" LAYOUT=pixel2 build-pixel2/config.h
  make -C "$dir" -j"$(nproc)" LAYOUT=pixel2 PREFIX=/usr DESTDIR="$pkg" install

  local pixel2="$pkg/usr/bin/wvkbd-pixel2"
  test "$("$pixel2" -l login,login_special --list-layers)" = $'login\nlogin_special'
  test "$("$pixel2" -l full,special --list-layers)" = $'full\nspecial'
  test "$("$pixel2" -l full,special --layers full,special \
    --landscape-layers full,special -H 250 -L 150 --hidden --no-popup \
    --bg 000000 --fg 222222 --fg-sp 333333 --press 444444 --press-sp 555555 \
    --text ffffff --text-sp eeeeee --list-layers)" = $'full\nspecial'
  install -Dm 0644 "$dir/COPYING" "$pkg/usr/share/doc/wvkbd/copyright"
  install -m 0644 "$dir/LICENSE" "$dir/COPYING_WESTON" "$pkg/usr/share/doc/wvkbd/"
  pack_deb "wvkbd" "$ver" "arm64" "$pkg" \
    "libc6, libcairo2, libpango-1.0-0, libpangocairo-1.0-0, libwayland-client0, libxkbcommon0" \
    $'Provides: wvkbd\nReplaces: wvkbd' \
    "Wayland on-screen keyboard with mobintl, terminal and login layouts" \
    "$url+pixel2-layout+wvkbd-pixel2.patch"
}

build_gtklock_virtkb_module() {
  local commit="fafbef742c582be361306ccf2d0b45cc1a09136d"
  local ver="4.0.0+git20251029.${commit:0:7}-2"
  local repo="https://github.com/progandy/gtklock-virtkb-module"
  local dir="$WORK/gtklock-virtkb-module"
  local pkg="$WORK/pkg-gtklock-virtkb-module"
  local libdir
  libdir="/usr/lib/$(dpkg-architecture -qDEB_HOST_MULTIARCH)"
  clone_pinned "$repo.git" "$commit" "$dir"
  install -m 0644 "$SRC/wvkbd/login-keys.h" "$dir/"
  patch -d "$dir" -p1 < "$SRC/patches/gtklock-virtkb-pixel2.patch"
  make -C "$dir" -j"$(nproc)" LDFLAGS="-Wl,-z,defs" \
    LDLIBS="$(pkg-config --libs gtk+-3.0 gmodule-export-2.0) -lm"
  make -C "$dir" PREFIX=/usr LIBDIR="$libdir" DESTDIR="$pkg" install
  install -Dm 0644 "$dir/COPYING" "$pkg/usr/share/doc/gtklock-virtkb-module/copyright"
  install -m 0644 "$dir/LICENSE" "$pkg/usr/share/doc/gtklock-virtkb-module/"

  apt-get install -y --no-install-recommends gtklock gtklock-userinfo-module xvfb xauth
  test "$(gtklock --version)" = 'gtklock v4.0.0'
  test -f "$libdir/gtklock/userinfo-module.so"
  install -m 0644 "$pkg$libdir/gtklock/virtkb-module.so" "$libdir/gtklock/"
  xvfb-run -a env G_DEBUG=fatal-warnings GDK_BACKEND=x11 \
    gtklock --modules virtkb-module.so --help >/dev/null

  pack_deb "gtklock-virtkb-module" "$ver" "arm64" "$pkg" \
    "gtklock (>= 4.0.0), gtklock (<< 4.1~), libc6, libglib2.0-0t64, libgtk-3-0t64" "" \
    "On-screen password keyboard module for gtklock 4.0" \
    "$repo@${commit}+gtklock-virtkb-pixel2.patch"
}

build_control_centerd() {
  local dir="$WORK/pixel2-control-centerd"
  local pkg="$WORK/pkg-pixel2-control-centerd"
  cp -a "$SRC/pixel2-control-centerd" "$dir"
  make -C "$dir" -j"$(nproc)" CFLAGS="$(dpkg-buildflags --get CFLAGS)" \
    LDFLAGS="$(dpkg-buildflags --get LDFLAGS)"
  make -C "$dir" DESTDIR="$pkg" install
  install -Dm0644 "$SRC/LICENSE" "$pkg/usr/share/doc/pixel2-control-centerd/copyright"
  install -d "$pkg/DEBIAN"

  cat > "$pkg/DEBIAN/postinst" <<'SCRIPT'
#!/bin/sh
set -eu
if [ "$1" = configure ]; then
  unit=pixel2-control-centerd.service
  if deb-systemd-helper was-enabled "$unit"; then
    deb-systemd-helper enable "$unit" >/dev/null
  else
    deb-systemd-helper update-state "$unit" >/dev/null
  fi
  if [ -d /run/systemd/system ]; then
    systemctl daemon-reload
    if [ -n "${2:-}" ]; then
      deb-systemd-invoke restart "$unit"
    else
      deb-systemd-invoke start "$unit"
    fi
  fi
fi
SCRIPT
  cat > "$pkg/DEBIAN/prerm" <<'SCRIPT'
#!/bin/sh
set -eu
if [ "$1" = remove ] && [ -d /run/systemd/system ]; then
  deb-systemd-invoke stop pixel2-control-centerd.service
fi
SCRIPT
  cat > "$pkg/DEBIAN/postrm" <<'SCRIPT'
#!/bin/sh
set -eu
if [ "$1" = purge ]; then
  deb-systemd-helper purge pixel2-control-centerd.service >/dev/null
fi
if [ -d /run/systemd/system ]; then
  systemctl daemon-reload
fi
SCRIPT
  chmod 0755 "$pkg/DEBIAN/"{postinst,prerm,postrm}
  pack_deb "pixel2-control-centerd" "1.0.0-6" "arm64" "$pkg" \
    "libc6 (>= 2.38), libjson-c5, libsystemd0, libnl-3-200, libnl-genl-3-200, libnl-route-3-200, qbootctl, systemd" "" \
    "Pixel 2 control center telemetry and privileged actions" "pixel2-control-centerd@${BUILD_COMMIT:-local}"
}

build_jetbrains_mono_nerd() {
  local ver="3.5.1"
  local url="https://github.com/ryanoasis/nerd-fonts/releases/download/v${ver}/JetBrainsMono.tar.xz"
  local sha256="04d5e8f903693f9dd13e16f867e994834e681eb3c72c0d337a770dcda09010cf"
  local archive="$WORK/JetBrainsMono.tar.xz"
  local dir="$WORK/jetbrains-mono-nerd"
  local pkg="$WORK/pkg-fonts-jetbrains-mono-nerd"
  curl -fsSL "$url" -o "$archive"
  printf '%s  %s\n' "$sha256" "$archive" | sha256sum --strict --check -
  mkdir -p "$dir" "$pkg/usr/share/fonts/truetype/jetbrains-mono-nerd" "$pkg/DEBIAN"
  tar -xJf "$archive" -C "$dir" --wildcards 'JetBrainsMonoNerdFontMono-*.ttf' OFL.txt
  install -m 0644 "$dir"/JetBrainsMonoNerdFontMono-*.ttf "$pkg/usr/share/fonts/truetype/jetbrains-mono-nerd/"
  install -Dm0644 "$dir/OFL.txt" "$pkg/usr/share/doc/fonts-jetbrains-mono-nerd/copyright"
  cat > "$pkg/DEBIAN/postinst" <<'SCRIPT'
#!/bin/sh
set -eu
if [ "$1" = configure ] && command -v fc-cache >/dev/null; then
  fc-cache /usr/share/fonts/truetype/jetbrains-mono-nerd
fi
SCRIPT
  chmod 0755 "$pkg/DEBIAN/postinst"
  pack_deb "fonts-jetbrains-mono-nerd" "${ver}-1" "all" "$pkg" "" "" \
    "Monospaced JetBrains Mono Nerd Font for terminals" "$url"
}

build_mihomo() {
  local ver="1.19.34"
  local url="https://github.com/MetaCubeX/mihomo/releases/download/v${ver}/mihomo-linux-arm64-v${ver}.gz"
  local pkg="$WORK/pkg-mihomo"
  mkdir -p "$pkg/usr/bin"
  curl -fsSL "$url" -o "$WORK/mihomo.gz"
  gzip -dc "$WORK/mihomo.gz" > "$pkg/usr/bin/mihomo"
  chmod 0755 "$pkg/usr/bin/mihomo"
  "$pkg/usr/bin/mihomo" -v
  install_release_copyright "$pkg" mihomo MetaCubeX/mihomo "v$ver"
  pack_deb "mihomo" "${ver}-2" "arm64" "$pkg" "ca-certificates" "" \
    "mihomo rule-based proxy core (no auto-enabled service)" \
    "$url"
}

build_sing_box() {
  local ver="1.14.5"
  local url="https://github.com/SagerNet/sing-box/releases/download/v${ver}/sing-box-${ver}-linux-arm64-glibc.tar.gz"
  local dir="$WORK/sing-box"
  local pkg="$WORK/pkg-sing-box"
  mkdir -p "$dir" "$pkg/usr/bin"
  curl -fsSL "$url" -o "$WORK/sing-box.tar.gz"
  tar -xzf "$WORK/sing-box.tar.gz" -C "$dir" --strip-components=1
  install -Dm 0755 "$dir/sing-box" "$pkg/usr/bin/sing-box"
  "$pkg/usr/bin/sing-box" version
  install_release_copyright "$pkg" sing-box SagerNet/sing-box "v$ver"
  pack_deb "sing-box" "${ver}-2" "arm64" "$pkg" "libc6, ca-certificates" "" \
    "sing-box universal proxy platform binary (no auto-enabled service)" \
    "$url"
}

build_zashboard() {
  local ver="3.30.0"
  local url="https://github.com/Zephyruso/zashboard/releases/download/v${ver}/dist.zip"
  local pkg="$WORK/pkg-zashboard"
  mkdir -p "$pkg/usr/share/pixel2-proxy/zashboard"
  curl -fsSL "$url" -o "$WORK/zashboard.zip"
  unzip -q "$WORK/zashboard.zip" -d "$WORK/zashboard-unzip"
  if [[ -d "$WORK/zashboard-unzip/dist" ]]; then
    cp -a "$WORK/zashboard-unzip/dist/." "$pkg/usr/share/pixel2-proxy/zashboard/"
  else
    cp -a "$WORK/zashboard-unzip/." "$pkg/usr/share/pixel2-proxy/zashboard/"
  fi
  test -f "$pkg/usr/share/pixel2-proxy/zashboard/index.html"
  install_release_copyright "$pkg" zashboard-static Zephyruso/zashboard "v$ver" \
    "$pkg/usr/share/pixel2-proxy/zashboard/THIRD_PARTY_NOTICES.md"
  pack_deb "zashboard-static" "${ver}-2" "all" "$pkg" "" "" \
    "Static Zashboard WebUI bundle for mihomo and sing-box" \
    "$url"
}

for pkg_name in "${SELECTED[@]}"; do
  echo "=== Building $pkg_name ==="
  case "$pkg_name" in
    qbootctl)       build_qbootctl ;;
    diag-router)    build_diag_router ;;
    tqftpserv)      build_tqftpserv ;;
    swclock-offset) build_swclock_offset ;;
    badwolf)        build_badwolf ;;
    wvkbd)          build_wvkbd ;;
    gtklock-virtkb-module) build_gtklock_virtkb_module ;;
    pixel2-control-centerd) build_control_centerd ;;
    fonts-jetbrains-mono-nerd) build_jetbrains_mono_nerd ;;
    mihomo)         build_mihomo ;;
    sing-box)       build_sing_box ;;
    zashboard)      build_zashboard ;;
    *)
      echo "Unknown package: $pkg_name" >&2
      exit 2
      ;;
  esac
done

python3 - "$MANIFEST_RECORDS" "$OUT/build-manifest.json" <<'PY'
import json, os, pathlib, sys
records = [json.loads(line) for line in pathlib.Path(sys.argv[1]).read_text().splitlines() if line.strip()]
manifest = {
    "schema": 1,
    "suite": "trixie",
    "arch": "arm64",
    "build_commit": os.environ.get("BUILD_COMMIT", ""),
    "build_image": os.environ.get("BUILD_IMAGE", ""),
    "source_date_epoch": int(os.environ.get("SOURCE_DATE_EPOCH", "0")),
    "packages": records,
}
pathlib.Path(sys.argv[2]).write_text(json.dumps(manifest, indent=2) + "\n")
PY

(
  cd "$OUT"
  dpkg-scanpackages --multiversion . > Packages
  gzip -knf -9 Packages
  sha256sum -- *.deb Packages Packages.gz build-manifest.json > SHA256SUMS.txt
  sha256sum --strict --check SHA256SUMS.txt
)

if [[ -n "${BUILD_UID:-}" ]]; then
  chown -R "${BUILD_UID}:${BUILD_UID}" "$OUT" /ccache || true
fi
