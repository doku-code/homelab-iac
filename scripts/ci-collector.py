#!/usr/bin/env python3
"""CI metrics from Forgejo Actions to VictoriaMetrics (TASK-112): queue time, duration and conclusion per workflow,
duration and conclusion per job, the running and waiting jobs per runner label, and the merge gate's steps from its
own reports.

  ci-collector.py                 read the new runs, push, write .local/ci-collector/report.json, advance the state
  ci-collector.py --no-push       the same without the push; the state does not advance (a dry run)
  ci-collector.py --baseline      median and p90 of the last N successful runs, from the state file only (no network);
                                  warnings, never a failing exit status

Read-only against the Forgejo API (docs/reference/external/forgejo-actions-17-runs-jobs-and-runner-queues-for-ci-metric.md),
for the repositories of services/forgejo/ci-collector/repositories.yaml: anonymous for a public one, else the
read-only token in CI_COLLECTOR_TOKEN, sent to git.doku-lab.net only, never on a redirect, never printed.
CI_COLLECTOR_FORGEJO_URL points the reads elsewhere (then no token is sent); CI_COLLECTOR_METRICS_URL=off disables the
push (scripts/job_metrics.py's address otherwise). The systemd user timer is services/forgejo/ci-collector/.

Series (METRICS below, the dashboard's allow-list): labels only repository, workflow (the file), job, runner (the
job's runs-on labels) and conclusion; never a commit, run number or branch, and a value that looks like one (a hex
run of 7 or more, a number of 4 digits or more) is masked. Each finished run and job is one sample stamped with its own
time (the run's or job's end): no histogram. Why: the panels need percentiles, counts and failure rates over a
window, which quantile_over_time and count_over_time give exactly from these samples; a histogram would multiply the
series by its buckets and need cumulative counters restored from the state after every loss of it, and its quantiles
are bucket estimates. The gauges (jobs running and waiting per label, the collector's own status) carry no timestamp.

Job times: a job carries none on Forgejo 17; its task does (the job's task_id is the task's id): duration =
updated_at - run_started_at of a finished task whose status is the job's, inside the run's [started, stopped]. A job's
queue time is not written: the API does not say when a job began to wait for a runner.

Idempotent and bounded: the state file (.local/ci-collector/state.json) holds per repository the highest run id
processed, the runs in progress and the end time of the last runs counted (a re-run, which Forgejo runs under the same
id, ends at a new time and is counted again), and the last merge-gate report read. At most runs_per_pass runs per
repository are counted in one invocation, oldest first, so a backlog (the first run, an outage) is worked off over
several timer runs; the state advances only after an accepted push, and only to the highest run id processed.
One invocation at a time (a lock in .local/ci-collector); a second one exits 0 with one line.
"""
from __future__ import annotations

import argparse
import datetime
import fcntl
import http.client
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
# name -> (labels, help). Every series this script writes; the dashboard and the alerts ask for nothing else
# (tests/observability.py).
METRICS = {
    "homelab_ci_run_duration_seconds": (("repository", "workflow", "conclusion"), "a finished run, start to end, at its end"),
    "homelab_ci_run_queue_seconds": (("repository", "workflow"), "a run's wait from creation to start, at its start (first attempt only)"),
    "homelab_ci_run_conclusion": (("repository", "workflow", "conclusion"), "1 per finished run, at its end"),
    "homelab_ci_job_duration_seconds": (("repository", "workflow", "job", "runner", "conclusion"), "a finished job (its task's times), at its end"),
    "homelab_ci_job_conclusion": (("repository", "workflow", "job", "runner", "conclusion"), "1 per finished job, at its end"),
    "homelab_ci_runner_jobs_running": (("runner",), "jobs a runner holds now, per runs-on label"),
    "homelab_ci_runner_jobs_waiting": (("runner",), "jobs waiting for a runner now (status waiting, not blocked), per runs-on label"),
    "homelab_ci_gate_step_seconds": (("repository", "workflow", "job", "conclusion"), "a merge-gate step (job: the step's name), at the gate's end"),
    # A merge-gate unit's resources as the lead read them (TASK-118; job: "<label> <mode>", such as "main steps"), at the
    # unit's end: the manager's CPU time and memory peak, the kernel's throttling and process peak, and the budget the
    # gate inside derived (CPUs granted, concurrent steps, workers per step: TEST_JOBS).
    "homelab_ci_gate_unit_cpu_seconds": (("repository", "job"), "a merge-gate unit's CPU time (the service manager's), at its end"),
    "homelab_ci_gate_unit_throttled_seconds": (("repository", "job"), "CPU-seconds a merge-gate unit's quota held back (cpu.stat throttled_usec, summed over CPUs)"),
    "homelab_ci_gate_unit_throttled_ratio": (("repository", "job"), "share of a merge-gate unit's periods its quota throttled (nr_throttled / nr_periods)"),
    "homelab_ci_gate_unit_pids_peak": (("repository", "job"), "a merge-gate unit's peak number of processes and threads (pids.peak)"),
    "homelab_ci_gate_unit_memory_peak_bytes": (("repository", "job"), "a merge-gate unit's memory peak (the service manager's)"),
    "homelab_ci_gate_unit_cpus": (("repository", "job"), "the CPUs a merge-gate unit was granted (its cpu.max, else the processors)"),
    "homelab_ci_gate_unit_jobs": (("repository", "job"), "the concurrent steps of a merge-gate unit (MERGE_GATE_JOBS or the default)"),
    "homelab_ci_gate_unit_test_jobs": (("repository", "job"), "the workers per step in a merge-gate unit (TEST_JOBS, the bound)"),
    "homelab_ci_collector_repository_ok": (("repository",), "1 when the last collection read the repository, else 0"),
    "homelab_ci_collector_last_run_timestamp_seconds": ((), "the end of the collector's last run"),
}
CONCLUSIONS = ("success", "failure", "cancelled", "skipped")
IN_PROGRESS = ("waiting", "running", "blocked", "unknown")
GATE_CONCLUSIONS = {"ok": "success", "failed": "failure", "cancelled": "cancelled"}
# A report's unit figure -> its series (TASK-118); a figure the report lacks (an older report, no reading) is skipped.
GATE_UNIT_FIGURES = {
    "homelab_ci_gate_unit_cpu_seconds": lambda u: u.get("cpu_seconds"),
    "homelab_ci_gate_unit_throttled_seconds": lambda u: u.get("throttled_seconds"),
    "homelab_ci_gate_unit_throttled_ratio": lambda u: (u["throttled_percent"] / 100
                                                      if isinstance(u.get("throttled_percent"), (int, float)) else None),
    "homelab_ci_gate_unit_pids_peak": lambda u: u.get("pids_peak"),
    "homelab_ci_gate_unit_memory_peak_bytes": lambda u: u.get("memory_peak_bytes"),
    "homelab_ci_gate_unit_cpus": lambda u: (u.get("budget") or {}).get("cpus"),
    "homelab_ci_gate_unit_jobs": lambda u: (u.get("budget") or {}).get("jobs"),
    "homelab_ci_gate_unit_test_jobs": lambda u: (u.get("budget") or {}).get("test_jobs"),
}

PAGE_LIMIT = 50          # Forgejo's MAX_RESPONSE_ITEMS (limit=50 returns 50, read live 2026-12-07)
MAX_PAGES = 20           # runs and tasks pages per repository and invocation: the newest 1000
RUNS_PER_PASS = 40       # runs counted per repository and invocation (runs_per_pass in the configuration)
PENDING_DAYS = 7         # a run not finished (or in a status word this script does not know) a week after its creation leaves
SEEN_KEEP = 300          # end times kept per repository, to notice a re-run
HISTORY_KEEP = 50        # successful durations kept per workflow and job, for --baseline
MAX_SERIES = 2000        # distinct label sets per push; beyond them samples are dropped and reported
MAX_GATE_REPORTS = 50
LABEL_MAX = 64
BASELINE_RUNS, BASELINE_MIN = 20, 5
# A run is reported slower than its baseline when both hold: the merge gate report's thresholds.
WARN_PERCENT, WARN_SECONDS = 20.0, 30.0
# VictoriaMetrics' rollup result cache: after a push of samples older than -search.cacheTimestampOffset (5m by
# default), range results it cached for that window are not recomputed and miss them until the entry goes. Resetting
# the cache after an accepted push makes the board show them at once. The path is not confirmed offline: off until the
# lead has verified it live (reset_rollup_cache in the configuration).
IMPORT_SUFFIX = "/api/v1/import/prometheus"
RESET_ROLLUP_CACHE_PATH = "/internal/resetRollupResultCache"

HEXISH = re.compile(r"(?<![0-9a-z])[0-9a-f]{7,64}(?![0-9a-z])", re.I)
LONG_NUMBER = re.compile(r"\d{4,}")


class ApiError(Exception):
    pass


class RedirectRefused(Exception):
    pass


# --- reading ---------------------------------------------------------------------------------------------------------

class _Redirects(urllib.request.HTTPRedirectHandler):
    """An authenticated request follows a redirect only to https on the same host; its token is an unredirected
    header, so even then it is not sent again."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if "Authorization" in req.unredirected_hdrs:
            old, new = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
            if new.scheme != "https" or new.netloc != old.netloc:
                fp.close()  # the 30x answer is not read further
                raise RedirectRefused(f"HTTP {code} to {new.scheme}://{new.netloc}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Api:
    """GET against Forgejo's API; (status, JSON). The token goes only to FORGEJO and only when asked for."""

    def __init__(self, base: str, token: str | None, timeout: float = 20.0, handlers=()):
        self.base, self.token, self.timeout = base.rstrip("/"), token, timeout
        self.opener = urllib.request.build_opener(_Redirects, *handlers)

    def get(self, path: str, authenticated: bool = False):
        request = urllib.request.Request(self.base + "/api/v1" + path,
                                         headers={"Accept": "application/json", "User-Agent": "homelab-ci-collector"})
        if authenticated:
            if not self.token or self.base != FORGEJO:
                raise ApiError("no token for this repository (CI_COLLECTOR_TOKEN, sent to git.doku-lab.net only)")
            request.add_unredirected_header("Authorization", "token " + self.token)
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                return response.status, json.loads(response.read() or b"null")
        except urllib.error.HTTPError as error:
            return error.code, None
        except RedirectRefused as error:
            raise ApiError(f"{path}: redirect refused ({error}); the token was not sent there") from None
        except (OSError, ValueError, http.client.HTTPException) as error:
            raise ApiError(f"{path}: {type(error).__name__}") from None


def when(item: dict, name: str, after: float | None = None) -> float | None:
    """The field as epoch seconds; None when it is absent, null, empty, unreadable, at or before the epoch (an unset
    time however it is written), or earlier than `after` (a run's creation)."""
    value = item.get(name)
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        seconds = float(value)
    elif isinstance(value, str) and value:
        try:
            seconds = datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    else:
        return None
    if seconds <= 0 or (after is not None and seconds < after):
        return None
    return seconds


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


def run_times(run: dict) -> tuple[float | None, float | None, float | None]:
    created = when(run, "created")
    return created, when(run, "started", created), when(run, "stopped", created)


def job_seconds(job: dict, task: dict | None, started: float | None, stopped: float | None, report: dict):
    """(start, end) of a job from its task, or None: the task must be finished, in the job's status, and lie inside
    the run's [started, stopped] (a later update of an old task, log expiry for one, is not an end)."""
    if task is None:
        if job.get("status") in ("success", "failure"):
            report["jobs_without_times"] += 1  # it ran, and no task with its id was found on the pages read
        return None
    if task.get("status") not in CONCLUSIONS or task.get("status") != job.get("status"):
        report["job_times_dropped"] += 1
        return None
    start, end = when(task, "run_started_at"), when(task, "updated_at")
    if None in (start, end, started, stopped) or not started <= start <= end <= stopped:
        report["job_times_dropped"] += 1
        return None
    return start, end


def record_run(samples: Samples, repository: str, run: dict, jobs: list, tasks: dict, history: dict, report: dict,
               rerun: bool = False) -> None:
    workflow = bounded(run.get("workflow_id"))
    outcome = conclusion(run.get("status"))
    created, started, stopped = run_times(run)
    end = stopped or started or created
    if end is not None:
        samples.add("homelab_ci_run_conclusion", {"repository": repository, "workflow": workflow, "conclusion": outcome}, 1, end)
    if started is not None and stopped is not None and stopped >= started:
        samples.add("homelab_ci_run_duration_seconds", {"repository": repository, "workflow": workflow, "conclusion": outcome},
                    stopped - started, stopped)
        if outcome == "success":
            remember(history, workflow, int(run["id"]), stopped - started)
    # A re-run keeps the run's creation: its new start minus that is not a wait for a runner.
    if not rerun and created is not None and started is not None:
        samples.add("homelab_ci_run_queue_seconds", {"repository": repository, "workflow": workflow}, started - created, started)
    for job in jobs:
        name, runner = bounded(job.get("name")), runner_label(job)
        result = conclusion(job.get("status"))
        task_id = job.get("task_id")
        # task_id 0: the job never got a runner (cancelled or skipped before it started): no duration
        times = job_seconds(job, tasks.get(task_id), started, stopped, report) \
            if isinstance(task_id, int) and task_id > 0 else None
        labels = {"repository": repository, "workflow": workflow, "job": name, "runner": runner}
        j_end = times[1] if times else end
        if j_end is not None:
            samples.add("homelab_ci_job_conclusion", {**labels, "conclusion": result}, 1, j_end)
        if times:
            samples.add("homelab_ci_job_duration_seconds", {**labels, "conclusion": result}, times[1] - times[0], times[1])
            if result == "success":
                remember(history, f"{workflow}\t{name}", int(run["id"]), times[1] - times[0])


def remember(history: dict, key: str, run_id: int, seconds: float) -> None:
    entries = [e for e in history.get(key, []) if e[0] != run_id] + [[run_id, round(seconds, 3)]]
    history[key] = entries[-HISTORY_KEEP:]


def end_key(run: dict) -> str:
    """What changes when a counted run runs again: its end (else status and update time)."""
    return str(run.get("stopped") or f"{run.get('status')}@{run.get('updated')}")


def read_tasks(get, needed: set) -> dict:
    """The tasks with the needed ids, newest first, until all are found, a short page, a page that reaches below the
    lowest id needed, or MAX_PAGES."""
    found = {}
    if not needed:
        return found
    lowest = min(needed)
    for page in range(1, MAX_PAGES + 1):
        status, body = get(f"/tasks?limit={PAGE_LIMIT}&page={page}")
        if status != 200 or not isinstance(body, dict):
            raise ApiError(f"tasks page {page}: HTTP {status}")
        items = [t for t in body.get("workflow_runs") or [] if isinstance(t, dict) and isinstance(t.get("id"), int)]
        found.update({t["id"]: t for t in items if t["id"] in needed})
        if needed <= set(found) or len(items) < PAGE_LIMIT or min(t["id"] for t in items) < lowest:
            break
    return found


def collect_repository(api, entry: dict, state: dict, samples: Samples, runners: dict, now: float,
                       runs_per_pass: int = RUNS_PER_PASS) -> tuple[dict, dict | None]:
    """Reads one repository's new and re-run runs into samples; returns its report and its next state (applied by the
    caller only after an accepted push). The state passed in is not changed."""
    repository, private = entry["name"], not entry.get("public", False)
    owner_repo = "/".join(urllib.parse.quote(part, safe="") for part in repository.split("/"))
    report = {"status": "ok", "runs_counted": 0, "reruns": 0, "in_progress": 0, "unknown_status": 0, "abandoned": 0,
              "jobs_without_times": 0, "job_times_dropped": 0, "left_for_next_pass": 0, "pages": 0, "truncated": False}
    last = int(state.get("last", 0))
    pending = {int(i) for i in state.get("pending", [])}
    seen = {int(k): v for k, v in state.get("seen", {}).items()}
    history = {k: [list(e) for e in v] for k, v in state.get("history", {}).items()}

    def get(path):
        return api.get(f"/repos/{owner_repo}/actions{path}", private)

    runs = {}
    for page in range(1, MAX_PAGES + 1):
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
        report["truncated"] = True  # more than MAX_PAGES pages of new runs: the oldest are not read
    for run_id in sorted(pending - set(runs)):
        status, body = get(f"/runs/{run_id}")
        if status == 200 and isinstance(body, dict) and body.get("id") == run_id:
            runs[run_id] = body
        elif status != 404:
            raise ApiError(f"run {run_id}: HTTP {status}")

    next_pending, to_count = set(), []
    for run_id in sorted(runs):
        run = runs[run_id]
        status = run.get("status")
        if status not in CONCLUSIONS:
            created = when(run, "created")
            if created is not None and now - created > PENDING_DAYS * 86400:
                report["abandoned"] += 1  # never finished, or a status word never learnt, within a week
                continue
            next_pending.add(run_id)
            if status in IN_PROGRESS:
                report["in_progress"] += 1
                code, jobs = get(f"/runs/{run_id}/jobs")
                for job in jobs if code == 200 and isinstance(jobs, list) else []:
                    # blocked: waiting on its needs, not on a runner
                    if isinstance(job, dict) and job.get("status") in ("running", "waiting"):
                        counts = runners.setdefault(runner_label(job), {"running": 0, "waiting": 0})
                        counts[job["status"]] += 1
            else:
                report["unknown_status"] += 1  # kept pending, counted here, until it ends or a week has passed
            continue
        key = end_key(run)
        if seen.get(run_id) == key:
            continue  # counted already
        if run_id <= last and run_id not in pending and run_id not in seen:
            continue  # older than this collector's memory
        to_count.append(run_id)

    counted, processed_to = to_count[:runs_per_pass], last
    if len(to_count) > runs_per_pass:
        report["left_for_next_pass"] = len(to_count) - runs_per_pass
        # the next pass starts after the last run counted: the finished runs above it are read again from the pages
        # then (their ids are above `last`); the runs in progress anywhere are pending already
        processed_to = max(last, counted[-1])
        # a finished run at or below the mark that did not fit (a pending run fetched by id, a re-run) is not on the
        # pages read next time: it stays pending, fetched by id and counted in a later pass
        next_pending |= {i for i in to_count[runs_per_pass:] if i <= processed_to}
    else:
        processed_to = max([last, *runs])
    jobs_of = {}
    for run_id in counted:
        code, jobs = get(f"/runs/{run_id}/jobs")
        if code != 200 or not isinstance(jobs, list):
            raise ApiError(f"run {run_id} jobs: HTTP {code}")
        jobs_of[run_id] = [j for j in jobs if isinstance(j, dict)]
    needed = {j["task_id"] for jobs in jobs_of.values() for j in jobs if isinstance(j.get("task_id"), int) and j["task_id"] > 0}
    tasks = read_tasks(get, needed)
    for run_id in counted:
        rerun = run_id in seen
        if rerun:
            report["reruns"] += 1  # counted before, ended again: a re-run (same id, a new attempt)
        record_run(samples, repository, runs[run_id], jobs_of[run_id], tasks, history, report, rerun)
        report["runs_counted"] += 1
        seen[run_id] = end_key(runs[run_id])
    kept = sorted(seen)[-SEEN_KEEP:]
    next_state = {"last": processed_to, "pending": sorted(next_pending),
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
        # Every unit's resource figures, at the unit's own end (two attempts of one label differ in time).
        for unit in data.get("units", []):
            if not isinstance(unit, dict) or not isinstance(unit.get("label"), str) or not isinstance(unit.get("mode"), str):
                continue
            end = unit.get("end") if isinstance(unit.get("end"), (int, float)) else data["finished"]
            for name, figure in GATE_UNIT_FIGURES.items():
                value = figure(unit)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    samples.add(name, {"repository": "Homelab/homelab-iac", "job": f"{unit['label']} {unit['mode']}"},
                                float(value), float(end))
    return len(reports), max([after, *(r["finished"] for r in reports)])


def load_config(path: Path = CONFIG) -> dict:
    import yaml  # the repository environment's PyYAML
    config = yaml.safe_load(path.read_text())
    names = [e["name"] for e in config["repositories"]]
    assert len(names) == len(set(names)) and all(re.fullmatch(r"[\w.-]+/[\w.-]+", n) for n in names), names
    assert isinstance(config.get("runs_per_pass", RUNS_PER_PASS), int) and config.get("runs_per_pass", RUNS_PER_PASS) > 0
    assert isinstance(config.get("reset_rollup_cache", False), bool)
    return config


def collect(api, config: dict, state: dict, gate_reports: Path, now: float) -> tuple[Samples, dict, dict]:
    """One collection: (samples, report, next state). Never changes `state`."""
    samples, runners = Samples(), {label: {"running": 0, "waiting": 0} for label in config.get("runner_labels", [])}
    report = {"started": now, "repositories": {}, "errors": 0}
    repositories = state.get("repositories", {})
    next_state = {"version": 1, "repositories": dict(repositories), "gate_last": state.get("gate_last", 0)}
    per_pass = config.get("runs_per_pass", RUNS_PER_PASS)
    for entry in config["repositories"]:
        name = entry["name"]
        try:
            result, repo_state = collect_repository(api, entry, repositories.get(name, {}), samples, runners, now, per_pass)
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
    """Per repository and workflow (and job, from its task's times): the latest successful duration against the median
    and p90 of the `runs` successful ones before it; a warning when it is both WARN_PERCENT and WARN_SECONDS above the
    median."""
    if runs < 1:
        raise ValueError("runs must be at least 1")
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


def reset_rollup_cache(import_url: str, timeout: float = 10.0) -> str:
    """One best-effort GET of VictoriaMetrics' cache reset beside the import URL; a description of the outcome."""
    if not import_url.endswith(IMPORT_SUFFIX):
        return "skipped: the import URL does not end in " + IMPORT_SUFFIX
    url = import_url[: -len(IMPORT_SUFFIX)] + RESET_ROLLUP_CACHE_PATH
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 - the configured VictoriaMetrics
            return f"done (HTTP {response.status})"
    except Exception as error:  # noqa: BLE001 - never fails the run
        return f"failed ({type(error).__name__})"


def run(args, api=None, push=None, now=None, reset=reset_rollup_cache) -> int:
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
    local.mkdir(parents=True, exist_ok=True)
    with open(local / "lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("ci-collector: another collection is running (lock held); nothing done")
            return 0
        state = load_json(local / "state.json", {})  # read again under the lock
        return collect_and_push(args, local, state, api, push, now, reset)


def collect_and_push(args, local: Path, state: dict, api, push, now, reset) -> int:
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
        if config.get("reset_rollup_cache", False):
            report["rollup_cache_reset"] = reset(url)
    write_json(local / "report.json", report)
    for name, result in report["repositories"].items():
        detail = result.get("error") or ", ".join(f"{k} {result[k]}" for k in (
            "runs_counted", "reruns", "in_progress", "unknown_status", "abandoned", "jobs_without_times",
            "job_times_dropped", "left_for_next_pass") if result.get(k))
        print(f"ci-collector: {name}: {result['status']}{' (' + detail + ')' if detail else ''}"
              f"{' TRUNCATED' if result.get('truncated') else ''}")
    print(f"ci-collector: {report['samples']} samples, {report['dropped_samples']} dropped, gate reports "
          f"{report['gate_reports']}, pushed {'to ' + url if report['pushed'] else 'no'}; state "
          f"{'advanced' if report['pushed'] else 'unchanged'}"
          f"{'; rollup cache reset ' + report['rollup_cache_reset'] if 'rollup_cache_reset' in report else ''}")
    if report.get("push_error"):
        print(f"ci-collector: push failed ({report['push_error']})", file=sys.stderr)
        return 1
    return 1 if report["errors"] else 0


def positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--runs", type=positive, default=BASELINE_RUNS, help="--baseline: the N successful runs before the latest")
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
