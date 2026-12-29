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
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import jinja2
import jinja2.nativetypes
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
    assert "var.memory_mib - var.running_memory_mib + var.host_reserve_mib <= var.available_mib" in variables
    # Every file of every root, not only variables.tf: the slot appears only in this root and in two legacy roots, and
    # the Make targets of those two are guarded (pve-compute-forgejo-runner refused outright; pve-core-tfstate by the
    # endpoint guard, which refuses its tfvars' cluster endpoint).
    named = set()
    for path in sorted((ROOT / "terraform").rglob("*")):
        if not path.is_file() or ".terraform" in path.parts or path.suffix not in {".tf", ".example", ".hcl"}:
            continue
        text = path.read_text()
        if re.search(rf"{re.escape(ADDRESS)}\b", text) or re.search(rf"\bvm_?id\s*=\s*{VMID}\b", text):
            named.add(path.relative_to(ROOT / "terraform/stacks").parts[0])
    assert named == {"agent-compute", "pve-core-tfstate", "pve-compute-forgejo-runner"}, named
    make = (ROOT / "Makefile").read_text()
    # Every recipe that reaches Proxmox with the runner root (credentials through INFISICAL_RUN) starts refused.
    live = [r for r in re.split(r"\n(?=[a-z][a-z0-9-]*:\n)", make)
            if "$(RUNNER_DIR)" in r and "INFISICAL_RUN" in r and not r.startswith(("RUNNER_DIR", "#"))]
    assert len(live) >= 2 and all("\t$(call RETIRED_ROOT,$(RUNNER_DIR))\n" in r.split("\n\n", 1)[0] for r in live), \
        [r.split(":", 1)[0] for r in live]
    for target in ("tfstate-plan", "tfstate-apply"):
        body = make.split(f"\n{target}:", 1)[1].split("\n\n", 1)[0]
        # The endpoint guard passes without the private tfvars, and the root's endpoint defaults to pve-core (.11):
        # refused outright, before anything else runs.
        assert body.lstrip("\n").startswith("\t$(call LEGACY_ENDPOINT_GUARD,$(TFSTATE_DIR))\n\t$(TFSTATE_REFUSED)\n"), target
    assert 'default     = "https://192.168.0.11:8006/"' in (ROOT / "terraform/stacks/pve-core-tfstate/variables.tf").read_text()
    # The refusal as Make expands it (static: the real target is never run here). A `#` would end the value early.
    refusal = re.search(r"^TFSTATE_REFUSED = (.*)$", make, re.M)[1]
    assert "#" not in refusal and refusal.startswith("@echo ") and refusal.endswith('This legacy root is refused." >&2; exit 1')
    # No inventory reaches the address as a host; VMID 300 only as the retired container's comments.
    for path in sorted((ROOT / "ansible/inventories").glob("*.yml")):
        for line in path.read_text().splitlines():
            if line.lstrip().startswith("#"):
                continue
            assert not re.search(rf"{re.escape(ADDRESS)}\b", line) and not re.search(rf"\bvmid:\s*{VMID}\b", line), (path, line)
    example = (STACK / "terraform.tfvars.example").read_text()
    assert "PROPOSAL" in example and "available_mib =" not in example


def test_layout_file():
    data = layout()
    paths, env, accounts = data["agent_layout"], data["agent_layout_environment"], data["agent_layout"]["accounts"]
    per_account = data["agent_layout_account_environment"]
    assert accounts == {"lead": LEAD, "worker": WORKER, "gate": "claude-gate", "work_group": "agent-work"}
    root = paths["agents_root"]
    for key in ("workers", "worktrees", "scratch", "cache"):
        assert paths[key] == f"{root}/{key}", key
    # The operator's layout: a brief is the work package's description, findings are its comments.
    assert not {"reviews", "briefs"} & set(paths) and not any("REVIEWS" in n or "BRIEFS" in n for n in env)
    assert paths["repos"] == f"/home/{LEAD}/repos" and paths["workspace"] == f"/home/{LEAD}/workspace"
    # The environment repeats the paths literally (no Jinja for a reader) and agrees with them.
    for name, value in {**env, **per_account}.items():
        assert "{{" not in value, name
    assert env["AGENT_WORKER_ROOT"] == paths["workers"] and env["MERGE_GATE_ROOT"] == paths["merge_gate"]
    assert env["LEAD_WORKTREES_ROOT"] == paths["worktrees"] and env["DOKULAB_AGENTS_ROOT"] == root
    # Scratch is per account (#641): Claude Code writes a file with a predictable name into CLAUDE_CODE_TMPDIR, so the
    # directory cannot be shared, and it is not in the global environment.
    assert "CLAUDE_CODE_TMPDIR" not in env and per_account["CLAUDE_CODE_TMPDIR"] == paths["scratch"] + "/{account}"
    # No cache is shared (the lead's review): a file the worker writes in a cache the lead reads would run as the lead
    # (OpenTofu launches a provider after checking it, npm installs here have no lock file, pip's requirements no hashes).
    assert not any(value.startswith(paths["cache"]) for value in env.values()), "a cache in the shared environment"
    assert set(per_account) == {"CLAUDE_CODE_TMPDIR", "TF_PLUGIN_CACHE_DIR", "npm_config_cache", "PIP_CACHE_DIR"}
    for name, value in per_account.items():
        assert value.startswith((paths["scratch"] if name == "CLAUDE_CODE_TMPDIR" else paths["cache"]) + "/{account}"), name
    # The gate's paths stay those of the agent_worker role.
    defaults = load("ansible/roles/agent_worker/defaults/main.yml")
    assert paths["merge_gate"] == defaults["agent_gate_root"] and paths["review_repository"] == defaults["agent_review_root"]


# The accounts as the playbook makes them: the lead and the worker share the work group (agent_worker), the gate has
# its own group only, the lead is in docker (toolchain.yml).
UIDS = {LEAD: 1000, WORKER: 1001}
GROUPS = {LEAD: {LEAD, "agent-work", "docker"}, WORKER: {WORKER, "agent-work"}, "claude-gate": {"claude-gate"}}


def role_directories():
    """Every directory the agent_compute role creates (path -> owner, group, mode), its loops and includes expanded."""
    native = jinja2.nativetypes.NativeEnvironment(undefined=jinja2.StrictUndefined)
    data = layout()
    base = {**data, "agent_compute_lead": LEAD, "agent_worker_user": WORKER,
            "ansible_facts": {"getent_passwd": {a: ["x", str(u)] for a, u in UIDS.items()}}}

    def value(template, values):
        if not isinstance(template, str) or "{{" not in template:
            return template
        return native.from_string(template).render(**values)

    found = {}

    def walk(name, values):
        for task in yaml.safe_load((ROLE / "tasks" / name).read_text()):
            if "ansible.builtin.include_tasks" in task:
                walk(task["ansible.builtin.include_tasks"],
                     {**values, **{k: value(v, values) for k, v in task.get("vars", {}).items()}})
                continue
            spec = task.get("ansible.builtin.file")
            if not spec or spec.get("state") != "directory":
                continue
            items = value(task.get("loop", [None]), values)
            for item in items:
                v = {**values, "item": value(item, values)}
                path = value(spec["path"], v)
                found[path] = (value(spec["owner"], v), value(spec["group"], v), int(str(spec["mode"]), 8))

    walk("layout.yml", base)
    walk("worker_layout.yml", base)
    return found


def can_write(account, entry):
    owner, group, mode = entry
    return bool((owner == account and mode & 0o200) or (group in GROUPS[account] and mode & 0o020) or mode & 0o002)


def can_enter(account, entry):
    owner, group, mode = entry
    return bool((owner == account and mode & 0o100) or (group in GROUPS[account] and mode & 0o010) or mode & 0o001)


def test_permission_model():
    """Evaluated, not compared as mode strings: for every directory the lead reads code or data from, neither the
    worker nor the gate can write it or any directory above it; neither can enter the lead's private directories."""
    dirs = role_directories()
    tree = {"/": ("root", "root", 0o755), "/srv": ("root", "root", 0o755), "/home": ("root", "root", 0o755),
            f"/home/{LEAD}": (LEAD, LEAD, 0o750), **dirs}
    paths, per_account = layout()["agent_layout"], layout()["agent_layout_account_environment"]
    lead_private = [paths["worktrees"], f"{paths['cache']}/{LEAD}",
                    *[v.replace("{account}", LEAD) for v in per_account.values()]]
    lead_used = [paths["repos"], paths["workspace"], *lead_private]
    for path in lead_used:
        assert path in tree, f"{path}: not created by the role"
        chain = [path] + [str(p) for p in Path(path).parents]
        for step in chain:
            entry = tree.get(step)
            assert entry, f"{step}: no known owner (above {path})"
            for other in (WORKER, "claude-gate"):
                assert not can_write(other, entry), f"{other} can write {step}, above or at the lead's {path}"
    for path in lead_private:
        for other in (WORKER, "claude-gate"):
            assert not can_enter(other, tree[path]), f"{other} can enter the lead's {path}"
    # The worker's own scratch and caches: its own, closed to the gate, and not writable by the lead either.
    for path in [f"{paths['scratch']}/{WORKER}", *[v.replace("{account}", WORKER) for v in per_account.values()]]:
        assert tree[path][0] == WORKER and not can_enter("claude-gate", tree[path]) and not can_write(LEAD, tree[path]), path
    for path, entry in tree.items():
        assert not entry[2] & 0o002, f"{path} is world-writable"
    # The model is only as good as its account facts: the worker role puts the lead in the work group, not the gate.
    worker_defaults = load("ansible/roles/agent_worker/defaults/main.yml")
    assert worker_defaults["agent_worker_group"] == "agent-work" and worker_defaults["agent_worker_lead"] == LEAD


def render(template, **values):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    env.filters["quote"] = shlex.quote
    return env.from_string(template).render(**values)


def sourced(script, account):
    """The environment a login shell of `account` gets from a rendered profile script."""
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
        assert "CLAUDE_CODE_TMPDIR" not in seen, "scratch is per account, never in the global script"
        assert seen["AGENT_WORKER_ROOT"] == "/srv/agents/workers" and seen["LEAD_WORKTREES_ROOT"] == "/srv/agents/worktrees"
        assert not {"TF_PLUGIN_CACHE_DIR", "npm_config_cache", "PIP_CACHE_DIR"} & set(seen), "caches in the global script"
    tasks = yaml.safe_load((ROLE / "tasks/account_environment.yml").read_text())
    for account in (LEAD, WORKER):
        values = {**data, "agent_compute_account": account}
        block = render(tasks[0]["ansible.builtin.blockinfile"]["block"], **values)
        assert tasks[0]["ansible.builtin.blockinfile"]["path"] == "/home/{{ agent_compute_account }}/.profile"
        seen = sourced(script + "\n" + block, account)
        for name in ("TF_PLUGIN_CACHE_DIR", "npm_config_cache", "PIP_CACHE_DIR"):
            assert seen[name].startswith(f"/srv/agents/cache/{account}/"), (account, name)
        assert seen["CLAUDE_CODE_TMPDIR"] == f"/srv/agents/scratch/{account}", account
        conf = render(tasks[2]["ansible.builtin.copy"]["content"], **values)
        assert f"\nCLAUDE_CODE_TMPDIR=/srv/agents/scratch/{account}\n" in conf
        assert f"\nTF_PLUGIN_CACHE_DIR=/srv/agents/cache/{account}/tofu-plugins\n" in conf and "{account}" not in conf


def test_playbook_and_role():
    play = yaml.safe_load(PLAYBOOK.read_text())[0]
    assert play["hosts"] == "agent_compute" and play["vars_files"] == ["../vars/agent-layout.yml"]
    assert [r["role"] for r in play["roles"]] == ["doku.infra.headless_baseline", "agent_compute", "agent_worker"], "the worker role is reused, not copied"
    v = play["vars"]
    assert v["agent_worker_root"] == "{{ agent_layout.workers }}" and v["agent_worker_lead"] == "{{ agent_layout.accounts.lead }}"
    assert v["agent_gate_root"] == "{{ agent_layout.merge_gate }}"
    # #583 section 10: on 8 GiB the workers are reclaimed above about 4 GiB.
    assert v["agent_worker_slice_memory_high"] == "4G" and v["agent_worker_slice_cpu_quota"] <= 1600
    assert play["post_tasks"][0]["ansible.builtin.include_role"] == {"name": "agent_compute", "tasks_from": "worker_layout.yml",
                                                                 "apply": {"tags": ["layout"]}}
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
    for tool in ("tmux", "git-lfs", "docker.io", "docker-compose-v2", "rsync", "php-cli"):  # php-cli: the gate's local run (#789)
        assert tool in defaults["agent_compute_apt"], tool
    for desktop in ("ubuntu-desktop-minimal", "gnome-remote-desktop", "flatpak", "xrdp"):
        assert desktop not in defaults["agent_compute_apt"], desktop
    # Installation scopes: the shared tools are root-owned and system-wide, each account keeps only what signs in as
    # that account, and together they are the workstation's catalog (a floating entry there is a pinned release here).
    toolchain_text = (ROLE / "tasks/toolchain.yml").read_text()
    shared, own = defaults["agent_compute_system_tools"], defaults["agent_compute_mise_tools"]
    assert set(own) == {"claude", "codex"} and not set(own) & set(shared), "per account: only what signs in per account"
    assert v["agent_worker_mise_tools"] == {"claude": "latest"}, "the worker's runtimes are the host's shared tools"
    admin = load("ansible/roles/admin_workstation/defaults/main.yml")
    assert defaults["agent_compute_mise_signing_sha256"] == admin["admin_workstation_mise_signing_sha256"]
    for tool, version in admin["admin_workstation_mise_tools"].items():
        here = {**shared, **own}.get(tool)
        floats = version in ("latest", "lts") or (here or "").startswith(version + ".")
        assert here == version or (floats and tool in shared and re.fullmatch(r"\d+\.\d+\.\d+", here or "")), \
            f"{tool}: the workstation's tool, at its version or a pinned release"
    assert all(re.fullmatch(r"\d+\.\d+\.\d+", x) for x in shared.values()), "every shared tool is an exact release"
    assert "chown -R -h root:root" in toolchain_text and "chmod -R go-w" in toolchain_text, "root owns the shared tools"
    assert "mktemp -d" in (ROLE / "templates/dokulab-playwright-mcp.j2").read_text()
    assert any(t.endswith("[bin=phase]") for t in shared), "the Phase CLI is a shared executable"
    assert "[mise, install, --system, --yes]" in toolchain_text and "dest: /etc/mise/config.toml" in toolchain_text
    assert defaults["agent_compute_system_mise_dir"] == "/usr/local/share/mise"
    profile = next(t for t in yaml.safe_load(toolchain_text) if t["name"] == "Put the shared shims on PATH for login shells")
    assert profile["ansible.builtin.copy"]["dest"] == "/etc/profile.d/dokulab-tools.sh"
    assert '"$(id -u)" -ge 1000' in profile["ansible.builtin.copy"]["content"], "never for root or a service account"
    for text in (toolchain_text, (ROLE / "templates/dokulab-playwright-mcp.j2").read_text(), PLAYBOOK.read_text()):
        assert "/home/ubuntu" not in text, "nothing shared depends on the lead's home"
    # The browser: pinned by a lock file with integrity hashes, sandbox on, a profile in memory, no listener.
    package = json.loads((ROLE / "files/playwright-mcp/package.json").read_text())
    lock = json.loads((ROLE / "files/playwright-mcp/package-lock.json").read_text())
    pinned = package["dependencies"]["@playwright/mcp"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", pinned) and lock["packages"]["node_modules/@playwright/mcp"]["version"] == pinned
    assert all(e["integrity"].startswith("sha512-") for name, e in lock["packages"].items() if name)
    browser = (ROLE / "tasks/browser.yml").read_text()
    assert "npm ci --omit=dev --ignore-scripts" in browser and "install-deps" not in browser
    config = (ROLE / "templates/playwright-mcp.json.j2").read_text()
    assert '"isolated": true' in config and '"headless": true' in config and '"chromiumSandbox": true' in config
    for text in (config, browser, (ROLE / "templates/dokulab-playwright-mcp.j2").read_text()):
        for word in ("no-sandbox", "--port", "--host", "cdp", "userDataDir", "storageState"):
            assert word not in text, f"the browser keeps its sandbox, opens no port and shares no profile ({word})"
    apparmor = (ROLE / "templates/apparmor-playwright-chromium.j2").read_text()
    assert "userns," in apparmor and "{{ agent_compute_browser_cache }}/chromium" in apparmor
    # Headed mode and a person's sign-in (#1066) bring Xvfb and x11vnc (tests/agent-browser.py); never a desktop, a
    # second Chromium or a web VNC client.
    for package_name in ("ubuntu-desktop-minimal", "chromium-browser", "novnc"):
        assert package_name not in defaults["agent_compute_browser_apt"] + defaults["agent_compute_apt"], package_name
    assert [t["ansible.builtin.include_role"]["tasks_from"] for t in play["post_tasks"]] == \
        ["worker_layout.yml", "shared_tool_copies.yml", "browser_clients.yml"]
    mgmt = (PLAYBOOK.parent / "configure-mgmt-control.yml").read_text()
    assert f'opentofu_version: "{defaults["agent_compute_opentofu"]["version"]}"' in mgmt
    assert f'sops_version: "{defaults["agent_compute_sops"]["version"]}"' in mgmt
    # The binaries are checked against a hash in Git, not a checksum file of the same release; OpenTofu's is the gate's.
    gate = load("ansible/roles/agent_worker/defaults/main.yml")["agent_gate_tools"]["tofu"]
    assert {k: defaults["agent_compute_opentofu"][k] for k in ("version", "url", "sha256")} == \
        {k: gate[k] for k in ("version", "url", "sha256")}
    toolchain = (ROLE / "tasks/toolchain.yml").read_text()
    assert 'checksum: "sha256:{{ agent_compute_opentofu.sha256 }}"' in toolchain and "SHA256SUMS" not in toolchain
    assert 'checksum: "sha256:{{ agent_compute_sops.sha256 }}"' in toolchain and "checksums.txt" not in toolchain
    assert re.fullmatch(r"[0-9a-f]{64}", defaults["agent_compute_sops"]["sha256"])
    sops = defaults["agent_compute_sops"]
    assert sops["url"].endswith(f"/v{sops['version']}/sops-v{sops['version']}.linux.amd64")
    # Docker's published ports go around ufw: the daemon publishes on the loopback address unless told otherwise.
    assert defaults["agent_compute_docker_daemon"] == {"ip": "127.0.0.1"}
    assert "enable-linger" in (ROLE / "tasks/layout.yml").read_text(), "the lead's timers run without a login"


def test_scripts_read_the_layout():
    # One derivation (#595, #831): lead-worktrees.sh's lw_integrate_root, which both scripts source and call; neither
    # builds a path from .local/integrate itself.
    library = (ROOT / "scripts/lead-worktrees.sh").read_text()
    assert library.count("$repo/.local/integrate") == 1, "lead-worktrees.sh: the fallback is derived in one place"
    for name in ("lead-integrate.sh", "lead-cleanup.sh"):
        text = (ROOT / "scripts" / name).read_text()
        assert "lead-worktrees.sh" in text and 'integrate_root=$(lw_integrate_root "$repo" 2>&1) || die "$integrate_root"' in text, name
        assert ".local/integrate/" not in "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#")), \
            f"{name}: the integration worktrees' path is derived by the library only"
    integrate = (ROOT / "scripts/lead-integrate.sh").read_text()
    assert "|LEAD_WORKTREES_(ROOT|MOUNTINFO|PIDNS))$'" in integrate, "the stamp records the override's name"
    home = "/home/ubuntu"
    for value, repo, expected in (
            ("/srv/agents/worktrees", f"{home}/repos/homelab-iac", "/srv/agents/worktrees/homelab-iac"),
            ("/srv/agents/worktrees", f"{home}/repos/doku-code/homelab-iac", "/srv/agents/worktrees/doku-code/homelab-iac"),
            ("", f"{home}/repos/homelab-iac", f"{home}/repos/homelab-iac/.local/integrate"),
            ("", "/elsewhere/homelab-iac", "/elsewhere/homelab-iac/.local/integrate"),
            ("/srv/agents/worktrees", "/elsewhere/homelab-iac", None),
            ("relative", f"{home}/repos/homelab-iac", None),
            ("/srv/../etc", f"{home}/repos/homelab-iac", None)):
        out = subprocess.run(["bash", "-c", '. "$1"; lw_integrate_root "$2"', "bash", str(ROOT / "scripts/lead-worktrees.sh"), repo],
                             env={"PATH": "/usr/bin:/bin", "HOME": home, "LEAD_WORKTREES_ROOT": value},
                             capture_output=True, text=True)
        if expected is None:
            assert out.returncode == 1 and ("not under" in out.stdout or "absolute path" in out.stdout), (value, repo, out)
        else:
            assert out.returncode == 0 and out.stdout == expected + "\n", (value, repo, out)


def test_integrations():
    inventory = load("services/netbox/inventory.yaml")
    roots = {r["root"]: r for r in inventory["iac_roots"]}
    assert roots["agent-compute"]["group"] == "agent_compute" and "unapplied" not in roots["agent-compute"]
    assert any(r.get("start") == ADDRESS and r.get("end") == ADDRESS and r.get("role") == "agent-compute"
               for r in inventory["ranges"])
    agents = yaml.safe_load((ROOT / "ansible/playbooks/configure-observability-agents.yml").read_text())
    assert any("agent_compute" in play["hosts"].split(":") for play in agents)
    # The backup job's line, added once the VM existed (#634; a job naming a missing guest fails every night): the
    # runbook gives the line, the coverage matrix the row, the job file holds it.
    guide = (ROOT / "docs/guides/agent-compute.md").read_text()
    line = f"- {{vmid: {VMID}, name: {NAME}, node: {NODE}, kind: qemu, gib: 96,"
    assert line in guide and "pbs-recovery-daily" in guide
    daily = next(j for j in load("services/pbs/backup-jobs.yaml")["jobs"] if j["id"] == "pbs-recovery-daily")
    assert {"vmid": VMID, "name": NAME, "node": NODE, "kind": "qemu", "gib": 96} == \
        {k: v for k, v in next(g for g in daily["guests"] if g["vmid"] == VMID).items() if k != "why"}
    assert line + ' why: "' + next(g for g in daily["guests"] if g["vmid"] == VMID)["why"] + '"}' in guide, "guide and job agree"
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
    before_first_command(apply, ['"$(AGENT_COMPUTE_APPLY_APPROVED)" = yes', '$(call PLAN_SHA256_REQUIRED,AGENT_COMPUTE_PLAN_SHA256)',
                                 "$(MGMT_REQUIRE_SOURCE)", "shasum -a 256 -c"], "$(TOFU)")
    before_first_command(configure, ['"$(AGENT_COMPUTE_CONFIGURE_APPROVED)" = yes'], "$(TOFU)")
    for args, message in ((["agent-compute-plan"], "AGENT_COMPUTE_ALLOCATION_REVIEWED=yes"),
                          (["agent-compute-apply"], "AGENT_COMPUTE_APPLY_APPROVED=yes"),
                          (["agent-compute-configure"], "AGENT_COMPUTE_CONFIGURE_APPROVED=yes")):
        result = make(*args)
        assert result.returncode != 0 and message in result.stderr, (args, result.stdout[-300:], result.stderr[-300:])
        assert "tofu" not in result.stdout and "ansible-playbook" not in result.stdout, args


def main():
    tests = [test_one_allocation, test_layout_file, test_permission_model, test_rendered_environment, test_playbook_and_role,
             test_scripts_read_the_layout, test_integrations, test_make_guards]
    only = os.environ.get("AGENT_COMPUTE_TEST_ONLY")
    if only:
        tests = [t for t in tests if t.__name__ in only.split(",")]
    for test in tests:
        test()
    print(f"agent-compute: {len(tests)} tests passed")


if __name__ == "__main__":
    sys.exit(main())
