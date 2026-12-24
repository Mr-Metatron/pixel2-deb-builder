#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Audit the names and text of a public source kit without printing a matched secret."""
import argparse
from pathlib import Path
import re
import sys

TEXT_TYPES = {".py", ".sh", ".S", ".dts", ".yml", ".md", ".json", ".config", ".service"}
TEXT_TYPES.update({".c", ".h", ".patch", ".conf", ".css", ".env", ".html", ".ini", ".js", ".jsonc", ".link",
                   ".rules", ".timer", ".toml", ".txt", ".ui", ".yaml"})
TEXT_NAMES = {"LICENSE", "COPYING", "config", "control", "copyright", "environments",
              "postinst", "postrm", "preinst", "prerm"}
RULES = {
    "radio address": r"(?i)(?<![0-9a-f])(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}(?![0-9a-f])",
    "device-tree address bytes": r"(?i)(?:local-bd-address|local-mac-address|mac-address)\s*=\s*\[\s*(?:[0-9a-f]{2}\s+){5}[0-9a-f]{2}\s*\]",
    "private IPv4": r"\b(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b",
    "personal directory": r"(?i)(?:/(?:home|Users)/[a-z0-9][\w.-]*|[a-z]:\\Users\\[a-z0-9][\w.-]*)",
    "device identifier": r"(?i)\b(?:FA|HT)[0-9A-F]{9,14}\b|(?:androidboot\.serialno|ANDROID_SERIAL)\s*=\s*[A-Za-z0-9]{5,}",
    "network credentials": r"(?im)^\s*(?:ssid|psk|bssid)\s*[:=]\s*\S",
    "private key or embedded SSH public key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bssh-(?:rsa|ed25519)\s+AAAA[A-Za-z0-9+/]{12,}",
    "subscription or token": r"(?i)(?:vless|vmess|trojan|ssr?|hysteria2)://[^\s]+|https?://[^\s<>\"]*[?&](?:token|access_token|subscription|password)=|(?:gh[pousr]_|github_pat_)[a-z0-9_]{20,}",
}
PATTERNS = {name: re.compile(rule) for name, rule in RULES.items()}


def scan(root, forbidden):
    failures = []
    count = 0
    for path in sorted(root.rglob("*")):
        rel = str(path.relative_to(root))
        if path.is_symlink() or (
            not path.is_dir() and path.suffix not in TEXT_TYPES and path.name not in TEXT_NAMES
            and not (path.name.startswith("pixel2-") and not path.suffix and path.is_file()
                     and path.read_bytes().startswith(b"#!"))
        ):
            failures.append((rel, "unexpected artifact or link"))
            continue
        content = rel
        if path.is_file():
            count += 1
            try:
                content += "\n" + path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                failures.append((rel, "binary data"))
                continue
        if "\0" in content:
            failures.append((rel, "binary data"))
        for name, pattern in PATTERNS.items():
            # Network definitions in access-control code are public RFC 1918
            # ranges. Continue to reject addresses inside each range.
            checked = content
            if name == "private IPv4":
                for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"):
                    checked = checked.replace(f'"{network}"', "")
            if pattern.search(checked):
                failures.append((rel, name))
        if any(word in content.casefold() for word in forbidden):
            failures.append((rel, "private denylist match"))
    return count, failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--forbidden-file", type=Path, help="Private external text file, one literal per line")
    args = parser.parse_args()
    if not args.root.is_dir():
        parser.error("Source kit root does not exist")
    forbidden = []
    if args.forbidden_file:
        if args.forbidden_file.resolve().is_relative_to(args.root.resolve()):
            parser.error("Keep private denylist files outside the public kit")
        forbidden = [line.casefold() for line in args.forbidden_file.read_text().splitlines() if line]
    count, failures = scan(args.root, forbidden)
    for rel, reason in failures:
        print(rel, reason, sep=" — ", file=sys.stderr)
    print(f"{count} source files scanned; {len(failures)} findings")
    sys.exit(bool(failures))
