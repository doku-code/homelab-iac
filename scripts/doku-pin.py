#!/usr/bin/env python3
"""The pinned DokuLab packages of requirements-doku.txt, for checks that need one of them alone (standard library only).

  doku-pin.py requirement PACKAGE                      the index line and the package's pinned block, for
                                                       `pip install --require-hashes --no-deps -r FILE`
  doku-pin.py sdist-member PACKAGE MEMBER DEST [--dist DIR]
                                                       extract MEMBER (a path inside the sdist, e.g. tests/fakeplane.py)
                                                       from the pinned sdist into DEST; the sdist comes from DIR or from
                                                       the index's simple page, and is used only if its SHA-256 is one
                                                       of the pinned hashes

The sdist is read, never built or installed: pip cannot download an sdist without preparing it, and its build
backend is not on the DokuLab index. Its one user, the Plane adapter's contract test, left with Plane (TASK-126); kept
for the next package whose consumer test needs the release's own fake.
"""
from __future__ import annotations

import argparse
import hashlib
import html.parser
import io
import re
import sys
import tarfile
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / "requirements-doku.txt"
MAX_BYTES = 64 * 1024 * 1024


class PinError(RuntimeError):
    pass


def pin(package: str, path: Path = REQUIREMENTS) -> dict:
    """{index, name, version, hashes, block} of PACKAGE in the requirements file."""
    text = path.read_text(encoding="utf-8")
    index = re.search(r"^--index-url\s+(\S+)", text, re.M)
    if not index:
        raise PinError(f"{path}: no --index-url line")
    lines = text.splitlines()
    for number, line in enumerate(lines):
        match = re.match(rf"^{re.escape(package)}==([0-9][0-9A-Za-z.+-]*)\s*\\?$", line)
        if not match:
            continue
        block = [line]
        while block[-1].rstrip().endswith("\\") and number + 1 < len(lines):
            number += 1
            block.append(lines[number])
        hashes = re.findall(r"--hash=sha256:([0-9a-f]{64})", "\n".join(block))
        if not hashes:
            raise PinError(f"{path}: {package} has no sha256 hash")
        return {"index": index.group(1), "name": package, "version": match.group(1), "hashes": hashes, "block": block}
    raise PinError(f"{path}: {package} is not pinned")


class _Links(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)


def _fetch(url: str) -> bytes:
    if urllib.parse.urlsplit(url).scheme != "https":
        raise PinError(f"{url}: only https")
    with urllib.request.urlopen(url, timeout=60) as response:  # noqa: S310 - https checked above
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise PinError(f"{url}: larger than {MAX_BYTES} bytes")
    return data


def sdist_bytes(found: dict, dist: Path | None) -> bytes:
    filename = f"{found['name'].replace('-', '_')}-{found['version']}.tar.gz"
    if dist is not None:
        data = (dist / filename).read_bytes()
    else:
        page_url = f"{found['index'].rstrip('/')}/{found['name']}/"
        parser = _Links()
        parser.feed(_fetch(page_url).decode("utf-8", "replace"))
        hrefs = [h for h in parser.links if urllib.parse.urlsplit(h).path.rsplit("/", 1)[-1] == filename]
        if not hrefs:
            raise PinError(f"{page_url}: no {filename}")
        data = _fetch(urllib.parse.urljoin(page_url, hrefs[0].split("#", 1)[0]))
    digest = hashlib.sha256(data).hexdigest()
    if digest not in found["hashes"]:
        raise PinError(f"{filename}: sha256 {digest} is not a pinned hash of {found['name']}=={found['version']}")
    return data


def extract(data: bytes, found: dict, member: str, dest: Path) -> Path:
    prefix = f"{found['name'].replace('-', '_')}-{found['version']}/"
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        try:
            info = archive.getmember(prefix + member)
        except KeyError:
            raise PinError(f"the sdist has no {member}") from None
        if not info.isfile():
            raise PinError(f"{member}: not a regular file in the sdist")
        content = archive.extractfile(info).read()
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / Path(member).name
    target.write_bytes(content)
    return target


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    req = sub.add_parser("requirement")
    req.add_argument("package")
    member = sub.add_parser("sdist-member")
    member.add_argument("package")
    member.add_argument("member")
    member.add_argument("dest", type=Path)
    member.add_argument("--dist", type=Path, help="a directory holding the sdist (offline), instead of the index")
    args = ap.parse_args(argv)
    try:
        found = pin(args.package)
        if args.command == "requirement":
            print(f"--index-url {found['index']}\n" + "\n".join(found["block"]))
            return 0
        target = extract(sdist_bytes(found, args.dist), found, args.member, args.dest)
        print(f"{target} (from {found['name']}=={found['version']}, hash checked)")
        return 0
    except (PinError, OSError, tarfile.TarError) as error:
        print(f"doku-pin: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
