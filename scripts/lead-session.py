#!/usr/bin/env python3
"""Start the orchestrator's Remote Control session (#642): `lead-session.py start|status [--checkout DIR]`.

Run by the user unit services/lead-session/lead-session.service (installed by `make lead-session-install`), in the
lead's account, so the lead comes back after a reboot of agent-compute-01. It starts the tmux session `lead` running
`claude remote-control` in the checkout, through a login shell (`bash -lc`): the shared tools (phase, terraform,
kubectl: /etc/profile.d) and CLAUDE_CODE_TMPDIR (~/.profile, #641) are in its environment, which a user unit has only
from ~/.config/environment.d. Server mode asks its trust and consent questions on a terminal, hence tmux.

Never a second lead: `start` does nothing, and says why, when
- a session of the lead's account is in the checkout, background or interactive, busy or idle, or one cannot be told
  (`claude agents --json --all`, read by scripts/openproject_dispatch.py Sessions.lead() and same_dir(): the one
  definition of "a lead exists", the dispatcher's "one lead at a time" rule of #363, not repeated here), or
- the tmux session `lead` exists (a lead that is starting, or a terminal left behind: look at it, do not start another),
  or
- a Remote Control unit claude-rc@<project> whose file names the checkout is active, starting or waiting to restart
  (scripts/claude_rc.py active_for(), #697: the two start mechanisms never run at once for one directory); systemctl
  that cannot be asked starts nothing (exit 1).

Started: first `claude remote-control --continue` (reattach to the session recorded for this directory, refused after
about four hours); when that ends with an error, a new one: `--spawn same-dir --capacity 1 --name "Homelab -
Orchestrator"`. `--continue` cannot be combined with `--spawn` or `--capacity`, and this checkout's saved spawn mode
is `worktree` (the default of an earlier start), so the fresh start states same-dir itself. Exit codes: 0 started or
nothing to do (one line says which), 1 the sessions could not be read or tmux failed (nothing started).
"""
from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from pathlib import Path

import claude_rc
import openproject_dispatch as dp

TMUX_SESSION = "lead"
NAME = "Homelab - Orchestrator"
TIMEOUT = 30


def login_command() -> str:
    """The command of the tmux window: a login shell that tries --continue, then a new session. The window ends with
    the server (a failed start leaves nothing running; the unit's next run starts again)."""
    fresh = f"claude remote-control --spawn same-dir --capacity 1 --name {shlex.quote(NAME)}"
    return f"claude remote-control --continue || {fresh}"


def tmux_argv(checkout: Path) -> list[str]:
    return ["tmux", "new-session", "-d", "-s", TMUX_SESSION, "-c", str(checkout), "bash", "-lc", login_command()]


def decide(sessions, checkout: Path, run=subprocess.run) -> tuple[bool, str]:
    """(start?, the one line saying why or why not). Raises RuntimeError when the sessions cannot be read."""
    mine = [r for r in sessions.lead() if dp.same_dir(r, checkout)]
    if mine:
        kinds = ", ".join(sorted({f"{r.get('kind', 'unknown')} {dp.session_state(r)}" for r in mine}))
        return False, f"a lead session already exists in {checkout} ({kinds}): nothing started"
    unit = claude_rc.active_for(checkout, run)
    if unit:
        return False, f"{unit}: nothing started"
    has = run(["tmux", "has-session", "-t", f"={TMUX_SESSION}"], capture_output=True, timeout=TIMEOUT)
    if has.returncode == 0:
        return False, f"the tmux session {TMUX_SESSION} exists but no lead session is listed in {checkout}: nothing started"
    return True, f"no lead session in {checkout}: starting tmux session {TMUX_SESSION}"


def main(argv=None, sessions=None, run=subprocess.run, out=sys.stdout) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=("start", "status"))
    ap.add_argument("--checkout", type=Path, default=dp.ROOT)
    args = ap.parse_args(argv)
    checkout = args.checkout.resolve()
    sessions = sessions or dp.Sessions()
    try:
        start, why = decide(sessions, checkout, run)
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(f"lead-session: the sessions could not be read ({error}): nothing started", file=out)
        return 1
    print(f"lead-session: {why}", file=out)
    if args.command == "status" or not start:
        return 0
    result = run(tmux_argv(checkout), capture_output=True, text=True, timeout=TIMEOUT, env=os.environ)
    if result.returncode != 0:
        print(f"lead-session: tmux exited {result.returncode}", file=out)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
