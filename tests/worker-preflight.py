#!/usr/bin/env python3
"""Offline: scripts/worker-preflight.sh, the worker's run of the gate's environment conditions before it requests
review (#689).

Each case works in a temporary repository of its own, created on the spot:
- `main` holds the preflight script and a passing test;
- `refs/remotes/base/main` stands for the lead's main;
- a work package branch adds the fixtures.

The interpreter is this one. `harness` and scripts/check-quality.py are stubs that pass. `systemctl` is a stub that
lists the merge-gate units a case gives it. `sudo` is a stub that records any call (there must be none). `mktemp`
fails on request for a test's temporary directory, `chmod` for the setgid bit. The script's copy names the account that runs this test as the
worker account (the script's own line; nothing at run time changes it); no PREFLIGHT_* of the caller is passed on.

Covered:
- a test that depends on the caller's umask passes in a umask-022 shell and fails in the preflight;
- so does a test that expects exactly 0700 on a directory it makes in TMPDIR (below a setgid parent it inherits the
  bit: 2700, the failure of #643);
- an uncommitted fix in the working tree does not hide the failure (the checkout is clean);
- a test that names a changed path runs, an unrelated one does not;
- a failing test the change does not touch that fails at the base too is inherited (named, not counted); one that
  passes at the base is the change's;
- PASS-INHERITED, never plain PASS, while an inherited test is named; plain PASS without one;
- a changed module of scripts/ or tests/fixtures/ selects the tests that load it by name; a changed path with
  non-ASCII characters selects the test naming it;
- a read-only directory a test leaves behind is removed;
- refusal for any account but the worker's (exit 2, nothing run);
- refusal as root (exit 2, nothing run): run for real when this test runs as root (the CI container, #798), which then
  runs every other case as nobody (drop_root); as any other account the check's line is read, since only root can run
  it;
- refusal while a merge-gate unit is active, activating or deactivating (exit 4, nothing run); inactive or failed
  units do not count;
- refusal when the listing fails (exit 2);
- an unexpected failure, and a candidate that tracks .venv: `preflight: ERROR`, exit 3, no work directory left;
- no sudo, called or written in the script.
"""
import getpass
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import scratch  # noqa: E402 - one temporary directory for the run, removed when it ends (TASK-112)
import unprivileged  # noqa: E402 - as root, the cases run as nobody (#798)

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
# Left behind read-only, with a file in it: the preflight must still remove its work directory.
os.mkdir(os.path.join(d, "ro"))
open(os.path.join(d, "ro", "f"), "w").close()
os.chmod(os.path.join(d, "ro"), 0o500)
'''
SYSTEMCTL = '''#!/usr/bin/env bash
[ -e "$FAKE_SYSTEMCTL_FAIL" ] && exit 1
[ "$*" = "list-units --plain --no-legend --type=service --all merge-gate-*" ] || { echo "systemctl stub: $*" >&2; exit 64; }
cat "$FAKE_UNITS" 2>/dev/null
exit 0
'''
MKTEMP = '''#!/usr/bin/env bash
[ -n "$FAKE_MKTEMP_FAIL" ] && [[ $* == *"/tmp.XXXXXX"* ]] && exit 1
exec /usr/bin/mktemp "$@"
'''
CHMOD = '''#!/usr/bin/env bash
[ -n "$FAKE_CHMOD_FAIL" ] && [ "$1" = 2700 ] && exit 1
exec /usr/bin/chmod "$@"
'''
SUDO = '#!/usr/bin/env bash\necho "$*" >> "$SUDO_LOG"\nexit 1\n'
PASS = "#!/usr/bin/env bash\nexit 0\n"


ROOT_REFUSAL = "preflight: not as root: the worker runs it as itself\n"


def drop_root():
    """CI runs the validation as root in its container (#798); the gate runs it as claude-gate. The script refuses root
    (the candidate's tests would run with root's reach), so as root this test first asserts that refusal on a copy of
    the script, in a directory of its own, then runs every other case as nobody (tests/fixtures/unprivileged.py), as
    it runs them as any other account: the copy names the running account as the worker (getpass reads USER and
    LOGNAME, which the drop sets). As any other account the refusal's line is checked instead, since only root can run
    it. Returns whether it ran as root."""
    if os.geteuid() != 0:
        text = SCRIPT.read_text()
        check = '(( EUID != 0 )) || die "not as root: the worker runs it as itself"'
        assert text.count(check) == 1 and text.index(check) < text.index("caller=$(id -un)"), \
            "the root refusal comes before anything the script does (run for real only as root)"
        return False
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "worker-preflight.sh"
        shutil.copy(SCRIPT, copy)
        result = subprocess.run([str(copy)], cwd=tmp, capture_output=True, text=True)
        assert (result.returncode, result.stdout, result.stderr) == (2, "", ROOT_REFUSAL), result
        assert sorted(p.name for p in Path(tmp).iterdir()) == ["worker-preflight.sh"], "nothing run"
    return unprivileged.drop(handed=[scratch.install()])


def main():
    as_root = drop_root()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        repo, stubs = tmp / "repo", tmp / "stubs"
        stubs.mkdir()
        for name, text in (("systemctl", SYSTEMCTL), ("sudo", SUDO), ("harness", PASS), ("mktemp", MKTEMP),
                           ("chmod", CHMOD)):
            (stubs / name).write_text(text)
            (stubs / name).chmod(0o755)
        units, fail = tmp / "units", tmp / "systemctl-fails"
        inherited = {k: v for k, v in os.environ.items() if not k.startswith("PREFLIGHT_")}
        env = {**inherited, "PATH": f"{stubs}:{os.environ['PATH']}", "HOME": str(tmp), "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_CONFIG_GLOBAL": "/dev/null",
               "GIT_AUTHOR_NAME": "T", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "T",
               "GIT_COMMITTER_EMAIL": "t@example.invalid", "PREFLIGHT_PYTHON": sys.executable,
               "PREFLIGHT_HARNESS": str(stubs / "harness"), "FAKE_UNITS": str(units), "FAKE_SYSTEMCTL_FAIL": str(fail),
               "SUDO_LOG": str(tmp / "sudo.log"), "TMPDIR": str(tmp)}
        git = lambda *a: subprocess.run(["git", *a], cwd=repo, env=env, check=True,  # noqa: E731
                                        capture_output=True, text=True).stdout.strip()
        repo.mkdir()
        git("init", "-q", "-b", "main")
        (repo / "scripts").mkdir()
        (repo / "tests").mkdir()
        text = SCRIPT.read_text()
        account = re.compile(r"^worker_account=claude-worker$", re.M)
        assert len(account.findall(text)) == 1, "the script names the worker account on one line of its own"
        # No sudo in the script, outside its comments.
        assert not [line for line in text.splitlines() if re.search(r"\bsudo\b", line.split("#", 1)[0])], "sudo in the script"
        (repo / "scripts/worker-preflight.sh").write_text(account.sub("worker_account=" + getpass.getuser(), text))
        (repo / "scripts/worker-preflight.sh").chmod(0o755)
        other = tmp / "other-account.sh"
        other.write_text(account.sub("worker_account=nobody-such-account", text))
        other.chmod(0o755)
        (repo / "scripts/check-quality.py").write_text("print('PASS')\n")
        (repo / "scripts/tool.sh").write_text("echo tool\n")
        (repo / "tests/tool.py").write_text("# exercises scripts/tool.sh\n"
                                            "assert 'broken' not in open('scripts/tool.sh').read()\n")
        # Fails wherever a package is missing that the clone lacks (the gate has it): inherited, not the change's.
        (repo / "tests/env_broken.py").write_text("# exercises scripts/tool.sh\nimport no_such_package_here\n")
        (repo / "tests/changed_broken.py").write_text("# exercises scripts/tool.sh\nimport no_such_package_here\n")
        (repo / "tests/unrelated.py").write_text("print('unrelated')\n")
        # Loaded by module name, not by path; and a path with non-ASCII characters and a space.
        (repo / "scripts/some_mod.py").write_text("X = 1\n")
        (repo / "tests/fixtures").mkdir()
        (repo / "tests/fixtures/helper.py").write_text("Y = 1\n")
        (repo / "tests/loads_mod.py").write_text("# loads the script as a module: some_mod\n")
        (repo / "tests/uses_helper.py").write_text("# import helper (from tests/fixtures)\n")
        odd = "scripts/t\u00fcl \u00f6.sh"
        (repo / odd).write_text("echo odd\n")
        (repo / "tests/names_odd.py").write_text(f"# exercises {odd}\n")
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
        assert last.startswith("preflight: PASS-INHERITED sha=" + git("rev-parse", "--short=12", "HEAD")), \
            ("never plain PASS while a test is inherited", last)
        assert last.endswith("tests=5 checks=3 umask=077 tmp=setgid checkout=clean inherited=tests/env_broken.py"), last
        assert not list(tmp.glob("preflight.*")), "a read-only directory a test left is removed too"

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

        # Modules loaded by name and a non-ASCII path select their tests; no inherited test: plain PASS.
        branch_tip, base_main = git("rev-parse", "HEAD"), git("rev-parse", "refs/remotes/base/main")
        git("update-ref", "refs/remotes/base/main", branch_tip)   # this commit alone is the candidate's change
        (repo / "scripts/some_mod.py").write_text("X = 2\n")
        (repo / "tests/fixtures/helper.py").write_text("Y = 2\n")
        (repo / odd).write_text("echo odd, changed\n")
        git("commit", "-q", "-am", "chore: modules")
        result = preflight()
        assert result.returncode == 0, result
        for name in ("loads_mod", "uses_helper", "names_odd"):
            assert f"ok   tests/{name}.py" in result.stdout, (name, result.stdout)
        assert "tests/tool.py" not in result.stdout and "tests/unrelated.py" not in result.stdout, result.stdout
        last = result.stdout.splitlines()[-1]
        assert last.startswith("preflight: PASS sha=") and last.endswith("tests=3 checks=3 umask=077 tmp=setgid checkout=clean"), last
        git("reset", "-q", "--hard", branch_tip)
        git("update-ref", "refs/remotes/base/main", base_main)

        # Only the worker account runs it: the candidate's tests run with the caller's reach.
        result = subprocess.run([str(other)], cwd=repo, env=env, capture_output=True, text=True)
        assert result.returncode == 2 and "only the worker account nobody-such-account runs it" in result.stderr, result
        assert result.stdout == "" and not list(tmp.glob("preflight.*")), result

        # An unexpected failure is an ERROR (exit 3), never a FAIL without a result line; the work directory goes.
        result = subprocess.run([str(repo / "scripts/worker-preflight.sh")], cwd=repo, env={**env, "FAKE_MKTEMP_FAIL": "1"},
                                capture_output=True, text=True)
        assert result.returncode == 3 and "preflight: ERROR could not create a temporary directory" in result.stderr, result
        assert "preflight: PASS" not in result.stdout and not list(tmp.glob("preflight.*")), result
        # Any other command that fails under set -e: the ERR trap names it, exit 3.
        result = subprocess.run([str(repo / "scripts/worker-preflight.sh")], cwd=repo, env={**env, "FAKE_CHMOD_FAIL": "1"},
                                capture_output=True, text=True)
        assert result.returncode == 3 and re.search(r"preflight: ERROR line \d+: chmod 2700", result.stderr), result
        assert result.stdout == "" and not list(tmp.glob("preflight.*")), result
        # A candidate that tracks .venv while the clone has one: said, exit 3.
        (repo / ".venv").write_text("tracked\n")
        git("add", ".venv")
        git("commit", "-q", "-m", "chore: track .venv")
        result = preflight()
        assert result.returncode == 3 and "tracks .venv" in result.stderr, result
        git("reset", "-q", "--hard", branch_tip)
        (repo / ".venv").unlink(missing_ok=True)

        # Never beside a gate in any state but inactive or failed, and not when that cannot be known.
        for state in ("active running", "activating start", "deactivating stop-sigterm"):
            units.write_text("merge-gate-0123456789ab-candidate-steps-77-1.service loaded " + state + " gate\n"
                             "merge-gate-0123456789ab-main-steps-76-1.service loaded inactive dead gate\n")
            result = preflight()
            assert result.returncode == 4 and "a merge gate is running on this host" in result.stderr, (state, result)
            assert "merge-gate-0123456789ab-candidate-steps-77-1.service" in result.stderr and result.stdout == "", result
            assert "main-steps-76" not in result.stderr, result
        units.write_text("merge-gate-0123456789ab-main-steps-76-1.service loaded inactive dead gate\n"
                         "\u25cf merge-gate-0123456789ab-main-steps-75-1.service loaded failed failed gate\n")
        result = preflight()
        assert result.returncode == 0 and result.stdout.splitlines()[-1].startswith("preflight: PASS-INHERITED"), result
        units.unlink()
        fail.touch()
        result = preflight()
        assert result.returncode == 2 and "could not list the merge-gate units" in result.stderr, result
        fail.unlink()

        # Usage errors.
        for args, why in ((("--base", "nosuch"), "no base nosuch"), (("nosuch",), "no commit nosuch"),
                          (("--bogus",), "unknown option"), (("--full",), "unknown option")):
            result = preflight(*args)
            assert result.returncode == 2 and why in result.stderr, (args, result)

        # Nothing asked sudo; nothing is left in TMPDIR but the test's own directories.
        assert not (tmp / "sudo.log").exists(), (tmp / "sudo.log").read_text()
        assert not list(tmp.glob("preflight.*")), "the work directories are removed"
    print("worker-preflight: ok" + (" (as root: the root refusal run, every other case as nobody)" if as_root else ""))


if __name__ == "__main__":
    main()
