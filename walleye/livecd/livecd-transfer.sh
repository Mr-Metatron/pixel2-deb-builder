# SPDX-License-Identifier: GPL-3.0-only
# shellcheck shell=sh
# A single connection owns stdin/stdout. Diagnostics go to stderr.
# The caller supplies prepare_image(bytes) and activate_root(upper, overlay, docker, utc_ms, receipt_uptime).
reject() {
    transfer_step=$*
    exit 1
}

valid_size() {
    case "$1" in ''|0*|*[!0-9]*) return 1 ;; esac
    [ "${#1}" -le 10 ]
}

valid_digest() {
    case "$1" in *[!0-9a-f]*) return 1 ;; esac
    [ "${#1}" -eq 64 ]
}

read_offer() {
    # Read exactly one fixed frame, including its newline. This also bounds an
    # unterminated header and leaves coalesced payload bytes on the socket.
    dd bs=256 count=1 iflag=fullblock status=none of="$1"
    [ "$(stat -c %s "$1")" -eq 256 ] || reject 'short header'
    IFS= read -r header < "$1" || reject 'missing header newline'
    [ "${#header}" -eq 255 ] || reject 'invalid header length or embedded control byte'
    case "$header" in *[!A-Za-z0-9/=_\ -]*) reject 'invalid header character' ;; esac
    # The alphabet above excludes shell glob characters. Split the ASCII fields.
    # shellcheck disable=SC2086
    set -- $header
    [ "$#" -eq 4 ] || [ "$#" -eq 6 ] || reject 'invalid field count'
    [ "$1" = WALLEYE-LIVE/3 ] || reject 'unsupported protocol'
    case "$2" in utc_ms=*) host_ms=${2#utc_ms=} ;; *) reject 'missing host time' ;; esac
    case "$host_ms" in 0*|*[!0-9]*) reject 'invalid host time' ;; esac
    [ "${#host_ms}" -eq 13 ] || reject 'invalid host time'
    read -r started _ < /proc/uptime
    shift 2
    case "$1 $2" in
        squashfs_bytes=*' squashfs_sha256='*) ;;
        *) reject 'missing squashfs fields' ;;
    esac
    squashfs_bytes=${1#squashfs_bytes=}
    squashfs_sha256=${2#squashfs_sha256=}
    valid_size "$squashfs_bytes" || reject 'invalid squashfs size'
    valid_digest "$squashfs_sha256" || reject 'invalid squashfs digest'
    overlay_bytes=0
    if [ "$#" -eq 4 ]; then
        case "$3 $4" in
            overlay_bytes=*' overlay_sha256='*) ;;
            *) reject 'missing overlay fields' ;;
        esac
        overlay_bytes=${3#overlay_bytes=}
        overlay_sha256=${4#overlay_sha256=}
        valid_size "$overlay_bytes" || reject 'invalid overlay size'
        valid_digest "$overlay_sha256" || reject 'invalid overlay digest'
    fi
}

receive_file() {
    # count_bytes limits the final read as well as the total. stdio-based
    # applets can read ahead into the next frame on a TCP socket.
    dd bs=64k count="$2" iflag=fullblock,count_bytes status=none of="$1"
    [ "$(stat -c %s "$1")" -eq "$2" ] || reject "short ${1##*/}"
}

verify_digest() {
    actual=$(/bin/sha256sum "$1") || reject "cannot hash ${1##*/}"
    [ "${actual%% *}" = "$2" ] || reject "SHA-256 mismatch for ${1##*/}"
}

phase() { transfer_step=$*; }

report_failure() {
    if [ "$?" -ne 0 ]; then
        printf 'livecd: %s\n' "$transfer_step" >&2
        printf 'ERR %s\n' "$transfer_step"
    fi
}

run_receiver() {
    control_dir=$1
    image_dir=$2
    meminfo=$3
    transfer_step='reading header'
    trap report_failure EXIT
    read_offer "$control_dir/header"

    transfer_step='reading available memory'
    kib=$(awk '$1 == "MemAvailable:" && $2 ~ /^[1-9][0-9]*$/ && $3 == "kB" {print $2}' "$meminfo")
    valid_size "$kib" || reject 'MemAvailable unavailable'
    # Walleye uses 4 KiB pages. Charge the last page of each file separately.
    image_bytes=$(( ((squashfs_bytes + 4095) / 4096 + (overlay_bytes + 4095) / 4096) * 4096 ))
    image_limit=$((kib * 1024 * 55 / 100))
    [ "$image_limit" -le 1610612736 ] || image_limit=1610612736
    [ "$image_bytes" -le "$image_limit" ] || reject 'transfer exceeds RAM budget'
    upper_bytes=$((kib * 1024 * 15 / 100 / 4096 * 4096))
    [ "$upper_bytes" -le 536870912 ] || upper_bytes=536870912
    docker_bytes=$((kib * 1024 * 10 / 100 / 4096 * 4096))
    [ "$docker_bytes" -le 402653184 ] || docker_bytes=402653184
    [ "$upper_bytes" -gt 0 ] || reject 'insufficient writable RAM'

    transfer_step='mounting image tmpfs'
    prepare_image "$image_bytes"
    printf 'READY\n'
    transfer_step='receiving squashfs'
    receive_file "$image_dir/rootfs.squashfs" "$squashfs_bytes"
    if [ "$overlay_bytes" -gt 0 ]; then
        transfer_step='receiving overlay'
        receive_file "$image_dir/overlay.tar" "$overlay_bytes"
    fi
    transfer_step='checking end of transfer'
    dd bs=1 count=1 status=none of="$control_dir/end"
    [ ! -s "$control_dir/end" ] || reject 'trailing payload'
    rm "$control_dir/header" "$control_dir/end"
    transfer_step='verifying payload'
    printf 'VERIFYING\n'
    verify_digest "$image_dir/rootfs.squashfs" "$squashfs_sha256"
    if [ "$overlay_bytes" -gt 0 ]; then verify_digest "$image_dir/overlay.tar" "$overlay_sha256"; fi
    transfer_step='preparing new root'
    printf 'STARTING\n'
    activate_root "$upper_bytes" "$overlay_bytes" "$docker_bytes" "$host_ms" "$started"
    printf 'OK SWITCH_ROOT\n'
    trap - EXIT
}
