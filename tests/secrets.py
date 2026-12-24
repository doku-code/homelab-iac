#!/usr/bin/env python3
"""Offline tests for scripts/secrets.py: explicit store, run, set, recovery bundle; the removed Infisical store refused.

A fake `phase` command serves synthetic values from a file; a fake `infisical` only records that it was started (it
must never be: the store was removed in #825); `age` is the real tool with a throw-away key. Nothing reaches a real
store.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/secrets.py"
SOURCE = {
    "/": {"ROOT_KEY": "synthetic-root"},
    "/ingress": {"INGRESS_TLS_CERT_B64": "c3ludGhldGlj"},
    "/k3s": {"K3S_TOKEN": "synthetic-" + "a" * 20},
    "/phase": {"PHASE_SERVER_SECRET": "synthetic-server", "PHASE_SECRET_KEY": "synthetic-key"},
    "/pbs": {"PBS_FIXTURE_ONE": "synthetic-pbs"},
    "/postgresql": {"PG_SUPERUSER_PASSWORD": "synthetic pass with 'quote' and $dollar", "MULTI": "line1\nline2 \"q\""},
    "/pve-management": {"PROXMOX_VE_API_TOKEN": "tofu@pve!mgmt=00000000-0000-0000-0000-000000000000"},
}

# Started by nothing: the Infisical store and its commands are gone (#825). It records any call and fails.
FAKE_INFISICAL = r'''#!/usr/bin/env python3
import os, sys
open(os.environ["FAKE_CALLS"], "a").write("infisical " + " ".join(sys.argv[1:]) + "\n")
sys.exit(3)
'''

FAKE_PHASE = r'''#!/usr/bin/env python3
import json, os, sys
open(os.environ["FAKE_CALLS"], "a").write("phase " + " ".join(sys.argv[1:2]) + "\n")
store_file = os.environ["FAKE_TARGET"]
store = json.load(open(store_file)) if os.path.exists(store_file) else {}
args = sys.argv[1:]
assert os.environ["PHASE_HOST"].startswith("https://"), "the wrapper sets the host"
path = args[args.index("--path") + 1]
assert args[args.index("--app") + 1] == "homelab-iac"
if args[:2] == ["secrets", "import"]:
    assert oct(os.stat(args[2]).st_mode & 0o777) == "0o600", "the transfer file is private"
    for line in open(args[2]).read().splitlines():
        key, raw = line.split("=", 1)
        if raw.startswith("'"):
            value = raw[1:-1]
        else:
            value = raw[1:-1].replace("\\n", "\n").replace('\\"', '"').replace("\\\\", "\\")
        if os.environ.get("FAKE_MANGLE") == key:
            value += "x"
        if key in store.get(path, {}):
            sys.exit(9)  # like the real CLI: HTTP 409, duplicate secret
        store.setdefault(path, {})[key] = value
    json.dump(store, open(store_file, "w"))
elif args[:2] == ["secrets", "update"]:
    assert args[2] in store.get(path, {}), "update needs an existing key"
    store[path][args[2]] = sys.stdin.read()
    json.dump(store, open(store_file, "w"))
elif args[:2] == ["secrets", "export"]:
    print(json.dumps(store.get(path, {})))
else:
    sys.exit(3)
'''


def main():
    with tempfile.TemporaryDirectory(prefix="secrets-test-") as directory:
        base = Path(directory)
        fake = base / "bin"
        fake.mkdir()
        for name, body in (("infisical", FAKE_INFISICAL), ("phase", FAKE_PHASE)):
            (fake / name).write_text(body)
            (fake / name).chmod(0o755)
        (base / "target.json").write_text(json.dumps(SOURCE))
        subprocess.run(["age-keygen", "-o", str(base / "identity.txt")], check=True, capture_output=True)
        public = subprocess.run(["age-keygen", "-y", str(base / "identity.txt")], check=True, capture_output=True, text=True).stdout
        (base / "recipients.txt").write_text(public)
        env = {"PATH": f"{fake}:{os.path.dirname(sys.executable)}:/usr/bin:/bin", "HOME": str(base),
               "FAKE_CALLS": str(base / "calls.log"), "FAKE_TARGET": str(base / "target.json"),
               "SECRETS_RECOVERY_BUNDLE": str(base / "bundle.age")}

        def run(*args, store=None, extra=None):
            return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                                  env={**env, **({"SECRET_STORE": store} if store else {}), **(extra or {})})

        secrets = [v for values in SOURCE.values() for v in values.values()]

        def leaks(result):
            return any(v in result.stdout + result.stderr for v in secrets)

        show = [sys.executable, "-c", "import os; print(len(os.environ['K3S_TOKEN']), 'PROXMOX_VE_API_TOKEN' in os.environ)"]
        def started():
            calls = base / "calls.log"
            text = calls.read_text() if calls.exists() else ""
            calls.unlink(missing_ok=True)
            return text

        # No store selected: refused (the repository's .local/secret-store may exist, so force an invalid one).
        refused = run("run", "/k3s", "--", *show, store="vault")
        assert refused.returncode == 2 and "no default, no fallback" in refused.stderr
        assert run("run", "../etc", "--", *show, store="phase").returncode == 2
        assert run("run", "/k3s", store="phase").returncode == 2, "a command is required"
        assert started() == ""
        ok = run("run", "/k3s", "/pve-management", "--", *show, store="phase")
        assert ok.returncode == 0 and ok.stdout.strip() == "30 True", ok.stderr
        assert run("run", "/nothing", "--", *show, store="phase").returncode == 2, "an empty path is an error"

        # set: values come from standard input, are read back and compared, and are never echoed.
        def put(store, text):
            return subprocess.run([sys.executable, str(SCRIPT), "set", "/headlamp"], input=text, capture_output=True,
                                  text=True, env={**env, "SECRET_STORE": store})

        assert put("phase", "lower=x\n").returncode == 2 and put("recovery", "A=b\n").returncode == 2
        # Phase refuses to import a key that exists: the first write creates it, the second updates it.
        for value in ("synthetic-phase-first", "synthetic-phase-second"):
            written = put("phase", f"ROTATED_TOKEN={value}\n")
            assert written.returncode == 0 and "stored ROTATED_TOKEN" in written.stdout, written.stderr
            assert value not in written.stdout + written.stderr
        assert json.loads((base / "target.json").read_text())["/headlamp"] == {"ROTATED_TOKEN": "synthetic-phase-second"}
        # New keys go through `phase secrets import` and its dotenv quoting: single and double quotes, dollars and
        # backslashes survive the write, in both quoting forms (#825 review 1: the cover the migrate case gave).
        tricky = {"QUOTED_VALUE": "synthetic with 'quote', \"double\", $dollar and \\back",
                  "PLAIN_DOLLAR": "synthetic $dollar and \"double\" only"}
        quoted = subprocess.run([sys.executable, str(SCRIPT), "set", "/quoting"], capture_output=True, text=True,
                                input="".join(f"{k}={v}\n" for k, v in tricky.items()), env={**env, "SECRET_STORE": "phase"})
        assert quoted.returncode == 0 and "stored PLAIN_DOLLAR, QUOTED_VALUE" in quoted.stdout, quoted.stderr
        assert not any(v in quoted.stdout + quoted.stderr for v in tricky.values())
        assert json.loads((base / "target.json").read_text())["/quoting"] == tricky, "quotes, dollars and backslashes survive"
        # A value the store keeps differently is refused when read back: exit 2, the key named, the value never shown.
        mangled = subprocess.run([sys.executable, str(SCRIPT), "set", "/quoting"], capture_output=True, text=True,
                                 input="MANGLED_VALUE=synthetic-mangled-value\n",
                                 env={**env, "SECRET_STORE": "phase", "FAKE_MANGLE": "MANGLED_VALUE"})
        assert mangled.returncode == 2 and "stored value differs for MANGLED_VALUE" in mangled.stderr, mangled
        assert "synthetic-mangled-value" not in mangled.stdout + mangled.stderr and "stored MANGLED" not in mangled.stdout
        assert "infisical" not in started()
        (base / "target.json").write_text(json.dumps(SOURCE))

        # Recovery bundle: bootstrap paths only, encrypted to the operator's recipients, opened only with the identity.
        assert run("recovery-export", store="phase").returncode == 2, "recipients are required"
        exported = run("recovery-export", store="phase", extra={"AGE_RECIPIENTS_FILE": str(base / "recipients.txt")})
        assert exported.returncode == 0 and "/phase  2 keys" in exported.stdout and not leaks(exported), exported.stderr
        raw = (base / "bundle.age").read_bytes()
        assert raw.startswith(b"age-encryption.org/") and not any(v.encode() in raw for v in secrets)
        assert oct((base / "bundle.age").stat().st_mode & 0o777) == "0o600"
        assert run("run", "/k3s", "--", *show, store="recovery").returncode == 2, "the identity is required"
        identity = {"AGE_IDENTITY_FILE": str(base / "identity.txt")}
        recovered = run("run", "/k3s", "/pve-management", "--", *show, store="recovery", extra=identity)
        assert recovered.returncode == 0 and recovered.stdout.strip() == "30 True", recovered.stderr
        assert run("run", "/", "--", *show, store="recovery", extra=identity).returncode == 2, "only bootstrap paths are in the bundle"
        # An incomplete source never overwrites a good bundle.
        (base / "target.json").write_text(json.dumps({k: v for k, v in SOURCE.items() if k != "/phase"}))
        before = (base / "bundle.age").read_bytes()
        partial = run("recovery-export", store="phase", extra={"AGE_RECIPIENTS_FILE": str(base / "recipients.txt")})
        assert partial.returncode == 2 and (base / "bundle.age").read_bytes() == before
    print("PASS: explicit store, run from phase/recovery, set read back (quotes and dollars survive, a differing value "
          "refused), age recovery bundle, no value printed")


def removed():
    """The removed Infisical store and its three commands (#825), refused with exit 2 before anything is started.
    Needs no age, so it runs whether or not the end-to-end part can (review 1)."""
    with tempfile.TemporaryDirectory(prefix="secrets-removed-") as directory:
        base = Path(directory)
        (base / "bin").mkdir()
        for name, body in (("infisical", FAKE_INFISICAL), ("phase", FAKE_PHASE)):
            (base / "bin" / name).write_text(body)
            (base / "bin" / name).chmod(0o755)
        (base / "recipients.txt").write_text("synthetic recipients file\n")  # recovery-export checks it exists first
        calls = base / "calls.log"
        env = {"PATH": f"{base / 'bin'}:{os.path.dirname(sys.executable)}:/usr/bin:/bin", "HOME": str(base),
               "FAKE_CALLS": str(calls), "FAKE_TARGET": str(base / "target.json"),
               "SECRETS_RECOVERY_BUNDLE": str(base / "bundle.age"), "AGE_RECIPIENTS_FILE": str(base / "recipients.txt")}

        def run(args, store, stdin=None):
            done = subprocess.run([sys.executable, str(SCRIPT), *args], input=stdin, capture_output=True, text=True,
                                  env={**env, "SECRET_STORE": store})
            assert not calls.exists(), (args, store, "nothing is started", calls.read_text())
            return done

        # The removed store: an unknown store for every command.
        for args, stdin in ((("run", "/k3s", "--", "true"), None), (("set", "/headlamp"), "A=b\n"), (("recovery-export",), None)):
            gone = run(args, "infisical", stdin)
            assert gone.returncode == 2 and "one of: phase, recovery (no default, no fallback)" in gone.stderr, (args, gone)
        # Its three commands: the usage error, whatever the store.
        for command in ("inventory", "migrate", "verify"):
            for store in ("phase", "infisical"):
                gone = run((command, *(["--dry-run"] if command == "migrate" else [])), store)
                assert gone.returncode == 2 and "usage: secrets.py run | set | recovery-export" in gone.stderr, (command, gone)


def delegation():
    """Phase and the recovery bundle go through the pinned package with the homelab configuration; the removed
    Infisical store is refused before the package is called (#825). The package functions are replaced by recorders:
    nothing runs."""
    # The operator's shell may export these; the assertions below are about the script's own defaults.
    shell = {name: os.environ.pop(name) for name in ("PHASE_APP", "PHASE_ENV", "PHASE_HOST", "SECRETS_RECOVERY_BUNDLE")
             if name in os.environ}
    try:
        spec = importlib.util.spec_from_file_location("homelab_secrets", SCRIPT)
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
    finally:
        os.environ.update(shell)
    import doku_secrets
    calls = []

    def record(name, result=None):
        def recorder(*args, **kwargs):
            calls.append((name, args, kwargs))
            return result
        return recorder

    def run(store, function, *args):
        calls.clear()
        os.environ["SECRET_STORE"] = store
        try:
            function(list(args))
        except SystemExit as error:  # os.execvpe replaced below raises it with the environment
            return error.code
        finally:
            del os.environ["SECRET_STORE"]

    saved = {name: getattr(doku_secrets, name) for name in ("secret_env", "set_secrets", "recovery_export")}
    saved_exec, saved_stdin = os.execvpe, sys.stdin
    try:
        doku_secrets.secret_env = record("secret_env", {"K3S_TOKEN": "synthetic"})
        doku_secrets.set_secrets = record("set_secrets")
        doku_secrets.recovery_export = record("recovery_export", {"/k3s": 1})

        def fake_exec(file, argv, env):
            raise SystemExit(("exec", argv, env.get("K3S_TOKEN")))
        os.execvpe = fake_exec

        assert run("phase", script.cmd_run, "/k3s", "--", "true") == ("exec", ["true"], "synthetic")
        ((name, args, kwargs),) = calls
        assert name == "secret_env" and args == (["/k3s"],) and kwargs["store"] == "phase"
        config = kwargs["config"]
        assert (config.phase_app, config.phase_env) == ("homelab-iac", "development")
        assert config.phase_host == "https://phase.doku-lab.net" and config.store_file is None
        assert config.bootstrap_paths == ("/pve-management", "/postgresql", "/k3s", "/ingress", "/phase", "/pbs")

        # DOKU_SECRETS_* and a DOKU_SECRETS_CONFIG file never choose the store or the app: the homelab configuration
        # is data in the script.
        with tempfile.NamedTemporaryFile("w", suffix=".toml") as toml:
            toml.write('[phase]\napp = "from-a-file"\nhost = "https://elsewhere.example"\n')
            toml.flush()
            os.environ.update(DOKU_SECRETS_STORE="recovery", DOKU_SECRETS_PHASE_APP="elsewhere",
                              DOKU_SECRETS_CONFIG=toml.name)
            try:
                resolved = script.config()
                assert resolved.store is None and resolved.phase_app == "homelab-iac"
                assert resolved.phase_host == "https://phase.doku-lab.net"
            finally:
                for name in ("DOKU_SECRETS_STORE", "DOKU_SECRETS_PHASE_APP", "DOKU_SECRETS_CONFIG"):
                    del os.environ[name]
        # The package's temporary files (the dotenv of new keys) stay under .local, never the system TMPDIR.
        assert Path(tempfile.gettempdir()) == ROOT / ".local/tmp"
        assert (ROOT / ".local/tmp").stat().st_mode & 0o777 == 0o700

        sys.stdin = __import__("io").StringIO("HEADLAMP_ADMIN_TOKEN=synthetic\n")
        assert run("phase", script.cmd_set, "/headlamp") is None
        ((name, args, kwargs),) = calls
        assert name == "set_secrets" and args == ("/headlamp", {"HEADLAMP_ADMIN_TOKEN": "synthetic"})
        assert kwargs["store"] == "phase"

        with tempfile.NamedTemporaryFile() as recipients:
            os.environ["AGE_RECIPIENTS_FILE"] = recipients.name
            try:
                assert run("phase", script.cmd_recovery_export) is None
            finally:
                del os.environ["AGE_RECIPIENTS_FILE"]
        assert [c[0] for c in calls] == ["recovery_export"] and calls[0][2]["store"] == "phase"
        assert calls[0][2]["config"].age_recipients == Path(recipients.name)

        # The Infisical store is gone (#825): refused as unknown by every command, before the package is called, and
        # nothing of it is left in the script.
        with tempfile.NamedTemporaryFile() as recipients:
            for function, args in ((script.cmd_run, ("/k3s", "--", "true")), (script.cmd_set, ("/headlamp",)),
                                   (script.cmd_recovery_export, ())):
                sys.stdin = __import__("io").StringIO("A=b\n")
                os.environ["AGE_RECIPIENTS_FILE"] = recipients.name
                try:
                    assert run("infisical", function, *args) == 2 and calls == [], function.__name__
                finally:
                    del os.environ["AGE_RECIPIENTS_FILE"]
        assert script.STORES == ("phase", "recovery") and list(script.COMMANDS) == ["run", "set", "recovery-export"]
        assert not [name for name in vars(script) if "infisical" in name.lower()], "no Infisical code left"
    finally:
        for name, function in saved.items():
            setattr(doku_secrets, name, function)
        os.execvpe, sys.stdin = saved_exec, saved_stdin


def cli_settings():
    """The Make targets' doku-secrets CLI (doku-secrets.toml) and scripts/secrets.py read the same Phase and recovery
    settings, and the CLI takes the store from the same file."""
    import doku_secrets
    spec = importlib.util.spec_from_file_location("homelab_secrets_cli", SCRIPT)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    toml = doku_secrets.load_config(ROOT / "doku-secrets.toml", environ={})
    ours = script.config()
    for name in ("phase_host", "phase_app", "phase_env", "bootstrap_paths", "recovery_bundle"):
        assert getattr(toml, name) == getattr(ours, name), name
    makefile = (ROOT / "Makefile").read_text()
    (line,) = [l for l in makefile.splitlines() if l.startswith("DOKU_SECRETS ?=")]
    assert "--config $(CURDIR)/doku-secrets.toml" in line and "--store-file $(CURDIR)/.local/secret-store" in line


def private_names():
    """The script uses doku-secrets' exported names only (TASK-109, audit A1-07; #825 removed the last private import,
    which only the Infisical store needed): no import of a doku_secrets submodule in any form, every name imported from
    the package and every attribute read from it in __all__."""
    import ast
    import doku_secrets

    def submodules(tree):
        return sorted({node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                       and node.module and node.module.startswith("doku_secrets.")}
                      | {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import)
                         for alias in node.names if alias.name.startswith("doku_secrets.")})

    tree = ast.parse(SCRIPT.read_text())
    assert submodules(tree) == [], submodules(tree)
    # The guard itself: a submodule import, in either form, anywhere in the file, is found.
    for text in ("from doku_secrets.stores import dotenv_line\n", "import doku_secrets.stores\n",
                 "try:\n    pass\nexcept ImportError:\n    from doku_secrets.stores import write_bundle\n"):
        assert submodules(ast.parse(text)) == ["doku_secrets.stores"], text
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                and node.module == "doku_secrets" for alias in node.names}
    assert imported == {"check_path"} and imported <= set(doku_secrets.__all__), sorted(imported)
    used = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name) and node.value.id == "doku_secrets"}
    assert used - {"__version__"} <= set(doku_secrets.__all__), sorted(used - set(doku_secrets.__all__))

    def load(name):
        spec = importlib.util.spec_from_file_location(name, SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    # The path check is resolved at import, under the same guard as the other names: a package without it stops the
    # script at once with the "not the pinned version" exit, not at the first path.
    saved = doku_secrets.check_path
    del doku_secrets.check_path
    try:
        load("homelab_secrets_without_check_path")
    except SystemExit as stopped:
        assert stopped.code == 2
    else:
        raise AssertionError("a doku-secrets without check_path is refused at import")
    finally:
        doku_secrets.check_path = saved
    script = load("homelab_secrets_names")
    assert script.check_path is doku_secrets.check_path
    assert script.check_paths(["/k3s", "/apps/x"]) == ["/k3s", "/apps/x"]
    try:
        script.check_paths(["/k3s", "/My_App"])
    except doku_secrets.InvalidPathError as error:
        assert error.exit_code == 2 and "My_App" in str(error)
    else:
        raise AssertionError("an invalid path is refused")


def reexec():
    """Started by an interpreter without the package, the script re-executes itself once in the repository's venv;
    with the marker set it stops (no loop), and a process that only imports it is never replaced."""
    system = Path("/usr/bin/python3")
    if not system.is_file() or subprocess.run([str(system), "-I", "-c", "import doku_secrets"],
                                              capture_output=True).returncode == 0:
        print("SKIP reexec: no system python3 without doku-secrets")
        return
    env = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/tmp")}
    usage = subprocess.run([str(system), "-I", str(SCRIPT)], capture_output=True, text=True, env=env)
    if (ROOT / ".venv/bin/python").is_file():
        assert usage.returncode == 2 and "usage: secrets.py" in usage.stderr, usage.stderr  # ran in the venv
    looped = subprocess.run([str(system), "-I", str(SCRIPT)], capture_output=True, text=True, timeout=30,
                            env={**env, "HOMELAB_SECRETS_REEXEC": "1"})
    assert looped.returncode == 2 and "not installed" in looped.stderr, looped.stderr
    imported = subprocess.run([str(system), "-I", "-c", "import importlib.util as u, sys; s = u.spec_from_file_location("
                               "'m', sys.argv[1]); s.loader.exec_module(u.module_from_spec(s))", str(SCRIPT)],
                              capture_output=True, text=True, env=env)
    assert imported.returncode == 1 and "ModuleNotFoundError" in imported.stderr, imported.stderr


if __name__ == "__main__":
    if shutil.which("age") and shutil.which("age-keygen"):
        main()
    else:  # the end-to-end part encrypts a real bundle; the delegation and name checks below need no age
        print("SKIPPED: the end-to-end store tests (age or age-keygen is not installed); run make phase-check where they are")
    removed()
    with __import__("contextlib").redirect_stdout(__import__("io").StringIO()):  # the commands' own lines
        delegation()
    cli_settings()
    private_names()
    reexec()
    print("PASS: Phase, run, set and recovery-export delegate to doku-secrets with the homelab configuration, through "
          "its exported names only; the removed Infisical store and its inventory, migrate and verify commands refused, "
          "nothing started (#825); one "
          "bounded re-exec into the venv (tests/doku-packages.py checks the pinned install)")
