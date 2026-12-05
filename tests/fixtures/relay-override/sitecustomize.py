"""Test-only (tests/plane-broker.py, tests/plane-orchestration.py): on this directory's PYTHONPATH, point
scripts/plane_broker.py at a temporary relay. Production code reads its relay's place and owner from constants
only (never the environment: a reader's environment is the shared uid's); this hook exists only on the tests' own
PYTHONPATH. TEST_PLANE_RELAY_ROOT and TEST_PLANE_RELAY_OWNER set the two constants when plane_broker is imported.
TEST_FAKE_WINDMILL installs the socket-free fake Windmill (fake_windmill.py); unset, nothing is installed."""
import importlib.abc
import importlib.machinery
import os
import sys


class _RelayOverride(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name != "plane_broker" or "TEST_PLANE_RELAY_ROOT" not in os.environ:
            return None
        spec = importlib.machinery.PathFinder.find_spec(name, path)
        if spec is None:
            return None
        original = spec.loader.exec_module

        def exec_module(module):
            original(module)
            module.RELAY_ROOT = os.environ["TEST_PLANE_RELAY_ROOT"]
            module.RELAY_OWNER = int(os.environ.get("TEST_PLANE_RELAY_OWNER", "0"))

        spec.loader.exec_module = exec_module
        return spec


sys.meta_path.insert(0, _RelayOverride())

# The fake Windmill (fake_windmill.py beside this file): installed only when TEST_FAKE_WINDMILL is set.
import fake_windmill  # noqa: E402

fake_windmill.install()
