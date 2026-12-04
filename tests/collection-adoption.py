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
"""
import hashlib
import io
import json
import posixpath
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path

import yaml
from ansible.module_utils.parsing.convert_bool import boolean
from jinja2 import Environment, StrictUndefined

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
    assert '-r collections/requirements.yml -p "$(THIRD_PARTY_COLLECTIONS_DIR)"' in setup
    assert "--proto-redir '=https'" in makefile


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
    test_nfs_server_files_byte_identical()
    test_headless_baseline_equivalent()
    test_guest_base_equivalent()
    test_playbooks_use_the_collection()
    print("PASS: doku.infra pinned and installed as released, reinstalled by every live target; nfs_server files byte-identical, "
          f"headless_baseline and guest_base equivalent to the former roles of {FORMER_ROLES_COMMIT[:7]}; "
          "playbooks use the collection")


if __name__ == "__main__":
    main()
