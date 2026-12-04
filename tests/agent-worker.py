"""Offline: the agent worker identity cannot reach the lead's credentials by construction (TASK-048).

Checks the agent_worker role, its playbooks and the lead-side helper without touching any host.
"""
import os
from pathlib import Path
import re
import subprocess
import tempfile

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ansible/roles/agent_worker"


def tasks_by_module(tasks, module):
    return [t for t in tasks if module in t]


def main():
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    user = defaults["agent_worker_user"]
    assert user != defaults["agent_worker_lead"]
    for group in ("sudo", "adm", "docker", "lxd", "libvirt", "kvm", "disk", "shadow"):
        assert group in defaults["agent_worker_forbidden_groups"], group
    tools = defaults["agent_worker_mise_tools"]
    assert "claude" in tools
    assert not any("phase" in t or "infisical" in t for t in tools), "no secret-store CLI for the worker"

    users = [t["ansible.builtin.user"] for t in tasks_by_module(tasks, "ansible.builtin.user")]
    worker = next(u for u in users if u["name"] == "{{ agent_worker_user }}")
    assert worker["append"] is False and worker["groups"] == ["{{ agent_worker_group }}"]
    assert worker["password"] == "!" and worker["password_lock"] is True
    lead = next(u for u in users if u["name"] == "{{ agent_worker_lead }}")
    assert lead["append"] is True and lead["groups"] == ["{{ agent_worker_group }}"]

    files = {t["ansible.builtin.file"]["path"]: t["ansible.builtin.file"] for t in tasks_by_module(tasks, "ansible.builtin.file")
             if "path" in t["ansible.builtin.file"]}
    assert files["/home/{{ agent_worker_user }}"]["mode"] == "0700"
    area = files["{{ agent_worker_root }}"]
    assert area["mode"] == "3770" and area["owner"] == "root" and area["group"] == "{{ agent_worker_group }}"
    # The gate account (tasks/merge_gate.yml) is not the worker and not in its group; tests/merge-gate.py checks it.
    assert defaults["agent_gate_user"] != user and defaults["agent_gate_root"] != defaults["agent_worker_root"]

    asserts = " ".join(str(t["ansible.builtin.assert"]["that"]) for t in tasks_by_module(tasks, "ansible.builtin.assert"))
    for needle in ("roth", "xoth", "intersect(agent_worker_forbidden_groups)", "is not allowed to run sudo"):
        assert needle in asserts, needle
    text = (ROLE / "tasks/main.yml").read_text()
    assert "sudoers" not in text and "NOPASSWD" not in text, "the role never grants sudo"
    settings = next(t["ansible.builtin.copy"] for t in tasks_by_module(tasks, "ansible.builtin.copy")
                    if t["ansible.builtin.copy"].get("dest", "").endswith("/.claude/settings.json"))
    assert settings["mode"] == "0600" and settings["src"] == "{{ agent_worker_claude_settings }}"
    assert defaults["agent_worker_claude_settings"].endswith(".claude/worker-settings.json")

    # Both playbooks apply the role; the full workstation run keeps it.
    own = yaml.safe_load((ROOT / "ansible/playbooks/configure-agent-worker.yml").read_text())
    assert own[0]["hosts"] == "mgmt_control" and own[0]["roles"] == ["agent_worker"]
    assert "name: agent_worker" in (ROOT / "ansible/playbooks/configure-mgmt-control.yml").read_text()

    # Helper: acts as the worker only through sudo -u, removes the clone's origin, probes the credential paths.
    helper = (ROOT / "scripts/agent-worker.sh").read_text()
    subprocess.run(["bash", "-n", str(ROOT / "scripts/agent-worker.sh")], check=True)
    assert 'sudo -n -u "$WORKER" -H bash -lc' in helper
    assert "remote remove origin" in helper and "--no-hardlinks" in helper
    for path in (".ssh/id_ed25519", ".git-credentials", ".kube/config", ".phase", ".infisical",
                 ".claude/.credentials.json", "homelab-iac/.local", "terraform.tfstate"):
        assert path in helper, path
    for check in ("docker.sock", "sudo -n true", "/proc/", "/run/user/", "BatchMode=yes"):
        assert check in helper, check
    assert "--dangerously-skip-permissions" not in helper and "bypassPermissions" not in helper

    # The lead's git in a worker clone: every call overrides what the clone's config could make it run, and `configs`
    # (also part of the probe) reports a clone whose config sets an executable option at all.
    lead_git = re.compile(r"(?:^|[\s(;|&$])git (?!config --no-includes --file)")
    for line in helper.splitlines():
        code = line.split("#", 1)[0]
        worker_side = code.lstrip().startswith(("if as_worker", "as_worker", "deny "))  # runs as the worker
        assert worker_side or not lead_git.search(code) or "lead_git()" in code, f"a bare git call: {line.strip()}"
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "AGENT_WORKER_ROOT": tmp, "AGENT_WORKER_REEXEC": "1", "GIT_CONFIG_NOSYSTEM": "1"}
        for name in ("clean", "hooked"):
            subprocess.run(["git", "init", "-q", f"{tmp}/{name}"], check=True, env=env)
        configs = lambda: subprocess.run([str(ROOT / "scripts/agent-worker.sh"), "configs"], env=env,  # noqa: E731
                                         capture_output=True, text=True)
        assert configs().returncode == 0
        for key, value in (("core.fsmonitor", "touch /tmp/owned"), ("core.hooksPath", "/tmp"), ("core.pager", "sh"),
                           ("filter.x.clean", "sh"), ("diff.x.command", "sh"), ("credential.helper", "!sh"),
                           ("include.path", "/tmp/x"), ("includeIf.gitdir:/.path", "/tmp/x"),
                           ("uploadpack.packObjectsHook", "sh"), ("core.sshCommand", "sh")):
            subprocess.run(["git", "-C", f"{tmp}/hooked", "config", key, value], check=True, env=env)
            result = configs()
            assert result.returncode != 0 and "hooked/.git/config sets an executable option" in result.stdout, (key, result)
            assert "clean/" not in result.stdout
            subprocess.run(["git", "-C", f"{tmp}/hooked", "config", "--unset", key], check=True, env=env)
        assert configs().returncode == 0

    # Make: configure is approval-gated; the probe is a separate target.
    make = (ROOT / "Makefile").read_text()
    assert 'test "$(AGENT_WORKER_CONFIGURE_APPROVED)" = yes' in make
    assert "agent-worker-probe:\n\tscripts/agent-worker.sh probe" in make
    print("agent-worker: ok")


if __name__ == "__main__":
    main()
