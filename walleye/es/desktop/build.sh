#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
set -euo pipefail
here=$(dirname "$(realpath "$0")")
out=${1:?Usage: build.sh OUTPUT_DIR}
export SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-1795743000}
for name in pixel2-embedded-ui pixel2-control-center-ui; do
    python3 -B "$here/deb-src/$name/build-deb.py" --output-dir "$out"
done
