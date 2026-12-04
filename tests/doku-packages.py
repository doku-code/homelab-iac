#!/usr/bin/env python3
"""The DokuLab packages (requirements-doku.txt) install from the Forgejo registry only, pinned by hash.

Offline: the file's shape, the setup-controller command, and pip refusing a file whose bytes are not the release's.
That the committed hashes are the release's is proven by the real install (make setup-controller, also in CI).
"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / "requirements-doku.txt"
FORGEJO_INDEX = "https://git.doku-lab.net/api/packages/doku-automation/pypi/simple/"
INSTALL = "pip install --isolated --require-hashes --no-deps --only-binary :all: -r requirements-doku.txt"


def main():
    text = "\n".join(line for line in REQUIREMENTS.read_text().splitlines() if not line.lstrip().startswith("#"))
    assert re.findall(r"^--index-url (\S+)$", text, re.M) == [FORGEJO_INDEX], "one index, the Forgejo registry"
    for option in ("--extra-index-url", "--find-links", "--trusted-host", "-i ", "-f "):
        assert option not in text, f"{option}: no second source (dependency confusion)"
    pins = re.findall(r"^(doku-[a-z]+)==([0-9.]+)((?:\s*\\\s*--hash=sha256:[0-9a-f]{64})+)\s*$", text, re.M)
    names = re.findall(r"^([A-Za-z0-9_.-]+)\s*[=<>~!]", text, re.M)
    assert pins and [n for n, _, _ in pins] == names, "every requirement is an exact doku-* pin with its hashes"
    assert all(len(re.findall("--hash=", hashes)) == 2 for _, _, hashes in pins), "wheel and sdist hashes"
    assert "doku-" not in (ROOT / "requirements-controller.txt").read_text(), "never from the default index"
    makefile = (ROOT / "Makefile").read_text()
    setup = makefile[makefile.index("\nsetup-controller:"):].split("\n\n", 1)[0]
    assert INSTALL in setup, "isolated from pip.conf and PIP_* variables, hash-checked, wheels only"
    assert "make setup-controller" in (ROOT / ".forgejo/workflows/validate.yml").read_text()

    # A wheel with the pinned name but other bytes, served from a local directory, is refused and nothing installed.
    with tempfile.TemporaryDirectory(prefix="doku-pin-") as directory:
        base = Path(directory)
        (base / "wheels").mkdir()
        for name, version, _ in pins:
            (base / "wheels" / f"{name.replace('-', '_')}-{version}-py3-none-any.whl").write_bytes(b"tampered")
        result = subprocess.run([sys.executable, "-m", *INSTALL.split()[:-1], str(REQUIREMENTS), "--no-index",
                                 "--find-links", str(base / "wheels"), "--target", str(base / "target")],
                                capture_output=True, text=True)
        assert result.returncode != 0 and "DO NOT MATCH THE HASHES" in result.stderr, result.stderr[-400:]
        assert not (base / "target").exists() or not any((base / "target").iterdir()), "nothing installed"
    print(f"PASS: {', '.join(f'{n}=={v}' for n, v, _ in pins)} from the Forgejo index only, isolated, hash-pinned "
          "(wheel and sdist), wheels only; a file with other bytes is refused")


if __name__ == "__main__":
    main()
