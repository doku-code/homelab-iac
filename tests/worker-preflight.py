#!/usr/bin/env python3
"""Offline: scripts/worker-preflight.sh, the worker's run of the gate's environment conditions before it requests
review (#689).

Each case works in a temporary repository of its own, created on the spot:
- `main` holds the preflight script and a passing test;
- `refs/remotes/base/main` stands for the lead's main;
- a work package branch adds the fixtures.

The interpreter is this one. `harness` and scripts/check-quality.py are stubs that pass. `systemctl` is a stub that
lists the merge-gate units a case gives it. `sudo` is a stub that records any call (there must be none).

Covered:
- a test that depends on the caller's umask passes in a umask-022 shell and fails in the preflight;
- so does a test that expects exactly 0700 on a directory it makes in TMPDIR (below a setgid parent it inherits the
  bit: 2700, the failure of #643);
- an uncommitted fix in the working tree does not hide the failure (the checkout is clean);
- a test that names a changed path runs, an unrelated one does not;
- a failing test the change does not touch that fails at the base too is inherited (named, not counted); one that
  passes at the base is the change's;
- the PASS line once the tests set their modes explicitly;
- refusal while a merge-gate unit is active (exit 4, nothing run);
- refusal when the listing fails (exit 2);
- no sudo.

Not covered: --full, which runs the whole gate (scripts/merge-gate.sh has its own tests).
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import scratch  # noqa: E402 - one temporary directory for the run, removed when it ends (TASK-112)

scratch.install(Path(__file__).stem)
SCRIPT = ROOT / "scripts/worker-preflight.sh"

UMASK_TEST = '''import os, tempfile
d = os.path.join(tempfile.mkdtemp(), "made")
os.mkdir(d)
mode = os.stat(d).st_mode & 0o777
assert mode == 0o755, "mode %o: this test assumes the caller's umask 022" % mode
'''
SETGID_TEST = '''import os, tempfile
d = os.path.join(tempfile.mkdtemp(), "lock")
os.mkdir(d, 0o700)
mode = os.stat(d).st_mode & 0o7777
assert mode == 0o700, "mode %o: this test assumes no setgid parent" % mode
'''
FIXED_TEST = '''import os, tempfile
d = os.path.join(tempfile.mkdtemp(), "made")
os.mkdir(d)
os.chmod(d, 0o755)
assert os.stat(d).st_mode & 0o777 == 0o755
'''
SYSTEMCTL = '''#!/usr/bin/env bash
[ -e "$FAKE_SYSTEMCTL_FAIL" ] && exit 1
[ "$1 $2 $3 $4 $5" = "list-units --plain --no-legend --type=service --state=active" ] || { echo "systemctl stub: $*" >&2; exit 64; }
cat "$FAKE_UNITS" 2>/dev/null
exit 0
'''
SUDO = '#!/usr/bin/env bash\necho "$*" >> "$SUDO_LOG"\nexit 1\n'
PASS = "#!/usr/bin/env bash\nexit 0\n"


def main():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        repo, stubs = tmp / "repo", tmp / "stubs"
        stubs.mkdir()
        for name, text in (("systemctl", SYSTEMCTL), ("sudo", SUDO), ("harness", PASS)):
            (stubs / name).write_text(text)
            (stubs / name).chmod(0o755)
        units, fail = tmp / "units", tmp / "systemctl-fails"
        env = {**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}", "HOME": str(tmp), "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "T",
               "GIT_COMMITTER_EMAIL": "t@example.invalid", "PREFLIGHT_PYTHON": sys.executable,
               "PREFLIGHT_HARNESS": str(stubs / "harness"), "FAKE_UNITS": str(units), "FAKE_SYSTEMCTL_FAIL": str(fail),
               "SUDO_LOG": str(tmp / "sudo.log"), "TMPDIR": str(tmp)}
        env.pop("PREFLIGHT_KEEP", None)
        git = lambda *a: subprocess.run(["git", *a], cwd=repo, env=env, check=True,  # noqa: E731
                                        capture_output=True, text=True).stdout.strip()
        repo.mkdir()
        git("init", "-q", "-b", "main")
        (repo / "scripts").mkdir()
        (repo / "tests").mkdir()
        (repo / "scripts/worker-preflight.sh").write_text(SCRIPT.read_text())
        (repo / "scripts/worker-preflight.sh").chmod(0o755)
        (repo / "scripts/check-quality.py").write_text("print('PASS')\n")
        (repo / "scripts/tool.sh").write_text("echo tool\n")
        (repo / "tests/tool.py").write_text("# exercises scripts/tool.sh\n"
                                            "assert 'broken' not in open('scripts/tool.sh').read()\n")
        # Fails wherever a package is missing that the clone lacks (the gate has it): inherited, not the change's.
        (repo / "tests/env_broken.py").write_text("# exercises scripts/tool.sh\nimport no_such_package_here\n")
        (repo / "tests/changed_broken.py").write_text("# exercises scripts/tool.sh\nimport no_such_package_here\n")
        (repo / "tests/unrelated.py").write_text("print('unrelated')\n")
        git("add", "-A")
        git("commit", "-q", "-m", "base")
        git("update-ref", "refs/remotes/base/main", "HEAD")
        preflight = lambda *a: subprocess.run([str(repo / "scripts/worker-preflight.sh"), *a], cwd=repo,  # noqa: E731
                                              env=env, capture_output=True, text=True)

        # The work package's branch: two environment-dependent tests, and a change to a path a test names.
        git("checkout", "-q", "-b", "wp/1-fixtures")
        (repo / "tests/umask_dependent.py").write_text(UMASK_TEST)
        (repo / "tests/setgid_dependent.py").write_text(SETGID_TEST)
        (repo / "scripts/tool.sh").write_text("echo tool, changed\n")
        # A test the change edits stays the change's even when it fails at the base too.
        (repo / "tests/changed_broken.py").write_text("# exercises scripts/tool.sh, edited\nimport no_such_package_here\n")
        git("add", "-A")
        git("commit", "-q", "-m", "test: fixtures")
        # They pass where they were written: a umask-022 shell, TMPDIR with no setgid parent.
        plain = tmp / "plain"
        plain.mkdir(mode=0o755)
        os.chmod(plain, 0o755)
        for name in ("umask_dependent", "setgid_dependent"):
            result = subprocess.run(["bash", "-c", f"umask 022; exec {sys.executable} tests/{name}.py"], cwd=repo,
                                    env={**env, "TMPDIR": str(plain)}, capture_output=True, text=True)
            assert result.returncode == 0, (name, result)

        result = preflight()
        assert result.returncode == 1, result
        out = result.stdout
        assert "FAIL tests/umask_dependent.py" in out and "assumes the caller's umask 022" in out, out
        assert "FAIL tests/setgid_dependent.py" in out and "mode 2700" in out, out
        assert "ok   tests/tool.py" in out, "a test naming a changed path runs"
        assert "FAIL tests/env_broken.py" in out and "also fails at the base" in out, out
        assert "failed=tests/changed_broken.py,tests/setgid_dependent.py,tests/umask_dependent.py inherited=tests/env_broken.py" in out, out
        assert "tests/unrelated.py" not in out, "an unrelated test does not"
        for check in ("git diff --check", "harness check", "check-quality"):
            assert f"ok   {check}" in out, (check, out)
        assert out.splitlines()[-1].startswith("preflight: FAIL sha=") and "tests/umask_dependent.py" in out.splitlines()[-1], out
        assert "umask 077, tmp below a setgid directory, clean checkout" in out.splitlines()[0], out

        # An uncommitted fix is not what the gate sees: the checkout is the commit's.
        (repo / "tests/umask_dependent.py").write_text(FIXED_TEST)
        (repo / "tests/setgid_dependent.py").write_text(FIXED_TEST)
        (repo / "tests/changed_broken.py").write_text("# exercises scripts/tool.sh, fixed\n")
        result = preflight()
        assert result.returncode == 1 and "FAIL tests/umask_dependent.py" in result.stdout, result
        # Committed, it passes.
        git("commit", "-q", "-am", "test: set the modes explicitly")
        result = preflight()
        assert result.returncode == 0, result
        last = result.stdout.splitlines()[-1]
        assert last.startswith("preflight: PASS sha=" + git("rev-parse", "--short=12", "HEAD")), last
        assert last.endswith("tests=5 checks=3 full=no umask=077 tmp=setgid checkout=clean inherited=tests/env_broken.py"), last

        # A test the change breaks, which passes at the base, is the change's.
        (repo / "scripts/tool.sh").write_text("echo broken\n")
        git("commit", "-q", "-am", "fix: break the tool")
        result = preflight()
        assert result.returncode == 1 and "FAIL tests/tool.py" in result.stdout, result
        assert "passes at the base" in result.stdout and "failed=tests/tool.py inherited=tests/env_broken.py" in result.stdout, result
        git("reset", "-q", "--hard", "HEAD~1")

        # A trailing space in a changed file fails the gate's whitespace check, as it does here.
        (repo / "scripts/tool.sh").write_text("echo tool, changed \n")
        git("commit", "-q", "-am", "chore: trailing space")
        result = preflight()
        assert result.returncode == 1 and "FAIL git diff --check" in result.stdout, result
        git("reset", "-q", "--hard", "HEAD~1")

        # Never beside a running gate, and not when that cannot be known.
        units.write_text("merge-gate-0123456789ab-candidate-steps-77-1.service loaded active running gate\n")
        result = preflight()
        assert result.returncode == 4 and "a merge gate is running on this host" in result.stderr, result
        assert "merge-gate-0123456789ab-candidate-steps-77-1.service" in result.stderr and result.stdout == "", result
        units.unlink()
        fail.touch()
        result = preflight()
        assert result.returncode == 2 and "could not list the merge-gate units" in result.stderr, result
        fail.unlink()

        # Usage errors.
        for args, why in ((("--base", "nosuch"), "no base nosuch"), (("nosuch",), "no commit nosuch"),
                          (("--bogus",), "unknown option")):
            result = preflight(*args)
            assert result.returncode == 2 and why in result.stderr, (args, result)

        # Nothing asked sudo; nothing is left in TMPDIR but the test's own directories.
        assert not (tmp / "sudo.log").exists(), (tmp / "sudo.log").read_text()
        assert not list(tmp.glob("preflight.*")), "the work directories are removed"
    print("worker-preflight: ok")


if __name__ == "__main__":
    main()
