#!/usr/bin/env python3
"""Secret store entry point for the workstation (ADR-004): one explicit store, no default, no fallback.

  scripts/secrets.py run /pve-management [/k3s ...] -- <command>   run a command with those paths' secrets
  scripts/secrets.py set /headlamp                                 create or update KEY=VALUE lines from stdin
  scripts/secrets.py inventory                                     folders and key names of the active store
  scripts/secrets.py migrate [--dry-run]                           copy every Infisical secret into Phase, verify
  scripts/secrets.py verify                                        compare Infisical and Phase by value digest
  scripts/secrets.py recovery-export                               age-encrypted copy of the bootstrap paths

The store is SECRET_STORE or the one-word file .local/secret-store: infisical | phase | recovery.
"recovery" reads the age bundle written by recovery-export; it exists for the day Phase itself is down
(Phase runs on k3s and needs the bootstrap paths to be rebuilt). Values are never printed.

Phase and the recovery bundle are handled by the pinned `doku-secrets` package (requirements-doku.txt); this
script holds the homelab configuration as data and what the package does not implement: the Infisical store
(inventory, migrate, verify) and the operator-facing command names, messages and exit codes.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

try:
    import doku_secrets
except ModuleNotFoundError:
    # Callers start this script with whatever python3 they have (shebang, sys.executable); the package is in the venv.
    # Only a script run re-executes itself, once (the marker), and never a process that merely imports this file.
    VENV = ROOT / ".venv"
    if __name__ != "__main__":
        raise
    if (os.environ.get("HOMELAB_SECRETS_REEXEC") != "1" and (VENV / "bin/python").is_file()
            and Path(sys.prefix).resolve() != VENV.resolve()):
        os.environ["HOMELAB_SECRETS_REEXEC"] = "1"
        os.execv(VENV / "bin/python", [str(VENV / "bin/python"), str(Path(__file__).resolve()), *sys.argv[1:]])
    print("secrets: the doku-secrets package is not installed: run `make setup-controller` (requirements-doku.txt)",
          file=sys.stderr)
    sys.exit(2)
try:
    # Paths are checked with the exported check_path. dotenv_line and write_bundle (Infisical paths only) are exported
    # from doku-secrets 0.1.1; 0.1.0 has them only in its stores module. Drop the fallback when the pin moves.
    from doku_secrets import InvalidPathError, check_path
    try:
        from doku_secrets import dotenv_line, write_bundle
    except ImportError:
        from doku_secrets.stores import dotenv_line, write_bundle
except ImportError:
    print(f"secrets: doku-secrets {getattr(doku_secrets, '__version__', '?')} is not the pinned version: run "
          "`make setup-controller` (requirements-doku.txt)", file=sys.stderr)
    sys.exit(2)
os.environ.pop("HOMELAB_SECRETS_REEXEC", None)  # a nested call from the child command may re-execute again

# Homelab configuration, as data: the package has no defaults.
STORES = ("infisical", "phase", "recovery")
STORE_FILE = ROOT / ".local/secret-store"
# Everything needed to rebuild the platform below Phase, and Phase itself.
BOOTSTRAP_PATHS = ("/pve-management", "/postgresql", "/k3s", "/ingress", "/phase", "/pbs")
INFISICAL_ENV = os.environ.get("INFISICAL_ENV", "dev")
PHASE_APP = os.environ.get("PHASE_APP", "homelab-iac")
PHASE_ENV = os.environ.get("PHASE_ENV", "development")
PHASE_HOST = os.environ.get("PHASE_HOST", "https://phase.doku-lab.net")
BUNDLE = Path(os.environ.get("SECRETS_RECOVERY_BUNDLE", ROOT / ".local/recovery/secrets.json.age"))


def die(message):
    print(f"secrets: {message}", file=sys.stderr)
    sys.exit(2)


def config():
    """The package configuration from homelab data only. DOKU_SECRETS_* variables and configuration files are not
    consulted, so the store stays selected by SECRET_STORE or .local/secret-store alone. The package's temporary
    files (the dotenv of new keys `phase secrets import` reads) go under .local/tmp, never the system's TMPDIR."""
    private = ROOT / ".local/tmp"
    private.mkdir(parents=True, exist_ok=True)
    os.chmod(private, 0o700)
    tempfile.tempdir = str(private)
    return doku_secrets.load_config(
        environ={},
        phase_host=PHASE_HOST,
        phase_app=PHASE_APP,
        phase_env=PHASE_ENV,
        bootstrap_paths=BOOTSTRAP_PATHS,
        recovery_bundle=BUNDLE,
        age_identity=os.environ.get("AGE_IDENTITY_FILE") or None,
        age_recipients=os.environ.get("AGE_RECIPIENTS_FILE") or None,
    )


def active_store():
    store = os.environ.get("SECRET_STORE") or (STORE_FILE.read_text().strip() if STORE_FILE.exists() else "")
    if store not in STORES:
        die("set SECRET_STORE or .local/secret-store to one of: " + ", ".join(STORES) + " (no default, no fallback)")
    return store


def require_identity():
    identity = os.environ.get("AGE_IDENTITY_FILE")
    if not identity or not Path(identity).is_file():
        die("set AGE_IDENTITY_FILE to the operator's age identity to open the recovery bundle")


def valid_path(path):
    try:
        check_path(path)
    except InvalidPathError:
        return False
    return True


def check_paths(paths):
    """The paths, each checked by doku-secrets (InvalidPathError, exit 2, names the path)."""
    return [check_path(path) for path in paths]


def infisical_paths():
    """Every Infisical folder that holds secrets; refused as a whole, before anything is read from Phase or written,
    when one is not a valid Phase path (the old script copied such folders as they were)."""
    paths = [p for p in ["/"] + infisical_folders() if infisical_read(p)]
    invalid = [p for p in paths if not valid_path(p)]
    if invalid:
        die("Infisical folders that are not valid Phase paths (lower-case, digits, '-'): " + ", ".join(invalid)
            + "; rename them in Infisical first, nothing was written")
    return paths


def output(argv, env=None, stdin=None):
    result = subprocess.run(argv, capture_output=True, text=True, env=env, input=stdin)
    if result.returncode != 0:
        die(f"{argv[0]} {argv[1] if len(argv) > 1 else ''} failed (exit {result.returncode}); its output is withheld")
    return result.stdout


# Infisical: not in the package; stays here until the store is retired.

def infisical_read(path):
    rows = json.loads(output(["infisical", "secrets", "--env", INFISICAL_ENV, "--path", path, "-o", "json"]) or "[]")
    return {row["secretKey"]: row["secretValue"] for row in rows or []}


def infisical_folders(path="/"):
    rows = json.loads(output(["infisical", "secrets", "folders", "get", "--env", INFISICAL_ENV, "--path", path, "-o", "json"]) or "[]")
    found = []
    for row in rows or []:
        child = path.rstrip("/") + "/" + row["folderName"]
        found += [child] + infisical_folders(child)
    return found


def infisical_write(path, pairs):
    (ROOT / ".local").mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".env", dir=ROOT / ".local", delete=True) as handle:
        os.chmod(handle.name, 0o600)
        handle.writelines(dotenv_line(key, value) for key, value in sorted(pairs.items()))
        handle.flush()
        parent, _, name = path.rpartition("/")
        subprocess.run(["infisical", "secrets", "folders", "create", "--env", INFISICAL_ENV, "--path", parent or "/",
                        "--name", name], capture_output=True)  # exists already on every run but the first
        output(["infisical", "secrets", "set", "--env", INFISICAL_ENV, "--path", path, "--file", handle.name])


def read(store, path):
    if store == "infisical":
        return infisical_read(path)
    return doku_secrets.load(path, store=store, config=config())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def cmd_run(args):
    if "--" not in args:
        die("usage: secrets.py run /path [/path ...] -- <command>")
    paths, command = check_paths(args[:args.index("--")]), args[args.index("--") + 1:]
    if not paths or not command:
        die("usage: secrets.py run /path [/path ...] -- <command>")
    store = active_store()
    if store == "recovery":
        require_identity()
    if store == "infisical":
        secrets = {}
        for path in paths:
            values = infisical_read(path)
            if not values:
                die(f"{store}: no secrets at {path}")
            forbidden = sorted(doku_secrets.FORBIDDEN_ENV_KEYS.intersection(values))
            if forbidden:
                die(f"{store}: {path} holds {', '.join(forbidden)}, which run refuses to set in a child's environment "
                    "(loader/interpreter variable)")
            secrets.update(values)
    else:
        secrets = doku_secrets.secret_env(paths, store=store, config=config())
    os.execvpe(command[0], command, {**os.environ, **secrets})


def cmd_inventory(_args):
    store = active_store()
    if store != "infisical":
        die("inventory lists the Infisical side; use `phase secrets list` for Phase")
    for path in ["/"] + infisical_folders():
        keys = sorted(infisical_read(path))
        print(f"{path}  {len(keys)}  {', '.join(keys)}")


def compare(paths):
    clean = True
    for path in paths:
        source, target = infisical_read(path), read("phase", path)
        missing = sorted(set(source) - set(target))
        different = sorted(k for k in set(source) & set(target) if digest(source[k]) != digest(target[k]))
        state = "ok" if not missing and not different else "MISMATCH"
        print(f"{path}  infisical={len(source)} phase={len(target)}  {state}"
              + (f"  missing: {', '.join(missing)}" if missing else "")
              + (f"  different: {', '.join(different)}" if different else ""))
        clean = clean and state == "ok"
    return clean


def cmd_migrate(args):
    dry_run = "--dry-run" in args
    paths = infisical_paths()
    for path in paths:
        source = infisical_read(path)
        print(f"{path}  {len(source)} keys{'  (dry run)' if dry_run else ''}")
        if dry_run:
            continue
        try:
            doku_secrets.set_secrets(path, source, store="phase", config=config())
        except doku_secrets.VerificationError:
            pass  # compare() below names every differing key of every path and fails
    if not dry_run and not compare(paths):
        die("the copy differs from the source: fix the listed keys before switching the store")


def cmd_set(args):
    """Create or update secrets at one path from KEY=VALUE lines on standard input."""
    if len(args) != 1:
        die("usage: secrets.py set /path  (KEY=VALUE lines on standard input)")
    path, store = check_paths(args)[0], active_store()
    if store == "recovery":
        die("the recovery bundle is read-only; write to the live store and export again")
    pairs = dict(line.split("=", 1) for line in sys.stdin.read().splitlines() if "=" in line)
    if not pairs or not all(re.fullmatch(r"[A-Z][A-Z0-9_]*", key) and value for key, value in pairs.items()):
        die("expected KEY=VALUE lines with upper-case keys and non-empty values")
    if store == "phase":
        doku_secrets.set_secrets(path, pairs, store="phase", config=config())  # writes, reads back, compares
    else:
        infisical_write(path, pairs)
        stored = infisical_read(path)
        wrong = sorted(key for key, value in pairs.items() if digest(stored.get(key, "")) != digest(value))
        if wrong:
            die(f"{store}: stored value differs for {', '.join(wrong)}")
    print(f"{store} {path}: stored {', '.join(sorted(pairs))}")


def cmd_verify(_args):
    paths = infisical_paths()
    if not compare(paths):
        sys.exit(1)


def cmd_recovery_export(_args):
    recipients = os.environ.get("AGE_RECIPIENTS_FILE")
    if not recipients or not Path(recipients).is_file():
        die("set AGE_RECIPIENTS_FILE to the operator's public age recipients file")
    store = active_store()
    if store == "recovery":
        die("export reads the live store (infisical or phase), not the bundle itself")
    if store == "phase":
        counts = doku_secrets.recovery_export(store="phase", config=config())
    else:
        bundle = {path: infisical_read(path) for path in BOOTSTRAP_PATHS}
        empty = [path for path, values in bundle.items() if not values]
        if empty:
            die(f"{store}: no secrets at {', '.join(empty)}; refusing to write an incomplete bundle")
        write_bundle(bundle, BUNDLE, Path(recipients))
        counts = {path: len(values) for path, values in bundle.items()}
    for path, count in counts.items():
        print(f"{path}  {count} keys")
    print(f"wrote {BUNDLE} from {store}; keep a copy and the age identity outside this infrastructure")


COMMANDS = {"run": cmd_run, "set": cmd_set, "inventory": cmd_inventory, "migrate": cmd_migrate, "verify": cmd_verify,
            "recovery-export": cmd_recovery_export}


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        die("usage: secrets.py " + " | ".join(COMMANDS))
    try:
        COMMANDS[sys.argv[1]](sys.argv[2:])
    except doku_secrets.SecretsError as error:  # messages name stores, paths, keys and files, never values
        print(f"secrets: {error}", file=sys.stderr)
        sys.exit(error.exit_code)


if __name__ == "__main__":
    main()
