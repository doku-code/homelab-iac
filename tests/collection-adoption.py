#!/usr/bin/env python3
"""Offline equivalence of the doku.infra collection (TASK-060) with homelab-iac's former roles.

The former roles headless_baseline, guest_base and nfs_server were removed from ansible/roles after the live
`--check --diff` on storage-01 showed no file or service change; the test reads them from FORMER_ROLES_COMMIT,
the last commit that has them (`git archive`, so it needs the Git history: the Validate workflow checks out
with fetch-depth 0). Renders the installed collection's nfs_server templates with its defaults and
homelab-iac's adoption values (ansible/vars/storage.yml) and compares them byte for byte with what the former
role renders from its own defaults; compares every file, mount, package, service, handler and host name the
three roles set. Pure Jinja rendering, configured like Ansible's template module: nothing runs against a host,
localhost included. Needs `make collections` first.

test_no_new_copies (TASK-109, audit A1-13) fails when a new copy of what a published package owns appears: a local
VM module or inline VM root, a Proxmox or NetBox HTTP client, a role of the collection; allow-lists name today's state.
It reads Python, shell, Jinja, YAML and Make files below scripts, services, windmill, ansible/roles,
ansible/playbooks, terraform, modules and stacks, and the root Makefile (its curl and wget lines one by one). It
works per file, so it cannot see a second client added inside a file that is already allow-listed (netbox-sync.py,
sso-check.py, the shared client itself), a
client in a form it does not search for (wget outside the Makefile, a binary, a container image), or code outside
those directories (tests/ and docs/ are not scanned).
"""
import hashlib
import io
import json
import posixpath
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import yaml
from ansible.module_utils.parsing.convert_bool import boolean
from jinja2 import Environment, StrictUndefined

sys.path.append(str(Path(__file__).resolve().parents[1] / "tests/fixtures"))  # last: nothing there shadows another module
import reaper  # noqa: E402 - make and what its recipe started end with the run, a timeout included (TASK-122)

ROOT = Path(__file__).resolve().parents[1]
# The last commit with the former roles in ansible/roles (main, before their removal).
FORMER_ROLES_COMMIT = "876a533b61f963c015368999a9f2e3c8ddd5ba34"
OLD = None  # set by main(): the former roles, extracted from FORMER_ROLES_COMMIT into a temporary directory
NEW = ROOT / "ansible/collections/ansible_collections/doku/infra"
REQUIREMENTS = ROOT / "ansible/requirements.yml"
STORAGE_VARS = ROOT / "ansible/vars/storage.yml"
PLAYBOOKS = ROOT / "ansible/playbooks"
FORMER_ROLES = ("headless_baseline", "guest_base", "nfs_server")

# ansible.builtin.template defaults: trim_blocks, trailing newline kept, "\n" line endings.
ENV = Environment(trim_blocks=True, lstrip_blocks=False, keep_trailing_newline=True, undefined=StrictUndefined)
# The two Ansible filters the roles use (core filters `bool` and `dirname`).
ENV.filters.update(bool=boolean, dirname=posixpath.dirname)


def load(path):
    return yaml.safe_load(path.read_text()) or {}


def resolve(value, variables):
    """Template a value the way Ansible resolves variables lazily: until nothing changes."""
    for _ in range(10):
        if not isinstance(value, str):
            break
        if "{{" not in value and "{%" not in value:
            return value
        # A value that is one expression keeps its native type (a list stays a list), as in Ansible.
        whole = re.fullmatch(r"\{\{(.*)\}\}", value.strip(), re.S)
        rendered = ENV.compile_expression(whole.group(1))(**variables) if whole else ENV.from_string(value).render(**variables)
        if rendered == value:
            return value
        value = rendered
    else:
        raise AssertionError(f"variable recursion: {value}")
    if isinstance(value, list):
        return [resolve(v, variables) for v in value]
    if isinstance(value, dict):
        return {k: resolve(v, variables) for k, v in value.items()}
    return value


def scope(variables):
    """Variables with their own templated values resolved (play vars that name other vars)."""
    out = dict(variables)
    for key, value in variables.items():
        out[key] = resolve(value, out)
    return out


def condition(expression, variables):
    return ENV.compile_expression(str(expression))(**variables)


def tasks(role_dir, name="main.yml"):
    return load(role_dir / "tasks" / name)


def module_runs(task_list, module, variables):
    """(task, resolved arguments) of every run of `module` (conditions applied, loops expanded), in task order."""
    found = []
    for task in task_list:
        if module not in task or ("when" in task and not condition(task["when"], variables)):
            continue
        items = resolve(task["loop"], variables) if "loop" in task else [None]
        for item in items:
            found.append((task, resolve(task[module], {**variables, "item": item})))
    return found


def module_args(task_list, module, variables):
    return [args for _, args in module_runs(task_list, module, variables)]


def notified(task, handlers):
    """The handlers a task notifies (task keyword, not a module argument); each must exist in the role."""
    names = task.get("notify") or []
    names = [names] if isinstance(names, str) else list(names)
    missing = [n for n in names if n not in handlers]
    assert not missing, f"task {task.get('name')!r} notifies unknown handlers {missing}"
    return sorted(names)


def written_files(role, variables):
    """Every file the role writes: destination -> owner, group, mode, validation, state, handlers notified, content."""
    handlers = {h["name"] for h in load(role / "handlers/main.yml")} if (role / "handlers/main.yml").exists() else set()
    written = {}
    for module in ("ansible.builtin.template", "ansible.builtin.copy", "ansible.builtin.file"):
        for task, args in module_runs(tasks(role), module, variables):
            dest = args.get("dest") or args["path"]
            entry = {k: args.get(k) for k in ("owner", "group", "mode", "validate", "state")}
            entry["notify"] = notified(task, handlers)
            if module == "ansible.builtin.template":
                entry["content"] = (role / "templates" / args["src"]).read_text()
                entry["content"] = ENV.from_string(entry["content"]).render(**variables)
            elif module == "ansible.builtin.copy":
                entry["content"] = args["content"]
            assert dest not in written, f"{dest} written twice"
            written[dest] = entry
    return written


def test_install_matches_pin():
    pins = load(REQUIREMENTS)["collections"]
    assert len(pins) == 1, "one DokuLab collection pinned so far"
    pin = pins[0]
    assert pin["type"] == "url" and pin["name"].startswith("https://"), pin
    assert re.fullmatch(r"[0-9a-f]{64}", pin["sha256"]), "a full SHA-256, checked by make collections"
    assert re.fullmatch(r"[0-9a-f]{64}", pin["files_sha256"]), "the release's FILES.json, pinned"
    assert pin["name"].endswith(f"/releases/download/v{pin['version']}/doku-infra-{pin['version']}.tar.gz"), pin
    assert NEW.is_dir(), "run `make collections` first"
    info = json.loads((NEW / "MANIFEST.json").read_text())["collection_info"]
    assert (info["namespace"], info["name"], info["version"]) == ("doku", "infra", pin["version"])
    # The installed tree is the release's: its FILES.json is the release's (pinned digest, deterministic per
    # release, so a 0.1.0 built from changed sources fails here) and every installed file matches it.
    files_json = (NEW / "FILES.json").read_bytes()
    assert hashlib.sha256(files_json).hexdigest() == pin["files_sha256"], \
        "installed doku.infra is not the pinned release: run `make collections`"
    for entry in json.loads(files_json)["files"]:
        if entry["ftype"] == "file":
            digest = hashlib.sha256((NEW / entry["name"]).read_bytes()).hexdigest()
            assert digest == entry["chksum_sha256"], f"installed file changed: {entry['name']}"
    cfg = (ROOT / "ansible.cfg").read_text()
    assert re.search(r"^collections_path = \./ansible/collections:", cfg, re.M), "repository copy searched first"
    assert "ansible/collections/" in (ROOT / ".gitignore").read_text().splitlines()
    # Only verified DokuLab releases in the first search path; nothing that would shadow it.
    installed = ROOT / "ansible/collections/ansible_collections"
    assert sorted(p.name for p in installed.iterdir() if p.is_dir()) == ["doku"], "third-party: ~/.ansible/collections"
    assert sorted(p.name for p in (installed / "doku").iterdir() if p.is_dir()) == ["infra"]
    # ansible-playbook searches a collections/ directory beside the playbook before collections_path.
    assert not (PLAYBOOKS / "collections").exists(), "ansible/playbooks/collections would shadow the verified copy"


def test_live_targets_reinstall_the_verified_release():
    """Every Make target that runs a playbook using doku.infra reinstalls the pinned release first."""
    makefile = (ROOT / "Makefile").read_text()
    assert re.search(r"^COLLECTIONS_STEP \?= \$\(MAKE\) --no-print-directory collections$", makefile, re.M), \
        "the step defaults to the collections target"
    step = "\t@$(COLLECTIONS_STEP)"
    playbook_runner = re.compile(r"\$\(ANSIBLE\)|ansible-playbook")
    users = {p.name for p in PLAYBOOKS.glob("*.yml")
             if any(str(r if isinstance(r, str) else r.get("role")).startswith("doku.infra.")
                    for play in load(p) or [] for r in play.get("roles") or [])}
    runners = {"$(GUEST_PLAYBOOK)": "configure-guests.yml", "$(DISPOSABLE_VM) up": "configure-disposable-vm.yml"}
    assert re.search(r"^GUEST_PLAYBOOK := ansible/playbooks/configure-guests\.yml$", makefile, re.M)
    covered = set()
    for block in re.split(r"\n(?=[A-Za-z0-9_.-]+:(?!=))", makefile):
        target = block.split(":", 1)[0]
        recipe = [line for line in block.splitlines()[1:] if line.startswith("\t") or line.startswith("  ")]
        for index, line in enumerate(recipe):
            names = [n for n in users if f"ansible/playbooks/{n}" in line and playbook_runner.search(line)]
            names += [n for marker, n in runners.items() if marker in line and (playbook_runner.search(line) or "up" in marker)]
            if not names or "--syntax-check" in line:
                continue
            assert any(r.startswith(step) for r in recipe[:index]), f"{target} runs {names} without `make collections` first"
            covered.update(names)
    assert covered == users, f"no live target found for {sorted(users - covered)}"
    setup = re.search(r"^setup-controller:\n((?:\t.*\n)+)", makefile, re.M).group(1)
    assert "\t$(MAKE) --no-print-directory third-party-collections\n" in setup and "ansible-galaxy" not in setup
    third = re.search(r"^third-party-collections:\n((?:\t.*\n)+)", makefile, re.M).group(1)
    assert '-r collections/requirements.yml -p "$(THIRD_PARTY_COLLECTIONS_DIR)"' in third
    assert "--proto-redir '=https'" in makefile


def test_third_party_install_retries():
    """The Galaxy download is retried (TASK-119: a reset connection failed a merge gate): a stub ansible-galaxy that
    fails a given number of times, run through the real target."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        stub = tmp / "venv/bin/ansible-galaxy"
        stub.parent.mkdir(parents=True)
        stub.write_text('#!/bin/sh\necho "$*" >> "$STUB_CALLS"\n'
                        'n=$(wc -l < "$STUB_CALLS"); [ "$n" -gt "$STUB_FAILS" ] || { echo "Connection reset by peer" >&2; exit 1; }\n')
        stub.chmod(0o755)
        for fails, expected_rc, expected_calls in ((0, 0, 1), (2, 0, 3), (3, 2, 3), (9, 2, 3)):
            calls = tmp / f"calls-{fails}"
            calls.write_text("")
            result = reaper.run(
                ["make", "-s", "--no-print-directory", "-C", str(ROOT), "third-party-collections", f"VENV={tmp / 'venv'}",
                 "GALAXY_RETRY_PAUSE=0", f"THIRD_PARTY_COLLECTIONS_DIR={tmp / 'collections'}"],
                capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "STUB_CALLS": str(calls), "STUB_FAILS": str(fails)})
            lines = calls.read_text().splitlines()
            assert (result.returncode, len(lines)) == (expected_rc, expected_calls), (fails, result.returncode, lines, result.stderr)
            assert set(lines) == {f"collection install -r collections/requirements.yml -p {tmp / 'collections'}"}, lines
            assert ("again in 0 s" in result.stderr) == (fails > 0), result.stderr
            assert ("ansible-galaxy failed 3 times" in result.stderr) == (expected_rc != 0), result.stderr
        # A count that is not a whole number from 1 (empty, a word, 0) fails at once instead of retrying forever.
        for attempts in ("", "three", "0", "-1", "2x"):
            calls = tmp / "calls-odd"
            calls.write_text("")
            result = reaper.run(
                ["make", "-s", "--no-print-directory", "-C", str(ROOT), "third-party-collections", f"VENV={tmp / 'venv'}",
                 "GALAXY_RETRY_PAUSE=0", f"GALAXY_INSTALL_ATTEMPTS={attempts}", f"THIRD_PARTY_COLLECTIONS_DIR={tmp / 'collections'}"],
                capture_output=True, text=True, timeout=30,
                env={"PATH": "/usr/bin:/bin", "STUB_CALLS": str(calls), "STUB_FAILS": "9"})
            assert result.returncode != 0 and calls.read_text() == "" and "must be a whole number" in result.stderr, (attempts, result.stderr)


def test_nfs_server_files_byte_identical():
    old_role, new_role = OLD / "nfs_server", NEW / "roles/nfs_server"
    adoption = load(STORAGE_VARS)
    old_vars = scope(load(old_role / "defaults/main.yml"))
    new_vars = scope({**load(new_role / "defaults/main.yml"), **adoption})
    assert (new_vars["nfs_server_data_device"], new_vars["nfs_server_data_mount"], new_vars["nfs_server_clients"]) == (
        old_vars["nfs_data_device"], old_vars["nfs_data_mount"], old_vars["nfs_clients"]), "same values, new names"

    old_files, new_files = written_files(old_role, old_vars), written_files(new_role, new_vars)
    assert sorted(old_files) == sorted(new_files), (sorted(old_files), sorted(new_files))
    for dest, entry in old_files.items():
        assert entry == new_files[dest], f"{dest} differs:\n{entry}\n{new_files[dest]}"
    for dest in ("/etc/exports.d/k3s.exports", "/etc/nftables.conf", "/etc/nfs.conf.d/10-homelab.conf"):
        assert new_files[dest]["content"].encode() == old_files[dest]["content"].encode(), dest
    assert "no_root_squash" in new_files["/etc/exports.d/k3s.exports"]["content"]
    assert {d: e["notify"] for d, e in new_files.items() if e["notify"]} == {
        "/etc/nfs.conf.d/10-homelab.conf": ["Restart NFS server"], "/etc/exports.d/k3s.exports": ["Reload exports"],
        "/etc/nftables.conf": ["Reload firewall"]}, "each written file triggers its own handler"

    # Disk check, filesystem, mount, packages, services: same arguments, same handlers.
    for module in ("ansible.builtin.stat", "community.general.filesystem", "ansible.posix.mount",
                   "ansible.builtin.apt", "ansible.builtin.systemd_service"):
        old_args = module_args(tasks(old_role), module, old_vars)
        assert old_args and old_args == module_args(tasks(new_role), module, new_vars), module
    assert load(old_role / "handlers/main.yml") == load(new_role / "handlers/main.yml"), "same handlers"

    # The adoption values pass the collection's client check (non-empty, no blank, wildcard or catch-all).
    clients = new_vars["nfs_server_clients"]
    assert clients and not [c for c in clients if not c.strip() or "*" in c or c.strip() in ("0.0.0.0/0", "::/0")]


def test_headless_baseline_equivalent():
    old_role, new_role = OLD / "headless_baseline", NEW / "roles/headless_baseline"
    # The k3s lab inventory sets stage_a_hostname apart from inventory_hostname: the mapping must win.
    host = {"inventory_hostname": "inventory-name", "stage_a_hostname": "lab-server-1"}
    old_vars = scope(host)
    new_vars = scope({**load(new_role / "defaults/main.yml"), **host,
                      "headless_baseline_hostname": "{{ stage_a_hostname }}"})
    for module in ("ansible.builtin.apt", "ansible.builtin.hostname", "ansible.builtin.systemd_service"):
        old_args = module_args(tasks(old_role), module, old_vars)
        new_args = module_args(tasks(new_role), module, new_vars)
        assert old_args and old_args == new_args, module
    assert module_args(tasks(new_role), "ansible.builtin.hostname", new_vars) == [{"name": "lab-server-1"}]

    users = [(p, play) for p in sorted(PLAYBOOKS.glob("*.yml")) for play in load(p) or []
             if "doku.infra.headless_baseline" in (play.get("roles") or [])]
    assert len(users) == 11, [p.name for p, _ in users]
    for playbook, play in users:
        assert play["vars"]["headless_baseline_hostname"] == "{{ stage_a_hostname }}", playbook.name


def test_guest_base_equivalent():
    old_role, new_role = OLD / "guest_base", NEW / "roles/guest_base"
    host = {"inventory_hostname": "guest-1", "ansible_system": "Linux"}
    old_vars, new_vars = scope(host), scope({**load(new_role / "defaults/main.yml"), **host})
    for name, modules in (("linux.yml", ("ansible.builtin.package", "ansible.builtin.service", "ansible.builtin.hostname")),
                          ("windows.yml", ("ansible.windows.win_hostname",))):
        for module in modules:
            old_args = module_args(tasks(old_role, name), module, old_vars)
            assert old_args and old_args == module_args(tasks(new_role, name), module, new_vars), (name, module)
    assert tasks(old_role) == tasks(new_role), "same OS check and dispatch"


def test_playbooks_use_the_collection():
    for playbook in sorted(PLAYBOOKS.glob("*.yml")):
        for play in load(playbook) or []:
            for role in play.get("roles") or []:
                name = role if isinstance(role, str) else role.get("role")
                assert name not in FORMER_ROLES, f"{playbook.name} still uses the former role {name}"
    storage = load(PLAYBOOKS / "configure-storage.yml")[0]
    assert storage["roles"] == ["doku.infra.headless_baseline", "doku.infra.nfs_server"]
    assert storage["vars_files"] == ["../vars/storage.yml"]
    assert load(PLAYBOOKS / "configure-guests.yml")[0]["roles"][0] == "doku.infra.guest_base"

# ───────────────────────── no new copy of what a published package owns (TASK-109, audit A1-13) ─────────────────────────
# Each allow-list is the state of 2026-12-07 with its reason: the check passes today and fails on a new copy. Remove an
# entry when its copy goes; add one only with a reason a reviewer accepts.

# Local OpenTofu modules that declare a Proxmox VM. The published module is doku-tofu-modules `headless-vm`.
LOCAL_VM_MODULES = {
    "terraform/modules/headless-vm": "the retired copy, kept only for the Stage A root pve-lab-k3s (guests deleted on "
                                     "2026-11-21, never applied again); deleted together with that root",
}
LOCAL_VM_MODULE_USERS = {"terraform/stacks/pve-lab-k3s"}
# Roots with their own `resource "proxmox_virtual_environment_vm"` body (audit D2): each switches to the published
# module when it is next changed, with a no-change plan and `moved` blocks; never as a sweep.
INLINE_VM_ROOTS = {
    **dict.fromkeys(("terraform/stacks/ci-disposable", "terraform/stacks/home-assistant"),
                    "live OpenTofu root with its own profile (disks, passthrough, agent); adopt the module when next changed"),
    "terraform/stacks/pve-management-control": "live root whose state exists only on the workstation; adopt only with "
                                               "a no-change plan run there",
    **dict.fromkeys(("terraform/stacks/deb13-monitoring", "terraform/stacks/pve-lab-controller",
                     "terraform/stacks/pve-lab-workstations"),
                    "legacy Terraform root (ADR-007), its directory never touched"),
    "terraform/examples/cloud-image-vm": "legacy Terraform example, validated by the terraform-validate check",
}
# Roots with their own `resource "proxmox_virtual_environment_container"` body (WP #354): the live ones call
# doku-tofu-modules lxc-container (or lxc-container-host-mounts) with `moved` blocks and a no-change plan.
INLINE_CONTAINER_ROOTS = {
    "terraform/stacks/media": "live root, moved onto lxc-container-host-mounts in its own commit (WP #354)",
    "terraform/stacks/vaultwarden": "live root, moved onto lxc-container in its own commit (WP #354)",
    **dict.fromkeys(("terraform/stacks/pve-compute-forgejo-runner", "terraform/stacks/pve-compute-forgejo-runner-migration",
                     "terraform/stacks/pve-core-garage", "terraform/stacks/pve-core-tfstate",
                     "terraform/stacks/pve-core-windmill", "terraform/stacks/pve-tailscale-routers"),
                    "legacy root behind LEGACY_ENDPOINT_GUARD or RETIRED_ROOT (ADR-007), its directory never touched"),
}
# Raw HTTP clients. Proxmox: scripts/proxmox_read.py. NetBox: doku-netbox (doku_netbox.client.NetBox, its CLI).
PROXMOX_CLIENTS = {
    "scripts/proxmox_read.py": "the shared GET-only Proxmox client of the scripts",
    "services/homepage/metrics/server.py": "runs in the Homepage pod, built from services/homepage/metrics alone: "
                                           "scripts/ is not on its path",
    "scripts/sso-check.py": "signs in to Proxmox's web interface through Authentik (OpenID login, a session cookie) to "
                            "prove SSO; not a token client",
    "Makefile: | curl -q -sk -w '\\n%{http_code}' --max-time 30 -H @- \"https":
        "make homepage-pbs-token-check (TASK-127): status codes of Proxmox Backup Server's API on port 8007 for the "
        "Homepage card's audit-only token, the token on standard input; Backup Server, not a Proxmox VE node, which "
        "scripts/proxmox_read.py does not address",
}
NETBOX_HTTP = {
    "scripts/netbox-sync.py": "reads through doku-netbox; raw HTTP only for token provisioning and the prune DELETE, "
                              "the two calls the package deliberately lacks",
    "scripts/sso-check.py": "signs in through Authentik in a browser session to prove SSO; not an API client",
    "scripts/disposable-vm.py": "urllib for VictoriaMetrics queries only; NetBox through the doku-netbox CLI",
    "scripts/pbs-alert-check.py": "urllib for Alertmanager only; NetBox leases through the doku-netbox CLI",
    "scripts/windmill-admin.py": "urllib for Windmill's API only; hands the NetBox token to a Windmill variable",
    "scripts/proxmox_read.py": "names netbox-sync.py in its documentation only",
    "scripts/sdk-release-upload.py": "urllib for Forgejo's API, a release artifact and the package index only; "
                                     "doku-netbox-sdk is one of the repositories it uploads for",
}
SCANNED = ("scripts", "services", "windmill", "ansible/roles", "ansible/playbooks", "terraform", "modules", "stacks")
SCANNED_FILES = ("*.py", "*.sh", "*.j2", "*.yml", "*.yaml", "*.mk")  # and the root Makefile
# Raw HTTP: urllib, the scripts' client over it (scripts/http_json.py), http.client, requests and httpx (any verb),
# curl, and Ansible's uri module.
HTTP_CALL = re.compile(r"urllib\.request\.Request\(|urlopen\(|\bhttp_json\.request\(|\bhttp\.client\b"
                       r"|^\s*(?:import|from) (?:requests|httpx)\b"
                       r"|\b(?:requests|httpx)\.(?:get|post|put|patch|delete|head|request|Session|Client)\b|\bcurl\s"
                       r"|(?:^|\s)(?:ansible\.builtin\.)?uri:", re.M)
# A Proxmox API client: the token header, the API path (a uri task or a curl call names it) or the proxmoxer library.
PROXMOX_API = re.compile(r"PVEAPIToken|api2/json|\bproxmoxer\b")
VM_RESOURCE = re.compile(r'^\s*resource\s+"proxmox_virtual_environment_vm"', re.M)
CONTAINER_RESOURCE = re.compile(r'^\s*resource\s+"proxmox_virtual_environment_container"', re.M)
MODULE_SOURCE = re.compile(r'^\s*source\s*=\s*"([^"]+)"', re.M)


def scanned(*patterns):
    seen = set()
    for top in SCANNED:
        for pattern in patterns:
            for path in sorted((ROOT / top).rglob(pattern)):
                if ".terraform" not in path.parts and path not in seen:
                    seen.add(path)
                    yield path, path.relative_to(ROOT).as_posix()
    if "*.mk" in patterns:
        yield ROOT / "Makefile", "Makefile"


def test_no_new_copies():
    found_modules, found_roots, users, container_roots = set(), set(), set(), set()
    for path, _ in scanned("*.tf"):
        text = path.read_text()
        directory = path.parent.relative_to(ROOT).as_posix()
        if CONTAINER_RESOURCE.search(text):
            container_roots.add(directory)
        if VM_RESOURCE.search(text):
            (found_modules if "/modules/" in f"/{directory}/" else found_roots).add(directory)
        for source in MODULE_SOURCE.findall(text):
            if source.startswith(".") and posixpath.normpath(posixpath.join(directory, source)) in LOCAL_VM_MODULES:
                users.add(directory)
    assert found_modules == set(LOCAL_VM_MODULES), \
        f"a local VM module besides the allow-list: {sorted(found_modules - set(LOCAL_VM_MODULES))}; use doku-tofu-modules headless-vm"
    assert users == LOCAL_VM_MODULE_USERS, f"roots on the retired local module: {sorted(users)}; pin doku-tofu-modules by commit"
    assert found_roots == set(INLINE_VM_ROOTS), (
        f"new inline proxmox_virtual_environment_vm: {sorted(found_roots - set(INLINE_VM_ROOTS))} (use doku-tofu-modules "
        f"headless-vm); gone, remove from INLINE_VM_ROOTS: {sorted(set(INLINE_VM_ROOTS) - found_roots)}")
    assert container_roots == set(INLINE_CONTAINER_ROOTS), (
        f"new inline proxmox_virtual_environment_container: {sorted(container_roots - set(INLINE_CONTAINER_ROOTS))} (use "
        f"doku-tofu-modules lxc-container); gone, remove from INLINE_CONTAINER_ROOTS: "
        f"{sorted(set(INLINE_CONTAINER_ROOTS) - container_roots)}")

    proxmox, netbox = set(), set()
    for path, relative in scanned(*SCANNED_FILES):
        text = path.read_text(errors="replace")
        if relative == "Makefile":  # names NetBox in many targets: only its HTTP lines (curl, wget) count, each alone
            for line in text.splitlines():
                if re.search(r"\b(?:curl|wget)\s", line) and re.search(r"(?i)netbox", line):
                    netbox.add(f"Makefile: {line.strip()[:60]}")
                if PROXMOX_API.search(line):
                    proxmox.add(f"Makefile: {line.strip()[:60]}")
            continue
        if PROXMOX_API.search(text):
            proxmox.add(relative)
        if re.search(r"(?i)netbox", text) and HTTP_CALL.search(text):
            netbox.add(relative)
    assert proxmox == set(PROXMOX_CLIENTS), (
        f"a Proxmox client outside scripts/proxmox_read.py: {sorted(proxmox - set(PROXMOX_CLIENTS))}; "
        f"gone, remove from PROXMOX_CLIENTS: {sorted(set(PROXMOX_CLIENTS) - proxmox)}")
    assert netbox == set(NETBOX_HTTP), (
        f"raw HTTP beside NetBox: {sorted(netbox - set(NETBOX_HTTP))}; read NetBox through doku-netbox "
        f"(windmill/f/netbox shows how); gone, remove from NETBOX_HTTP: {sorted(set(NETBOX_HTTP) - netbox)}")

    # Every role of the installed collection belongs to the collection only: no local role of that name, and no
    # playbook names it unqualified.
    owned = sorted(p.name for p in (NEW / "roles").iterdir() if p.is_dir())
    assert set(FORMER_ROLES) <= set(owned), owned
    for role in owned:
        assert not (ROOT / "ansible/roles" / role).exists(), f"ansible/roles/{role}: a role doku.infra owns"
        for playbook in sorted(PLAYBOOKS.glob("*.yml")):
            for play in load(playbook) or []:
                for entry in play.get("roles") or []:
                    name = entry if isinstance(entry, str) else entry.get("role")
                    assert name != role, f"{playbook.name}: {role} unqualified; use doku.infra.{role}"


def extract_former_roles(target):
    """ansible/roles/<former role> of FORMER_ROLES_COMMIT, extracted below `target`; returns the roles directory."""
    paths = [f"ansible/roles/{role}" for role in FORMER_ROLES]
    result = subprocess.run(["git", "archive", "--format=tar", FORMER_ROLES_COMMIT, *paths], cwd=ROOT,
                            capture_output=True, timeout=60)
    assert result.returncode == 0, (
        f"the former roles are read from commit {FORMER_ROLES_COMMIT}, which this checkout lacks "
        f"(shallow clone? fetch the full history): {result.stderr.decode(errors='replace').strip()}")
    with tarfile.open(fileobj=io.BytesIO(result.stdout)) as archive:
        names = archive.getnames()
        archive.extractall(target, filter="data")
    roles = Path(target) / "ansible/roles"
    assert sorted(p.name for p in roles.iterdir()) == sorted(FORMER_ROLES), names
    for role in FORMER_ROLES:
        assert (roles / role / "tasks/main.yml").is_file(), f"{role} missing from {FORMER_ROLES_COMMIT}"
        assert not (ROOT / "ansible/roles" / role).exists(), f"former role {role} is back in ansible/roles"
    return roles


def main():
    global OLD
    with tempfile.TemporaryDirectory(prefix="former-roles-") as directory:
        OLD = extract_former_roles(directory)
        run_tests()


def run_tests():
    test_install_matches_pin()
    test_live_targets_reinstall_the_verified_release()
    test_third_party_install_retries()
    test_nfs_server_files_byte_identical()
    test_headless_baseline_equivalent()
    test_guest_base_equivalent()
    test_playbooks_use_the_collection()
    test_no_new_copies()
    print("PASS: doku.infra pinned and installed as released, reinstalled by every live target; the Galaxy install retried; nfs_server files byte-identical, "
          f"headless_baseline and guest_base equivalent to the former roles of {FORMER_ROLES_COMMIT[:7]}; "
          "playbooks use the collection; no new local VM module, inline VM or container root, Proxmox or NetBox HTTP client, "
          "or role the collection owns")


if __name__ == "__main__":
    main()
