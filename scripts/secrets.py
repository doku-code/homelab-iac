#!/usr/bin/env python3
"""Secret store entry point for the workstation (ADR-004): one explicit store, no default, no fallback.

  scripts/secrets.py run /pve-management [/k3s ...] -- <command>   run a command with those paths' secrets
  scripts/secrets.py set /headlamp                                 create or update KEY=VALUE lines from stdin
  scripts/secrets.py recovery-export                               age-encrypted copy of the bootstrap paths

The store is SECRET_STORE or the one-word file .local/secret-store: phase | recovery.
"recovery" reads the age bundle written by recovery-export; it exists for the day Phase itself is down
(Phase runs on k3s and needs the bootstrap paths to be rebuilt). Values are never printed.

Phase and the recovery bundle are handled by the pinned `doku-secrets` package (requirements-doku.txt), through its
exported names only; this script holds the homelab configuration as data and the operator-facing command names,
messages and exit codes. The Infisical store (deleted on 2026-11-21) and its inventory, migrate and verify commands
were removed in #825: SECRET_STORE=infisical is refused as an unknown store.
"""
import os
import re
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
    from doku_secrets import check_path
except ImportError:
    print(f"secrets: doku-secrets {getattr(doku_secrets, '__version__', '?')} is not the pinned version: run "
          "`make setup-controller` (requirements-doku.txt)", file=sys.stderr)
    sys.exit(2)
os.environ.pop("HOMELAB_SECRETS_REEXEC", None)  # a nested call from the child command may re-execute again

# Homelab configuration, as data: the package has no defaults.
STORES = ("phase", "recovery")
STORE_FILE = ROOT / ".local/secret-store"
# Everything needed to rebuild the platform below Phase, and Phase itself.
BOOTSTRAP_PATHS = ("/pve-management", "/postgresql", "/k3s", "/ingress", "/phase", "/pbs")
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


def check_paths(paths):
    """The paths, each checked by doku-secrets (InvalidPathError, exit 2, names the path)."""
    return [check_path(path) for path in paths]


def cmd_run(args):
    if "--" not in args:
        die("usage: secrets.py run /path [/path ...] -- <command>")
    paths, command = check_paths(args[:args.index("--")]), args[args.index("--") + 1:]
    if not paths or not command:
        die("usage: secrets.py run /path [/path ...] -- <command>")
    store = active_store()
    if store == "recovery":
        require_identity()
    secrets = doku_secrets.secret_env(paths, store=store, config=config())
    os.execvpe(command[0], command, {**os.environ, **secrets})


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
    doku_secrets.set_secrets(path, pairs, store="phase", config=config())  # writes, reads back, compares
    print(f"{store} {path}: stored {', '.join(sorted(pairs))}")


def cmd_recovery_export(_args):
    recipients = os.environ.get("AGE_RECIPIENTS_FILE")
    if not recipients or not Path(recipients).is_file():
        die("set AGE_RECIPIENTS_FILE to the operator's public age recipients file")
    store = active_store()
    if store == "recovery":
        die("export reads the live store (phase), not the bundle itself")
    counts = doku_secrets.recovery_export(store="phase", config=config())
    for path, count in counts.items():
        print(f"{path}  {count} keys")
    print(f"wrote {BUNDLE} from {store}; keep a copy and the age identity outside this infrastructure")


COMMANDS = {"run": cmd_run, "set": cmd_set, "recovery-export": cmd_recovery_export}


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
