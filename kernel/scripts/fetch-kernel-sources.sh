#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
mkdir -p sources
manifest=configs/embedded-server/kernel/manifest.json
for source in linux smb2; do
    name=$(jq -er --arg key "$source" '.archives[$key].name' "$manifest")
    digest=$(jq -er --arg key "$source" '.archives[$key].sha256' "$manifest")
    case "$source" in
        linux) url="https://cdn.kernel.org/pub/linux/kernel/v6.x/$name" ;;
        smb2)
            commit=${name#qcom-pmic-typec-smb2-}
            url="https://github.com/samcday/qcom-pmic-typec-smb2/archive/${commit%.tar.gz}.tar.gz"
            ;;
    esac
    if [[ ! -f "sources/$name" ]]; then
        curl --fail --location --silent --show-error --retry 2 "$url" -o "sources/$name.part"
        printf '%s  %s\n' "$digest" "sources/$name.part" | sha256sum --check --strict -
        mv "sources/$name.part" "sources/$name"
    fi
    printf '%s  %s\n' "$digest" "sources/$name" | sha256sum --check --strict -
done
