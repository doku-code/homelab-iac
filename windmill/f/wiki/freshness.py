# requirements:
# wmill==1.876.1
"""Does the wiki show the current main? Scheduled check of the documentation publication (TASK-088, TASK-111,
docs/guides/wiki.md "Failure detection").

The check's whole code is this script, published to Windmill by `scripts/windmill-admin.py push` from a reviewed
commit (nothing is downloaded and run at run time). An anonymous, read-only fetch of main and of the branch `wiki`
of the public homelab-iac repository compares the commit the last export recorded (`.wiki-export.json`) with the
commits on main's first-parent line that change what the export reads (TRIGGERS: the `paths` of
.forgejo/workflows/harness-wiki-publish.yml and scripts/wiki-export.py's TRIGGERS; tests/wiki.py checks all three
are equal). A scheduled run (WM_SCHEDULE_PATH set) pushes the result to VictoriaMetrics on infra-observability-01
(the import API; its firewall admits the k3s servers):

- homelab_job_*{job="wiki-publication"}: the last success is now while the branch is the export of main; otherwise
  the moment this check first saw the oldest commit the export has not taken (kept in the script state, so a commit
  written hours before it was merged does not count from its author's clock; the first scheduled run, with no state
  yet, counts from now). Only when the state cannot be read or saved does it fall back to the commit time on the
  first-parent line. vmalert's group `automation` alerts when that is over 30 minutes old
  (AutomationJobStale: the export workflow failed or did not run) and when the check itself failed 3 runs in a row
  (AutomationJobFailing);
- homelab_wiki_export_pages: how many pages the export holds; WikiPagesNotPulled (group `wiki`) compares it with
  the wiki's own wiki_pages_total.

No credential anywhere: the repository is public, the import API needs none. git runs with PATH, PYTHONPATH and a
scratch HOME only (the rest of the environment holds the job's token and is never passed on). Needs `git` in the
worker image. A failed push is logged and never changes the job's outcome. Manual runs push nothing.

From a workstation, the same check without Windmill: `python3 windmill/f/wiki/freshness.py <remote>` prints the
JSON of freshness().
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

try:
    import wmill
except ImportError:  # a workstation run: no script state, no push
    wmill = None

REMOTE = "https://git.doku-lab.net/Homelab/homelab-iac.git"
BRANCH = "wiki"
MANIFEST = ".wiki-export.json"
REPOSITORY = "Homelab/homelab-iac"
TRIGGERS = ["README.md", "docs/**", "tasks/**", "milestones/**", "history/**", "AGENTS.md", "scripts/wiki-export.py",
            "scripts/docs-maps.py", ".forgejo/workflows/harness-wiki-publish.yml"]
METRICS_URL = "http://192.168.0.55:8428/api/v1/import/prometheus"
METRICS_LABELS = '{job="wiki-publication",instance="windmill"}'
PASSED_ON = ("PATH", "HOME", "PYTHONPATH")


def child_environment(environ, home):
    """What git may see: PATH and PYTHONPATH, a scratch HOME, and no terminal prompt."""
    env = {key: environ[key] for key in PASSED_ON if key in environ and key != "HOME"}
    env.setdefault("PATH", "/usr/bin:/bin")
    env["HOME"] = str(home)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def trigger_pathspecs():
    """TRIGGERS as git pathspecs (`docs/**` is the folder docs)."""
    return [t[:-3] if t.endswith("/**") else t for t in TRIGGERS]


def freshness(remote, now=None, environ=None):
    """Whether the branch `wiki` of remote is the export of main's newest change to what the export reads.

    Read-only and anonymous. `pending` lists the commits of main's first-parent line after the exported one that
    touch a path the export reads, oldest first, as [hash, commit time]; `behind_since` is the first one's time (None
    when current). On the first-parent line a merge's own time is when its change reached main; a commit that reached
    main by fast-forward keeps its author's time, so the scheduled run records when it first saw each pending commit
    and uses that instead (behind_since). `pages` is the number of pages of the export."""
    now = int(now if now is not None else time.time())
    with tempfile.TemporaryDirectory(prefix="wiki-freshness-") as directory:
        env = child_environment(os.environ if environ is None else environ, directory)
        repository = os.path.join(directory, "repository.git")

        def git(*args):
            return subprocess.run(["git", "-C", repository, *args], check=True, env=env, capture_output=True, text=True,
                                  timeout=600).stdout.strip()

        subprocess.run(["git", "init", "--quiet", "--bare", repository], check=True, env=env, capture_output=True)
        git("fetch", "--quiet", remote, "+refs/heads/main:refs/heads/main", f"+refs/heads/{BRANCH}:refs/heads/{BRANCH}")
        manifest = json.loads(git("show", f"{BRANCH}:{MANIFEST}"))
        exported = next(r["commit"] for r in manifest["repositories"] if r["repository"] == REPOSITORY)
        main_commit = git("rev-parse", "main")
        if subprocess.run(["git", "-C", repository, "merge-base", "--is-ancestor", exported, "main"], env=env,
                          capture_output=True).returncode != 0:
            raise ValueError(f"the exported commit {exported[:12]} is not on main")
        log = git("log", "--first-parent", "--reverse", "--format=%H %ct", f"{exported}..main", "--", *trigger_pathspecs())
        pending = [[sha, int(when)] for sha, when in (line.split() for line in log.split("\n") if line)]
    return {"main": main_commit, "exported": exported, "current": not pending,
            "behind_since": pending[0][1] if pending else None, "pending": pending[:500], "pending_commits": len(pending),
            "pages": int(manifest["pages"]), "checked_at": now}


def behind_since(status, seen, now):
    """When the branch fell behind, and the state to keep: {pending commit: first time this check saw it}.

    seen is the state of the previous run (None when it could not be read: then the first-parent commit time)."""
    if status["current"]:
        return int(now), {}
    pending = [sha for sha, _ in status["pending"]]
    if seen is None:
        return int(status["behind_since"]), {sha: int(now) for sha in pending}
    kept = {sha: int(seen.get(sha, now)) for sha in pending}
    return kept[pending[0]], kept


def metrics_text(status, failures, now, since=None):
    """The check's result as Prometheus text. status is the JSON of `wiki-export.py --freshness`, or None when the
    check itself failed (then only the run, the exit code and the failures in a row are reported); since is the
    time the branch fell behind (behind_since)."""
    lines = [f"homelab_job_last_run_timestamp_seconds{METRICS_LABELS} {int(now)}",
             f"homelab_job_last_exit_code{METRICS_LABELS} {0 if status else 1}",
             f"homelab_job_consecutive_failures{METRICS_LABELS} {int(failures)}"]
    if status:
        success = int(now) if status["current"] else int(since if since is not None else status["behind_since"])
        lines += [f"homelab_job_last_success_timestamp_seconds{METRICS_LABELS} {success}",
                  f"homelab_wiki_export_pages{METRICS_LABELS} {int(status['pages'])}"]
    return "\n".join(lines) + "\n"


def check():
    return freshness(REMOTE)


def report(status):
    """A scheduled run's result to the alert route; never raises."""
    if not os.environ.get("WM_SCHEDULE_PATH") or wmill is None:
        return
    try:
        state = wmill.get_state()
        state = state if isinstance(state, dict) else {}
        # No state yet (the first scheduled run: manual runs save none) is an empty one: pending commits first seen now.
        seen = state.get("seen") if isinstance(state.get("seen"), dict) else {}
    except Exception:  # noqa: BLE001 - unreadable state: the first-parent fallback
        state, seen = {}, None
    failures = 0 if status else int(state.get("failures") or 0) + 1
    now = time.time()
    since, kept = behind_since(status, seen, now) if status else (None, state.get("seen") or {})
    try:
        wmill.set_state({"failures": failures, "seen": kept})
    except Exception as error:  # noqa: BLE001 - not kept, "first seen now" would never age: the first-parent fallback
        print(f"status: the script state was not saved ({type(error).__name__})")
        if status:
            since = behind_since(status, None, now)[0]
    try:
        request = urllib.request.Request(METRICS_URL, data=metrics_text(status, failures, now, since).encode(), method="POST",
                                         headers={"Content-Type": "text/plain"})
        with urllib.request.urlopen(request, timeout=10):
            pass
    except Exception as error:  # noqa: BLE001 - the alert route is down or unreachable: the job's own outcome stands
        print(f"status: not published to {METRICS_URL} ({type(error).__name__})")


def main():
    try:
        status = check()
    except BaseException:
        report(None)
        raise
    report(status)
    print(json.dumps({"wiki_freshness": {k: v for k, v in status.items() if k != "pending"}}, sort_keys=True))
    return status


if __name__ == "__main__":
    print(json.dumps(freshness(sys.argv[1] if len(sys.argv) > 1 else REMOTE), sort_keys=True))
