#!/usr/bin/env python3
"""scripts/ci-collector.py against a stand-in Forgejo API (TASK-112): pagination, a run in progress, a re-run, a
cancelled run, a deleted repository, the state file, label bounds, the gate's reports, the baseline's arithmetic.
Offline: no listener, no network; the push is a function that records."""
import contextlib
import importlib.util
import io
import json
import re
import sys
import tempfile
from argparse import Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ci_collector", ROOT / "scripts/ci-collector.py")
C = importlib.util.module_from_spec(spec)
spec.loader.exec_module(C)

T0 = 1_796_000_000  # 2026-11-30


def iso(t):
    import datetime
    return datetime.datetime.fromtimestamp(t, datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_of(run_id, status="success", workflow="validate.yml", created=None, queue=30, seconds=300):
    created = T0 + run_id * 1000 if created is None else created
    done = status in C.CONCLUSIONS
    return {"id": run_id, "workflow_id": workflow, "status": status, "commit_sha": "a" * 40, "prettyref": "main",
            "run_number": run_id, "created": iso(created), "started": iso(created + queue) if status != "waiting" else "0001-01-01T00:00:00Z",
            "stopped": iso(created + queue + seconds) if done else "0001-01-01T00:00:00Z", "updated": iso(created + queue + seconds)}


def job_of(job_id, run, name="check", status=None, runs_on=("homelab-iac",), queue=10, seconds=200):
    created = C.when(run, "created")
    status = status or run["status"]
    job = {"id": job_id, "run_id": run["id"], "name": name, "status": status, "runs_on": list(runs_on), "attempt": 1}
    job["created"] = iso(created)
    if status not in ("waiting", "blocked"):
        job["started"] = iso(created + queue)
    if status in C.CONCLUSIONS and status != "skipped":
        job["stopped"] = iso(created + queue + seconds)
    return job


class FakeApi:
    """GET /repos/{owner}/{repo}/actions/runs[?limit&page], /runs/{id}, /runs/{id}/jobs; newest first; 404 for an
    unknown repository; records each call and whether it was authenticated."""

    def __init__(self, repos, limit_cap=50):
        self.repos, self.calls, self.limit_cap = repos, [], limit_cap

    def get(self, path, authenticated=False):
        self.calls.append((path, authenticated))
        m = re.fullmatch(r"/repos/([^/]+/[^/]+)/actions/runs(?:/(\d+))?(/jobs)?(?:\?limit=(\d+)&page=(\d+))?", path)
        assert m, path
        repo = self.repos.get(m.group(1).replace("%2F", "/"))
        if repo is None:
            return 404, {"message": "Not Found"}
        runs, jobs = repo
        if m.group(2):
            run_id = int(m.group(2))
            if m.group(3):
                return (200, jobs.get(run_id, [])) if any(r["id"] == run_id for r in runs) else (404, None)
            match = [r for r in runs if r["id"] == run_id]
            return (200, match[0]) if match else (404, None)
        limit, page = min(int(m.group(4)), self.limit_cap), int(m.group(5))
        ordered = sorted(runs, key=lambda r: -r["id"])
        return 200, {"workflow_runs": ordered[(page - 1) * limit: page * limit], "total_count": len(runs)}


CONFIG = {"repositories": [{"name": "Homelab/homelab-iac", "public": True}], "runner_labels": ["homelab-iac", "homelab-publish"]}


def collect(api, state, gate=Path("/nonexistent"), config=CONFIG, now=T0 + 10**6):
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


def check_pagination_and_conclusions():
    runs = [run_of(i) for i in range(1, 121)]
    runs[9] = run_of(10, "cancelled")
    runs[19] = run_of(20, "failure", seconds=50)
    jobs = {r["id"]: [job_of(r["id"] * 10, r), job_of(r["id"] * 10 + 1, r, name="lint", status="skipped")] for r in runs}
    api = FakeApi({"Homelab/homelab-iac": (runs, jobs)})
    samples, report, state = collect(api, {})
    repo = report["repositories"]["Homelab/homelab-iac"]
    assert repo["status"] == "ok" and repo["runs_counted"] == 120 and repo["pages"] == 3 and not repo["truncated"], repo
    series = parse(samples.text())
    conclusions = [l["conclusion"] for l, _, _ in series["homelab_ci_run_conclusion"]]
    assert conclusions.count("cancelled") == 1 and conclusions.count("failure") == 1 and conclusions.count("success") == 118
    durations = {l["conclusion"]: (v, ts) for l, v, ts in series["homelab_ci_run_duration_seconds"]}
    assert durations["failure"][0] == 50 and durations["failure"][1] == (T0 + 20000 + 30 + 50) * 1000, "at the run's end"
    assert {v for _, v, _ in series["homelab_ci_run_queue_seconds"]} == {30}
    job_queue = series["homelab_ci_job_queue_seconds"]
    assert len(job_queue) == 120 and {v for _, v, _ in job_queue} == {10} and job_queue[0][0]["runner"] == "homelab-iac"
    assert sum(1 for l, _, _ in series["homelab_ci_job_conclusion"] if l["conclusion"] == "skipped") == 120
    assert report["repositories"]["Homelab/homelab-iac"]["jobs_without_times"] == 0, "a skipped job has no times to miss"
    assert state["repositories"]["Homelab/homelab-iac"]["last"] == 120 and state["repositories"]["Homelab/homelab-iac"]["pending"] == []
    # A first read stops at FIRST_PAGES pages and says so; a later one reads down to the state's last id only.
    many = [run_of(i) for i in range(1, C.PAGE_LIMIT * C.FIRST_PAGES + 11)]
    api = FakeApi({"Homelab/homelab-iac": (many, {})})
    _, report, state = collect(api, {})
    assert report["repositories"]["Homelab/homelab-iac"]["truncated"] and state["repositories"]["Homelab/homelab-iac"]["last"] == len(many)
    many += [run_of(i) for i in range(len(many) + 1, len(many) + 61)]
    api = FakeApi({"Homelab/homelab-iac": (many, {})})
    _, report, _ = collect(api, state)
    repo = report["repositories"]["Homelab/homelab-iac"]
    assert repo["runs_counted"] == 60 and repo["pages"] == 2, repo
    # A server that caps the page below our limit: a short page ends the read (documented assumption, to verify live).
    api = FakeApi({"Homelab/homelab-iac": (runs, jobs)}, limit_cap=30)
    _, report, _ = collect(api, {})
    assert report["repositories"]["Homelab/homelab-iac"]["runs_counted"] == 30


def check_in_progress_rerun_and_state():
    runs = [run_of(1), run_of(2, "running"), run_of(3, "waiting")]
    jobs = {1: [job_of(10, runs[0])],
            2: [job_of(20, runs[1], status="running"), job_of(21, runs[1], name="publish", status="waiting", runs_on=("homelab-publish",))],
            3: [job_of(30, runs[2], status="waiting"), job_of(31, runs[2], name="deploy", status="waiting", runs_on=("homelab-deploy",))]}
    repos = {"Homelab/homelab-iac": (runs, jobs)}
    samples, report, state = collect(FakeApi(repos), {})
    series = parse(samples.text())
    assert report["repositories"]["Homelab/homelab-iac"]["runs_counted"] == 1 and report["repositories"]["Homelab/homelab-iac"]["in_progress"] == 2
    running = {l["runner"]: v for l, v, _ in series["homelab_ci_runner_jobs_running"]}
    waiting = {l["runner"]: v for l, v, _ in series["homelab_ci_runner_jobs_waiting"]}
    assert running == {"homelab-iac": 1, "homelab-publish": 0, "homelab-deploy": 0}, running
    assert waiting == {"homelab-iac": 1, "homelab-publish": 1, "homelab-deploy": 1}, waiting
    assert all(ts is None for name in ("homelab_ci_runner_jobs_running", "homelab_ci_runner_jobs_waiting") for _, _, ts in series[name])
    repo_state = state["repositories"]["Homelab/homelab-iac"]
    assert repo_state["last"] == 3 and repo_state["pending"] == [2, 3] and list(repo_state["seen"]) == ["1"]

    # Same API, same state: nothing counted twice (idempotent).
    samples, report, same = collect(FakeApi(repos), state)
    assert report["repositories"]["Homelab/homelab-iac"]["runs_counted"] == 0 and "homelab_ci_run_conclusion" not in parse(samples.text())
    assert same["repositories"] == state["repositories"]

    # The two finish (one cancelled before it started), and run 1 is re-run in place: same id, a new end.
    runs[1] = run_of(2, "success")
    jobs[2] = [{"id": 20, "run_id": 2, "name": "check", "status": "success", "runs_on": ["homelab-iac"]}]  # no time fields at all
    runs[2] = dict(run_of(3, "cancelled"), started="0001-01-01T00:00:00Z")
    jobs[3] = [dict(job_of(30, runs[2]), status="cancelled", started="0001-01-01T00:00:00Z", stopped="0001-01-01T00:00:00Z")]
    runs[0] = run_of(1, "failure", created=T0 + 5000)
    jobs[1] = [dict(job_of(10, runs[0]), attempt=2)]
    api = FakeApi(repos)
    samples, report, state2 = collect(api, state)
    repo = report["repositories"]["Homelab/homelab-iac"]
    assert repo["runs_counted"] == 3 and repo["reruns"] == 1 and repo["in_progress"] == 0, repo
    assert repo["jobs_without_times"] == 1, "the job without time fields, not the cancelled one that never started"
    series = parse(samples.text())
    conclusions = sorted(l["conclusion"] for l, _, _ in series["homelab_ci_run_conclusion"])
    assert conclusions == ["cancelled", "failure", "success"], conclusions
    assert not any(l["conclusion"] == "cancelled" for l, _, _ in series["homelab_ci_run_duration_seconds"]), "no start, no duration"
    assert state2["repositories"]["Homelab/homelab-iac"]["pending"] == []
    # And again: nothing new.
    _, report, _ = collect(FakeApi(repos), state2)
    assert report["repositories"]["Homelab/homelab-iac"]["runs_counted"] == 0

    # A pending run far below the pages read (a long run, many runs since): fetched by its id, then counted.
    old_runs = [run_of(i) for i in range(1, 251)]
    old_jobs = {5: [job_of(50, old_runs[4])]}
    api = FakeApi({"Homelab/homelab-iac": (old_runs, old_jobs)})
    before = {"repositories": {"Homelab/homelab-iac": {"last": 200, "pending": [5], "seen": {}, "history": {}}}}
    _, report, after = collect(api, before)
    assert ("/repos/Homelab/homelab-iac/actions/runs/5", False) in api.calls and report["repositories"]["Homelab/homelab-iac"]["pages"] == 2
    assert report["repositories"]["Homelab/homelab-iac"]["runs_counted"] == 51 and after["repositories"]["Homelab/homelab-iac"]["pending"] == []

    # A pending run that was deleted: dropped from the state, no error.
    del runs[2]
    _, report, state3 = collect(FakeApi(repos), state)
    assert report["errors"] == 0 and state3["repositories"]["Homelab/homelab-iac"]["pending"] == []


def check_deleted_repository_and_errors():
    config = {"repositories": [{"name": "Homelab/homelab-iac", "public": True}, {"name": "doku-automation/gone", "public": True},
                               {"name": "doku-automation/private-one", "public": False}]}
    runs = [run_of(1)]
    api = FakeApi({"Homelab/homelab-iac": (runs, {1: [job_of(10, runs[0])]}), "doku-automation/private-one": ([], {})})
    old = {"repositories": {"doku-automation/gone": {"last": 7, "pending": [], "seen": {}, "history": {}}}}
    samples, report, state = collect(api, old, config=config)
    assert report["repositories"]["doku-automation/gone"]["status"] == "missing" and report["errors"] == 0
    assert state["repositories"]["doku-automation/gone"]["last"] == 7, "a missing repository keeps its state"
    ok = {l["repository"]: v for l, v, _ in parse(samples.text())["homelab_ci_collector_repository_ok"]}
    assert ok == {"Homelab/homelab-iac": 1, "doku-automation/gone": 0, "doku-automation/private-one": 1}, ok
    assert all(auth == path.startswith("/repos/doku-automation/private-one/") for path, auth in api.calls), "token only for the private one"

    # The real Api: a private repository without a token, or a token for another host, never sends a request.
    for api in (C.Api(C.FORGEJO, None), C.Api("http://127.0.0.1:9", "secret-token")):
        try:
            api.get("/repos/a/b/actions/runs", authenticated=True)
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
        api = Broken({"Homelab/homelab-iac": (runs, {1: [job_of(10, runs[0])]}), "doku-automation/private-one": ([], {})})
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = C.run(args, api=api, push=lambda text, url: pushed.append(text), now=T0)
        state = json.loads((Path(tmp) / "state.json").read_text())
        assert rc == 1 and pushed and "doku-automation/private-one" not in state["repositories"] and state["repositories"]["Homelab/homelab-iac"]["last"] == 1
        report = json.loads((Path(tmp) / "report.json").read_text())
        assert report["repositories"]["doku-automation/private-one"]["status"] == "error" and report["pushed"]


def check_state_file_and_push():
    runs = [run_of(1), run_of(2)]
    jobs = {r["id"]: [job_of(r["id"] * 10, r)] for r in runs}
    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp)
        C.load_config = lambda path: CONFIG
        args = Namespace(baseline=False, no_push=False, config="", local=str(local), gate_reports="/nonexistent", runs=20)

        def refuse(text, url):
            raise OSError("HTTP 503")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = C.run(args, api=FakeApi({"Homelab/homelab-iac": (runs, jobs)}), push=refuse, now=T0)
        assert rc == 1 and not (local / "state.json").exists(), "a refused push leaves the state where it was"
        assert json.loads((local / "report.json").read_text())["push_error"] == "OSError: HTTP 503"
        pushed = []
        with contextlib.redirect_stdout(io.StringIO()):
            rc = C.run(args, api=FakeApi({"Homelab/homelab-iac": (runs, jobs)}), push=lambda t, u: pushed.append(t), now=T0)
        assert rc == 0 and json.loads((local / "state.json").read_text())["repositories"]["Homelab/homelab-iac"]["last"] == 2
        assert "homelab_ci_run_conclusion" in pushed[0]
        with contextlib.redirect_stdout(io.StringIO()):
            C.run(args, api=FakeApi({"Homelab/homelab-iac": (runs, jobs)}), push=lambda t, u: pushed.append(t), now=T0)
        assert "homelab_ci_run_conclusion" not in pushed[1] and "homelab_ci_collector_last_run_timestamp_seconds" in pushed[1]
        # --no-push: the report, not the state.
        before = (local / "state.json").read_text()
        runs.append(run_of(3))
        with contextlib.redirect_stdout(io.StringIO()):
            rc = C.run(Namespace(**{**vars(args), "no_push": True}), api=FakeApi({"Homelab/homelab-iac": (runs, jobs)}), now=T0)
        assert rc == 0 and (local / "state.json").read_text() == before
        assert json.loads((local / "report.json").read_text())["repositories"]["Homelab/homelab-iac"]["runs_counted"] == 1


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
    # Every metric's labels are within the five; no commit, run number or branch reaches the text.
    assert all(set(labels) <= set(C.LABELS) for labels, _ in C.METRICS.values())
    runs = [run_of(i) for i in range(1, 4)]
    text, _, _ = collect(FakeApi({"Homelab/homelab-iac": (runs, {r["id"]: [job_of(r["id"], r, name=f"job {r['id'] * 1000}")] for r in runs})}), {})
    text = text.text()
    assert "a" * 40 not in text and '"main"' not in text and 'job="job #"' in text
    assert not re.search(r'="[^"]*\d{4,}[^"]*"', text), "no long number in a label value"
    for line in text.splitlines():
        name = line.split("{")[0].split(" ")[0]
        assert name in C.METRICS, name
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
        assert series[0] == ({"repository": "Homelab/homelab-iac", "workflow": "validate.yml", "job": "Offline tests", "conclusion": "success"},
                             120.5, (T0 + 100) * 1000)
        assert series[1][0]["conclusion"] == "failure" and "a" * 40 not in samples.text()
        samples = C.Samples()
        assert C.collect_gate(samples, directory, newest) == (0, newest) and not samples.lines, "read once"


def check_baseline():
    assert C.percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 0.9) == 9 and C.percentile([5], 0.9) == 5
    assert C.percentile([10, 20, 30], 0.9) == 30 and C.percentile([4, 1, 3, 2], 0.5) == 2
    assert C.slower(200, 100) and not C.slower(125, 100), "25 s: under the absolute threshold"
    assert not C.slower(1050, 1000), "50 s but 5 %: under the relative threshold"
    assert C.slower(1300, 1000) and not C.slower(10, 0)
    history = {"validate.yml": [[i, 100.0 + i] for i in range(1, 22)] + [[22, 400.0]],
               "validate.yml\tcheck": [[i, 50.0] for i in range(1, 6)],  # five runs: the latest has four before it, too few
               "release.yml": [[i, 60.0] for i in range(1, 8)]}
    result = C.baseline({"repositories": {"Homelab/homelab-iac": {"history": history}}}, runs=20)
    rows = {(r["workflow"], r["job"]): r for r in result["rows"]}
    assert set(rows) == {("validate.yml", ""), ("release.yml", "")}, rows
    row = rows[("validate.yml", "")]
    # The 20 before the latest: 102..121; median (111 + 112) / 2, p90 the 18th of 20 = 119.
    assert row["runs"] == 20 and row["median"] == 111.5 and row["p90"] == 119 and row["latest"] == 400 and row["slower"]
    assert not rows[("release.yml", "")]["slower"] and len(result["warnings"]) == 1 and "validate.yml" in result["warnings"][0]
    # The mode: no network, never a failing exit status, even with no state or a broken one.
    with tempfile.TemporaryDirectory() as tmp:
        args = Namespace(baseline=True, no_push=False, config="", local=tmp, gate_reports="/nonexistent", runs=20)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            assert C.run(args, api=object()) == 0
        assert "no workflow has" in out.getvalue()
        (Path(tmp) / "state.json").write_text(json.dumps({"repositories": {"Homelab/homelab-iac": {"history": history}}}))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            assert C.run(args, api=object()) == 0
        assert "WARNING Homelab/homelab-iac validate.yml: latest 400s" in out.getvalue()
        (Path(tmp) / "state.json").write_text("{")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            assert C.main(["--baseline", "--local", tmp]) == 0
        assert "baseline unavailable" in out.getvalue()


def check_config_and_units():
    import yaml
    config = C.load_config()
    names = [e["name"] for e in config["repositories"]]
    assert len(names) == 7 and names[0] == "Homelab/homelab-iac" and all(e["public"] for e in config["repositories"])
    unit_dir = ROOT / "services/forgejo/ci-collector"
    service, timer = (unit_dir / "ci-collector.service").read_text(), (unit_dir / "ci-collector.timer").read_text()
    assert "ExecStart=@REPOSITORY@/.venv/bin/python scripts/ci-collector.py" in service and "Type=oneshot" in service
    assert "secrets.py" not in service and "TOKEN" not in service.replace("CI_COLLECTOR_TOKEN", ""), "no credential in the unit"
    assert "EnvironmentFile=-@REPOSITORY@/.local/ci-collector.env" in service
    assert re.search(r"^OnCalendar=\*:0/5$", timer, re.M) and "Persistent=true" in timer
    makefile = (ROOT / "Makefile").read_text()
    assert "ci-collector-install:" in makefile and "services/forgejo/ci-collector/ci-collector.timer" in makefile
    assert yaml.safe_load((unit_dir / "repositories.yaml").read_text()) == config
    text = (ROOT / "scripts/ci-collector.py").read_text()
    assert "print(" not in "".join(l for l in text.splitlines() if "token" in l.lower() and "print(" in l), "the token is never printed"


CHECKS = [check_pagination_and_conclusions, check_in_progress_rerun_and_state, check_deleted_repository_and_errors,
          check_state_file_and_push, check_label_bounds, check_gate_reports, check_baseline, check_config_and_units]

if __name__ == "__main__":
    original = C.load_config
    for check in CHECKS:
        C.load_config = original
        check()
    print(f"PASS: ci-collector, {len(CHECKS)} checks (stand-in API: pagination, in progress, re-run, cancelled, deleted "
          "repository, state file and push, label bounds, gate reports, baseline)")
