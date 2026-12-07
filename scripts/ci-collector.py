#!/usr/bin/env python3
"""CI metrics from Forgejo Actions to VictoriaMetrics (TASK-112): queue time, duration and conclusion per workflow and
job, the running and waiting jobs per runner label, and the merge gate's steps from its own reports.

  ci-collector.py                 read the new runs, push, write .local/ci-collector/report.json, advance the state
  ci-collector.py --no-push       the same without the push; the state does not advance (a dry run)
  ci-collector.py --baseline      median and p90 of the last N successful runs, from the state file only (no network);
                                  warnings, never a failing exit status

Read-only against the Forgejo API (docs/reference/external/forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric.md),
for the repositories of services/forgejo/ci-collector/repositories.yaml: anonymous for a public one, else the
read-only token in CI_COLLECTOR_TOKEN, sent to git.doku-lab.net only and never printed. CI_COLLECTOR_FORGEJO_URL
points the reads elsewhere (then no token is sent); CI_COLLECTOR_METRICS_URL=off disables the push
(scripts/job_metrics.py's address otherwise). The systemd user timer is services/forgejo/ci-collector/.

Series (METRICS below, the dashboard's allow-list): labels only repository, workflow (the file), job, runner (the
job's runs-on labels) and conclusion; never a commit, run number or branch, and a value that looks like one (a hex
run of 7 or more, a number of 4 digits or more) is masked. Each finished run and job is one sample stamped with its own
time (the run's or job's end): no histogram. Why: the panels need percentiles, counts and failure rates over a
window, which quantile_over_time and count_over_time give exactly from these samples; a histogram would multiply the
series by its buckets and need cumulative counters restored from the state after every loss of it, and its quantiles
are bucket estimates. The gauges (jobs running and waiting per label, the collector's own status) carry no timestamp.

Idempotent: the state file (.local/ci-collector/state.json) holds per repository the highest run id read, the runs
in progress and the end time of the last runs counted (a re-run, which Forgejo runs under the same id, ends at a new
time and is counted again), and the last merge-gate report read. It advances only after an accepted push.
"""
from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import math
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORGEJO = "https://git.doku-lab.net"
CONFIG = ROOT / "services/forgejo/ci-collector/repositories.yaml"
LOCAL = ROOT / ".local/ci-collector"
GATE_REPORTS = ROOT / ".local/merge-gate"
TOKEN_VARIABLE = "CI_COLLECTOR_TOKEN"

LABELS = ("repository", "workflow", "job", "runner", "conclusion")
# name -> (labels, help). Every series this script writes; the dashboard and the alert ask for nothing else
# (tests/observability.py).
METRICS = {
    "homelab_ci_run_duration_seconds": (("repository", "workflow", "conclusion"), "a finished run, start to end, at its end"),
    "homelab_ci_run_queue_seconds": (("repository", "workflow"), "a run's wait from creation to start, at its start"),
    "homelab_ci_run_conclusion": (("repository", "workflow", "conclusion"), "1 per finished run, at its end"),
    "homelab_ci_job_duration_seconds": (("repository", "workflow", "job", "runner", "conclusion"), "a finished job, at its end"),
    "homelab_ci_job_queue_seconds": (("repository", "workflow", "job", "runner"), "a job's wait for a runner, at its start"),
    "homelab_ci_job_conclusion": (("repository", "workflow", "job", "runner", "conclusion"), "1 per finished job, at its end"),
    "homelab_ci_runner_jobs_running": (("runner",), "jobs a runner holds now, per runs-on label"),
    "homelab_ci_runner_jobs_waiting": (("runner",), "jobs waiting for a runner now, per runs-on label"),
    "homelab_ci_gate_step_seconds": (("repository", "workflow", "job", "conclusion"), "a merge-gate step (job: the step's name), at the gate's end"),
    "homelab_ci_collector_repository_ok": (("repository",), "1 when the last collection read the repository, else 0"),
    "homelab_ci_collector_last_run_timestamp_seconds": ((), "the end of the collector's last run"),
}
CONCLUSIONS = ("success", "failure", "cancelled", "skipped")
IN_PROGRESS = ("waiting", "running", "blocked", "unknown")
GATE_CONCLUSIONS = {"ok": "success", "failed": "failure", "cancelled": "cancelled"}

PAGE_LIMIT = 50          # Forgejo's default MAX_RESPONSE_ITEMS
FIRST_PAGES = 4          # a repository read for the first time: its newest 200 runs, not its whole history
MAX_PAGES = 20           # later: at most 1000 new runs per repository and run
SEEN_KEEP = 300          # end times kept per repository, to notice a re-run
HISTORY_KEEP = 50        # successful durations kept per workflow and job, for --baseline
MAX_SERIES = 2000        # distinct label sets per push; beyond them samples are dropped and reported
MAX_GATE_REPORTS = 50
LABEL_MAX = 64
BASELINE_RUNS, BASELINE_MIN = 20, 5
# A run is reported slower than its baseline when both hold: the merge gate report's thresholds.
WARN_PERCENT, WARN_SECONDS = 20.0, 30.0

HEXISH = re.compile(r"(?<![0-9a-z])[0-9a-f]{7,64}(?![0-9a-z])", re.I)
LONG_NUMBER = re.compile(r"\d{4,}")


class ApiError(Exception):
    pass


# --- reading ---------------------------------------------------------------------------------------------------------

class Api:
    """GET against Forgejo's API; (status, JSON). The token goes only to FORGEJO and only when asked for."""

    def __init__(self, base: str, token: str | None, timeout: float = 20.0):
        self.base, self.token, self.timeout = base.rstrip("/"), token, timeout

    def get(self, path: str, authenticated: bool = False):
        headers = {"Accept": "application/json", "User-Agent": "homelab-ci-collector"}
        if authenticated:
            if not self.token or self.base != FORGEJO:
                raise ApiError("no token for this repository (CI_COLLECTOR_TOKEN, sent to git.doku-lab.net only)")
            headers["Authorization"] = "token " + self.token
        request = urllib.request.Request(self.base + "/api/v1" + path, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310 - the configured Forgejo
                return response.status, json.loads(response.read() or b"null")
        except urllib.error.HTTPError as error:
            return error.code, None
        except (OSError, ValueError) as error:
            raise ApiError(f"{path}: {type(error).__name__}") from None


def when(item: dict, *names: str) -> float | None:
    """The first of the fields that holds a real time, as epoch seconds; None for absent, empty or Go's zero time."""
    for name in names:
        value = item.get(name)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return float(value)
        if isinstance(value, str) and value and not value.startswith("0001-01-01"):
            try:
                return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
            except ValueError:
                continue
    return None


def bounded(value) -> str:
    """A label value: one line, no quote or backslash, no commit- or run-number-like token, at most LABEL_MAX."""
    text = " ".join(str(value if value is not None else "").split())
    text = LONG_NUMBER.sub("#", HEXISH.sub("#", text)).replace("\\", "/").replace('"', "'")
    return text[:LABEL_MAX] or "-"


def runner_label(job: dict) -> str:
    runs_on = job.get("runs_on")
    if isinstance(runs_on, str):
        runs_on = [runs_on]
    return bounded(",".join(sorted(str(x) for x in runs_on or []))) if runs_on else "-"


def conclusion(status) -> str:
    return status if status in CONCLUSIONS else "other"


# --- the samples -------------------------------------------------------------------------------------------------------

class Samples:
    """Prometheus text lines with the label whitelist and the series bound enforced."""

    def __init__(self, max_series: int = MAX_SERIES):
        self.lines, self.series, self.dropped, self.max_series = [], set(), 0, max_series

    def add(self, name: str, labels: dict, value: float, at: float | None = None) -> None:
        names, _ = METRICS[name]
        if tuple(labels) != names:
            raise ValueError(f"{name}: labels {tuple(labels)}, expected {names}")
        key = (name, tuple(labels.values()))
        if key not in self.series and len(self.series) >= self.max_series:
            self.dropped += 1
            return
        self.series.add(key)
        body = ",".join(f'{k}="{bounded(v)}"' for k, v in labels.items())
        stamp = f" {int(round(at * 1000))}" if at is not None else ""
        self.lines.append(f"{name}{{{body}}} {value:.3f}{stamp}" if body else f"{name} {value:.3f}{stamp}")

    def text(self) -> str:
        return "".join(line + "\n" for line in self.lines)


def record_run(samples: Samples, repository: str, run: dict, jobs: list, history: dict, report: dict) -> None:
    workflow = bounded(run.get("workflow_id"))
    outcome = conclusion(run.get("status"))
    created, started, stopped = when(run, "created"), when(run, "started"), when(run, "stopped")
    end = stopped or started or created
    if end is not None:
        samples.add("homelab_ci_run_conclusion", {"repository": repository, "workflow": workflow, "conclusion": outcome}, 1, end)
    if started is not None and stopped is not None and stopped >= started:
        samples.add("homelab_ci_run_duration_seconds", {"repository": repository, "workflow": workflow, "conclusion": outcome},
                    stopped - started, stopped)
        if outcome == "success":
            remember(history, workflow, int(run["id"]), stopped - started)
    if created is not None and started is not None and started >= created:
        samples.add("homelab_ci_run_queue_seconds", {"repository": repository, "workflow": workflow}, started - created, started)
    for job in jobs:
        name, runner = bounded(job.get("name")), runner_label(job)
        result = conclusion(job.get("status"))
        j_created = when(job, "created", "created_at")
        j_started = when(job, "started", "started_at")
        j_stopped = when(job, "stopped", "completed_at")
        j_end = j_stopped or j_started or end
        labels = {"repository": repository, "workflow": workflow, "job": name, "runner": runner}
        if j_end is not None:
            samples.add("homelab_ci_job_conclusion", {**labels, "conclusion": result}, 1, j_end)
        if j_started is None or j_stopped is None:
            if result in ("success", "failure"):  # it ran: the API gave no times (skipped or cancelled may never start)
                report["jobs_without_times"] += 1
            continue
        if j_stopped >= j_started:
            samples.add("homelab_ci_job_duration_seconds", {**labels, "conclusion": result}, j_stopped - j_started, j_stopped)
            if result == "success":
                remember(history, f"{workflow}\t{name}", int(run["id"]), j_stopped - j_started)
        if j_created is not None and j_started >= j_created:
            samples.add("homelab_ci_job_queue_seconds", labels, j_started - j_created, j_started)


def remember(history: dict, key: str, run_id: int, seconds: float) -> None:
    entries = [e for e in history.get(key, []) if e[0] != run_id] + [[run_id, round(seconds, 3)]]
    history[key] = entries[-HISTORY_KEEP:]


def end_key(run: dict) -> str:
    """What changes when a counted run runs again: its end (else status and update time)."""
    return str(run.get("stopped") or f"{run.get('status')}@{run.get('updated')}")


def collect_repository(api, entry: dict, state: dict, samples: Samples, runners: dict) -> dict:
    """Reads one repository's new and re-run runs into samples; returns its report and its next state (applied by the
    caller only after an accepted push). The state passed in is not changed."""
    repository, private = entry["name"], not entry.get("public", False)
    owner_repo = "/".join(urllib.parse.quote(part, safe="") for part in repository.split("/"))
    report = {"status": "ok", "runs_counted": 0, "reruns": 0, "in_progress": 0, "jobs_without_times": 0,
              "pages": 0, "truncated": False}
    last = int(state.get("last", 0))
    pending = {int(i) for i in state.get("pending", [])}
    seen = {int(k): v for k, v in state.get("seen", {}).items()}
    history = {k: [list(e) for e in v] for k, v in state.get("history", {}).items()}

    def get(path):
        status, body = api.get(f"/repos/{owner_repo}/actions{path}", private)
        return status, body

    runs = {}
    pages = MAX_PAGES if last else FIRST_PAGES
    for page in range(1, pages + 1):
        status, body = get(f"/runs?limit={PAGE_LIMIT}&page={page}")
        report["pages"] = page
        if status == 404 and page == 1:
            return {**report, "status": "missing"}, None
        if status != 200 or not isinstance(body, dict):
            raise ApiError(f"runs page {page}: HTTP {status}")
        items = [r for r in body.get("workflow_runs") or [] if isinstance(r, dict) and isinstance(r.get("id"), int)]
        for run in items:
            runs[run["id"]] = run
        if len(items) < PAGE_LIMIT or min((r["id"] for r in items), default=0) <= last:
            break
    else:
        report["truncated"] = True  # more runs than the page limit allows: the oldest are not read
    for run_id in sorted(pending - set(runs)):
        status, body = get(f"/runs/{run_id}")
        if status == 200 and isinstance(body, dict) and body.get("id") == run_id:
            runs[run_id] = body
        elif status != 404:
            raise ApiError(f"run {run_id}: HTTP {status}")

    next_pending = set()
    for run_id in sorted(runs):
        run = runs[run_id]
        status = run.get("status")
        if status not in CONCLUSIONS:
            if status in IN_PROGRESS or status is None:
                next_pending.add(run_id)
                report["in_progress"] += 1
                code, jobs = get(f"/runs/{run_id}/jobs")
                for job in jobs if code == 200 and isinstance(jobs, list) else []:
                    if isinstance(job, dict) and job.get("status") in ("running", "waiting", "blocked"):
                        counts = runners.setdefault(runner_label(job), {"running": 0, "waiting": 0})
                        counts["running" if job["status"] == "running" else "waiting"] += 1
            continue
        key = end_key(run)
        if seen.get(run_id) == key:
            continue  # counted already
        if run_id <= last and run_id not in pending and run_id not in seen:
            continue  # older than this collector's memory
        if run_id in seen:
            report["reruns"] += 1  # counted before, ended again: a re-run (same id, a new attempt)
        code, jobs = get(f"/runs/{run_id}/jobs")
        if code != 200 or not isinstance(jobs, list):
            raise ApiError(f"run {run_id} jobs: HTTP {code}")
        record_run(samples, entry["name"], run, [j for j in jobs if isinstance(j, dict)], history, report)
        report["runs_counted"] += 1
        seen[run_id] = key
    kept = sorted(seen)[-SEEN_KEEP:]
    next_state = {"last": max([last, *runs]), "pending": sorted(next_pending),
                  "seen": {str(k): seen[k] for k in kept}, "history": history}
    return report, next_state


def collect_gate(samples: Samples, directory: Path, after: float) -> tuple[int, float]:
    """The merge gate's reports finished after `after`: each step that ran, at the gate's end. (count, newest end)"""
    reports = []
    for path in sorted(directory.glob("*.report.json")) if directory.is_dir() else []:
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("kind") == "merge-gate" and isinstance(data.get("finished"), (int, float)) \
                and data["finished"] > after:
            reports.append(data)
    reports = sorted(reports, key=lambda r: r["finished"])[-MAX_GATE_REPORTS:]
    for data in reports:
        units = [u for u in data.get("units", []) if isinstance(u, dict) and u.get("mode") in ("steps", "local")]
        unit = ([u for u in units if u.get("label") in ("main", "local")] or units or [None])[-1]
        for step in (unit or {}).get("steps", []):
            outcome = GATE_CONCLUSIONS.get(step.get("result"))
            if outcome and isinstance(step.get("seconds"), (int, float)):
                samples.add("homelab_ci_gate_step_seconds", {"repository": "Homelab/homelab-iac", "workflow": step.get("workflow"),
                                                             "job": step.get("name"), "conclusion": outcome},
                            float(step["seconds"]), float(data["finished"]))
    return len(reports), max([after, *(r["finished"] for r in reports)])


def load_config(path: Path = CONFIG) -> dict:
    import yaml  # the repository environment's PyYAML
    config = yaml.safe_load(path.read_text())
    names = [e["name"] for e in config["repositories"]]
    assert len(names) == len(set(names)) and all(re.fullmatch(r"[\w.-]+/[\w.-]+", n) for n in names), names
    return config


def collect(api, config: dict, state: dict, gate_reports: Path, now: float) -> tuple[Samples, dict, dict]:
    """One collection: (samples, report, next state). Never changes `state`."""
    samples, runners = Samples(), {label: {"running": 0, "waiting": 0} for label in config.get("runner_labels", [])}
    report = {"started": now, "repositories": {}, "errors": 0}
    repositories = state.get("repositories", {})
    next_state = {"version": 1, "repositories": dict(repositories), "gate_last": state.get("gate_last", 0)}
    for entry in config["repositories"]:
        name = entry["name"]
        try:
            result, repo_state = collect_repository(api, entry, repositories.get(name, {}), samples, runners)
        except ApiError as error:
            result, repo_state = {"status": "error", "error": str(error)}, None
            report["errors"] += 1
        report["repositories"][name] = result
        if repo_state is not None:
            next_state["repositories"][name] = repo_state
        samples.add("homelab_ci_collector_repository_ok", {"repository": name}, 1 if result["status"] == "ok" else 0)
    for label, counts in sorted(runners.items()):
        samples.add("homelab_ci_runner_jobs_running", {"runner": label}, counts["running"])
        samples.add("homelab_ci_runner_jobs_waiting", {"runner": label}, counts["waiting"])
    report["runners"] = runners
    report["gate_reports"], next_state["gate_last"] = collect_gate(samples, gate_reports, float(next_state["gate_last"]))
    samples.add("homelab_ci_collector_last_run_timestamp_seconds", {}, now)
    report.update(samples=len(samples.lines), series=len(samples.series), dropped_samples=samples.dropped)
    return samples, report, next_state


# --- the baseline ------------------------------------------------------------------------------------------------------

def percentile(values: list[float], fraction: float) -> float:
    """Nearest rank: the smallest value with at least `fraction` of the values at or below it."""
    ordered = sorted(values)
    return ordered[max(1, math.ceil(fraction * len(ordered))) - 1]


def slower(latest: float, median: float) -> bool:
    return median > 0 and latest - median > WARN_SECONDS and (latest - median) / median * 100 > WARN_PERCENT


def baseline(state: dict, runs: int = BASELINE_RUNS) -> dict:
    """Per repository and workflow (and job): the latest successful duration against the median and p90 of the `runs`
    successful ones before it; a warning when it is both WARN_PERCENT and WARN_SECONDS above the median."""
    rows, warnings = [], []
    for repository, repo_state in sorted(state.get("repositories", {}).items()):
        for key, entries in sorted(repo_state.get("history", {}).items()):
            durations = [e[1] for e in sorted(entries)]
            if len(durations) < BASELINE_MIN + 1:
                continue
            latest, before = durations[-1], durations[-1 - runs:-1]
            row = {"repository": repository, "workflow": key.split("\t")[0], "job": key.split("\t")[1] if "\t" in key else "",
                   "runs": len(before), "median": statistics.median(before), "p90": percentile(before, 0.9), "latest": latest}
            row["slower"] = slower(latest, row["median"])
            rows.append(row)
            if row["slower"]:
                warnings.append(f"{repository} {row['workflow']}{' ' + row['job'] if row['job'] else ''}: latest "
                                f"{latest:.0f}s against a median of {row['median']:.0f}s (p90 {row['p90']:.0f}s, {len(before)} runs)")
    return {"rows": rows, "warnings": warnings}


# --- running -------------------------------------------------------------------------------------------------------------

def load_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    os.replace(tmp, path)


def load_pusher():
    spec = importlib.util.spec_from_file_location("job_metrics", Path(__file__).resolve().parent / "job_metrics.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(args, api=None, push=None, now=None) -> int:
    local = Path(args.local)
    state = load_json(local / "state.json", {})
    if args.baseline:
        result = baseline(state, args.runs)
        write_json(local / "baseline.json", result)
        for row in result["rows"]:
            print(f"{row['repository']:40} {row['workflow']:28} {row['job'][:28]:28} median {row['median']:7.1f}s "
                  f"p90 {row['p90']:7.1f}s latest {row['latest']:7.1f}s ({row['runs']} runs)")
        for warning in result["warnings"]:
            print(f"ci-collector: WARNING {warning}")
        if not result["rows"]:
            print(f"ci-collector: no workflow has {BASELINE_MIN + 1} successful runs in the state yet")
        return 0
    config = load_config(Path(args.config))
    if api is None:
        base = os.environ.get("CI_COLLECTOR_FORGEJO_URL", FORGEJO).rstrip("/")
        api = Api(base, os.environ.get(TOKEN_VARIABLE) or None)
    now = time.time() if now is None else now
    samples, report, next_state = collect(api, config, state, Path(args.gate_reports), now)
    report["finished"] = time.time()
    url = None
    if not args.no_push:
        pusher = load_pusher()
        url = pusher.url_from("CI_COLLECTOR_METRICS_URL")
        push = push or pusher.push
    report["pushed"] = False
    if url is not None:
        try:
            push(samples.text(), url)
            report["pushed"] = True
        except OSError as error:
            report["push_error"] = f"{type(error).__name__}: {error}"
    if report["pushed"]:
        write_json(local / "state.json", next_state)
    write_json(local / "report.json", report)
    for name, result in report["repositories"].items():
        detail = result.get("error") or ", ".join(f"{k} {result[k]}" for k in ("runs_counted", "reruns", "in_progress",
                                                                                 "jobs_without_times") if k in result)
        print(f"ci-collector: {name}: {result['status']}{' (' + detail + ')' if detail else ''}"
              f"{' TRUNCATED' if result.get('truncated') else ''}")
    print(f"ci-collector: {report['samples']} samples, {report['dropped_samples']} dropped, gate reports "
          f"{report['gate_reports']}, pushed {'to ' + url if report['pushed'] else 'no'}; state "
          f"{'advanced' if report['pushed'] else 'unchanged'}")
    if report.get("push_error"):
        print(f"ci-collector: push failed ({report['push_error']})", file=sys.stderr)
        return 1
    return 1 if report["errors"] else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--runs", type=int, default=BASELINE_RUNS, help="--baseline: the N successful runs before the latest")
    parser.add_argument("--no-push", action="store_true")
    parser.add_argument("--config", default=str(CONFIG))
    parser.add_argument("--local", default=str(LOCAL))
    parser.add_argument("--gate-reports", default=str(GATE_REPORTS))
    args = parser.parse_args(argv)
    try:
        return run(args)
    except Exception as error:  # noqa: BLE001
        if args.baseline:  # never a failing exit status
            print(f"ci-collector: baseline unavailable ({type(error).__name__}: {error})")
            return 0
        raise


if __name__ == "__main__":
    sys.exit(main())
