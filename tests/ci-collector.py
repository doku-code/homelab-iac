#!/usr/bin/env python3
"""scripts/ci-collector.py against a stand-in Forgejo API in the shapes read live on 2026-12-07 (runs without
run_number and with `started` null before a start, jobs without times and with task_id, the tasks endpoint): pagination,
job times through tasks, a run in progress, waiting versus blocked, a re-run, a cancelled run, unknown status words, a
deleted repository, the per-pass cap, redirects and the token, the state file, the lock, the cache reset, label bounds,
the gate's reports, the baseline's arithmetic. Offline: no listener, no network; the push is a function that records,
and the HTTP test drives urllib's real redirect handling through in-process handlers."""
import contextlib
import datetime
import email.parser
import fcntl
import http.client
import importlib.util
import io
import json
import re
import tempfile
import urllib.request
import urllib.response
from argparse import Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ci_collector", ROOT / "scripts/ci-collector.py")
C = importlib.util.module_from_spec(spec)
spec.loader.exec_module(C)

T0 = 1_796_000_000  # 2026-11-30
NOW = T0 + 2 * 86400  # within PENDING_DAYS of the fixtures' runs in progress
REPO = "Homelab/homelab-iac"


def iso(t):
    return datetime.datetime.fromtimestamp(t, datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_of(run_id, status="success", workflow="validate.yml", created=None, queue=30, seconds=300, started=True, event="push"):
    """A run as Forgejo 17 lists it (keys of the live read). started=False: cancelled or skipped before it started,
    `started` null and no `duration` key, as run 1612 was."""
    created = T0 + run_id * 1000 if created is None else created
    run = {"id": run_id, "index_in_repo": run_id, "workflow_id": workflow, "status": status, "event": event,
           "trigger_event": event, "commit_sha": "a" * 40, "prettyref": "main", "title": "a commit subject",
           "created": iso(created), "is_fork_pull_request": False, "need_approval": False, "approved_by": 0, "ScheduleID": 0}
    if status in C.CONCLUSIONS:
        if started:
            run.update(started=iso(created + queue), stopped=iso(created + queue + seconds), updated=iso(created + queue + seconds),
                       duration=seconds * 10**9)
        else:
            run.update(started=None, stopped=iso(created + 10), updated=iso(created + 10))
    elif status == "running":
        run.update(started=iso(created + queue), stopped=None, updated=iso(created + queue))
    else:
        run.update(started=None, stopped=None, updated=iso(created))
    return run


def job_of(job_id, run, name="check", status=None, runs_on=("homelab-iac",), task_id=None):
    """A job as Forgejo 17 lists it: no time of any kind; task_id 0 when no runner took it."""
    status = status or run["status"]
    if task_id is None:
        task_id = 0 if run.get("started") is None and status in ("cancelled", "skipped", "waiting", "blocked") else job_id + 5000
    return {"id": job_id, "run_id": run["id"], "name": name, "status": status, "runs_on": list(runs_on), "attempt": 1,
            "handle": "00000000-0000-0000-0000-000000000000", "needs": None, "owner_id": 3, "repo_id": 47, "task_id": task_id,
            "html_url": f"https://forgejo.invalid/runs/{run['id']}/jobs/0/attempt/1"}


def task_of(job, run, status=None, offset=0, seconds=None, updated=None):
    """The job's task: run_started_at at the run's start (+offset), updated_at at its end unless given."""
    start = C.when(run, "started") + offset
    end = C.when(run, "stopped") if seconds is None else start + seconds
    return {"id": job["task_id"], "name": job["name"], "workflow_id": run["workflow_id"], "run_number": run["index_in_repo"],
            "head_branch": "main", "head_sha": "a" * 40, "event": run["event"], "status": status or job["status"],
            "display_title": "a commit subject", "url": "https://forgejo.invalid/task",
            "created_at": iso(start), "run_started_at": iso(start), "updated_at": updated or iso(end)}


class FakeApi:
    """GET /repos/{owner}/{repo}/actions/runs[?limit&page], /runs/{id}, /runs/{id}/jobs, /tasks?limit&page; newest
    first; 404 for an unknown repository. A repository is (runs, jobs by run id, tasks). Records each call."""

    def __init__(self, repos, limit_cap=50):
        self.repos, self.calls, self.limit_cap = repos, [], limit_cap

    def get(self, path, authenticated=False):
        self.calls.append((path, authenticated))
        m = re.fullmatch(r"/repos/([^/]+/[^/]+)/actions/(runs|tasks)(?:/(\d+))?(/jobs)?(?:\?limit=(\d+)&page=(\d+))?", path)
        assert m, path
        repo = self.repos.get(m.group(1).replace("%2F", "/"))
        if repo is None:
            return 404, {"message": "Not Found"}
        runs, jobs, tasks = (list(repo) + [[]])[:3]
        items = tasks if m.group(2) == "tasks" else runs
        if m.group(3):
            run_id = int(m.group(3))
            match = [r for r in runs if r["id"] == run_id]
            if m.group(4):
                return (200, jobs.get(run_id, [])) if match else (404, None)
            return (200, match[0]) if match else (404, None)
        limit, page = min(int(m.group(5)), self.limit_cap), int(m.group(6))
        ordered = sorted(items, key=lambda r: -r["id"])
        return 200, {"workflow_runs": ordered[(page - 1) * limit: page * limit], "total_count": len(items)}


CONFIG = {"repositories": [{"name": REPO, "public": True}], "runner_labels": ["homelab-iac", "homelab-publish"]}


def collect(api, state, gate=Path("/nonexistent"), config=CONFIG, now=NOW):
    return C.collect(api, config, state, gate, now)


def parse(text):
    """name -> [(labels, value, timestamp ms or None)]"""
    out = {}
    for line in text.splitlines():
        m = re.fullmatch(r'([a-z_]+)(?:\{(.*)\})? (-?[0-9.]+)(?: (\d+))?', line)
        assert m, line
        labels = dict(re.findall(r'(\w+)="([^"]*)"', m.group(2) or ""))
        out.setdefault(m.group(1), []).append((labels, float(m.group(3)), int(m.group(4)) if m.group(4) else None))
    return out


def repo_of(runs, two_jobs=True, job_seconds=200):
    """Each run with a job `check` (its task lasting job_seconds from the run's start) and, if two_jobs, a skipped `lint`."""
    jobs, tasks = {}, []
    for r in runs:
        check = job_of(r["id"] * 10, r)
        jobs[r["id"]] = [check] + ([job_of(r["id"] * 10 + 1, r, name="lint", status="skipped", task_id=0)] if two_jobs else [])
        if check["task_id"]:
            tasks.append(task_of(check, r, seconds=job_seconds if r.get("started") else None))
    return runs, jobs, tasks


def check_pagination_conclusions_and_job_times():
    runs = [run_of(i) for i in range(1, 121)]
    runs[9] = run_of(10, "cancelled", started=False)
    runs[19] = run_of(20, "failure", seconds=50, event="")
    api = FakeApi({REPO: repo_of(runs, job_seconds=40)})
    samples, report, state = collect(api, {})
    repo = report["repositories"][REPO]
    assert repo["status"] == "ok" and repo["runs_counted"] == 40 and repo["pages"] == 3 and repo["left_for_next_pass"] == 80, repo
    for _ in range(2):
        more, report, state = collect(api, state)
        samples.lines += more.lines
    assert report["repositories"][REPO]["runs_counted"] == 40 and report["repositories"][REPO]["left_for_next_pass"] == 0
    series = parse(samples.text())
    conclusions = [l["conclusion"] for l, _, _ in series["homelab_ci_run_conclusion"]]
    assert len(conclusions) == 120 and conclusions.count("cancelled") == 1 and conclusions.count("failure") == 1, "each run once"
    durations = {l["conclusion"]: (v, ts) for l, v, ts in series["homelab_ci_run_duration_seconds"]}
    assert "cancelled" not in durations, "started null: no duration"
    assert durations["failure"] == (50, (T0 + 20000 + 30 + 50) * 1000), "at the run's end"
    queue = series["homelab_ci_run_queue_seconds"]
    assert len(queue) == 119 and {v for _, v, _ in queue} == {30}, "no queue sample without a start"
    assert "homelab_ci_job_queue_seconds" not in series and "homelab_ci_job_queue_seconds" not in C.METRICS, "removed: not exposed"
    job_durations = series["homelab_ci_job_duration_seconds"]
    assert len(job_durations) == 119 and {v for _, v, _ in job_durations} == {40} and job_durations[0][0]["runner"] == "homelab-iac"
    assert job_durations[0][2] == (T0 + 1000 + 30 + 40) * 1000, "at the task's end"
    skipped = [l for l, _, _ in series["homelab_ci_job_conclusion"] if l["conclusion"] == "skipped"]
    assert len(skipped) == 120 and state["repositories"][REPO]["last"] == 120 and state["repositories"][REPO]["pending"] == []
    assert sum(report["repositories"][REPO].get(k, 0) for k in ("jobs_without_times", "job_times_dropped")) == 0
    # The tasks pages: newest first, read only down to the lowest id needed.
    api = FakeApi({REPO: repo_of([run_of(i) for i in range(1, 201)])})
    _, _, state = collect(api, {"repositories": {REPO: {"last": 160, "pending": [], "seen": {}, "history": {}}}})
    task_pages = [p for p, _ in api.calls if "/tasks?" in p]
    assert task_pages == [f"/repos/{REPO}/actions/tasks?limit=50&page=1"], task_pages
    # A server that caps the page below our limit: a short page ends the read (and the cap still counts 40).
    api = FakeApi({REPO: repo_of(runs)}, limit_cap=30)
    _, report, _ = collect(api, {})
    assert report["repositories"][REPO]["runs_counted"] == 30 and report["repositories"][REPO]["pages"] == 1


def check_job_times_rules():
    run = run_of(1)
    good, running, other, late, outside, missing = (job_of(10 + i, run, name=f"j{i}") for i in range(6))
    never = job_of(20, run, name="never", status="cancelled", task_id=0)
    tasks = [task_of(good, run, seconds=100), task_of(running, run, status="running", seconds=100),
             task_of(other, run, status="failure", seconds=100),
             # updated long after the run ended (log expiry on an old task): not an end
             task_of(late, run, updated=iso(C.when(run, "stopped") + 86400)),
             task_of(outside, run, offset=-5, seconds=10)]
    api = FakeApi({REPO: ([run], {1: [good, running, other, late, outside, missing, never]}, tasks)})
    samples, report, _ = collect(api, {})
    series = parse(samples.text())
    assert [(l["job"], v) for l, v, _ in series["homelab_ci_job_duration_seconds"]] == [("j0", 100)]
    repo = report["repositories"][REPO]
    assert repo["job_times_dropped"] == 4 and repo["jobs_without_times"] == 1, repo
    assert len(series["homelab_ci_job_conclusion"]) == 7, "every job's conclusion, at the run's end without times"
    history = collect(api, {})[2]["repositories"][REPO]["history"]
    assert list(history) == ["validate.yml", "validate.yml\tj0"], history


def check_in_progress_waiting_and_rerun():
    runs = [run_of(1), run_of(2, "running"), run_of(3, "waiting")]
    jobs = {1: [job_of(10, runs[0])],
            2: [job_of(20, runs[1], status="running"), job_of(21, runs[1], name="publish", status="waiting", runs_on=("homelab-publish",)),
                job_of(22, runs[1], name="after", status="blocked")],
            3: [job_of(30, runs[2], status="waiting"), job_of(31, runs[2], name="deploy", status="blocked", runs_on=("homelab-deploy",))]}
    tasks = [task_of(jobs[1][0], runs[0])]
    repos = {REPO: (runs, jobs, tasks)}
    samples, report, state = collect(FakeApi(repos), {})
    series = parse(samples.text())
    assert report["repositories"][REPO]["runs_counted"] == 1 and report["repositories"][REPO]["in_progress"] == 2
    running = {l["runner"]: v for l, v, _ in series["homelab_ci_runner_jobs_running"]}
    waiting = {l["runner"]: v for l, v, _ in series["homelab_ci_runner_jobs_waiting"]}
    assert running == {"homelab-iac": 1, "homelab-publish": 0}, running
    assert waiting == {"homelab-iac": 1, "homelab-publish": 1}, "blocked waits on its needs, not on a runner"
    assert all(ts is None for name in ("homelab_ci_runner_jobs_running", "homelab_ci_runner_jobs_waiting") for _, _, ts in series[name])
    repo_state = state["repositories"][REPO]
    assert repo_state["last"] == 3 and repo_state["pending"] == [2, 3] and list(repo_state["seen"]) == ["1"]

    # Same API, same state: nothing counted twice (idempotent).
    samples, report, same = collect(FakeApi(repos), state)
    assert report["repositories"][REPO]["runs_counted"] == 0 and "homelab_ci_run_conclusion" not in parse(samples.text())
    assert same["repositories"] == state["repositories"]

    # Run 2 succeeds, run 3 is cancelled before it started (the live shape), and run 1 is re-run in place: same id and
    # creation, a new start and end, the job's task_id pointing to the new attempt's task.
    runs[1] = run_of(2, "success")
    jobs[2] = [job_of(20, runs[1])]
    runs[2] = run_of(3, "cancelled", started=False)
    jobs[3] = [job_of(30, runs[2], status="cancelled")]
    runs[0] = run_of(1, "failure", queue=7200)
    jobs[1] = [dict(job_of(10, runs[0]), attempt=2, task_id=9010)]
    tasks[:] = [task_of(jobs[1][0], runs[0], seconds=60), task_of(jobs[2][0], runs[1], seconds=60)]
    samples, report, state2 = collect(FakeApi(repos), state)
    repo = report["repositories"][REPO]
    assert repo["runs_counted"] == 3 and repo["reruns"] == 1 and repo["in_progress"] == 0, repo
    series = parse(samples.text())
    assert sorted(l["conclusion"] for l, _, _ in series["homelab_ci_run_conclusion"]) == ["cancelled", "failure", "success"]
    assert not any(l["conclusion"] == "cancelled" for l, _, _ in series["homelab_ci_run_duration_seconds"]), "no start, no duration"
    assert [v for _, v, _ in series["homelab_ci_run_queue_seconds"]] == [30], "run 2 only: no queue sample for the re-run (7200 s)"
    assert {l["job"]: v for l, v, _ in series["homelab_ci_job_duration_seconds"]} == {"check": 60} and len(series["homelab_ci_job_duration_seconds"]) == 2
    assert repo["jobs_without_times"] == 0, "the cancelled job had no task (task_id 0): nothing missing"
    assert state2["repositories"][REPO]["pending"] == []
    _, report, _ = collect(FakeApi(repos), state2)
    assert report["repositories"][REPO]["runs_counted"] == 0

    # A pending run far below the pages read (a long run, many runs since): fetched by its id, then counted.
    old_runs = [run_of(i) for i in range(1, 251)]
    api = FakeApi({REPO: repo_of(old_runs, two_jobs=False)})
    before = {"repositories": {REPO: {"last": 200, "pending": [5], "seen": {}, "history": {}}}}
    _, report, after = collect(api, before)
    assert (f"/repos/{REPO}/actions/runs/5", False) in api.calls and report["repositories"][REPO]["pages"] == 2
    assert report["repositories"][REPO]["runs_counted"] == 40 and after["repositories"][REPO]["pending"] == []

    # More than a pass's cap of finished runs at or below the mark (pending runs that all ended during an outage):
    # those beyond the cap stay pending and are counted in the next passes, each exactly once.
    many = [run_of(i) for i in range(1, 101)]
    api = FakeApi({REPO: repo_of(many, two_jobs=False)})
    state = {"repositories": {REPO: {"last": 100, "pending": list(range(1, 51)), "seen": {}, "history": {}}}}
    ids = []
    for _ in range(3):
        samples, report, state = collect(api, state)
        ids += [ts for _, _, ts in parse(samples.text()).get("homelab_ci_run_conclusion", [])]
    assert sorted(ids) == sorted(C.when(r, "stopped") * 1000 for r in many[:50]), (len(ids), len(set(ids)))
    assert state["repositories"][REPO]["pending"] == [] and state["repositories"][REPO]["last"] == 100

    # A pending run that was deleted: dropped from the state, no error.
    del runs[2]
    _, report, state3 = collect(FakeApi(repos), state)
    assert report["errors"] == 0 and state3["repositories"][REPO]["pending"] == []


def check_unset_times_and_unknown_status():
    # Unset times however they are written: null, absent, empty, epoch zero, Go's zero time (additional defensive
    # cases: the live API gave null), and a time before the run's creation.
    created = run_of(1)["created"]
    for started in (None, "", "1970-01-01T00:00:00Z", "0001-01-01T00:00:00Z", 0, -5, iso(T0 - 1)):
        run = dict(run_of(1, "cancelled"), started=started)
        samples, report, _ = collect(FakeApi({REPO: ([run], {1: [job_of(10, run, status="cancelled", task_id=0)]})}), {})
        series = parse(samples.text())
        assert "homelab_ci_run_duration_seconds" not in series and "homelab_ci_run_queue_seconds" not in series, started
        assert series["homelab_ci_run_conclusion"][0][2] == C.when(run, "stopped") * 1000
    assert C.when({"t": created}, "t") == T0 + 1000 and C.when({}, "t") is None and C.when({"t": True}, "t") is None
    # Without a creation to compare with (the run's own created, a task's times), the epoch guard alone holds.
    for unset in ("1970-01-01T00:00:00Z", "0001-01-01T00:00:00Z", 0, None, ""):
        assert C.when({"t": unset}, "t") is None, unset
    run = dict(run_of(1, "cancelled"), started=None)
    del run["started"]
    assert C.run_times(run)[1] is None, "absent"
    # A status word this script does not know: kept pending and counted, never lost; gone after a week.
    runs = [run_of(1), dict(run_of(2), status="queued_somewhere")]
    api = FakeApi({REPO: repo_of(runs)})
    _, report, state = collect(api, {})
    assert report["repositories"][REPO]["unknown_status"] == 1 and state["repositories"][REPO]["pending"] == [2]
    _, report, state = collect(api, state, now=T0 + 2000 + 8 * 86400)
    assert report["repositories"][REPO]["abandoned"] == 1 and state["repositories"][REPO]["pending"] == []
    assert C.IN_PROGRESS == ("waiting", "running", "blocked", "unknown")


def check_cap_makes_progress():
    # 844 runs (the live count): oldest first, 40 a pass, 22 passes, each run once, the state at the highest id processed.
    runs = [run_of(i) for i in range(1, 845)]
    api = FakeApi({REPO: repo_of(runs, two_jobs=False)})
    state, counted, passes = {}, [], 0
    while True:
        samples, report, state = collect(api, state)
        passes += 1
        counted += [ts for _, _, ts in parse(samples.text()).get("homelab_ci_run_conclusion", [])]
        repo = report["repositories"][REPO]
        assert repo["pages"] <= C.MAX_PAGES and repo["runs_counted"] <= 40
        if not repo["left_for_next_pass"]:
            break
        assert state["repositories"][REPO]["last"] == 40 * passes, "advanced to the highest id processed"
    assert passes == 22 and len(counted) == 844 and len(set(counted)) == 844, (passes, len(counted))
    # Requests per pass stay within the arithmetic of repositories.yaml (80 per repository).
    api.calls.clear()
    collect(api, {"repositories": {REPO: {"last": 0, "pending": [], "seen": {}, "history": {}}}})
    assert len(api.calls) <= 2 * C.MAX_PAGES + 40, len(api.calls)
    # A capped pass with a run in progress above the boundary: kept pending, counted once when it ends.
    runs = [run_of(i) for i in range(1, 60)] + [run_of(60, "running")]
    repos = {REPO: repo_of(runs, two_jobs=False)}
    _, _, state = collect(FakeApi(repos), {})
    assert state["repositories"][REPO]["pending"] == [60] and state["repositories"][REPO]["last"] == 40
    repos[REPO][0][-1] = run_of(60)
    repos[REPO][1][60] = [job_of(600, repos[REPO][0][-1])]
    samples, report, state = collect(FakeApi(repos), state)
    assert report["repositories"][REPO]["runs_counted"] == 20 and state["repositories"][REPO]["pending"] == []
    assert state["repositories"][REPO]["last"] == 60


def check_deleted_repository_errors_and_token():
    config = {"repositories": [{"name": REPO, "public": True}, {"name": "doku-automation/gone", "public": True},
                               {"name": "doku-automation/private-one", "public": False}]}
    runs = [run_of(1)]
    api = FakeApi({REPO: repo_of(runs), "doku-automation/private-one": ([], {})})
    old = {"repositories": {"doku-automation/gone": {"last": 7, "pending": [], "seen": {}, "history": {}}}}
    samples, report, state = collect(api, old, config=config)
    assert report["repositories"]["doku-automation/gone"]["status"] == "missing" and report["errors"] == 0
    assert state["repositories"]["doku-automation/gone"]["last"] == 7, "a missing repository keeps its state"
    ok = {l["repository"]: v for l, v, _ in parse(samples.text())["homelab_ci_collector_repository_ok"]}
    assert ok == {REPO: 1, "doku-automation/gone": 0, "doku-automation/private-one": 1}, ok
    assert all(auth == path.startswith("/repos/doku-automation/private-one/") for path, auth in api.calls), "token only for the private one"

    # The real Api: a private repository without a token, or a token for another host, never sends a request.
    for real in (C.Api(C.FORGEJO, None), C.Api("http://127.0.0.1:9", "secret-token")):
        try:
            real.get("/repos/a/b/actions/runs", authenticated=True)
        except C.ApiError as error:
            assert "secret-token" not in str(error)
        else:
            raise AssertionError("a token request went out")

    # An API error in one repository: that one reported, its state unchanged, the others collected; exit status 1.
    class Broken(FakeApi):
        def get(self, path, authenticated=False):
            if path.startswith("/repos/doku-automation/private-one/"):
                return 500, None
            return super().get(path, authenticated)
    config2 = {"repositories": config["repositories"][::2]}
    with tempfile.TemporaryDirectory() as tmp:
        pushed = []
        args = Namespace(baseline=False, no_push=False, config="", local=tmp, gate_reports="/nonexistent", runs=20)
        C.load_config = lambda path: config2
        api = Broken({REPO: repo_of(runs), "doku-automation/private-one": ([], {})})
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = C.run(args, api=api, push=lambda text, url: pushed.append(text), now=NOW)
        state = json.loads((Path(tmp) / "state.json").read_text())
        assert rc == 1 and pushed and "doku-automation/private-one" not in state["repositories"] and state["repositories"][REPO]["last"] == 1
        report = json.loads((Path(tmp) / "report.json").read_text())
        assert report["repositories"]["doku-automation/private-one"]["status"] == "error" and report["pushed"]


class Recorder:
    """In-process HTTP(S) handlers: each request's URL and headers recorded, answered by `answer(url)` ->
    (status, extra header lines, body). urllib's own redirect and error processing run on top; nothing leaves."""

    def __init__(self, answer):
        self.seen, self.answer, self.bodies, self.responses = [], answer, [], []
        recorder = self

        class Https(urllib.request.HTTPSHandler):
            def https_open(self, req):
                return recorder.respond(req)

        class Plain(urllib.request.HTTPHandler):
            def http_open(self, req):
                return recorder.respond(req)
        self.handlers = (Https(), Plain())

    def respond(self, req):
        self.seen.append((req.full_url, {k.lower(): v for k, v in req.header_items()}))
        status, header_lines, body = self.answer(req.full_url)
        headers = email.parser.Parser(_class=http.client.HTTPMessage).parsestr(header_lines + "Content-Type: application/json\n\n")
        self.bodies.append(io.BytesIO(body))
        response = urllib.response.addinfourl(self.bodies[-1], headers, req.full_url, status)
        response.msg = "Moved" if 300 <= status < 400 else "OK"
        self.responses.append(response)  # held, so that only an explicit close closes it (not reference counting)
        return response


def check_redirects_keep_the_token():
    base = C.FORGEJO + "/api/v1/repos/o/private/actions/runs"

    def answer_with(location, code=301):
        def answer(url):
            if url.startswith(base):
                return code, f"Location: {location}\n", b""
            return 200, "", b'{"workflow_runs": []}'
        return answer
    # Same host, https: followed, and the token is not sent again.
    recorder = Recorder(answer_with(C.FORGEJO + "/api/v1/repos/o/renamed/actions/runs"))
    api = C.Api(C.FORGEJO, "secret-token", handlers=recorder.handlers)
    assert api.get("/repos/o/private/actions/runs", authenticated=True) == (200, {"workflow_runs": []})
    assert [u for u, _ in recorder.seen] == [base, C.FORGEJO + "/api/v1/repos/o/renamed/actions/runs"]
    assert recorder.seen[0][1]["authorization"] == "token secret-token" and "authorization" not in recorder.seen[1][1]
    # Another host, or http: refused before any request goes there.
    for location in ("https://elsewhere.invalid/x", "http://git.doku-lab.net/api/v1/x", "/relative-is-same-host-https"):
        recorder = Recorder(answer_with(location))
        api = C.Api(C.FORGEJO, "secret-token", handlers=recorder.handlers)
        try:
            result = api.get("/repos/o/private/actions/runs", authenticated=True)
        except C.ApiError as error:
            assert location.startswith(("https://elsewhere", "http://")) and "redirect refused" in str(error)
            assert "secret-token" not in str(error) and len(recorder.seen) == 1, recorder.seen
        else:
            assert location.startswith("/") and result[0] == 200 and "authorization" not in recorder.seen[1][1]
    # A 307 (and every 30x urllib follows) goes through the same check; the refused answer is closed.
    recorder = Recorder(answer_with("https://elsewhere.invalid/x", code=307))
    try:
        C.Api(C.FORGEJO, "secret-token", handlers=recorder.handlers).get("/repos/o/private/actions/runs", authenticated=True)
    except C.ApiError as error:
        assert "HTTP 307 to elsewhere.invalid" in str(error) and len(recorder.seen) == 1
    else:
        raise AssertionError("a 307 to another host was followed with a token")
    assert recorder.bodies[0].closed, "the refused redirect's answer is closed"
    # An unauthenticated request follows the same rule (scripts/http_json.py, #362): within the origin only.
    recorder = Recorder(answer_with("https://elsewhere.invalid/x"))
    try:
        C.Api(C.FORGEJO, None, handlers=recorder.handlers).get("/repos/o/private/actions/runs")
        raise AssertionError("an unauthenticated redirect to another origin was followed")
    except C.ApiError as error:
        assert "redirect refused" in str(error) and len(recorder.seen) == 1
    recorder = Recorder(answer_with(C.FORGEJO + "/api/v1/repos/o/renamed/actions/runs"))
    assert C.Api(C.FORGEJO, None, handlers=recorder.handlers).get("/repos/o/private/actions/runs")[0] == 200
    assert all("authorization" not in headers for _, headers in recorder.seen)
    # A truncated answer (http.client.HTTPException, not OSError) is the repository's error, not a crash.

    class Truncated:
        def open(self, request, timeout):
            raise http.client.IncompleteRead(b"{")
    api = C.Api(C.FORGEJO, None)
    api.opener = Truncated()
    try:
        api.get("/repos/o/r/actions/runs")
    except C.ApiError as error:
        assert "IncompleteRead" in str(error)
    else:
        raise AssertionError("IncompleteRead escaped")


def check_state_lock_push_and_cache_reset():
    runs = [run_of(1), run_of(2)]
    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp)
        C.load_config = lambda path: CONFIG
        args = Namespace(baseline=False, no_push=False, config="", local=str(local), gate_reports="/nonexistent", runs=20)
        resets = []

        def refuse(text, url):
            raise OSError("HTTP 503")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = C.run(args, api=FakeApi({REPO: repo_of(runs)}), push=refuse, now=NOW, reset=resets.append)
        assert rc == 1 and not (local / "state.json").exists(), "a refused push leaves the state where it was"
        assert json.loads((local / "report.json").read_text())["push_error"] == "OSError: HTTP 503"
        pushed = []
        with contextlib.redirect_stdout(io.StringIO()):
            rc = C.run(args, api=FakeApi({REPO: repo_of(runs)}), push=lambda t, u: pushed.append(t), now=NOW, reset=resets.append)
        assert rc == 0 and json.loads((local / "state.json").read_text())["repositories"][REPO]["last"] == 2
        assert "homelab_ci_run_conclusion" in pushed[0] and resets == [], "the cache reset is off by default"
        with contextlib.redirect_stdout(io.StringIO()):
            C.run(args, api=FakeApi({REPO: repo_of(runs)}), push=lambda t, u: pushed.append(t), now=NOW)
        assert "homelab_ci_run_conclusion" not in pushed[1] and "homelab_ci_collector_last_run_timestamp_seconds" in pushed[1]
        # --no-push: the report, not the state.
        before = (local / "state.json").read_text()
        runs.append(run_of(3))
        with contextlib.redirect_stdout(io.StringIO()):
            rc = C.run(Namespace(**{**vars(args), "no_push": True}), api=FakeApi({REPO: repo_of(runs)}), now=NOW)
        assert rc == 0 and (local / "state.json").read_text() == before
        assert json.loads((local / "report.json").read_text())["repositories"][REPO]["runs_counted"] == 1
        # The lock: a second invocation while one holds it does nothing and exits 0 with one line.
        with open(local / "lock", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                rc = C.run(args, api=object(), push=lambda t, u: pushed.append(t), now=NOW)
        assert rc == 0 and out.getvalue() == "ci-collector: another collection is running (lock held); nothing done\n" and len(pushed) == 2
        # The cache reset, when configured: once, after an accepted push only; its failure changes nothing.
        C.load_config = lambda path: {**CONFIG, "reset_rollup_cache": True}
        with contextlib.redirect_stdout(io.StringIO()) as out:
            rc = C.run(args, api=FakeApi({REPO: repo_of(runs)}), push=lambda t, u: pushed.append(t), now=NOW,
                       reset=lambda url: resets.append(url) or "failed (URLError)")
        assert rc == 0 and len(resets) == 1 and json.loads((local / "state.json").read_text())["repositories"][REPO]["last"] == 3
        assert json.loads((local / "report.json").read_text())["rollup_cache_reset"] == "failed (URLError)"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            C.run(args, api=FakeApi({REPO: repo_of(runs)}), push=refuse, now=NOW, reset=resets.append)
        assert len(resets) == 1, "no reset after a refused push"
    assert C.reset_rollup_cache("http://192.0.2.1:8428/elsewhere") .startswith("skipped")


def check_label_bounds():
    assert C.bounded("build 1af3b93b6815bc44a9784bd300feb67ff0d1eeb3") == "build #"
    assert C.bounded("run 12345 of main") == "run # of main" and C.bounded("test (3.12)") == "test (3.12)"
    assert C.bounded('a "quoted"\\ name\nnext') == "a 'quoted'/ name next" and len(C.bounded("x" * 500)) == C.LABEL_MAX
    assert C.bounded("") == "-" and C.bounded(None) == "-" and C.bounded("deploy") == "deploy"
    assert C.runner_label({"runs_on": ["b", "a"]}) == "a,b" and C.runner_label({}) == "-"
    samples = C.Samples(max_series=3)
    try:
        samples.add("homelab_ci_run_queue_seconds", {"repository": "r", "workflow": "w", "branch": "main"}, 1)
    except ValueError:
        pass
    else:
        raise AssertionError("a label outside the metric's own was accepted")
    for i in range(5):
        samples.add("homelab_ci_run_queue_seconds", {"repository": "r", "workflow": f"w{i}"}, 1)
    samples.add("homelab_ci_run_queue_seconds", {"repository": "r", "workflow": "w0"}, 2)
    assert len(samples.series) == 3 and samples.dropped == 2 and len(samples.lines) == 4, "known series still written"
    assert all(set(labels) <= set(C.LABELS) for labels, _ in C.METRICS.values())
    runs = [run_of(i) for i in range(1, 4)]
    jobs = {r["id"]: [job_of(r["id"], r, name=f"job {r['id'] * 1000}")] for r in runs}
    text = collect(FakeApi({REPO: (runs, jobs, [task_of(j[0], r) for r, j in zip(runs, jobs.values())])}), {})[0].text()
    assert "a" * 40 not in text and '"main"' not in text and 'job="job #"' in text
    assert not re.search(r'="[^"]*\d{4,}[^"]*"', text), "no long number in a label value"
    for line in text.splitlines():
        assert line.split("{")[0].split(" ")[0] in C.METRICS, line
        assert set(re.findall(r'(\w+)="', line)) <= set(C.LABELS), line


def check_gate_reports():
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)

        def report(sha, finished, steps, label="main"):
            (directory / f"{sha}.report.json").write_text(json.dumps({"kind": "merge-gate", "finished": finished, "sha": sha, "units": [
                {"label": "candidate", "mode": "steps", "steps": [{"workflow": "validate.yml", "name": "other", "result": "ok", "seconds": 1}]},
                {"label": label, "mode": "steps", "steps": steps}]}))
        report("a" * 40, T0 + 100, [{"workflow": "validate.yml", "name": "Offline tests", "result": "ok", "seconds": 120.5},
                                    {"workflow": "validate.yml", "name": "Lint", "result": "failed", "seconds": 3},
                                    {"workflow": "validate.yml", "name": "Skipped one", "result": "skipped", "seconds": 0}])
        (directory / "broken.report.json").write_text("{")
        samples = C.Samples()
        count, newest = C.collect_gate(samples, directory, 0)
        series = parse(samples.text())["homelab_ci_gate_step_seconds"]
        assert count == 1 and newest == T0 + 100 and len(series) == 2, series
        assert series[0] == ({"repository": REPO, "workflow": "validate.yml", "job": "Offline tests", "conclusion": "success"},
                             120.5, (T0 + 100) * 1000)
        assert series[1][0]["conclusion"] == "failure" and "a" * 40 not in samples.text()
        samples = C.Samples()
        assert C.collect_gate(samples, directory, newest) == (0, newest) and not samples.lines, "read once"
        # TASK-118: each unit's resource figures, the lead's, at the unit's end; a report without them (before TASK-118)
        # gives none, a figure the report lacks (no cgroup reading) is skipped, never written as 0.
        figures = {"label": "main", "mode": "steps", "end": T0 + 190, "steps": [], "cpu_seconds": 62.5,
                   "throttled_seconds": 45.0, "throttled_percent": 40.0, "pids_peak": 157, "memory_peak_bytes": 1610612736,
                   "budget": {"cpus": 5, "jobs": 4, "test_jobs": 1, "source": "cpu.max_of_/system.slice/x.service"}}
        bare = {"label": "trusted", "mode": "checks", "end": T0 + 120, "steps": [], "cpu_seconds": 3.0, "pids_peak": None,
                "budget": None, "throttled_percent": None}
        (directory / f"{'b' * 40}.report.json").write_text(json.dumps(
            {"kind": "merge-gate", "finished": T0 + 200, "sha": "b" * 40, "units": [bare, figures, "junk", {"label": 3}]}))
        samples = C.Samples()
        assert C.collect_gate(samples, directory, newest) == (1, T0 + 200)
        parsed = parse(samples.text())
        main = {"repository": REPO, "job": "main steps"}
        expected = {"homelab_ci_gate_unit_cpu_seconds": 62.5, "homelab_ci_gate_unit_throttled_seconds": 45.0,
                    "homelab_ci_gate_unit_throttled_ratio": 0.4, "homelab_ci_gate_unit_pids_peak": 157,
                    "homelab_ci_gate_unit_memory_peak_bytes": 1610612736, "homelab_ci_gate_unit_cpus": 5,
                    "homelab_ci_gate_unit_jobs": 4, "homelab_ci_gate_unit_test_jobs": 1}
        for name, value in expected.items():
            assert (main, value, (T0 + 190) * 1000) in parsed[name], (name, parsed.get(name))
        assert parsed["homelab_ci_gate_unit_cpu_seconds"][0] == ({"repository": REPO, "job": "trusted checks"}, 3.0, (T0 + 120) * 1000)
        assert all(len(parsed[name]) == 1 for name in expected if name != "homelab_ci_gate_unit_cpu_seconds"), parsed
        assert set(expected) <= set(C.METRICS) and all(C.METRICS[n][0] == ("repository", "job") for n in expected)


def check_baseline():
    assert C.percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 0.9) == 9 and C.percentile([5], 0.9) == 5
    assert C.percentile([10, 20, 30], 0.9) == 30 and C.percentile([4, 1, 3, 2], 0.5) == 2
    assert C.slower(200, 100) and not C.slower(125, 100), "25 s: under the absolute threshold"
    assert not C.slower(1050, 1000), "50 s but 5 %: under the relative threshold"
    assert C.slower(1300, 1000) and not C.slower(10, 0)
    history = {"validate.yml": [[i, 100.0 + i] for i in range(1, 22)] + [[22, 400.0]],
               "validate.yml\tcheck": [[i, 50.0] for i in range(1, 6)],  # five runs: the latest has four before it, too few
               "release.yml": [[i, 60.0] for i in range(1, 8)]}
    result = C.baseline({"repositories": {REPO: {"history": history}}}, runs=20)
    rows = {(r["workflow"], r["job"]): r for r in result["rows"]}
    assert set(rows) == {("validate.yml", ""), ("release.yml", "")}, rows
    row = rows[("validate.yml", "")]
    # The 20 before the latest: 102..121; median (111 + 112) / 2, p90 the 18th of 20 = 119.
    assert row["runs"] == 20 and row["median"] == 111.5 and row["p90"] == 119 and row["latest"] == 400 and row["slower"]
    assert not rows[("release.yml", "")]["slower"] and len(result["warnings"]) == 1 and "validate.yml" in result["warnings"][0]
    with tempfile.TemporaryDirectory() as tmp:
        args = Namespace(baseline=True, no_push=False, config="", local=tmp, gate_reports="/nonexistent", runs=20)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            assert C.run(args, api=object()) == 0
        assert "no workflow has" in out.getvalue()
        (Path(tmp) / "state.json").write_text(json.dumps({"repositories": {REPO: {"history": history}}}))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            assert C.run(args, api=object()) == 0
        assert "WARNING Homelab/homelab-iac validate.yml: latest 400s" in out.getvalue()
        (Path(tmp) / "state.json").write_text("{")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            assert C.main(["--baseline", "--local", tmp]) == 0
        assert "baseline unavailable" in out.getvalue()
        # --runs 0 is a usage error, not a median of nothing.
        with contextlib.redirect_stderr(io.StringIO()) as err:
            try:
                C.main(["--baseline", "--runs", "0", "--local", tmp])
            except SystemExit as stop:
                assert stop.code == 2 and "must be at least 1" in err.getvalue()
            else:
                raise AssertionError("--runs 0 accepted")


def check_config_and_units():
    import yaml
    config = C.load_config()
    names = [e["name"] for e in config["repositories"]]
    # doku-plane-sdk left with Plane (TASK-126): its repository is archived, no runs to collect.
    assert len(names) == 7 and "doku-automation/doku-plane-sdk" not in names and names[0] == REPO and all(e["public"] for e in config["repositories"])
    assert config["runs_per_pass"] == 35 <= C.RUNS_PER_PASS == 40 and config["reset_rollup_cache"] is False
    unit_dir = ROOT / "services/forgejo/ci-collector"
    service, timer = (unit_dir / "ci-collector.service").read_text(), (unit_dir / "ci-collector.timer").read_text()
    assert "ExecStart=@REPOSITORY@/.venv/bin/python scripts/ci-collector.py" in service and "Type=oneshot" in service
    assert "secrets.py" not in service and "TOKEN" not in service.replace("CI_COLLECTOR_TOKEN", ""), "no credential in the unit"
    assert "EnvironmentFile=-@REPOSITORY@/.local/ci-collector.env" in service and "TimeoutStartSec=10min" in service
    # 8 repositories x (20 runs pages + runs_per_pass jobs + 20 tasks pages) at 0.5 s fits the timeout with room.
    assert len(names) * (2 * C.MAX_PAGES + config["runs_per_pass"]) * 0.5 <= 600 / 2 + 5
    # No sandboxing: user units cannot set up namespaces on this machine (apparmor_restrict_unprivileged_userns=1).
    assert not re.search(r"^(Private|Protect|ReadWritePaths|RestrictNamespaces)", service, re.M)
    assert re.search(r"^OnCalendar=\*:0/5$", timer, re.M) and "Persistent=true" in timer
    makefile = (ROOT / "Makefile").read_text()
    install = makefile.split("\nci-collector-install:")[1].split("\n\n")[0]
    assert "services/forgejo/ci-collector/ci-collector.timer" in install
    assert 'stat -c %a .local/ci-collector.env)" = 600' in install and install.index("stat -c") < install.index("install -d")
    assert yaml.safe_load((unit_dir / "repositories.yaml").read_text()) == config


CHECKS = [check_pagination_conclusions_and_job_times, check_job_times_rules, check_in_progress_waiting_and_rerun,
          check_unset_times_and_unknown_status, check_cap_makes_progress, check_deleted_repository_errors_and_token,
          check_redirects_keep_the_token, check_state_lock_push_and_cache_reset, check_label_bounds, check_gate_reports,
          check_baseline, check_config_and_units]

if __name__ == "__main__":
    original = C.load_config
    for check in CHECKS:
        C.load_config = original
        check()
    print(f"PASS: ci-collector, {len(CHECKS)} checks (stand-in API in the live shapes: pagination, job times through "
          "tasks, in progress, waiting versus blocked, re-run, cancelled, unset times, unknown status, the per-pass cap, "
          "deleted repository, redirects and the token, state, lock, cache reset, label bounds, gate reports, baseline)")
