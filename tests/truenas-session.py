#!/usr/bin/env python3
"""scripts/truenas_session.py (work package #362, inventory T1): the scripts' one TrueNAS session and one job wait.

Offline: a fake session answers core.get_jobs; the exporter's own connect is replaced, nothing is contacted.
tests/shared-clients.py stops a private copy from reappearing in scripts/.
"""
import os
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import truenas_session as ts  # noqa: E402


class Died(Exception):
    pass


def die(message):
    raise Died(message)


class Jobs:
    def __init__(self, states):
        self.states, self.calls = list(states), []

    def call(self, method, filters):
        self.calls.append((method, filters))
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return [state]


def test_connect():
    with mock.patch.dict(os.environ, {}, clear=True), \
            mock.patch.object(ts.importlib.util, "spec_from_file_location", side_effect=AssertionError("loaded")):
        try:
            ts.connect(die)
            raise AssertionError("no session without the key")
        except Died as error:
            assert str(error) == ts.MISSING_KEY and "TRUENAS_API_KEY" in str(error)
        # a `fail` that returns does not lead to a session either
        try:
            ts.connect(lambda message: None)
            raise AssertionError("no session without the key")
        except SystemExit as stopped:
            assert stopped.code == 1
    loaded = []

    class Loader:
        def exec_module(self, module):
            loaded.append(module)
            module.connect = lambda: "session"

    spec = type("Spec", (), {"loader": Loader()})()
    with mock.patch.dict(os.environ, {"TRUENAS_API_KEY": "SENTINEL"}, clear=True), \
            mock.patch.object(ts.importlib.util, "spec_from_file_location", return_value=spec) as located, \
            mock.patch.object(ts.importlib.util, "module_from_spec", return_value=type("M", (), {})()):
        assert ts.connect(die) == "session" and loaded
        assert located.call_args.args == ("truenas_exporter", ts.EXPORTER) and ts.EXPORTER.is_file()
        assert os.environ["TRUENAS_VERIFY"] == "false", "the certificate TrueNAS was installed with"
    with mock.patch.dict(os.environ, {"TRUENAS_API_KEY": "x", "TRUENAS_VERIFY": "true"}, clear=True), \
            mock.patch.object(ts.importlib.util, "spec_from_file_location", return_value=spec), \
            mock.patch.object(ts.importlib.util, "module_from_spec", return_value=type("M", (), {})()):
        ts.connect(die)
        assert os.environ["TRUENAS_VERIFY"] == "true", "an explicit choice is kept"


def test_wait():
    slept = []
    running, done = {"state": "RUNNING"}, {"state": "SUCCESS"}
    jobs = Jobs([running, running, done])
    assert ts.wait(jobs, 7, "setperm", 10, sleep=slept.append) is None
    assert slept == [5, 5] and jobs.calls[0] == ("core.get_jobs", [["id", "=", 7]])
    for state in ("FAILED", "ABORTED"):
        failed = {"state": state, "error": "E" * 1000}
        for fail, raised in ((None, ts.JobFailed), (die, Died)):
            try:
                ts.wait(Jobs([failed]), 7, "app update", 30, fail, sleep=slept.append)
                raise AssertionError("a job that did not succeed is a failure")
            except raised as error:
                assert str(error) == f"app update: {state}: {'E' * 400}", str(error)[:80]
                assert isinstance(error, RuntimeError) or fail is die
    for minutes, polls in ((10, 120), (30, 360)):
        slept.clear()
        for fail, raised in ((None, ts.JobFailed), (die, Died)):
            slept.clear()
            try:
                ts.wait(Jobs([running]), 7, "pool", minutes, fail, sleep=slept.append)
                raise AssertionError("a job without an end is a failure")
            except raised as error:
                assert str(error) == f"pool: still running after {minutes} minutes" and len(slept) == polls
    assert ts.wait(Jobs([{"state": "SUCCESS", "error": None}]), 1, "x", 1, sleep=slept.append) is None


def main():
    test_connect()
    test_wait()
    print("PASS: truenas-session (the key checked before the exporter is loaded, the caller's own refusal; a job waited "
          "for in 5-second polls up to its bound, a failure or a timeout named with its state and bounded error)")


if __name__ == "__main__":
    main()
