"""The offline Plane worlds write to Plane whichever value the cutover leaves in services/plane/projects.yaml (TASK-097).

The cutover commit changes one line of the committed file, `writes: enabled` to `writes: disabled`; the tests of the
Plane writers must pass on both sides of it (the merge gate runs them on that commit and on its revert). A test world
therefore never reads the committed file as it is: it takes `enabled()` of its content, or the copy at `path()`, which
`install()` also names in PLANE_PROJECTS_CONFIG for the test process and the children that inherit its environment. A
child started with an environment of its own gets the copy only if the test passes `env()` on. The switch itself is
tested with its own copies (tests/plane-sync.py test_cutover_switch, tests/plane-broker.py test_cutover_disabled).
"""
from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path

import yaml

COMMITTED = Path(__file__).resolve().parents[2] / "services/plane/projects.yaml"
_path: Path | None = None


def enabled(config: dict | None = None) -> dict:
    """The configuration (by default the committed file's) with `writes: enabled`."""
    config = yaml.safe_load(COMMITTED.read_text(encoding="utf-8")) if config is None else config
    return {**config, "writes": "enabled"}


def path() -> Path:
    """A copy of the committed file with `writes: enabled`, created once per process and removed when it exits."""
    global _path
    if _path is None:
        directory = tempfile.mkdtemp(prefix="pw.")
        atexit.register(shutil.rmtree, directory, True)
        _path = Path(directory) / "projects.yaml"
        _path.write_text(yaml.safe_dump(enabled()), encoding="utf-8")
    return _path


def env() -> dict:
    """The environment entry naming the enabled copy, for a child started with an environment of its own."""
    return {"PLANE_PROJECTS_CONFIG": str(path())}


def install() -> Path:
    """Point this process (and the children that inherit its environment) at the enabled copy."""
    os.environ.update(env())
    return path()
