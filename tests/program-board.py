"""Offline: program blocks on tasks are validated, the board lists open delegated work, the worker profile denies credentials."""
import importlib.util
import json
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("program_board", ROOT / "scripts/program-board.py")
pb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pb)


def task(tid, status, program=None):
    meta = {"id": tid, "type": "task", "status": status}
    if program is not None:
        meta["program"] = program
    import yaml
    return "---\n" + yaml.safe_dump(meta, sort_keys=False) + "---\n\n# " + tid + "\n"


def main():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "tasks").mkdir()
        good = {"repo": "homelab-iac", "stage": "implementation", "agent": "sdk-tofu",
                "workspace": ".claude/worktrees/task-900", "branch": "task/TASK-900", "pr": "",
                "ci": "pending", "artifacts": [], "blockers": ["needs registry"], "authorization": "none",
                "workstream": "Automation SDK"}
        files = {
            "TASK-900-a.md": task("TASK-900", "in-progress", good),
            "TASK-901-b.md": task("TASK-901", "completed", {"repo": "homelab-iac", "stage": "done"}),
            "TASK-902-c.md": task("TASK-902", "planned"),
        }
        for name, text in files.items():
            (root / "tasks" / name).write_text(text)
        tasks = pb.load(root)
        assert [t["id"] for t in tasks] == ["TASK-900", "TASK-901", "TASK-902"]
        assert all(pb.problems(t) == [] for t in tasks), [pb.problems(t) for t in tasks]
        out = pb.board(tasks, show_all=False)
        assert "TASK-900" in out and "sdk-tofu" in out and "Automation SDK" in out and "TASK-901" not in out and "TASK-902" not in out
        assert "TASK-901" in pb.board(tasks, show_all=True)
        assert pb.main(["--check", "--root", d]) == 0

        bad = [
            ({"stage": "implementation"}, "program.repo is required"),
            ({"repo": "x", "stage": "merged"}, "not in"),
            ({"repo": "x", "ci": "green"}, "program.ci"),
            ({"repo": "x", "ci": ""}, "program.ci"),
            ({"repo": "x", "ci": None}, "program.ci"),
            ({"repo": "x", "blockers": "one"}, "must be a list"),
            ({"repo": "x", "agent": "worker-1"}, "needs program.workspace"),
            ({"repo": "x", "owner": "me"}, "unknown program key"),
            ({"repo": "x", "workstream": "automation-sdk"}, "program.workstream"),
            ({"repo": "x", "workstream": None}, "program.workstream"),
            ({"repo": "x", "workstream": ["Experiments"]}, "program.workstream"),
            ({"repo": "x", "workstream": "SDK"}, "program.workstream"),
        ]
        for program, expected in bad:
            found = pb.problems({"id": "TASK-999", "status": "in-progress", "program": program})
            assert any(expected in e for e in found), (program, found)
        for name in pb.WORKSTREAMS:
            assert pb.problems({"id": "T", "status": "planned", "program": {"repo": "x", "workstream": name}}) == [], name
        assert len(pb.WORKSTREAMS) == 8 and "Security and Recovery" in pb.WORKSTREAMS
        assert pb.problems({"id": "T", "status": "planned", "program": {"repo": "x", "agent": "none"}}) == []
        # A string added to a list field character by character (twelve records until 2026-12-07) is refused,
        # with or without a program block; ordinary entries and short identifiers are not.
        assert any("evidence holds 10 one-character items" in e for e in pb.problems({"id": "T", "evidence": list("2026-12: x")}))
        assert any("program.blockers holds 5" in e for e in pb.problems(
            {"id": "T", "status": "planned", "program": {"repo": "x", "blockers": list("abcde")}}))
        assert pb.problems({"id": "T", "evidence": ["2026-12-05: checked", "ok"], "depends_on": ["TASK-001"]}) == []
        assert pb.problems({"id": "T", "status": "completed", "program": {"repo": "x", "stage": "ci"}})
        assert pb.problems({"id": "T", "status": "in-progress", "program": {"repo": "x", "stage": "done"}})
        (root / "tasks" / "TASK-903-d.md").write_text(task("TASK-903", "in-progress", {"stage": "review"}))
        assert pb.main(["--check", "--root", d]) == 1

    # The real backlog stays valid.
    assert pb.main(["--check", "--root", str(ROOT)]) == 0

    # Worker profile: credentials and live operations are denied, nothing is allowed.
    worker = json.loads((ROOT / ".claude/worker-settings.json").read_text())
    deny = worker["permissions"]["deny"]
    assert "allow" not in worker["permissions"]
    for rule in ("Agent", "Workflow", "Read(~/.ssh/**)", "Read(~/.kube/**)", "Read(~/.phase/**)", "Read(~/.git-credentials)",
                 "Bash(*secrets.py*)", "Bash(git push*)", "Bash(make *-apply*)", "Bash(make *-configure*)",
                 "Bash(tofu apply*)", "Bash(ssh *)", "Bash(kubectl *)"):
        assert rule in deny, rule
    settings = json.loads((ROOT / ".claude/settings.json").read_text())
    assert settings["env"]["CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS"] == "4"
    assert settings["env"]["CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH"] == "1"
    assert settings["worktree"]["baseRef"] == "head"
    assert "bypassPermissions" not in json.dumps(settings) + json.dumps(worker)
    print("program-board: ok")


if __name__ == "__main__":
    main()
