"""How many workers a test's own pool may start (TASK-118): one bound with the merge gate.

`budget.jobs(cases)`: TEST_JOBS when it is set (the merge gate exports it to every step: the CPUs granted to the gate
divided by its concurrent steps), else half the CPUs this process may use, at least 1, never more than `cases` (and
`most`, when given). The CPUs come from the gate's own definition (scripts/merge-gate-steps.py granted_cpus: the
processors, lowered by the tightest cpu.max of this process's cgroup and its parents), so a worker's run in its
slice (dokulab-workers.slice) and a CI job in its container count what they were granted, not the host's processors.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

_STEPS = Path(__file__).resolve().parents[2] / "scripts/merge-gate-steps.py"
_module = None


def granted_cpus() -> int:
    global _module
    if _module is None:
        spec = importlib.util.spec_from_file_location("merge_gate_steps_budget", _STEPS)
        _module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_module)
    return _module.granted_cpus()[0]


def jobs(cases: int, most: int | None = None) -> int:
    """TEST_JOBS, else half the granted CPUs (at most `most`); never more than `cases`, never below 1."""
    given = os.environ.get("TEST_JOBS")
    if given:
        count = int(given)
    else:
        count = max(1, granted_cpus() // 2)
        if most is not None:
            count = min(count, most)
    return max(1, min(count, cases))
