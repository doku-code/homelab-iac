#!/usr/bin/env python3
"""The DokuLab packages (requirements-doku.txt) install from DokuLab's own forge only, pinned by hash.

Two forms: a release file (`name @ https://<forge>/doku-automation/<name>-sdk/releases/download/v<version>/<wheel>`, one
SHA-256, the wheel's; #1222) and the package registry (`name==version`, the wheel's and the sdist's SHA-256).
Offline: the file's shape, the setup-controller command, and pip refusing a file whose bytes are not the release's,
for each form. That the committed hashes are the release's is proven by the real install (make setup-controller, also
in CI).
"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / "requirements-doku.txt"
FORGE = "https://git.doku-lab.net/"
FORGEJO_INDEX = FORGE + "api/packages/doku-automation/pypi/simple/"
INSTALL = "pip install --isolated --require-hashes --no-deps --only-binary :all: -r requirements-doku.txt"
HASH = r"\s*\\\s*--hash=sha256:([0-9a-f]{64})"
REGISTRY_PIN = re.compile(rf"^(doku-[a-z]+)==([0-9.]+)((?:{HASH})+)\s*$", re.M)
RELEASE_PIN = re.compile(rf"^(doku-[a-z]+) @ (\S+){HASH}\s*$", re.M)
RELEASE_URL = re.compile(re.escape(FORGE) + r"doku-automation/([a-z-]+)-sdk/releases/download/v([0-9]+\.[0-9]+\.[0-9]+)/"
                         r"([a-z_]+)-([0-9.]+)-py3-none-any\.whl")


# Every line pip reads (continuations joined, comments and blank lines left out) is one of these, whole: a registry
# pin with its hashes, a release file of the forge with its one hash, or the Forgejo index. No extras, no bare URL,
# no other option (-r, -c, --index-url=…, --no-binary …) (#1104 review, finding 5).
LINES = (re.compile(r"doku-[a-z]+==[0-9.]+(?: --hash=sha256:[0-9a-f]{64})+"),
         re.compile(r"doku-[a-z]+ @ " + RELEASE_URL.pattern + r" --hash=sha256:[0-9a-f]{64}"),
         re.compile(r"--index-url " + re.escape(FORGEJO_INDEX)))


def logical_lines(text):
    """The lines as pip reads them: a trailing backslash joins the next line; comments and blank lines dropped."""
    joined = re.sub(r"[ \t]*\\\n[ \t]*", " ", text)
    return [line.strip() for line in joined.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def unrecognised(text):
    """The lines that are no recognised pin (see LINES), and every comment line that ends in a backslash: pip drops a
    comment before it joins continuations, so the line after it would be read as a requirement of its own while
    logical_lines joins it into the comment (#1104 review round 2, the minor)."""
    escaped = [line.strip() for line in text.splitlines() if line.lstrip().startswith("#") and line.endswith("\\")]
    return escaped + [line for line in logical_lines(text) if not any(shape.fullmatch(line) for shape in LINES)]


def pins(text):
    """(name, version, form, hashes, url) of every requirement; fails on a line of another shape."""
    found = []
    for match in REGISTRY_PIN.finditer(text):
        name, version, hashes = match.groups()[:3]
        found.append((match.start(), name, version, "registry", re.findall("[0-9a-f]{64}", hashes), None))
    for match in RELEASE_PIN.finditer(text):
        name, url, digest = match.groups()
        parts = RELEASE_URL.fullmatch(url)
        assert parts, f"{name}: {url} is not a release file of DokuLab's forge"
        repository, tag, distribution, version = parts.groups()
        assert repository == name and distribution == name.replace("-", "_") and tag == version, \
            f"{name}: the URL names another package or version ({url})"
        found.append((match.start(), name, version, "release", [digest], url))
    names = re.findall(r"^([A-Za-z0-9_.-]+)\s*(?:[=<>~!]|@)", text, re.M)
    found.sort()
    assert found and [f[1] for f in found] == names, "every requirement is an exact doku-* pin with its hashes"
    return [f[1:] for f in found]


def refused(requirements, extra):
    """pip, as setup-controller runs it, on these requirement lines: True when it refuses for the hashes and installs
    nothing."""
    with tempfile.TemporaryDirectory(prefix="doku-pin-") as directory:
        base = Path(directory)
        (base / "requirements.txt").write_text(requirements)
        result = subprocess.run([sys.executable, "-m", *INSTALL.split()[:-1], str(base / "requirements.txt"), "--no-index",
                                 *extra(base), "--target", str(base / "target")], capture_output=True, text=True)
        assert result.returncode != 0 and "DO NOT MATCH THE HASHES" in result.stderr, result.stderr[-400:]
        return not (base / "target").exists() or not any((base / "target").iterdir())


def shapes():
    """What unrecognised refuses and what it accepts (finding 5: such lines escaped both checks before)."""
    url = FORGE + "doku-automation/doku-netbox-sdk/releases/download/v0.5.0/doku_netbox-0.5.0-py3-none-any.whl"
    digest = "a" * 64
    good = [f"doku-netbox @ {url} \\\n    --hash=sha256:{digest}\n", f"doku-secrets==0.1.0 \\\n    --hash=sha256:{digest} \\\n"
            f"    --hash=sha256:{'b' * 64}\n", f"--index-url {FORGEJO_INDEX}\n", "# a comment\n\n"]
    for text in good:
        assert unrecognised(text) == [], text
    bad = [f"doku-netbox[cli] @ {url} --hash=sha256:{digest}\n",  # an extra
           f"{url} --hash=sha256:{digest}\n",  # a bare URL
           "https://elsewhere.example/doku_netbox-0.5.0-py3-none-any.whl --hash=sha256:" + digest + "\n",
           "-r other.txt\n", "-c constraints.txt\n", f"--index-url={FORGEJO_INDEX}\n",
           "--index-url https://pypi.org/simple/\n", f"doku-netbox @ {url} --hash=sha256:{digest} --no-binary :all:\n",
           "doku-netbox==0.5.0\n", f"doku-netbox @ {url.replace('git.doku-lab.net', 'git.doku-lab.net.example')} "
           f"--hash=sha256:{digest}\n", f"doku-netbox @ {url} \\\n    --hash=sha256:{digest} \\\n    -r x.txt\n",
           # a comment line ending in a backslash hides the next line from the join, not from pip
           f"# note \\\nhttps://elsewhere.example/x.whl --hash=sha256:{digest}\n", "# note \\\n-r other.txt\n",
           "   # indented note \\\n-r other.txt\n", "# a backslash, then spaces: no continuation \\  \n-r other.txt\n",
           f"doku-netbox @ {url} --hash=sha256:{digest} # inline \\\n-r other.txt\n"]
    for text in bad:
        assert len(unrecognised(text)) == 1, text


def main():
    shapes()
    raw = REQUIREMENTS.read_text()
    assert unrecognised(raw) == [], f"requirements-doku.txt: not a recognised pin: {unrecognised(raw)}"
    text = "\n".join(line for line in raw.splitlines() if not line.lstrip().startswith("#"))
    for option in ("--extra-index-url", "--find-links", "--trusted-host", "-i ", "-f "):
        assert option not in text, f"{option}: no second source (dependency confusion)"
    found = pins(text)
    registry = [p for p in found if p[2] == "registry"]
    indexes = re.findall(r"^--index-url (\S+)$", text, re.M)
    assert indexes == ([FORGEJO_INDEX] if registry else []), "one index, the Forgejo registry, and only for its pins"
    assert all(len(hashes) == 2 for _, _, form, hashes, _ in registry), "registry: wheel and sdist hashes"
    assert all(len(hashes) == 1 for _, _, form, hashes, _ in found if form == "release"), "release file: its one hash"
    assert "doku-" not in (ROOT / "requirements-controller.txt").read_text(), "never from the default index"
    makefile = (ROOT / "Makefile").read_text()
    setup = makefile[makefile.index("\nsetup-controller:"):].split("\n\n", 1)[0]
    assert INSTALL in setup, "isolated from pip.conf and PIP_* variables, hash-checked, wheels only"
    assert "make setup-controller" in (ROOT / ".forgejo/workflows/validate.yml").read_text()

    # A wheel with the pinned name but other bytes is refused and nothing installed: served from a local directory for
    # a registry pin, at the pinned line's place (a local file instead of the release URL, the same hash) for a release.
    for name, version, form, hashes, url in found:
        wheel = f"{name.replace('-', '_')}-{version}-py3-none-any.whl"
        if form == "registry":
            line = f"{name}=={version} " + " ".join(f"--hash=sha256:{h}" for h in hashes) + "\n"

            def extra(base, wheel=wheel):
                (base / "wheels").mkdir()
                (base / "wheels" / wheel).write_bytes(b"tampered")
                return ["--find-links", str(base / "wheels")]
            assert refused(line, extra), f"{name}: nothing installed"
        else:
            with tempfile.TemporaryDirectory(prefix="doku-release-") as files:
                (Path(files) / wheel).write_bytes(b"tampered")
                line = f"{name} @ {(Path(files) / wheel).as_uri()} --hash=sha256:{hashes[0]}\n"
                assert refused(line, lambda base: []), f"{name}: nothing installed"
    described = ", ".join(f"{n}=={v} ({form})" for n, v, form, _, _ in found)
    print(f"PASS: {described}: release files of DokuLab's forge by URL and hash, registry pins from the Forgejo index only "
          "with wheel and sdist hashes; isolated, wheels only; a file with other bytes is refused")


if __name__ == "__main__":
    main()
