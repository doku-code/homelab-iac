#!/usr/bin/env python3
"""The merge gate's run report (TASK-112): per step its name, workflow, result, seconds; per unit and in total the
time; the commit, tree and tool versions; a Markdown summary with the slowest ten steps and a comparison with the
previous passing run; one metric push.

lead-integrate.sh runs main's copy of this file (and of job_metrics.py beside it) as the lead when an
integration ends, passing, failing or interrupted, with the units it ran:

  merge-gate-report.py --units UNITS.tsv --stamps DIR --sha SHA --tree TREE --base BASE --result pass|fail
                       --exit N --started US --finished US [--log PATH] [--no-push]

UNITS.tsv: one line per systemd unit, `label  mode  attempt  exit  start_us  end_us  output-file  [memory-peak
[cpu-time  usage]]` (the output already stripped of control characters; the memory peak and the CPU time as systemd-run
printed them after the unit ended, such as `1.2G` and `1min 2.345s`, empty when it printed none; usage: the lead's last
reading of the unit's cgroup while it ran, `key=value` words: usage_usec, throttled_usec, nr_periods, nr_throttled,
pids_peak, memory_peak, cpu_max, and the budget the gate inside derives, cpus, jobs, test_jobs, source; TASK-118),
then `host  transfer-seconds  code-sha256  plan-sha256  tools-check` (TASK-118, work package 312: where the unit ran,
local or a validation guest's name; the seconds of the transfer and the guest's checks before it, empty here; the
sha256 of the code copy and of its plan as they ran; the tools check the guest's helper made, empty here). Lines of 7,
8 or 10 fields (earlier lead-integrate.sh) are read as before, as units run here. lead.tsv beside it adds `queue
<seconds>` (until the integration's locks were held). The comparison with the previous passing run and the medians use
only runs whose steps ran on the same host: a guest's history never mixes with this machine's. Writes DIR/<sha>.report.json and DIR/<sha>.report.md beside the stamp and the log,
prints the summary's warning lines, and pushes `homelab_merge_gate_*{job="merge-gate",instance,result}` (no commit,
run or branch label) with job_metrics.py's push, the repository's one (JOB_METRICS_URL=off: none).

A hand run of the gate: `scripts/merge-gate.sh . HEAD | tee gate.out`, then
  merge-gate-report.py --gate-output gate.out --out DIR [--no-push]

The report never changes a result: lead-integrate.sh ignores its exit status. What it reads from a unit's output is
evidence, not a trusted measurement (a step can print gate-shaped lines); its own timings of the units and the exit
codes are the lead's, and so are the resource figures (TASK-118): the CPU time and the memory peak from the service
manager's summary (complete, for the whole unit), the throttling, the process peak and the budget from the lead's
readings of the unit's cgroup (the kernel's counters; the last reading misses at most the sampling interval before the
unit ended). A unit held back by its CPU quota in more than THROTTLE_WARN_PERCENT of its periods gets a warning: then
the budget, not the candidate, set the pace.
"""
from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import os
import re
import socket
import sys
import time
from pathlib import Path

SCHEMA = 1
# A slower step or run is reported when it is both this much slower in percent and in seconds than the previous
# passing run.
WARN_PERCENT, WARN_SECONDS = 20.0, 30.0
# A step is also reported when it took MEDIAN_FACTOR times its median over the last MEDIAN_RUNS passing runs (of other
# commits) and MEDIAN_SECONDS more, once it has at least MEDIAN_MIN of them (TASK-112): one slow previous run hides
# nothing and one fast one raises no false alarm. The alert on the pushed step times (CiGateStepSlower) uses the same
# factor over days; this line is the same signal in the report of the run itself.
MEDIAN_FACTOR, MEDIAN_SECONDS, MEDIAN_RUNS, MEDIAN_MIN = 1.5, 30.0, 10, 3
MAX_STEPS, MAX_TEXT = 500, 300
# A unit throttled by its CPU quota in more than this share of its scheduling periods (cpu.stat nr_throttled /
# nr_periods): the budget is the bottleneck (TASK-118). throttled_usec itself is summed over the CPUs the unit's
# processes waited on, so it can exceed the run's wall time: it is reported, the warning uses the periods.
THROTTLE_WARN_PERCENT = 25.0
TIMESPAN = re.compile(r"([0-9]+(?:\.[0-9]+)?)(y|month|w|d|h|min|ms|us|s)")
TIMESPAN_SECONDS = {"y": 31557600, "month": 2629800, "w": 604800, "d": 86400, "h": 3600, "min": 60, "s": 1,
                    "ms": 1e-3, "us": 1e-6}
USAGE_KEYS = {"usage_usec", "throttled_usec", "nr_periods", "nr_throttled", "pids_peak", "memory_peak", "cpus", "jobs",
              "test_jobs"}

# ok and cancel: the label is everything up to the last " (" (labels have parentheses, the details none); skip: up
# to the first (a skip reason has parentheses, the skipped steps' labels none).
STEP = re.compile(r"^merge-gate: (ok  |cancel) +(\d+)/(\d+) (.*) \((.*)\)$")
SKIP = re.compile(r"^merge-gate: (skip) +(\d+)/(\d+) (.*?) \((.*)\)$")
FAIL = re.compile(r"^merge-gate: FAIL step (\d+)/(\d+) (.*) \(exit (\d+), ([0-9.]+)s\)$")
SECONDS = re.compile(r"^([0-9]+(?:\.[0-9]+)?)s$")
CANCEL = re.compile(r"^(?:stopped after ([0-9.]+)s|not started): step (\d+) failed$")
CANDIDATE = re.compile(r"^merge-gate: candidate ([0-9a-f]{40,64}) tree ([0-9a-f]{40,64})")
TOOLS = re.compile(r"^merge-gate-steps: tools verified: (.*)$")
TIMING = re.compile(r"^merge-gate: timing steps=([0-9.]+)s summed=([0-9.]+)s jobs=(\d+) concurrent=(\d+)"
                    r"(?: memory_high=(\d+) memory_max=(\d+)| memory_events=unavailable)?$")
SKIPPED_CASE = re.compile(r"^merge-gate: skipped-case (\d+) \| ")
SKIPPED_MORE = re.compile(r"^merge-gate: skipped-more (\d+) ([1-9]\d{0,5})$")  # beyond the first 50 named
PEAK = re.compile(r"([0-9]+(?:\.[0-9]+)?)([BKMGTPE]?)")
BUDGET = re.compile(r"^merge-gate: budget cpus=(\d+) jobs=(\d+) test_jobs=(\d+) source=(\S{1,200})$")
RESULT = re.compile(r"^merge-gate: (PASS|CHECKS-PASS|CHECKS-FAIL|MAPS-STALE) ")


def text(value: str) -> str:
    return value[:MAX_TEXT]


def split_label(label: str) -> tuple[str, str]:
    workflow, sep, name = label.partition(": ")
    return (workflow, name) if sep else ("", label)


def parse_output(lines) -> dict:
    """Steps, tools, timing and the result word from one unit's (or one hand run's) output."""
    out = {"steps": [], "tools": {}, "tools_verified": False, "timing": None, "result_line": None, "sha": None,
           "tree": None, "budget": None}
    by_index: dict[int, dict] = {}
    seen: dict[int, int] = {}
    cases: dict[int, int] = {}

    def record(step: dict) -> None:
        # The gate prints one line per step; a step can print gate-shaped lines into the unit's output too. Every
        # index seen more than once is marked conflicting, and a failed or cancelled line wins over any other.
        index = step["index"]
        seen[index] = seen.get(index, 0) + 1
        rank = {"failed": 0, "cancelled": 1}
        old = by_index.get(index)
        if old is None or rank.get(step["result"], 2) < rank.get(old["result"], 2):
            by_index[index] = step
        if seen[index] > 1:
            by_index[index]["conflicting"] = True

    for line in lines:
        line = line.rstrip("\n")
        if m := CANDIDATE.match(line):
            out["sha"], out["tree"] = out["sha"] or m.group(1), out["tree"] or m.group(2)
        elif m := TOOLS.match(line):
            out["tools_verified"] = True
            for item in m.group(1).split(", "):
                name, _, version = item.partition(" ")
                if name and version and len(out["tools"]) < 20:
                    out["tools"][text(name)] = text(version)
        elif m := TIMING.match(line):
            out["timing"] = {"wall_seconds": float(m.group(1)), "summed_seconds": float(m.group(2)),
                             "jobs": int(m.group(3)), "concurrent": int(m.group(4)),
                             # memory.events of the gate's cgroup: None when the gate could not read them
                             "memory_high_events": int(m.group(5)) if m.group(5) else None,
                             "memory_max_events": int(m.group(6)) if m.group(6) else None}
        elif m := BUDGET.match(line):
            # What the gate printed (evidence; the lead's own figure is the unit's "budget"): the first line only.
            out["budget"] = out["budget"] or {"cpus": int(m.group(1)), "jobs": int(m.group(2)),
                                              "test_jobs": int(m.group(3)), "source": text(m.group(4))}
        elif m := SKIPPED_CASE.match(line):
            cases[int(m.group(1))] = cases.get(int(m.group(1)), 0) + 1
        elif m := SKIPPED_MORE.match(line):
            cases[int(m.group(1))] = cases.get(int(m.group(1)), 0) + int(m.group(2))
        elif m := RESULT.match(line):
            out["result_line"] = out["result_line"] or m.group(1)
        elif m := FAIL.match(line):
            index = int(m.group(1))
            workflow, name = split_label(m.group(3))
            record({"index": index, "workflow": text(workflow), "name": text(name), "result": "failed",
                    "exit": int(m.group(4)), "seconds": float(m.group(5))})
        elif m := STEP.match(line) or SKIP.match(line):
            word, index, label, detail = m.group(1).strip(), int(m.group(2)), m.group(4), m.group(5)
            workflow, name = split_label(label)
            step = {"index": index, "workflow": text(workflow), "name": text(name)}
            if word == "ok" and (s := SECONDS.match(detail)):
                step.update(result="ok", seconds=float(s.group(1)))
            elif word == "skip":
                step.update(result="skipped", reason=text(detail), seconds=0.0)
            elif word == "cancel" and (c := CANCEL.match(detail)):
                step.update(result="cancelled", reason=text(detail), seconds=float(c.group(1) or 0))
            else:
                continue
            record(step)
        if len(by_index) >= MAX_STEPS:
            break
    for index, n in cases.items():
        if index in by_index:
            by_index[index]["cases_skipped"] = n
    out["steps"] = [by_index[i] for i in sorted(by_index)]
    return out


def peak_bytes(value: str) -> int | None:
    """systemd's format_bytes (1024-based: 512B, 16.0K, 1.2G) as bytes; None when absent or malformed."""
    m = PEAK.fullmatch(value or "")
    if not m:
        return None
    return int(float(m.group(1)) * 1024 ** "BKMGTPE".index(m.group(2) or "B"))


def timespan_seconds(value: str) -> float | None:
    """systemd's format_timespan (`1min 2.345s`, `345ms`, `1h 2min`) as seconds; None when absent or malformed."""
    words = (value or "").split()
    if not words or len(words) > 8:
        return None
    total = 0.0
    for word in words:
        m = TIMESPAN.fullmatch(word)
        if not m:
            return None
        total += float(m.group(1)) * TIMESPAN_SECONDS[m.group(2)]
    return round(total, 6)


def usage_figures(words: str) -> dict:
    """The lead's cgroup reading of a unit (key=value words) as the report's figures; absent keys are None."""
    raw = {}
    for word in (words or "").split()[:20]:
        key, _, value = word.partition("=")
        if key in USAGE_KEYS and value.isdigit() and len(value) <= 20:
            raw[key] = int(value)
        elif key in ("cpu_max", "source") and value and len(value) <= 200:
            raw[key] = text(value)
    periods, throttled = raw.get("nr_periods"), raw.get("nr_throttled")
    share = round(throttled / periods * 100, 1) if periods and throttled is not None else None
    budget = ({k: raw[k] for k in ("cpus", "jobs", "test_jobs") if k in raw} | ({"source": raw["source"]} if "source" in raw else {}))
    return {"cpu_seconds_sampled": round(raw["usage_usec"] / 1e6, 1) if "usage_usec" in raw else None,
            "throttled_seconds": round(raw["throttled_usec"] / 1e6, 1) if "throttled_usec" in raw else None,
            "throttled_periods": throttled, "periods": periods, "throttled_percent": share,
            "pids_peak": raw.get("pids_peak"), "memory_peak_sampled_bytes": raw.get("memory_peak"),
            "cpu_max": raw.get("cpu_max"), "budget": budget or None}


def budget_warnings(units: list[dict]) -> list[str]:
    warnings = []
    for unit in units:
        share = unit.get("throttled_percent")
        if share is not None and share > THROTTLE_WARN_PERCENT:
            warnings.append(f"unit {unit['label']} ({unit['mode']}) was held back by its CPU quota in {share:.0f} % of its "
                            f"periods ({unit.get('throttled_seconds') or 0:.0f} CPU-seconds throttled; cpu.max "
                            f"{unit.get('cpu_max') or '?'}): the budget set the pace, not the candidate")
        # The lead's figure is a recomputation (main's parser on the unit's cgroup, with the lead's CPU affinity), the
        # printed one what the gate inside derived: they differ when the two see different processors or limits.
        lead, printed = unit.get("budget"), unit.get("budget_printed")
        if lead and printed and any(lead.get(k) != printed.get(k) for k in ("cpus", "jobs", "test_jobs")):
            shown = lambda b: " ".join(f"{k}={b.get(k)}" for k in ("cpus", "jobs", "test_jobs"))  # noqa: E731
            warnings.append(f"unit {unit['label']} ({unit['mode']}): the gate printed the budget {shown(printed)}, the "
                            f"lead's recomputation gives {shown(lead)}: the gate ran with what it printed")
    return warnings


def unit_result(mode: str, exit_code: int) -> str:
    if exit_code == 0:
        return "pass"
    if mode == "steps" and exit_code == 3:
        return "maps-stale"
    return "fail"


def totals(units: list[dict]) -> dict:
    counts = {"ok": 0, "failed": 0, "skipped": 0, "cancelled": 0}
    for unit in units:
        for step in unit["steps"]:
            counts[step["result"]] = counts.get(step["result"], 0) + 1
    counts["conflicting"] = sum(1 for unit in units for step in unit["steps"] if step.get("conflicting"))
    return {"units": len(units), "unit_seconds": round(sum(u["seconds"] for u in units), 1),
            "step_seconds_summed": round(sum(s["seconds"] for u in units for s in u["steps"]), 1),
            **{f"steps_{k}": v for k, v in counts.items()}}


def report_host(report: dict) -> str:
    """Where the run's main steps unit ran: local, or the validation guest's name (reports before TASK-118 part 312
    have none: local)."""
    host = report.get("host")
    return host if isinstance(host, str) and host else "local"


def main_unit(report: dict) -> dict | None:
    """The last steps unit that ran main's gate (else any steps unit), or None."""
    steps_units = [u for u in report.get("units", []) if u.get("mode") in ("steps", "local")]
    preferred = [u for u in steps_units if u.get("label") in ("main", "local")] or steps_units
    return preferred[-1] if preferred else None


def main_steps(report: dict) -> dict:
    """(workflow, name) -> seconds of the main steps unit's steps that passed."""
    unit = main_unit(report)
    return {(s["workflow"], s["name"]): s["seconds"] for s in (unit or {}).get("steps", []) if s["result"] == "ok"}


def main_cases(report: dict) -> dict:
    """(workflow, name) -> test cases that skipped themselves in that step of the main steps unit (only steps with any)."""
    unit = main_unit(report)
    return {(s["workflow"], s["name"]): s["cases_skipped"] for s in (unit or {}).get("steps", [])
            if s.get("cases_skipped")}


def previous_pass(directory: Path, current_sha: str, host: str = "local") -> dict | None:
    """The newest report in directory (by finished time) of a passing run of another commit on the same host."""
    best = None
    for path in directory.glob("*.report.json"):
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("schema") != SCHEMA or data.get("result") != "pass":
            continue
        if data.get("sha") == current_sha or not isinstance(data.get("finished"), (int, float)):
            continue
        if report_host(data) != host:
            continue
        if best is None or data["finished"] > best["finished"]:
            best = data
    return best


def recent_passes(directory: Path, current_sha: str, count: int = MEDIAN_RUNS, host: str = "local") -> list[dict]:
    """The `count` newest reports (by finished time) of passing runs of other commits on the same host."""
    found = []
    for path in directory.glob("*.report.json"):
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if (isinstance(data, dict) and data.get("schema") == SCHEMA and data.get("result") == "pass"
                and data.get("sha") != current_sha and isinstance(data.get("finished"), (int, float))
                and report_host(data) == host):
            found.append(data)
    return sorted(found, key=lambda d: d["finished"])[-count:]


def against_median(report: dict, passes: list[dict]) -> dict | None:
    """Each step that passed against its median over `passes`; a warning for one MEDIAN_FACTOR times its median and
    MEDIAN_SECONDS more. None without passes."""
    if not passes:
        return None
    history: dict = {}
    for data in passes:
        try:  # one malformed report in the window must not keep this run's report from being written
            steps = main_steps(data)
        except (KeyError, TypeError, AttributeError):
            continue
        for key, seconds in steps.items():
            history.setdefault(key, []).append(seconds)
    rows, warnings = [], []
    for key, seconds in main_steps(report).items():
        values = sorted(history.get(key, []))
        if len(values) < MEDIAN_MIN:
            continue
        middle = len(values) // 2
        median = values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2
        if median > 0 and seconds >= MEDIAN_FACTOR * median and seconds - median > MEDIAN_SECONDS:
            rows.append({"workflow": key[0], "name": key[1], "seconds": seconds, "median": round(median, 1),
                         "runs": len(values)})
            warnings.append(f"step '{key[0]}: {key[1]}' took {seconds:.0f}s, {seconds / median:.1f} times its median "
                            f"{median:.0f}s over the last {len(values)} passing runs")
    return {"runs": len(passes), "first_sha": passes[0]["sha"], "last_sha": passes[-1]["sha"], "slower": rows,
            "warnings": warnings}


def throughput_line(report: dict) -> str:
    """The gate's throughput, apart from its CPU containment (resources_line): what got done per minute of wall time."""
    timing = (main_unit(report) or {}).get("timing") or {}
    wall, summed = timing.get("wall_seconds"), timing.get("summed_seconds")
    steps = len(main_steps(report))  # of the main steps unit, as the wall time is: the totals count every unit
    if not isinstance(wall, (int, float)) or wall <= 0:
        return "not reported"
    line = f"{steps} steps ok in {wall:.0f}s of the main steps unit, {steps / wall * 60:.1f} steps per minute"
    if isinstance(summed, (int, float)):
        line += f", {summed:.0f}s summed: {summed / wall:.1f} steps at once on average"
    return line


def slower(before: float, after: float) -> bool:
    return after - before > WARN_SECONDS and before > 0 and (after - before) / before * 100 > WARN_PERCENT


def compare(report: dict, previous: dict | None) -> dict | None:
    if previous is None:
        return None
    rows, warnings = [], []
    before, after = previous["gate_seconds"], report["gate_seconds"]
    delta = after - before
    total = {"before": before, "after": after, "delta": round(delta, 1),
             "percent": round(delta / before * 100, 1) if before else None}
    if slower(before, after):
        warnings.append(f"the gate took {after:.0f}s, {delta:.0f}s ({total['percent']:.0f} %) more than "
                        f"{previous['sha'][:12]}")
    old, new = main_steps(previous), main_steps(report)
    for key in new:
        if key in old:
            d = new[key] - old[key]
            rows.append({"workflow": key[0], "name": key[1], "before": old[key], "after": new[key], "delta": round(d, 1),
                         "percent": round(d / old[key] * 100, 1) if old[key] else None})
            if slower(old[key], new[key]):
                warnings.append(f"step '{key[0]}: {key[1]}' took {new[key]:.0f}s, {d:.0f}s "
                                f"({d / old[key] * 100:.0f} %) more than {previous['sha'][:12]}")
    # Self-skipped test cases (a download that timed out under load prints SKIPPED): more than last time is a warning,
    # with the steps that grew.
    old_cases, new_cases = main_cases(previous), main_cases(report)
    cases = {"before": sum(old_cases.values()), "after": sum(new_cases.values()),
             "grew": [{"workflow": k[0], "name": k[1], "before": old_cases.get(k, 0), "after": n}
                      for k, n in new_cases.items() if n > old_cases.get(k, 0)]}
    if cases["after"] > cases["before"]:
        warnings.append(f"{cases['after']} test case(s) skipped themselves, {cases['after'] - cases['before']} more than "
                        f"{previous['sha'][:12]}: " + "; ".join(f"step '{g['workflow']}: {g['name']}' {g['before']} to "
                                                               f"{g['after']}" for g in cases["grew"]))
    return {"previous_sha": previous["sha"], "previous_finished": previous["finished"], "total": total,
            "steps": rows, "cases_skipped": cases, "warnings": warnings,
            "note": "" if previous.get("jobs") == report.get("jobs") else "the previous run used another number of jobs"}


def resources_line(report: dict) -> str:
    """The steps units' figures in one line (the lead's: the manager's CPU time, the kernel's counters)."""
    units = [u for u in report.get("units", []) if u.get("mode") == "steps"]
    if not units or all(u.get("cpu_seconds") is None and u.get("pids_peak") is None for u in units):
        return "not reported"
    cpu = [u["cpu_seconds"] for u in units if u.get("cpu_seconds") is not None]
    throttled = [u["throttled_seconds"] for u in units if u.get("throttled_seconds") is not None]
    shares = [u["throttled_percent"] for u in units if u.get("throttled_percent") is not None]
    pids = [u["pids_peak"] for u in units if u.get("pids_peak") is not None]
    budget = next((u["budget"] for u in reversed(units) if u.get("budget")), None)
    parts = [f"CPU {sum(cpu):.0f}s" if cpu else "CPU not reported",
             (f"throttled {sum(throttled):.0f} CPU-s, at most {max(shares):.0f} % of the periods" if throttled and shares
              else "throttling not read"),
             f"process peak {max(pids)}" if pids else "process peak not read"]
    if budget:
        parts.append(f"budget cpus={budget.get('cpus', '?')} jobs={budget.get('jobs', '?')} "
                     f"test_jobs={budget.get('test_jobs', '?')}")
    return ", ".join(parts)


def memory_line(report: dict) -> str:
    timing = (main_unit(report) or {}).get("timing") or {}
    high, cap = timing.get("memory_high_events"), timing.get("memory_max_events")
    if high is None:
        return "not reported"
    return (f"high {high}, max {cap}" + (" (**throttled above MemoryHigh: lower the jobs**)" if high or cap else ""))


def markdown(report: dict) -> str:
    def cell(value) -> str:
        return str(value).replace("|", "\\|").replace("`", "'")

    lines = [f"# Merge gate {report['result'].upper()} {report['sha'][:12]}", "",
             f"- commit `{report['sha']}`, tree `{report['tree']}`, base `{report['base']}`",
             f"- steps units on: {cell(report_host(report))}; queue "
             + (f"{report['queue_seconds']:.0f}s" if report.get("queue_seconds") is not None else "-")
             + (f"; transfer {report['transfer_seconds']:.0f}s" if report.get("transfer_seconds") else ""),
             f"- {report['finished_iso']}; gate {report['gate_seconds']:.0f}s in {len(report['units'])} unit(s); "
             f"integration {report['integration_seconds']:.0f}s; exit {report['exit_status']}",
             f"- tools: {', '.join(f'{k} {v}' for k, v in report['tools'].items()) or 'not verified'}",
             f"- steps: {report['totals']['steps_ok']} ok, {report['totals']['steps_failed']} failed, "
             f"{report['totals']['steps_skipped']} skipped, {report['totals']['steps_cancelled']} cancelled; "
             f"{report['totals']['step_seconds_summed']:.0f}s summed"
             + (f"; {report['totals']['steps_conflicting']} with conflicting lines (a step printed gate-shaped lines)"
                if report["totals"].get("steps_conflicting") else ""),
             "- memory peak of the steps unit: " + (f"{report['memory_peak_bytes'] / 2 ** 30:.2f} GiB (systemd)"
                                                    if report.get("memory_peak_bytes") is not None else
                                                    "not reported (systemd-run prints it from systemd 256 on)"),
             "- memory.events of the steps unit: " + memory_line(report),
             "- resources of the steps units (the lead's): " + resources_line(report),
             "- throughput: " + throughput_line(report)]
    scans = report.get("scans") or []
    if scans:
        full = [x["seconds"] for x in scans if x["kind"] == "full"]
        lines.append(f"- the lead's searches for files of the gate account: {len(scans)} in {report['scan_seconds']:.0f}s "
                     f"({len(full)} full: {', '.join(f'{x:.0f}s' for x in full) or 'none'}; {len(scans) - len(full)} of "
                     f"the units' write set); outside the units {report.get('seconds_outside_units', 0):.0f}s")
    if report.get("candidate_gate"):
        lines.append(f"- candidate gate: {cell(report['candidate_gate'])}")
    lines.append("")
    comparison = report.get("comparison")
    for warning in (comparison or {}).get("warnings", []) + (report.get("median") or {}).get("warnings", []) \
            + report.get("warnings", []):
        lines.insert(2, f"**WARNING** {cell(warning)}")

    def figure(value, form="{}") -> str:
        return "-" if value is None else form.format(value)

    lines += ["| Unit | Mode | Attempt | Result | Seconds | Steps wall / summed | Jobs | Memory peak | CPU s | "
              "Throttled CPU-s (periods) | Process peak | Budget cpus/jobs/test_jobs | Host | Transfer s |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for unit in report["units"]:
        timing = unit.get("timing") or {}
        budget = unit.get("budget") or {}
        lines.append(f"| {cell(unit['label'])} | {unit['mode']} | {unit['attempt']} | {unit['result']} | "
                     f"{unit['seconds']:.0f} | {timing.get('wall_seconds', '-')} / {timing.get('summed_seconds', '-')} | "
                     f"{timing.get('jobs', '-')} | {cell(unit.get('memory_peak') or '-')} | "
                     f"{figure(unit.get('cpu_seconds'), '{:.0f}')} | "
                     f"{figure(unit.get('throttled_seconds'), '{:.0f}')} ({figure(unit.get('throttled_percent'), '{:.0f} %')}) | "
                     f"{figure(unit.get('pids_peak'))} | "
                     + (f"{budget.get('cpus', '-')}/{budget.get('jobs', '-')}/{budget.get('test_jobs', '-')}" if budget else "-")
                     + f" | {cell(unit.get('host') or 'local')} | {figure(unit.get('transfer_seconds'), '{:.0f}')} |")
    steps = sorted(((s, u["label"]) for u in report["units"] for s in u["steps"] if s["result"] != "skipped"),
                   key=lambda pair: -pair[0]["seconds"])[:10]
    lines += ["", "## Slowest ten steps", "", "| Seconds | Result | Unit | Step |", "|---|---|---|---|"]
    lines += [f"| {s['seconds']:.1f} | {s['result']} | {cell(label)} | {cell(s['workflow'])}: {cell(s['name'])} |"
              for s, label in steps]
    failed = [s for u in report["units"] for s in u["steps"] if s["result"] in ("failed", "cancelled")]
    if failed:
        lines += ["", "## Failed and cancelled", ""]
        lines += [f"- {s['result']} {s['index']}: {cell(s['workflow'])}: {cell(s['name'])}"
                  + (f" (exit {s['exit']})" if "exit" in s else f" ({cell(s.get('reason', ''))})") for s in failed]
    lines += ["", "## Against the previous passing run", ""]
    if not comparison:
        lines.append("No earlier passing report in this directory.")
    else:
        t = comparison["total"]
        lines.append(f"Previous: `{comparison['previous_sha']}`. Gate {t['before']:.0f}s to {t['after']:.0f}s "
                     f"({t['delta']:+.0f}s" + (f", {t['percent']:+.0f} %" if t["percent"] is not None else "") + ")."
                     + (f" Note: {comparison['note']}." if comparison["note"] else ""))
        changed = sorted(comparison["steps"], key=lambda r: -abs(r["delta"]))[:10]
        if changed:
            lines += ["", "| Step | Before | After | Change |", "|---|---|---|---|"]
            lines += [f"| {cell(r['workflow'])}: {cell(r['name'])} | {r['before']:.1f} | {r['after']:.1f} | "
                      f"{r['delta']:+.1f}s" + (f" ({r['percent']:+.0f} %)" if r["percent"] is not None else "") + " |"
                      for r in changed]
    median = report.get("median")
    lines += ["", "## Against the median of the recent passing runs", ""]
    if not median:
        lines.append("No earlier passing report in this directory.")
    else:
        lines.append(f"{median['runs']} passing runs, `{median['first_sha'][:12]}` to `{median['last_sha'][:12]}`: "
                     + (f"{len(median['slower'])} step(s) took {MEDIAN_FACTOR} times their median or more."
                        if median["slower"] else "no step took {MEDIAN_FACTOR} times its median or more.".format(
                            MEDIAN_FACTOR=MEDIAN_FACTOR)))
        if median["slower"]:
            lines += ["", "| Step | Seconds | Median | Runs |", "|---|---|---|---|"]
            lines += [f"| {cell(r['workflow'])}: {cell(r['name'])} | {r['seconds']:.1f} | {r['median']:.1f} | {r['runs']} |"
                      for r in median["slower"]]
    return "\n".join(lines) + "\n"


def metrics(report: dict, instance: str) -> str:
    """One push: bounded labels only (job, instance, result), never a commit, run or branch."""
    labels = f'job="merge-gate",instance="{instance}",result="{report["result"]}"'
    return (f"homelab_merge_gate_duration_seconds{{{labels}}} {report['gate_seconds']:.1f}\n"
            f"homelab_merge_gate_steps{{{labels}}} {report['totals']['steps_ok']}\n"
            f"homelab_merge_gate_last_run_timestamp_seconds{{{labels}}} {report['finished']:.0f}\n")


def load_pusher():
    """scripts/job_metrics.py beside this file (url_from, push): VictoriaMetrics' one address and the one push."""
    path = Path(__file__).resolve().parent / "job_metrics.py"
    spec = importlib.util.spec_from_file_location("job_metrics", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_lead(path: Path) -> dict:
    """The lead's own facts beside units.tsv (lead.tsv, TASK-118 part 2; absent: an older lead, nothing recorded):
    `candidate_gate<TAB>text` (the candidate's steps unit not run, and why) and `scan<TAB>kind<TAB>when<TAB>seconds`
    (each search for files of the gate account: full, or only what a unit can write)."""
    lead = {"candidate_gate": None, "scans": [], "queue_seconds": None}
    try:
        lines = path.read_text(errors="replace").splitlines()[:1000]
    except OSError:
        return lead
    for line in lines:
        fields = line.split("\t")
        if fields[0] == "candidate_gate" and len(fields) == 2 and fields[1]:
            lead["candidate_gate"] = text(fields[1])
        elif fields[0] == "queue" and len(fields) == 2 and re.fullmatch(r"\d{1,7}(\.\d)?", fields[1]):
            lead["queue_seconds"] = float(fields[1])
        elif fields[0] == "scan" and len(fields) == 4 and fields[1] in ("full", "write-set") \
                and re.fullmatch(r"\d{1,7}(\.\d)?", fields[3]):
            lead["scans"].append({"kind": fields[1], "when": text(fields[2]), "seconds": float(fields[3])})
    return lead


def read_units(path: Path) -> list[dict]:
    units = []
    for line in path.read_text().splitlines():
        fields = line.split("\t")
        if len(fields) not in (7, 8, 10, 15):
            continue
        label, mode, attempt, exit_code, start, end, output = fields[:7]
        peak = fields[7] if len(fields) >= 8 else ""
        cpu_time, usage = (fields[8], fields[9]) if len(fields) >= 10 else ("", "")
        host, transfer, code_sha, plan_sha, tools_check = fields[10:15] if len(fields) == 15 else ("local", "", "", "", "")
        try:
            lines = Path(output).read_text(errors="replace").splitlines()
        except OSError:
            lines = []
        parsed = parse_output(lines)
        units.append({"label": text(label), "mode": text(mode), "attempt": int(attempt), "exit": int(exit_code),
                      "result": unit_result(mode, int(exit_code)), "seconds": round((int(end) - int(start)) / 1e6, 1),
                      "start": int(start) / 1e6, "end": int(end) / 1e6, "steps": parsed["steps"],
                      "timing": parsed["timing"], "tools": parsed["tools"], "tools_verified": parsed["tools_verified"],
                      "result_line": parsed["result_line"], "memory_peak": text(peak) or None,
                      "memory_peak_bytes": peak_bytes(peak), "cpu_seconds": timespan_seconds(cpu_time),
                      **usage_figures(usage), "budget_printed": parsed["budget"],
                      "host": text(host) or "local",
                      "transfer_seconds": float(transfer) if re.fullmatch(r"\d{1,7}(\.\d)?", transfer) else None,
                      "code_sha256": code_sha if re.fullmatch(r"[0-9a-f]{64}", code_sha) else None,
                      "plan_sha256": plan_sha if re.fullmatch(r"[0-9a-f]{64}", plan_sha) else None,
                      "tools_check": text(tools_check) or None})
    return units


def build(units, sha, tree, base, result, exit_status, started, finished, log, lead=None) -> dict:
    lead = lead or {}
    tools = {}
    for unit in units:
        tools.update(unit.pop("tools"))
    gate_seconds = round(max((u["end"] for u in units), default=finished) - min((u["start"] for u in units),
                                                                                    default=finished), 1)
    return {"schema": SCHEMA, "kind": "merge-gate", "sha": sha, "tree": tree, "base": base, "result": result,
            "exit_status": exit_status, "started": started, "finished": finished,
            "finished_iso": datetime.datetime.fromtimestamp(finished, datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "gate_seconds": gate_seconds, "integration_seconds": round(finished - started, 1),
            "jobs": [u["timing"]["jobs"] for u in units if u.get("timing")], "tools": tools,
            "tools_verified": any(u["tools_verified"] for u in units), "log": log, "units": units,
            # The steps units' highest peak as the service manager measured it (None: no unit reported one).
            "memory_peak_bytes": max((u["memory_peak_bytes"] for u in units if u.get("mode") == "steps"
                                      and u.get("memory_peak_bytes") is not None), default=None),
            "totals": totals(units),
            # The lead's (TASK-118): the steps units' CPU time (the manager's), their throttling and process peak
            # (the kernel's counters, last reading), and a warning per unit its CPU quota held back.
            "cpu_seconds": round(sum(u["cpu_seconds"] for u in units if u.get("mode") == "steps"
                                     and u.get("cpu_seconds") is not None), 1)
            if any(u.get("cpu_seconds") is not None for u in units if u.get("mode") == "steps") else None,
            "pids_peak": max((u["pids_peak"] for u in units if u.get("pids_peak") is not None), default=None),
            "warnings": budget_warnings(units),
            # The lead's: the candidate's steps unit not run because its executor is main's (None: run, or no gate change).
            "candidate_gate": lead.get("candidate_gate"),
            # The lead's overhead (TASK-118 part 2): its searches for files of the gate account, and the integration's
            # time outside the units (the searches, the plan, the code copies, the merge, the report's start).
            "scans": lead.get("scans", []),
            "scan_seconds": round(sum(x["seconds"] for x in lead.get("scans", [])), 1),
            "seconds_outside_units": round(finished - started - sum(u["seconds"] for u in units), 1),
            # Where the steps units ran (TASK-118, work package 312): the comparison and the medians are keyed by it.
            "host": next((u.get("host") or "local" for u in reversed(units) if u.get("mode") == "steps"), "local"),
            "queue_seconds": lead.get("queue_seconds"),
            "transfer_seconds": round(sum(u["transfer_seconds"] for u in units if u.get("transfer_seconds")), 1)
            if any(u.get("transfer_seconds") for u in units) else None,
            "trust": "steps, tools and timing lines come from the units' output (evidence); unit times, exit codes and "
                     "the resource figures are the lead's (systemd-run's summary, the unit's cgroup read while it ran)"}


def write(report: dict, directory: Path, push: bool) -> int:
    report["comparison"] = compare(report, previous_pass(directory, report["sha"], report_host(report)))
    report["median"] = against_median(report, recent_passes(directory, report["sha"], host=report_host(report)))
    directory.mkdir(parents=True, exist_ok=True)
    stem = directory / f"{report['sha']}.report"
    for suffix, content in ((".json", json.dumps(report, indent=1, sort_keys=True) + "\n"), (".md", markdown(report))):
        tmp = stem.with_name(stem.name + suffix + ".tmp")
        tmp.write_text(content)
        os.replace(tmp, stem.with_name(stem.name + suffix))
    print(f"merge-gate-report: {stem}.json and .md: {report['result']}, gate {report['gate_seconds']:.0f}s, "
          f"{report['totals']['steps_ok']} steps ok")
    for warning in (report["comparison"] or {}).get("warnings", []) + (report["median"] or {}).get("warnings", []) \
            + report.get("warnings", []):
        print(f"merge-gate-report: WARNING {warning}")
    if push:
        try:
            pusher = load_pusher()
            url = pusher.url_from("JOB_METRICS_URL")  # None: off
            if url is not None:
                pusher.push(metrics(report, socket.gethostname().split(".")[0]), url)
                print(f"merge-gate-report: pushed the run's metrics to {url}")
        except Exception as error:  # noqa: BLE001 (whatever the push raises, a malformed URL too, the report stands)
            print(f"merge-gate-report: metric push failed ({type(error).__name__}: {error}); the report stands",
                  file=sys.stderr)
            return 1
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--units", type=Path)
    parser.add_argument("--stamps", type=Path)
    parser.add_argument("--sha", default="")
    parser.add_argument("--tree", default="")
    parser.add_argument("--base", default="none")
    parser.add_argument("--result", choices=("pass", "fail"))
    parser.add_argument("--exit", type=int, default=0)
    parser.add_argument("--started", type=int, help="microseconds since the epoch")
    parser.add_argument("--finished", type=int)
    parser.add_argument("--log", default="")
    parser.add_argument("--gate-output", type=Path, help="a hand run's output (scripts/merge-gate.sh . HEAD)")
    parser.add_argument("--out", type=Path, help="with --gate-output: the directory for the report")
    parser.add_argument("--no-push", action="store_true")
    args = parser.parse_args(argv)
    if args.gate_output:
        if not args.out:
            parser.error("--gate-output needs --out")
        lines = args.gate_output.read_text(errors="replace").splitlines()
        parsed = parse_output(lines)
        result = "pass" if parsed["result_line"] == "PASS" else "fail"
        now = time.time()
        wall = (parsed["timing"] or {}).get("wall_seconds", 0.0)
        unit = {"label": "local", "mode": "local", "attempt": 1, "exit": 0 if result == "pass" else 1,
                "result": result, "seconds": wall, "start": now - wall, "end": now, "steps": parsed["steps"],
                "timing": parsed["timing"], "tools": parsed["tools"], "tools_verified": parsed["tools_verified"],
                "result_line": parsed["result_line"], "memory_peak": None, "memory_peak_bytes": None,
                # A hand run has no lead: its budget is the one the gate printed.
                "budget": parsed["budget"], "budget_printed": parsed["budget"]}
        report = build([unit], parsed["sha"] or "unknown", parsed["tree"] or "unknown", "none", result,
                       unit["exit"], now - wall, now, str(args.gate_output))
        return write(report, args.out, not args.no_push)
    for name in ("units", "stamps", "result", "started", "finished"):
        if getattr(args, name) is None:
            parser.error(f"--{name} is required")
    if not re.fullmatch(r"[0-9a-f]{40,64}", args.sha):
        parser.error("--sha must be a commit id")
    units = read_units(args.units)
    report = build(units, args.sha, args.tree, args.base, args.result, args.exit, args.started / 1e6,
                   args.finished / 1e6, args.log, read_lead(args.units.with_name("lead.tsv")))
    return write(report, args.stamps, not args.no_push)


if __name__ == "__main__":
    sys.exit(main())
