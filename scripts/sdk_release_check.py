#!/usr/bin/env python3
"""Check a DokuLab SDK release's wheel and sdist against the tagged source (standard library only; TASK-113).

The files are only read, never installed or built. Refused: anything but the two expected files; an unsafe member
(absolute, `..`, a link, a device); a member that is not a package file, its dist-info or its licence; a `.pth` file or
a `.data` directory; a package file whose bytes differ from the tagged source, or one missing; metadata naming
another distribution or version; a version that is not the tag's (`vX.Y.Z`) or not the source's `__version__`;
Requires-Dist other than exactly what pyproject.toml declares (normalized), or any `name @ URL`; console scripts,
GUI scripts or entry points other than pyproject's; a RECORD that misses a member or holds a wrong hash; an sdist file
that is not byte-identical to the tagged source.

The source is the tag's tree: a directory (the SDK's own CI, after its build) or a `git archive` tar of the tag
(homelab-iac's `make sdk-release-upload`, which never checks out or runs the SDK's code). The authoritative copy is
homelab-iac's scripts/sdk_release_check.py; each SDK repository holds an identical copy for its CI only.

    sdk_release_check.py --source-dir DIR | --source-tar FILE  --distribution NAME --tag vX.Y.Z  DIST_DIR
"""

from __future__ import annotations

import argparse
import base64
import configparser
import email.parser
import hashlib
import io
import re
import stat
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path, PurePosixPath

TAG = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
MAX_MEMBER = 64 * 1024 * 1024


class Refused(Exception):
    pass


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe(name: str, where: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if not name or name.startswith("/") or "\\" in name or ".." in path.parts or path.is_absolute() or not path.parts:
        raise Refused(f"{where}: unsafe member {name!r}")
    return path


class Source:
    """The tagged tree as {relative path: bytes}; links and other non-files are kept apart, never followed."""

    def __init__(self, files: dict[str, bytes], others: set[str]):
        self.files, self.others = files, others

    @classmethod
    def from_dir(cls, base: Path) -> Source:
        files, others = {}, set()
        for path in base.rglob("*"):
            relative = path.relative_to(base).as_posix()
            if ".git" in path.relative_to(base).parts or "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            if path.is_symlink() or not (path.is_file() or path.is_dir()):
                others.add(relative)
            elif path.is_file():
                files[relative] = path.read_bytes()
        return cls(files, others)

    @classmethod
    def from_tar(cls, data: bytes) -> Source:
        files, others = {}, set()
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
            for member in archive.getmembers():
                if member.name == "pax_global_header":
                    continue
                relative = safe(member.name, "source archive").as_posix()
                if member.isdir():
                    continue
                if not member.isfile() or member.size > MAX_MEMBER:
                    others.add(relative)
                    continue
                files[relative] = archive.extractfile(member).read()
        return cls(files, others)

    def read(self, relative: str, where: str) -> bytes:
        if relative in self.others or relative not in self.files:
            raise Refused(f"{where}: {relative} is not a regular file of the tagged source")
        return self.files[relative]

    def under(self, prefix: str) -> set[str]:
        return {name.removeprefix(prefix) for name in self.files if name.startswith(prefix)
                and "__pycache__" not in name.split("/") and not name.endswith(".pyc")}


# PEP 508 requirements, compared after a light normalization: the name (PEP 503), no whitespace, one quote style.
REQUIREMENT = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*([^;]*?)\s*(?:;\s*(.*))?$")


def normalize(requirement: str, where: str) -> str:
    match = REQUIREMENT.match(requirement)
    if not match:
        raise Refused(f"{where}: unreadable requirement {requirement!r}")
    name, extras, specifier, marker = match.groups()
    if "@" in specifier or "://" in requirement:
        raise Refused(f"{where}: direct reference {requirement!r} (a dependency from a URL)")
    text = re.sub(r"[-_.]+", "-", name).lower() + (extras or "").replace(" ", "").lower() + re.sub(r"\s+", "", specifier)
    if marker:
        text += ";" + re.sub(r"\s+", "", marker.replace("'", '"'))
    return text


def declared(project: dict, where: str) -> tuple[list[str], set[str]]:
    """Requires-Dist pyproject.toml implies, normalized (a sorted list: duplicates count), and its extras."""
    expected = [normalize(r, where) for r in project.get("dependencies", [])]
    extras = project.get("optional-dependencies", {})
    for extra, requirements in extras.items():
        for requirement in requirements:
            base = normalize(requirement, where)
            body, _, marker = base.partition(";")
            clause = f'extra=="{extra}"'
            expected.append(f"{body};({marker})and{clause}" if marker else f"{body};{clause}")
    return sorted(expected), set(extras)


def check_metadata(text: str, project: dict, distribution: str, version: str, where: str) -> None:
    metadata = email.parser.Parser().parsestr(text)
    for header in ("Metadata-Version", "Name", "Version"):
        if len(metadata.get_all(header) or []) != 1:
            raise Refused(f"{where}: {header} must appear exactly once")
    if metadata["Name"] != distribution or metadata["Version"] != version:
        raise Refused(f"{where}: names {metadata['Name']} {metadata['Version']}, not {distribution} {version}")
    expected, extras = declared(project, "pyproject.toml")
    found = sorted(normalize(r, where) for r in metadata.get_all("Requires-Dist") or [])
    if found != expected:
        raise Refused(f"{where}: Requires-Dist {found} is not exactly pyproject.toml's {expected}")
    provided = set(metadata.get_all("Provides-Extra") or [])
    if provided != extras:
        raise Refused(f"{where}: Provides-Extra {sorted(provided)} is not pyproject.toml's {sorted(extras)}")


def expected_entry_points(project: dict) -> dict[str, dict[str, str]]:
    groups = {"console_scripts": project.get("scripts", {}), "gui_scripts": project.get("gui-scripts", {})}
    groups.update(project.get("entry-points", {}))
    return {group: {k: v.replace(" ", "") for k, v in points.items()} for group, points in groups.items() if points}


def check_entry_points(text: str | None, project: dict, where: str) -> None:
    found: dict[str, dict[str, str]] = {}
    if text is not None:
        parser = configparser.ConfigParser(delimiters=("=",), interpolation=None)
        parser.optionxform = str
        try:
            parser.read_string(text)
            if parser.defaults() or re.search(r"^\s*\[DEFAULT\]", text, re.M):
                raise Refused(f"{where}: a [DEFAULT] section in entry_points.txt adds its keys to every group")
        except configparser.Error as error:
            raise Refused(f"{where}: unreadable entry_points.txt ({error.__class__.__name__})") from None
        found = {s: {k: v.replace(" ", "") for k, v in parser[s].items()} for s in parser.sections() if parser[s]}
    if found != expected_entry_points(project):
        raise Refused(f"{where}: entry points {found} are not pyproject.toml's {expected_entry_points(project)}")


def zip_member_is_file(info: zipfile.ZipInfo) -> bool:
    # Hatchling writes some members with permission bits only (no file type): those are files; a link is not.
    kind = stat.S_IFMT(info.external_attr >> 16)
    return kind in (0, stat.S_IFREG)


def check_wheel(data: bytes, name: str, source: Source, project: dict, distribution: str, module: str, version: str) -> None:
    info = f"{module}-{version}.dist-info"
    allowed_info = {f"{info}/METADATA", f"{info}/WHEEL", f"{info}/RECORD", f"{info}/entry_points.txt"}
    with zipfile.ZipFile(io.BytesIO(data)) as wheel:
        members = {}
        for member in wheel.infolist():
            parts = safe(member.filename, name).parts
            if member.is_dir():
                continue
            if not zip_member_is_file(member) or member.file_size > MAX_MEMBER:
                raise Refused(f"{name}: {member.filename} is not a regular file")
            if member.filename in members:
                raise Refused(f"{name}: {member.filename} twice")
            if member.filename.endswith(".pth"):
                raise Refused(f"{name}: {member.filename}: a .pth file runs code at every interpreter start")
            if parts[0].endswith(".data"):
                raise Refused(f"{name}: {member.filename}: a .data directory installs outside the package")
            members[member.filename] = member
        packaged = set()
        for member in members:
            parts = PurePosixPath(member).parts
            if parts[0] == module:
                if source.read(f"src/{member}", name) != wheel.read(member):
                    raise Refused(f"{name}: {member} differs from the tagged source")
                packaged.add(PurePosixPath(*parts[1:]).as_posix())
            elif member.startswith(f"{info}/licenses/"):
                if source.read(member.removeprefix(f"{info}/licenses/"), name) != wheel.read(member):
                    raise Refused(f"{name}: {member} differs from the tagged source")
            elif member not in allowed_info:
                raise Refused(f"{name}: unexpected member {member}")
        missing = source.under(f"src/{module}/") - packaged
        if missing:
            raise Refused(f"{name}: package files missing: {sorted(missing)}")
        if f"{info}/METADATA" not in members or f"{info}/RECORD" not in members:
            raise Refused(f"{name}: no METADATA or RECORD")
        check_metadata(wheel.read(f"{info}/METADATA").decode(), project, distribution, version, name)
        entry = f"{info}/entry_points.txt"
        check_entry_points(wheel.read(entry).decode() if entry in members else None, project, name)
        listed = {}
        for row in wheel.read(f"{info}/RECORD").decode().splitlines():
            if not row.strip():
                continue
            member, digest, _size = row.rsplit(",", 2)
            if member in listed:
                raise Refused(f"{name}: RECORD lists {member} twice")
            listed[member] = digest
        if set(listed) != set(members):
            raise Refused(f"{name}: RECORD lists {sorted(set(listed) ^ set(members))} wrongly")
        for member, digest in listed.items():
            if member == f"{info}/RECORD":
                continue
            expected = "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(wheel.read(member)).digest()).rstrip(b"=").decode()
            if digest != expected:
                raise Refused(f"{name}: RECORD hash of {member} is wrong")


def check_sdist(data: bytes, name: str, source: Source, project: dict, distribution: str, module: str, version: str) -> None:
    top = f"{module}-{version}"
    seen, files = False, set()
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as sdist:
        for member in sdist.getmembers():
            parts = safe(member.name, name).parts
            if parts[0] != top:
                raise Refused(f"{name}: member outside {top}/: {member.name}")
            if member.isdir():
                continue
            if not member.isfile() or member.size > MAX_MEMBER:
                raise Refused(f"{name}: {member.name} is not a regular file")
            relative = PurePosixPath(*parts[1:]).as_posix()
            if relative in files:
                raise Refused(f"{name}: {relative} twice")
            files.add(relative)
            content = sdist.extractfile(member).read()
            if relative == "PKG-INFO":
                check_metadata(content.decode(), project, distribution, version, name)
                seen = True
            elif source.read(relative, name) != content:
                raise Refused(f"{name}: {relative} differs from the tagged source")
    if not seen:
        raise Refused(f"{name}: no PKG-INFO")
    missing = {f"src/{module}/{p}" for p in source.under(f"src/{module}/")} - files
    if missing or "pyproject.toml" not in files:
        raise Refused(f"{name}: package files missing: {sorted(missing) or ['pyproject.toml']}")


def check(dist: dict[str, bytes], source: Source, distribution: str, tag: str) -> dict[str, str]:
    """The sha256 of the wheel and the sdist when both pass; Refused otherwise."""
    if not TAG.fullmatch(tag):
        raise Refused(f"tag {tag!r} is not vMAJOR.MINOR.PATCH")
    version = tag[1:]
    module = distribution.replace("-", "_")
    try:
        project = tomllib.loads(source.read("pyproject.toml", "source").decode())["project"]
    except (tomllib.TOMLDecodeError, KeyError, UnicodeDecodeError):
        raise Refused("source: pyproject.toml has no [project] table") from None
    if project.get("name") != distribution:
        raise Refused(f"source: pyproject.toml names {project.get('name')!r}, not {distribution}")
    init = source.read(f"src/{module}/__init__.py", "source").decode()
    declared_version = re.findall(r"^__version__\s*=\s*[\"']([^\"']+)[\"']\s*$", init, re.M)
    if declared_version != [version]:
        raise Refused(f"source: __version__ is {declared_version}, the tag says {version}")
    wheel, sdist = f"{module}-{version}-py3-none-any.whl", f"{module}-{version}.tar.gz"
    if sorted(dist) != sorted([wheel, sdist]):
        raise Refused(f"expected exactly {wheel} and {sdist}, found {sorted(dist)}")
    try:
        check_wheel(dist[wheel], wheel, source, project, distribution, module, version)
        check_sdist(dist[sdist], sdist, source, project, distribution, module, version)
    except (zipfile.BadZipFile, tarfile.TarError, UnicodeDecodeError, ValueError, KeyError, EOFError) as error:
        raise Refused(f"unreadable distribution ({error.__class__.__name__})") from None
    return {wheel: sha256(dist[wheel]), sdist: sha256(dist[sdist])}


def read_dist(directory: Path) -> dict[str, bytes]:
    found = {}
    for path in directory.iterdir():
        if path.is_symlink() or not path.is_file():
            raise Refused(f"{path.name} is not a regular file")
        found[path.name] = path.read_bytes()
    return found


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    origin = parser.add_mutually_exclusive_group(required=True)
    origin.add_argument("--source-dir", type=Path)
    origin.add_argument("--source-tar", type=Path)
    parser.add_argument("--distribution", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("dist", type=Path)
    args = parser.parse_args(argv)
    try:
        source = Source.from_dir(args.source_dir) if args.source_dir else Source.from_tar(args.source_tar.read_bytes())
        hashes = check(read_dist(args.dist), source, args.distribution, args.tag)
    except (Refused, OSError, tarfile.TarError) as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    for name, digest in sorted(hashes.items()):
        print(f"{digest}  {name}")
    print(f"{args.distribution} {args.tag[1:]}: both files equal to the tagged source")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
