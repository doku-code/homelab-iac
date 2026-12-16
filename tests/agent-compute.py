#!/usr/bin/env python3
"""agent-compute-01, the headless orchestration VM (work package #595, docs/guides/agent-compute.md), offline: no host,
no key, no credential. `make agent-compute-check` runs it after the root's mocked `tofu test` and the playbook's syntax
check.

It checks what the root's own tests cannot:
- one allocation, the same in the root, its example and the Make targets (VM 300 at .30 on pve-compute, a proposal
  until the lead confirms it), and no other current root that admits it;
- the layout file is the operator's (#595, 2026-12-15): plain YAML, no reviews or briefs folders, its environment
  agrees with its paths; scratch is per account below a root-owned parent, the shared caches are only those whose tool
  checks a lock file (pip's is not shared), and the rendered profile script and user-unit environment carry them;
- the playbook loads the layout and gives the agent_worker role this host's paths and budget; the role reuses that
  role (never a copy), reads no secret, keeps SSH key-only and the firewall closed but for SSH;
- the scripts that knew one path read the layout's variable (LEAD_WORKTREES_ROOT, AGENT_WORKER_ROOT, MERGE_GATE_ROOT);
- the integrations: NetBox, monitoring, backup, Renovate, OS patching, CI, no Homepage card;
- the Make targets' guards refuse without their approvals, and the plan always runs the memory preflight.
"""
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ansible/roles/agent_compute"
STACK = ROOT / "terraform/stacks/agent-compute"
PLAYBOOK = ROOT / "ansible/playbooks/configure-agent-compute.yml"
NAME, VMID, ADDRESS, NODE, LEAD, WORKER = "agent-compute-01", 300, "192.168.0.30", "pve-compute", "ubuntu", "claude-worker"


def load(path):
    return yaml.safe_load((ROOT / path).read_text())


def layout():
    return load("ansible/vars/agent-layout.yml")


def test_one_allocation():
    variables = (STACK / "variables.tf").read_text()
    assert f"var.vm_id == {VMID}" in variables and f'var.ipv4 == "{ADDRESS}/24"' in variables
    assert f'var.node == "{NODE}"' in variables and f'var.name == "{NAME}"' in variables
    assert "PROPOSAL for the lead" in variables, "the allocation stays marked as a proposal until the lead confirms it"
    block = variables.split('variable "available_mib" {', 1)[1].split("\n}\n", 1)[0]
    assert not re.search(r"^\s*default\s*=", block, re.M), "available_mib must stay without a default"
    assert "var.memory_mib + var.host_reserve_mib <= var.available_mib" in variables
    # No other current root admits the slot (pve-core-tfstate is the legacy root the Make guards hold).
    for path in sorted((ROOT / "terraform/stacks").glob("*/variables.tf")):
        if path.parent.name in {"agent-compute", "pve-core-tfstate"}:
            continue
        text = path.read_text()
        assert f'"{ADDRESS}/24"' not in text and not re.search(rf"vm_id\s*==\s*{VMID}\b", text), path
    example = (STACK / "terraform.tfvars.example").read_text()
    assert "PROPOSAL" in example and "available_mib =" not in example


def test_layout_file():
    data = layout()
    paths, env, accounts = data["agent_layout"], data["agent_layout_environment"], data["agent_layout"]["accounts"]
    assert accounts == {"lead": LEAD, "worker": WORKER, "gate": "claude-gate", "work_group": "agent-work"}
    root = paths["agents_root"]
    for key in ("workers", "worktrees", "scratch", "cache"):
        assert paths[key] == f"{root}/{key}", key
    # The operator's layout: a brief is the work package's description, findings are its comments.
    assert not {"reviews", "briefs"} & set(paths) and not any("REVIEWS" in n or "BRIEFS" in n for n in env)
    assert paths["repos"] == f"/home/{LEAD}/repos" and paths["workspace"] == f"/home/{LEAD}/workspace"
    # The environment repeats the paths literally (no Jinja for a reader) and agrees with them.
    for name, value in env.items():
        assert "{{" not in value, name
    assert env["AGENT_WORKER_ROOT"] == paths["workers"] and env["MERGE_GATE_ROOT"] == paths["merge_gate"]
    assert env["LEAD_WORKTREES_ROOT"] == paths["worktrees"] and env["DOKULAB_AGENTS_ROOT"] == root
    assert env["CLAUDE_CODE_TMPDIR"] == paths["scratch"]
    # Shared caches only where the tool checks what it takes against the repository's lock file; pip's would hand the
    # lead's .venv a wheel the worker planted (the requirements carry no hashes).
    shared = {name for name, value in env.items() if value.startswith(paths["cache"])}
    assert shared == {"TF_PLUGIN_CACHE_DIR", "npm_config_cache"} and "PIP_CACHE_DIR" not in env, shared
    assert "--hash" not in (ROOT / "requirements-controller.txt").read_text(), "pip's cache could be shared now"
    tasks = yaml.safe_load((ROLE / "tasks/worker_layout.yml").read_text())
    caches = next(t for t in tasks if t["name"] == "Create the shared caches")["ansible.builtin.file"]
    assert caches["mode"] == "2770" and caches["owner"] == "root"
    # Each account's scratch: claude-<uid>, its own, 0700, below a parent neither account can write.
    dirs = yaml.safe_load((ROLE / "tasks/account_dirs.yml").read_text())[1]["ansible.builtin.file"]
    assert dirs["path"].endswith("/claude-{{ ansible_facts.getent_passwd[agent_compute_account][1] }}")
    assert dirs["mode"] == "0700"
    layout_tasks = yaml.safe_load((ROLE / "tasks/layout.yml").read_text())
    parent = next(t for t in layout_tasks if t["name"] == "Create the agents tree and the scratch's parent")
    assert parent["ansible.builtin.file"]["owner"] == "root" and parent["ansible.builtin.file"]["mode"] == "0755"
    # The gate's paths stay those of the agent_worker role.
    defaults = load("ansible/roles/agent_worker/defaults/main.yml")
    assert paths["merge_gate"] == defaults["agent_gate_root"] and paths["review_repository"] == defaults["agent_review_root"]


def render(template, **values):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    env.filters["quote"] = shlex.quote
    return env.from_string(template).render(**values)


def sourced(script, account):
    """The environment a login shell of `account` gets from the rendered profile script."""
    program = f"id() {{ echo {shlex.quote(account)}; }}\n{script}\nenv\n"
    out = subprocess.run(["bash", "--noprofile", "--norc", "-c", program], capture_output=True, text=True, check=True,
                         env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")}).stdout
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def test_rendered_environment():
    data = layout()
    script = render((ROLE / "templates/dokulab-layout.sh.j2").read_text(), **data)
    subprocess.run(["bash", "-n"], input=script, text=True, check=True)
    for account in (LEAD, WORKER, "someone"):
        seen = sourced(script, account)
        assert seen["CLAUDE_CODE_TMPDIR"] == "/srv/agents/scratch", account
        assert seen["TF_PLUGIN_CACHE_DIR"] == "/srv/agents/cache/tofu-plugins", account
        assert seen["AGENT_WORKER_ROOT"] == "/srv/agents/workers" and seen["LEAD_WORKTREES_ROOT"] == "/srv/agents/worktrees"
    tasks = yaml.safe_load((ROLE / "tasks/account_environment.yml").read_text())
    content = tasks[1]["ansible.builtin.copy"]["content"]
    conf = render(content, agent_layout_environment=data["agent_layout_environment"], agent_compute_account=WORKER)
    assert "\nCLAUDE_CODE_TMPDIR=/srv/agents/scratch\n" in conf and "PIP_CACHE_DIR" not in conf


def test_playbook_and_role():
    play = yaml.safe_load(PLAYBOOK.read_text())[0]
    assert play["hosts"] == "agent_compute" and play["vars_files"] == ["../vars/agent-layout.yml"]
    assert [r["role"] for r in play["roles"]] == ["doku.infra.headless_baseline", "agent_compute", "agent_worker"], "the worker role is reused, not copied"
    v = play["vars"]
    assert v["agent_worker_root"] == "{{ agent_layout.workers }}" and v["agent_worker_lead"] == "{{ agent_layout.accounts.lead }}"
    assert v["agent_gate_root"] == "{{ agent_layout.merge_gate }}"
    # #583 section 10: on 8 GiB the workers are reclaimed above about 4 GiB.
    assert v["agent_worker_slice_memory_high"] == "4G" and v["agent_worker_slice_cpu_quota"] <= 1600
    assert play["post_tasks"][0]["ansible.builtin.include_role"] == {"name": "agent_compute", "tasks_from": "worker_layout.yml"}
    role_text = "\n".join(p.read_text() for p in sorted(ROLE.rglob("*")) if p.is_file())
    for word in ("secrets.py", "password:", "ansible.builtin.env", "token", "no_log"):
        assert word not in role_text, f"the role handles no secret ({word})"
    assert not list(ROLE.glob("tasks/merge_gate*.yml")), "the gate's tasks stay the agent_worker role's"
    base = (ROLE / "tasks/base.yml").read_text()
    for line in ("PasswordAuthentication no", "KbdInteractiveAuthentication no", "PermitRootLogin no",
                 "AuthenticationMethods publickey"):
        assert line in base
    ufw = [t["community.general.ufw"] for t in yaml.safe_load(base) if "community.general.ufw" in t]
    assert [a["port"] for a in ufw if a.get("rule") == "allow"] == ["22"], "only SSH is open"
    assert ufw[-1] == {"state": "enabled", "default": "deny", "direction": "incoming"}, "rules come before enabling"
    defaults = load("ansible/roles/agent_compute/defaults/main.yml")
    assert defaults["agent_compute_authorized_keys"] == ["doku-lab-admin.pub", "mgmt-control-01.pub"]
    for key in defaults["agent_compute_authorized_keys"]:
        assert (ROOT / "keys" / key).read_text().startswith("ssh-ed25519 "), key
    for tool in ("tmux", "git-lfs", "docker.io", "docker-compose-v2", "rsync"):
        assert tool in defaults["agent_compute_apt"], tool
    for desktop in ("ubuntu-desktop-minimal", "gnome-remote-desktop", "flatpak", "xrdp"):
        assert desktop not in defaults["agent_compute_apt"], desktop
    assert defaults["agent_compute_mise_tools"]["claude"] == "latest"
    admin = load("ansible/roles/admin_workstation/defaults/main.yml")
    assert defaults["agent_compute_mise_signing_sha256"] == admin["admin_workstation_mise_signing_sha256"]
    for tool, version in admin["admin_workstation_mise_tools"].items():
        assert defaults["agent_compute_mise_tools"].get(tool) == version, f"{tool}: the lead keeps the workstation's tools"
    mgmt = (PLAYBOOK.parent / "configure-mgmt-control.yml").read_text()
    assert f'opentofu_version: "{defaults["agent_compute_opentofu_version"]}"' in mgmt
    assert f'sops_version: "{defaults["agent_compute_sops_version"]}"' in mgmt
    assert "enable-linger" in (ROLE / "tasks/layout.yml").read_text(), "the lead's timers run without a login"


def test_scripts_read_the_layout():
    for name in ("lead-integrate.sh", "lead-cleanup.sh"):
        text = (ROOT / "scripts" / name).read_text()
        assert "integrate_root=${LEAD_WORKTREES_ROOT:+$LEAD_WORKTREES_ROOT/${repo##*/}}\n" in text, name
        # .local/integrate stays the fallback only: no other line builds a path from it.
        assert text.count("$repo/.local/integrate") == 1 and "integrate_root=${integrate_root:-$repo/.local/integrate}" in text, \
            f"{name}: the integration worktrees' path is derived in one place"
    # The derivation, run: the layout's root per repository, else the checkout's .local/integrate.
    integrate = (ROOT / "scripts/lead-integrate.sh").read_text()
    derive = "\n".join(line for line in integrate.splitlines() if line.startswith("integrate_root="))
    for value, expected in (("/srv/agents/worktrees", "/srv/agents/worktrees/homelab-iac"),
                            ("", "/home/ubuntu/repos/homelab-iac/.local/integrate")):
        out = subprocess.run(["bash", "-c", f'repo=/home/ubuntu/repos/homelab-iac\n{derive}\nprintf %s "$integrate_root"'],
                             env={"PATH": "/usr/bin:/bin", "LEAD_WORKTREES_ROOT": value}, capture_output=True, text=True, check=True)
        assert out.stdout == expected, (value, out.stdout)
    assert "${AGENT_WORKER_ROOT:-/srv/agent-work}" in (ROOT / "scripts/agent-worker.sh").read_text()
    assert '"-/srv/agents"' in (ROOT / "scripts/merge-gate-steps.py").read_text(), \
        "the gate's steps unit cannot reach the agents tree"


def test_integrations():
    inventory = load("services/netbox/inventory.yaml")
    roots = {r["root"]: r for r in inventory["iac_roots"]}
    assert roots["agent-compute"]["group"] == "agent_compute" and roots["agent-compute"].get("unapplied") is True
    assert any(r.get("start") == ADDRESS and r.get("end") == ADDRESS and r.get("role") == "agent-compute"
               for r in inventory["ranges"])
    agents = yaml.safe_load((ROOT / "ansible/playbooks/configure-observability-agents.yml").read_text())
    assert any("agent_compute" in play["hosts"].split(":") for play in agents)
    # The backup job's line is added once the VM exists (a job naming a missing guest fails every night): the runbook
    # gives the line, the coverage matrix the row; the job file has no line for it yet.
    guide = (ROOT / "docs/guides/agent-compute.md").read_text()
    line = f"- {{vmid: {VMID}, name: {NAME}, node: {NODE}, kind: qemu, gib: 96,"
    assert line in guide and "pbs-recovery-daily" in guide
    assert "`agent-compute`" in (ROOT / "docs/architecture/backup-and-recovery.md").read_text()
    assert "terraform/stacks/agent-compute/**" in (ROOT / "renovate.json").read_text()
    assert "terraform/stacks/agent-compute/*.tf" in (ROOT / "services/renovate/coverage.yaml").read_text()
    assert NAME not in (ROOT / "services/homepage/config/services.yaml").read_text(), \
        "no Homepage card without the operator's approval (NO_CARD)"
    assert "agent-compute" in (ROOT / "tests/service-integration.py").read_text()
    assert "agent_compute" in (ROOT / "services/os-patching/inventory.yaml").read_text()
    assert "run: make agent-compute-check" in (ROOT / ".forgejo/workflows/validate.yml").read_text()


def make(*args):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AGENT_COMPUTE_", "MGMT_", "INFISICAL_", "PROXMOX_"))}
    return subprocess.run(["make", "--no-print-directory", *args], cwd=ROOT, capture_output=True, text=True, env=env)


def test_make_guards():
    makefile = (ROOT / "Makefile").read_text()
    plan = makefile.split("\nagent-compute-plan:")[1].split("\n\n")[0]
    assert "-var available_mib=$(AGENT_COMPUTE_AVAILABLE_MIB) -var memory_mib=$(AGENT_COMPUTE_MEMORY_MIB)" in plan
    preflight = [line for line in plan.splitlines() if "ci-runner-pool-preflight.py" in line]
    assert len(preflight) == 1 and '--exclude-stopped "$(AGENT_COMPUTE_EXCLUDE_STOPPED)")' in preflight[0]
    assert plan.index("ci-runner-pool-preflight.py") < plan.index("shasum -a 256"), "no checksum for a refused plan"
    assert "NETBOX_ALLOCATION,agent-compute" in plan
    assert re.search(r"^AGENT_COMPUTE_MEMORY_MIB \?= 8192$", makefile, re.M)
    configure = makefile.split("\nagent-compute-configure:")[1].split("\n\n")[0]
    assert "ANSIBLE_HOST_KEY_CHECKING=True" in configure and "secrets.py" not in configure

    def before_first_command(recipe, guards, first):
        positions = [recipe.index(g) for g in guards]
        assert positions == sorted(positions) and positions[-1] < recipe.index(first), (guards, first)
    before_first_command(plan, ['"$(AGENT_COMPUTE_ALLOCATION_REVIEWED)" = yes', "AGENT_COMPUTE_AVAILABLE_MIB)\" | grep -Eq",
                                "AGENT_COMPUTE_MEMORY_MIB)\" | grep -Eq", "AGENT_COMPUTE_EXCLUDE_STOPPED)\" | grep -Eq",
                                "$(MGMT_REQUIRE_SOURCE)", 'test -f "$(AGENT_COMPUTE_DIR)/terraform.tfvars"',
                                'test "$(AGENT_COMPUTE_NEW_STATE)" = yes'], "$(TOFU)")
    apply = makefile.split("\nagent-compute-apply:")[1].split("\n\n")[0]
    before_first_command(apply, ['"$(AGENT_COMPUTE_APPLY_APPROVED)" = yes', 'test -n "$(AGENT_COMPUTE_PLAN_SHA256)"',
                                 "$(MGMT_REQUIRE_SOURCE)", "shasum -a 256 -c"], "$(TOFU)")
    before_first_command(configure, ['"$(AGENT_COMPUTE_CONFIGURE_APPROVED)" = yes'], "$(TOFU)")
    for args, message in ((["agent-compute-plan"], "AGENT_COMPUTE_ALLOCATION_REVIEWED=yes"),
                          (["agent-compute-apply"], "AGENT_COMPUTE_APPLY_APPROVED=yes"),
                          (["agent-compute-configure"], "AGENT_COMPUTE_CONFIGURE_APPROVED=yes")):
        result = make(*args)
        assert result.returncode != 0 and message in result.stderr, (args, result.stdout[-300:], result.stderr[-300:])
        assert "tofu" not in result.stdout and "ansible-playbook" not in result.stdout, args


def main():
    tests = [test_one_allocation, test_layout_file, test_rendered_environment, test_playbook_and_role,
             test_scripts_read_the_layout, test_integrations, test_make_guards]
    only = os.environ.get("AGENT_COMPUTE_TEST_ONLY")
    if only:
        tests = [t for t in tests if t.__name__ in only.split(",")]
    for test in tests:
        test()
    print(f"agent-compute: {len(tests)} tests passed")


if __name__ == "__main__":
    sys.exit(main())
