#!/usr/bin/env python3
"""What a machine would fetch from the network boot server (make provisioning-status, #1107): read-only.

The iPXE loader and its first script over TFTP, the menu over HTTP, and the sizes of the release's files; with --full the
files are read whole and compared with the local release's SHA256SUMS. Exit 0 when everything a boot needs is served."""
import argparse
import hashlib
import re
import socket
import struct
import sys
import urllib.request
from pathlib import Path


def tftp(server, name, timeout=5):
    """One file by TFTP (RFC 1350, 512-byte blocks), as firmware reads it."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        s.sendto(struct.pack("!H", 1) + name.encode() + b"\0octet\0", (server, 69))
        data, expected = b"", 1
        while True:
            packet, peer = s.recvfrom(4 + 512)
            code, block = struct.unpack("!HH", packet[:4])
            if code == 5:
                raise OSError(f"{name}: {packet[4:-1].decode(errors='replace')}")
            if code == 3 and block == expected & 0xFFFF:
                data += packet[4:]
                expected += 1
            s.sendto(struct.pack("!HH", 4, block), peer)
            if len(packet) < 4 + 512:
                return data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("server")
    parser.add_argument("release", type=Path, help="the local prepared release")
    parser.add_argument("--variable", default="catalog", choices=("catalog", "live"), help="the menu's variable naming the catalogue")
    parser.add_argument("--full",action="store_true", help="read the image files whole and compare their SHA-256")
    args = parser.parse_args(argv)
    wanted = {}
    for line in (args.release / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split("  ", 1)
        if "/" not in name:  # the loaders beside the installer are not served
            wanted[name] = {"sha256": digest, "bytes": (args.release / name).stat().st_size}
    bad = []

    def say(ok, text):
        print(("ok      " if ok else "FAILED  ") + text)
        if not ok:
            bad.append(text)
    for name, magic in (("snponly.efi", b"MZ"), ("ipxe.efi", b"MZ"), ("autoexec.ipxe", b"#!ipxe")):
        try:
            data = tftp(args.server, name)
            say(data.startswith(magic),f"tftp {name}: {len(data)} bytes")
        except OSError as error:
            say(False, f"tftp {name}: {error}")
    try:
        menu = urllib.request.urlopen(f"http://{args.server}/boot.ipxe", timeout=10).read().decode()
        say(menu.startswith("#!ipxe"), f"http boot.ipxe: {len(menu)} bytes")
        catalog = re.search(rf"^set {args.variable} (\S+)$", menu, re.M).group(1)
    except (OSError, AttributeError) as error:
        say(False, f"http boot.ipxe: {error}")
        return 1
    for name, want in wanted.items():
        request = urllib.request.Request(f"{catalog}/{name}", method="GET" if args.full else "HEAD")
        try:
            with urllib.request.urlopen(request, timeout=60) as answer:
                size = int(answer.headers["Content-Length"])
                if args.full:
                    digest = hashlib.sha256()
                    while block := answer.read(1 << 20):
                        digest.update(block)
                    say(digest.hexdigest() == want["sha256"], f"http {name}: {size} bytes, SHA-256 {digest.hexdigest()[:16]}")
                else:
                    say(size == want["bytes"], f"http {name}: {size} bytes")
        except OSError as error:
            say(False, f"http {name}: {error}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
