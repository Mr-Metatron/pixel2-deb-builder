#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Send a gzip SquashFS and optional owner overlay to the walleye RAM receiver."""
import argparse
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import socket
import stat
import struct
import sys
import time
from typing import BinaryIO

MIB = 1 << 20
MAX_TRANSFER = 1536 * MIB


@dataclass
class Payload:
    name: str
    stream: BinaryIO
    size: int
    digest: str


def inspect_payload(name, stream):
    info = os.fstat(stream.fileno())
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_TRANSFER:
        raise ValueError(f"{name} must be a nonempty regular file of at most 1536 MiB")
    if name == "squashfs":
        header = stream.read(96)
        if (len(header) != 96 or header[:4] != b"hsqs" or
                struct.unpack_from("<H", header, 20)[0] != 1 or
                struct.unpack_from("<HH", header, 28) != (4, 0)):
            raise ValueError("Expected a gzip-compressed SquashFS v4 image")
        used, = struct.unpack_from("<Q", header, 40)
        if not 96 <= used <= info.st_size:
            raise ValueError("SquashFS superblock reports an invalid file size")
        stream.seek(0)
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(MIB), b""):
        digest.update(block)
    stream.seek(0)
    return Payload(name, stream, info.st_size, digest.hexdigest())


def offer(payloads, clock=time.time):
    fields = ["WALLEYE-LIVE/3", f"utc_ms={int(clock() * 1000)}"]
    for part in payloads:
        fields.extend((f"{part.name}_bytes={part.size}", f"{part.name}_sha256={part.digest}"))
    line = " ".join(fields).encode("ascii")
    if len(line) > 255:
        raise ValueError("Transfer header exceeds the protocol limit")
    return line.ljust(255, b" ") + b"\n"


def connect(host, port, seconds):
    deadline = time.monotonic() + seconds
    last_error = None
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            return socket.create_connection((host, port), timeout=min(2, remaining))
        except OSError as error:
            last_error = error
            time.sleep(min(0.25, max(0, deadline - time.monotonic())))
    raise TimeoutError(f"Receiver at {host}:{port} unavailable after {seconds}s: {last_error}") from last_error


def expect(reader, expected):
    line = reader.readline(257)
    if line != expected + b"\n":
        if line.startswith(b"ERR ") and line.endswith(b"\n"):
            raise ValueError(f"Receiver rejected transfer: {line[4:-1].decode('ascii', 'replace')}")
        raise ValueError(f"Expected {expected.decode()!r}, received {line[:256]!r}")


def send_file(conn, part, progress):
    sent = 0
    last_report = time.monotonic()
    while sent < part.size:
        chunk = part.stream.read(min(MIB, part.size - sent))
        if not chunk:
            raise ValueError(f"{part.name} became shorter during transfer")
        conn.sendall(chunk)
        sent += len(chunk)
        now = time.monotonic()
        if sent == part.size or now - last_report >= 1:
            print(f"{part.name}: {sent}/{part.size} bytes ({100 * sent // part.size}%)", file=sys.stderr)
            if progress:
                progress(part.name, sent, part.size)
            last_report = now


def upload(args, payloads, tr, clock, progress):
    print(f"Waiting for {args.host}:{args.port}", file=sys.stderr)
    with connect(args.host, args.port, args.wait_seconds) as conn, conn.makefile("rb") as reader:
        conn.settimeout(args.wait_seconds)
        conn.sendall(offer(payloads, clock))
        expect(reader, b"READY")
        for part in payloads:
            send_file(conn, part, progress)
        conn.shutdown(socket.SHUT_WR)
        expect(reader, b"VERIFYING")
        print(tr("The phone is verifying the files. Keep USB connected.",
                 "手机正在核对文件，请保持 USB 连接。"), file=sys.stderr)
        expect(reader, b"STARTING")
        print(tr("Files verified. Preparing Debian in memory…",
                 "文件核对通过，正在内存中准备 Debian…"), file=sys.stderr)
        expect(reader, b"OK SWITCH_ROOT")
    print("OK SWITCH_ROOT")


def main(argv=None, *, before_transfer=None, tr=lambda en, zh: en, progress=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--squashfs", type=Path)
    parser.add_argument("--overlay-tar", type=Path)
    parser.add_argument("--squashfs-sha256", help="Expected digest from the verified release manifest")
    parser.add_argument("--host", default="169.254.77.2")
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--wait-seconds", type=int, default=90)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if not args.squashfs and not args.dry_run:
        parser.error("--squashfs is required for transfer")
    if not 1 <= args.port <= 65535 or args.wait_seconds <= 0 or not args.host:
        parser.error("Use a host, a port in 1..65535 and a positive --wait-seconds")
    with ExitStack() as files:
        payloads = []
        for label, path in (("squashfs", args.squashfs), ("overlay", args.overlay_tar)):
            if path:
                stream = files.enter_context(path.open("rb"))
                part = inspect_payload(label, stream)
                if label == "squashfs" and args.squashfs_sha256 and part.digest != args.squashfs_sha256:
                    raise ValueError("The system image no longer matches its release.")
                payloads.append(part)
                print(f"{label}: {part.size} bytes, SHA-256 {part.digest}", file=sys.stderr)
        if sum((p.size + 4095) // 4096 * 4096 for p in payloads) > MAX_TRANSFER:
            raise ValueError("Combined payload exceeds the 1536 MiB RAM budget")
        # Complete all file checks before the wizard starts the USB deadline.
        clock = before_transfer(args.host) if before_transfer else time.time
        if args.dry_run and not before_transfer:
            print(f"Dry run: {args.host}:{args.port}, wait {args.wait_seconds}s, no connection")
        elif not args.dry_run:
            upload(args, payloads, tr, clock, progress)


if __name__ == "__main__":
    main()
