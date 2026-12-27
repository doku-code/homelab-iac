#!/usr/bin/env python3
"""Prints collections/requirements.yml with each collection of collections/git-sources.yml taken from its own Git
repository at a pinned commit, for `make third-party-collections` when galaxy.ansible.com does not answer.

A source whose version is not the pinned one is left out and said so: that collection still needs Galaxy. The output
is JSON, which ansible-galaxy reads as YAML."""
import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def requirements(pinned, sources):
    entries = []
    for entry in pinned:
        source = sources.get(entry["name"])
        if source and source["version"] != entry["version"]:
            print(f"galaxy-fallback: {entry['name']} {entry['version']}: collections/git-sources.yml has "
                  f"{source['version']}, not used", file=sys.stderr)
            source = None
        if source:
            # the whole URL: ansible-galaxy reads `,<ref>` and `#<directory>` after it, and a ref there wins over the commit
            if not re.fullmatch(r"[0-9a-f]{40}", source["commit"]) \
                    or not re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+\.git", source["repository"]):
                raise SystemExit(f"galaxy-fallback: {entry['name']}: a GitHub https repository and a full commit are required")
            entry = {"name": source["repository"], "type": "git", "version": source["commit"]}
        entries.append(entry)
    return {"collections": entries}


if __name__ == "__main__":
    pins = yaml.safe_load((ROOT / "collections/requirements.yml").read_text())["collections"]
    print(json.dumps(requirements(pins, yaml.safe_load((ROOT / "collections/git-sources.yml").read_text())["sources"])))
