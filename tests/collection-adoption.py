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
import ast
import fnmatch
import hashlib
import importlib.util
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
from ansible.parsing.yaml.loader import AnsibleLoader
from jinja2 import Environment, StrictUndefined

sys.path.append(str(Path(__file__).resolve().parents[1] / "tests/fixtures"))  # last: nothing there shadows another module
import reaper  # noqa: E402 - make and what its recipe started end with the run, a timeout included (TASK-122)
sys.path.append(str(Path(__file__).resolve().parent))  # tests/vm_module.py
from vm_module import _block_body  # noqa: E402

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


def test_git_sources():
    """The fallback's sources: one of another version than the pin is not used, a commit that is not whole or a
    repository that is not https is refused."""
    spec = importlib.util.spec_from_file_location("galaxy_fallback", ROOT / "scripts/galaxy-fallback.py")
    fallback = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fallback)
    source = {"version": "1.0.0", "repository": "https://github.com/o/a.git", "commit": "a" * 40}
    pin, moved = [{"name": "x.y", "version": "1.0.0"}], [{"name": "x.y", "version": "1.0.1"}]
    from_git = [{"name": source["repository"], "type": "git", "version": source["commit"]}]
    assert fallback.requirements(pin, {"x.y": source}) == {"collections": from_git}
    assert fallback.requirements(moved, {"x.y": source}) == {"collections": moved}, "still from Galaxy"
    for wrong in ({"commit": "v1.0.0"}, {"commit": "a" * 7}, {"repository": "http://github.com/o/a.git"},
                  {"repository": "https://github.com/o/a.git,main"}, {"repository": "https://github.com/o/a.git#sub"},
                  {"repository": "https://u:t@github.com/o/a.git"}, {"repository": "https://example.org/o/a.git"}):
        try:
            fallback.requirements(pin, {"x.y": source | wrong})
        except SystemExit:
            continue
        raise AssertionError(f"accepted {wrong}")


def test_third_party_install_retries():
    """The Galaxy download is retried (TASK-119: a reset connection failed a merge gate), then the pinned Git sources
    serve once (Galaxy's outage of 2026-12-27): a stub ansible-galaxy that fails a given number of times, run through
    the real target."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        stub = tmp / "venv/bin/ansible-galaxy"
        stub.parent.mkdir(parents=True)
        stub.write_text('#!/bin/sh\necho "$*" >> "$STUB_CALLS"\n'
                        'n=$(wc -l < "$STUB_CALLS"); [ "$n" -gt "$STUB_FAILS" ] || { echo "Connection reset by peer" >&2; exit 1; }\n')
        stub.chmod(0o755)
        python = tmp / "venv/bin/python"
        python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        python.chmod(0o755)
        pins = yaml.safe_load((ROOT / "collections/requirements.yml").read_text())["collections"]
        sources = yaml.safe_load((ROOT / "collections/git-sources.yml").read_text())["sources"]
        generated = tmp / "venv/galaxy-fallback.yml"
        assert {n: s["version"] for n, s in sources.items()} == {p["name"]: p["version"] for p in pins if p["name"] in sources}, \
            "collections/git-sources.yml follows the pins of requirements.yml (version and commit together)"
        for fails, expected_rc, expected_calls in ((0, 0, 1), (2, 0, 3), (3, 0, 4), (9, 2, 4)):
            calls = tmp / f"calls-{fails}"
            calls.write_text("")
            result = reaper.run(
                ["make", "-s", "--no-print-directory", "-C", str(ROOT), "third-party-collections", f"VENV={tmp / 'venv'}",
                 "GALAXY_RETRY_PAUSE=0", f"THIRD_PARTY_COLLECTIONS_DIR={tmp / 'collections'}"],
                capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "STUB_CALLS": str(calls), "STUB_FAILS": str(fails)})
            lines = calls.read_text().splitlines()
            assert (result.returncode, len(lines)) == (expected_rc, expected_calls), (fails, result.returncode, lines, result.stderr)
            assert set(lines[:3]) == {f"collection install -r collections/requirements.yml -p {tmp / 'collections'}"}, lines
            assert ("again in 0 s" in result.stderr) == (fails > 0), result.stderr
            assert ("ansible-galaxy failed 3 times" in result.stderr) == (expected_calls == 4), result.stderr
            assert generated.exists() == (expected_calls == 4), "the Git sources only once Galaxy failed every attempt"
            if expected_calls == 4:  # the same collections, those with a source of the pinned version from its commit
                assert lines[3] == f"collection install -r {generated} -p {tmp / 'collections'}", lines
                asked = json.loads(generated.read_text())["collections"]
                assert asked == [{"name": sources[p["name"]]["repository"], "type": "git", "version": sources[p["name"]]["commit"]}
                                 if p["name"] in sources else p for p in pins], asked
        # The generator failing is a failure: nothing is installed from what it did not write.
        python.write_text("#!/bin/sh\nexit 1\n")
        calls = tmp / "calls-generator"
        calls.write_text("")
        result = reaper.run(
            ["make", "-s", "--no-print-directory", "-C", str(ROOT), "third-party-collections", f"VENV={tmp / 'venv'}",
             "GALAXY_RETRY_PAUSE=0", f"THIRD_PARTY_COLLECTIONS_DIR={tmp / 'collections'}"],
            capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "STUB_CALLS": str(calls), "STUB_FAILS": "3"})
        assert (result.returncode, len(calls.read_text().splitlines())) == (2, 3), result.stderr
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

    # Filesystem, mount, packages, services: same arguments.
    for module in ("community.general.filesystem", "ansible.posix.mount", "ansible.builtin.apt",
                   "ansible.builtin.systemd_service"):
        old_args = module_args(tasks(old_role), module, old_vars)
        assert old_args and old_args == module_args(tasks(new_role), module, new_vars), module
    # The disk check: the same path, and since 0.3.0 a symbolic link (/dev/disk/by-id/...) followed to its device
    # (changelog 0.3.0, "For consumers"): the former arguments plus `follow: true`, nothing else.
    old_stat = module_args(tasks(old_role), "ansible.builtin.stat", old_vars)
    assert old_stat and module_args(tasks(new_role), "ansible.builtin.stat", new_vars) == [
        {**args, "follow": True} for args in old_stat], "the disk check: same path, link followed"
    # The same handlers, but "Reload firewall" reloads nftables instead of restarting it (0.3.0: a restart flushed
    # every table, NFS briefly open to everyone): `state: reloaded`, the one difference.
    old_handlers, new_handlers = load(old_role / "handlers/main.yml"), load(new_role / "handlers/main.yml")
    expected = [{**h, "ansible.builtin.systemd_service": {**h["ansible.builtin.systemd_service"], "state": "reloaded"}}
                if h["name"] == "Reload firewall" else h for h in old_handlers]
    assert [h["name"] for h in old_handlers].count("Reload firewall") == 1
    assert old_handlers[[h["name"] for h in old_handlers].index("Reload firewall")]["ansible.builtin.systemd_service"] == {
        "name": "nftables", "state": "restarted"}, "the former handler restarted nftables"
    assert new_handlers == expected, f"same handlers but the firewall reload:\n{new_handlers}"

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
    assert len(users) == 12, [p.name for p, _ in users]
    for playbook, play in users:
        assert play["vars"]["headless_baseline_hostname"] == "{{ stage_a_hostname }}", playbook.name


def test_guest_base_equivalent():
    """Since 0.3.0 the role reads ansible_facts['system'], not the injected ansible_system (deprecated by
    ansible-core 2.21): the former role gets the host variable, the collection's only the fact, and StrictUndefined
    refuses a role that still reads the variable."""
    old_role, new_role = OLD / "guest_base", NEW / "roles/guest_base"
    for system in ("Linux", "Win32NT", "Darwin"):
        old_vars = scope({"inventory_hostname": "guest-1", "ansible_system": system})
        new_vars = scope({**load(new_role / "defaults/main.yml"), "inventory_hostname": "guest-1", "ansible_facts": {"system": system}})
        if system != "Darwin":
            for name, modules in (("linux.yml", ("ansible.builtin.package", "ansible.builtin.service", "ansible.builtin.hostname")),
                                  ("windows.yml", ("ansible.windows.win_hostname",))):
                for module in modules:
                    old_args = module_args(tasks(old_role, name), module, old_vars)
                    assert old_args and old_args == module_args(tasks(new_role, name), module, new_vars), (name, module)
        # The OS check and the dispatch decide the same for each system, with the same message.
        assert dispatch(tasks(old_role), old_vars) == dispatch(tasks(new_role), new_vars), system
    old_main, new_main = tasks(old_role), tasks(new_role)
    assert [{k: v for k, v in t.items() if k != "when"} for t in old_main if "ansible.builtin.assert" not in t] == [
        {k: v for k, v in t.items() if k != "when"} for t in new_main if "ansible.builtin.assert" not in t], "same dispatch"
    assert not re.search(r"\bansible_system\b", (new_role / "tasks/main.yml").read_text()), "the fact, not the variable"


def runner_instances():
    """(where, instance) for every forgejo_runner_instances entry this repository passes to doku.infra.forgejo_runner:
    the CI runner play's two instances, the CT301 bootstrap play's list and CT301's vars file."""
    found = []
    ci = load(PLAYBOOKS / "configure-ci-runner.yml")[0]["vars"]
    found += [(f"configure-ci-runner.yml {key}", ci[key]) for key in ("ci_runner_main_instance", "ci_runner_publish_instance")]
    assert set(re.findall(r"ci_runner_\w+_instance", ci["forgejo_runner_instances"])) == {
        "ci_runner_main_instance", "ci_runner_publish_instance"}, "the play's instances are the two above"
    for play in load(PLAYBOOKS / "bootstrap-forgejo-runner-migration.yml"):
        found += [("bootstrap-forgejo-runner-migration.yml", i) for i in (play.get("vars") or {}).get("forgejo_runner_instances") or []]
    found += [("vars/forgejo-runner-ct301.yml", i) for i in load(ROOT / "ansible/vars/forgejo-runner-ct301.yml")["forgejo_runner_instances"]]
    return found


def test_forgejo_runner_inputs_pass_the_argument_spec():
    """doku.infra 0.3.0 refuses, before its first task, an instance with a missing required key, an unknown key, a
    checksum not `<algorithm>:<digest>` and a shutdown timeout not seconds, minutes or hours (changelog 0.3.0, "For
    consumers": every instance uses only the README's keys, the checksum keeps the `sha256:<digest>` form)."""
    spec = load(NEW / "roles/forgejo_runner/meta/argument_specs.yml")["argument_specs"]["main"]["options"]
    keys = spec["forgejo_runner_instances"]["options"]
    required = {k for k, v in keys.items() if v.get("required")}
    instances = runner_instances()
    assert len(instances) >= 4, instances
    for where, instance in instances:
        assert set(instance) <= set(keys), f"{where}: keys the role refuses: {sorted(set(instance) - set(keys))}"
        assert required <= set(instance), f"{where}: required keys missing: {sorted(required - set(instance))}"
    checksum = load(ROOT / "ansible/vars/forgejo-runner.yml")["forgejo_runner_checksum"]
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", checksum), "the `sha256:<digest>` form, lower-case"
    timeout = load(PLAYBOOKS / "configure-ci-runner.yml")[0]["vars"]["ci_runner_shutdown_timeout"]
    assert re.fullmatch(r"[1-9][0-9]*[smh]", timeout), "seconds, minutes or hours, nothing else (no trailing newline)"


def dispatch(task_list, variables):
    """What guest_base's main tasks decide for a host: the OS check's outcome and message, then the task files included."""
    decided = []
    for task in task_list:
        if "ansible.builtin.assert" in task:
            check = task["ansible.builtin.assert"]
            passed = all(condition(c, variables) for c in check["that"])
            decided.append(("assert", passed, None if passed else ENV.from_string(check["fail_msg"]).render(**variables)))
        elif "when" not in task or condition(task["when"], variables):
            decided.append(("include", task.get("ansible.builtin.include_tasks")))
    return decided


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

# ───────────────────────── no new copy of what a published package owns (TASK-109, WP #358) ─────────────────────────
# Each allow-list is exact: a new copy fails, and so does an entry whose copy is gone. Add one only with a reason and
# the work package that accepted it (test_exceptions_are_explained). docs/guides/shared-building-blocks.md.

# Local OpenTofu modules that declare a Proxmox guest. The published modules are doku-tofu-modules'.
LOCAL_VM_MODULES = {
    "terraform/modules/headless-vm": "the retired copy, kept only for the Stage A root pve-lab-k3s (guests deleted on "
                                     "2026-11-21, never applied again); deleted together with that root (WP #353)",
}
LOCAL_VM_MODULE_USERS = {"terraform/stacks/pve-lab-k3s"}
LEGACY = "legacy Terraform root (ADR-007), frozen: its directory is never touched"
# Roots with their own VM resource. Every live root of the headless cloud-image shape calls a doku-tofu-modules module.
INLINE_VM_ROOTS = {
    "terraform/stacks/ci-disposable": "empty CI probe, outside the module's shape (gap table, table B) (WP #353)",
    "terraform/stacks/home-assistant": "appliance without cloud-init, outside the module's shape (gap table, table B) "
                                       "(WP #353)",
    "terraform/stacks/pve-management-control": "installer from an ISO, outside the module's shape (gap table, table B); "
                                               "its state exists only on the workstation (WP #353)",
    **dict.fromkeys(("terraform/stacks/deb13-monitoring", "terraform/stacks/pve-lab-controller",
                     "terraform/stacks/pve-lab-workstations"), f"{LEGACY} (WP #353)"),
    "terraform/examples/cloud-image-vm": "legacy Terraform example, validated by the terraform-validate check (WP #353)",
}
# Roots with their own container resource: only legacy roots; every live one calls lxc-container or
# lxc-container-host-mounts.
INLINE_CONTAINER_ROOTS = dict.fromkeys(
    ("terraform/stacks/pve-compute-forgejo-runner", "terraform/stacks/pve-compute-forgejo-runner-migration",
     "terraform/stacks/pve-core-garage", "terraform/stacks/pve-core-tfstate", "terraform/stacks/pve-core-windmill",
     "terraform/stacks/pve-tailscale-routers"),
    f"{LEGACY}, behind LEGACY_ENDPOINT_GUARD or RETIRED_ROOT (WP #354)")
# Top-level definitions that share a name with something a doku_* package provides and are not a copy of it.
PACKAGE_NAMESAKES = {
    ("scripts/merge-gate-steps.py", "PlanError"): "the gate's step plan, not a NetBox plan (WP #358)",
    ("scripts/disposable-vm.py", "host"): "a host name helper of the disposable VM workflow (WP #358)",
    ("scripts/openproject-structure.py", "Plan"): "the OpenProject structure plan (WP #358)",
    ("scripts/openproject_config.py", "ConfigError"): "the OpenProject configuration's own error (WP #358)",
    ("scripts/openproject_dispatch.py", "ConfigError"): "the dispatcher's own error (WP #358)",
    ("scripts/truenas-vms.py", "Plan"): "the TrueNAS VM plan (WP #358)",
    ("scripts/netbox-sync.py", "discover"): "the CLI step that calls doku_netbox.observe.discover (WP #358)",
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
    "scripts/pbs-alert-check.py": "curl over SSH for one Alertmanager call; NetBox leases through the doku-netbox CLI",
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
# Every way the Proxmox providers declare a guest, not only the two types in use.
VM_RESOURCE = re.compile(
    r'^\s*resource\s+"(?:proxmox_virtual_environment_(?:vm2?|cloned_vm)|proxmox_(?:cloned_)?vm|proxmox_vm_qemu)"', re.M)
CONTAINER_RESOURCE = re.compile(r'^\s*resource\s+"(?:proxmox_virtual_environment_container|proxmox_lxc)"', re.M)
MODULE_BLOCK = re.compile(r'^module\s+"[^"]+"\s*\{', re.M)
MODULES_REPOSITORY = "git.doku-lab.net/doku-automation/doku-tofu-modules"
PINNED_MODULE = re.compile(r'^  source\s*=\s*"git::https://' + re.escape(MODULES_REPOSITORY)
                           + r'\.git//modules/[a-z0-9-]+\?ref=[0-9a-f]{40}" # v\d+\.\d+\.\d+$')
MODULE_SOURCE = re.compile(r'^\s*source\s*=\s*"([^"]+)"', re.M)
# The commit of each doku-tofu-modules release a root may pin (F12 of the Phase 2 review, #820): a pin names a commit
# and, in its comment, a tag; the two must agree. A new release enters here with the commit its tag points to (the
# release page, or `git ls-remote --tags` on the repository: the peeled ^{} line of an annotated tag).
MODULE_RELEASES = {
    "v1.3.0": "17faee8c5aa8e12fcc6cc9e7255ee8b3b250a3f7",
    "v1.4.0": "3c6e3e7f05fc9869c393398744fb554b0348ca38",
    "v1.5.0": "80924c4ac37979997d451f454bfcae49cb139740",
    "v1.6.0": "6951f412beafdf0c1349eb0ced53c280383284d4",
}
# The one release every root pins (#820, group D of the review): one pin to reason about; a bump moves every root at
# once, with a plan per root.
MODULE_RELEASE = "v1.6.0"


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


def terraform_files(base=None):
    """(directory, text) of every OpenTofu/Terraform file, of the repository or of a case's tree."""
    base = base or ROOT
    for top in ("terraform", "modules", "stacks", "services"):
        for pattern in ("*.tf", "*.tofu"):
            for path in sorted((base / top).rglob(pattern)):
                if ".terraform" not in path.parts:
                    yield path.parent.relative_to(base).as_posix(), path.read_text()


def check_guests(files):
    """No guest resource outside the listed local module and roots, and no list entry left without its copy."""
    found_modules, found_roots, users, container_roots = set(), set(), set(), set()
    for directory, text in files:
        in_module = "/modules/" in f"/{directory}/"
        if CONTAINER_RESOURCE.search(text):
            (found_modules if in_module else container_roots).add(directory)
        if VM_RESOURCE.search(text):
            (found_modules if in_module else found_roots).add(directory)
        for source in MODULE_SOURCE.findall(text):
            if source.startswith(".") and posixpath.normpath(posixpath.join(directory, source)) in LOCAL_VM_MODULES:
                users.add(directory)
    assert found_modules == set(LOCAL_VM_MODULES), \
        f"a local guest module besides the allow-list: {sorted(found_modules - set(LOCAL_VM_MODULES))}; use doku-tofu-modules"
    assert users == LOCAL_VM_MODULE_USERS, f"roots on the retired local module: {sorted(users)}; pin doku-tofu-modules by commit"
    assert found_roots == set(INLINE_VM_ROOTS), (
        f"new inline VM resource: {sorted(found_roots - set(INLINE_VM_ROOTS))} (use doku-tofu-modules headless-vm); "
        f"gone, remove from INLINE_VM_ROOTS: {sorted(set(INLINE_VM_ROOTS) - found_roots)}")
    assert container_roots == set(INLINE_CONTAINER_ROOTS), (
        f"new inline container resource: {sorted(container_roots - set(INLINE_CONTAINER_ROOTS))} (use doku-tofu-modules "
        f"lxc-container); gone, remove from INLINE_CONTAINER_ROOTS: "
        f"{sorted(set(INLINE_CONTAINER_ROOTS) - container_roots)}")


def check_module_pins(files, release=None):
    """Every module block is a local path or doku-tofu-modules at a full commit with its tag in a comment, and with
    `release`, that one release in every root. Returns the directories that use the shared modules."""
    users, tags = set(), {}
    for directory, text in files:
        for block in MODULE_BLOCK.finditer(text):
            body = _block_body(text, block.end() - 1)
            sources = [line for line in body.splitlines() if re.match(r"  source\s*=", line)]
            assert len(sources) == 1, f"{directory}: a module block with {len(sources)} source arguments"
            if re.match(r'  source\s*=\s*"\.{1,2}/', sources[0]):
                continue
            assert PINNED_MODULE.match(sources[0]), (
                f'{directory}: {sources[0].strip()}: a shared module is doku-tofu-modules at "?ref=<40 hex>" # vX.Y.Z')
            commit, tag = re.search(r"\?ref=([0-9a-f]{40})\" # (v[0-9.]+)$", sources[0]).groups()
            assert MODULE_RELEASES.get(tag) == commit, (
                f"{directory}: pins {commit[:12]} as {tag}, but {tag} is "
                f"{MODULE_RELEASES[tag][:12] if tag in MODULE_RELEASES else 'not a release in MODULE_RELEASES'}: the commit "
                "and the tag in its comment must name the same release")
            users.add(directory)
            tags.setdefault(tag, set()).add(directory)
    if release is not None:
        others = {tag: sorted(roots) for tag, roots in tags.items() if tag != release}
        assert not others, f"every root pins doku-tofu-modules {release} (MODULE_RELEASE); others: {others}"
    return users


def role_names(node):
    """Every role a playbook or task file names: `roles:`, include_role and import_role, role dependencies."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("roles", "dependencies") and isinstance(value, list):
                for entry in value:
                    yield entry if isinstance(entry, str) else entry.get("role") or entry.get("name")
            if key.rsplit(".", 1)[-1] in ("include_role", "import_role") and isinstance(value, dict):
                yield value.get("name")
            yield from role_names(value)
    elif isinstance(node, list):
        for item in node:
            yield from role_names(item)


def check_roles(owned, base=None):
    """A role the collection owns exists nowhere in the repository and is only named as doku.infra.<role>."""
    base = base or ROOT
    ansible = base / "ansible"
    for path in sorted(ansible.rglob("*")):
        relative = path.relative_to(ansible)
        if "collections" in relative.parts:
            continue
        if path.is_dir() and path.parent.name == "roles":
            assert path.name not in owned, f"{path.relative_to(base)}: a role doku.infra owns"
        elif path.suffix in (".yml", ".yaml") and (relative.parts[0] == "playbooks" or "roles" in relative.parts):
            for name in role_names(yaml.load(path.read_text(), Loader=AnsibleLoader)):
                assert name not in owned, f"{path.relative_to(base)}: {name} unqualified; use doku.infra.{name}"


def check_package_copies(base=None):
    """No module of a doku_* package in the repository's code, by its name or by a name the repository imports from it."""
    base = base or ROOT
    trees = {}
    for top in ("scripts", "windmill", "services", "ansible"):
        for path in sorted((base / top).rglob("*.py")):
            relative = path.relative_to(base)
            if "collections" in relative.parts:
                continue
            assert not any(re.fullmatch(r"doku_\w+(\.py)?", part) for part in relative.parts), \
                f"{relative.as_posix()}: a doku package's module in the repository; install the pinned package"
            trees[relative.as_posix()] = ast.parse(path.read_text())
    provided = {alias.name for tree in trees.values() for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("doku_") for alias in node.names}
    found = {(name, node.name) for name, tree in trees.items() for node in tree.body
             if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in provided}
    allowed = set(PACKAGE_NAMESAKES) if base == ROOT else set()
    assert found == allowed, (
        f"defines what a doku package provides: {sorted(found - allowed)} (import it, or extend the package and bump "
        f"the pin); gone, remove from PACKAGE_NAMESAKES: {sorted(allowed - found)}")


def check_inventory(module_users, rows):
    """Each shared pin is named by a row of Renovate's coverage inventory (services/renovate/coverage.yaml)."""
    def deps(row):
        dep = row.get("dep") or []
        return [dep] if isinstance(dep, str) else dep

    def row_files(row):
        return [row["file"], *row.get("covers", [])]

    for directory in sorted(module_users):
        assert any(MODULES_REPOSITORY in deps(r) and any(fnmatch.fnmatchcase(f"{directory}/main.tf", f) for f in row_files(r))
                   for r in rows), f"{directory}: uses a shared module and no coverage.yaml row for it covers the root"
    packages = re.findall(r"^(doku-[a-z-]+)==", (ROOT / "requirements-doku.txt").read_text(), re.M)
    assert packages, "requirements-doku.txt names no package"
    for name in packages:
        assert any(name in deps(r) for r in rows), f"{name}: no coverage.yaml row names it"
    for pin in load(REQUIREMENTS)["collections"]:
        assert any(pin["name"] in deps(r) for r in rows), f"{pin['name']}: no coverage.yaml row names this release"


def refused(check, *args, needle):
    try:
        check(*args)
    except AssertionError as error:
        assert needle in str(error), (needle, str(error))
        return
    raise AssertionError(f"{check.__name__} accepted a case that must fail ({needle})")


def test_exceptions_are_explained():
    for allowed in (LOCAL_VM_MODULES, INLINE_VM_ROOTS, INLINE_CONTAINER_ROOTS, PACKAGE_NAMESAKES):
        for entry, reason in allowed.items():
            assert re.search(r"\(WP #\d+\)$", reason) and len(reason) > 20, f"{entry}: reason and (WP #n), got {reason!r}"


def test_guard_cases():
    """The guard fails where it must: on the real tree with an exception taken away, and on synthetic copies."""
    files = list(terraform_files())
    for allowed in (INLINE_VM_ROOTS, INLINE_CONTAINER_ROOTS, LOCAL_VM_MODULES):
        for root in list(allowed):
            reason = allowed.pop(root)
            try:
                refused(check_guests, files, needle=root)  # unlisted while it still defines a guest
            finally:
                allowed[root] = reason
    for allowed in (INLINE_VM_ROOTS, INLINE_CONTAINER_ROOTS):
        allowed["terraform/stacks/gone"] = "a case (WP #358)"
        try:
            refused(check_guests, files, needle="gone, remove from")
        finally:
            del allowed["terraform/stacks/gone"]
    for kind in ("proxmox_virtual_environment_vm", "proxmox_virtual_environment_vm2",
                 "proxmox_virtual_environment_cloned_vm", "proxmox_virtual_environment_container", "proxmox_vm_qemu"):
        for directory in ("terraform/stacks/new", "terraform/modules/new"):
            refused(check_guests, [*files, (directory, f'resource "{kind}" "x" {{}}\n')], needle=directory)

    shared = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm"
    commit = MODULE_RELEASES["v1.4.0"]
    block = 'module "x" {{\n  source = "{}"{}\n}}\n'.format
    root = "terraform/stacks/new"
    assert check_module_pins([(root, block(f"{shared}?ref={commit}", " # v1.4.0"))]) == {root}
    # F12 (#820): a commit that is not its tag's, a tag that is not a known release.
    for source, comment, needle in ((f"{shared}?ref={commit}", " # v1.3.0", "but v1.3.0 is 17faee8c5aa8"),
                                    (f"{shared}?ref={'0' * 40}", " # v1.4.0", "pins 000000000000 as v1.4.0"),
                                    (f"{shared}?ref={commit}", " # v9.9.9", "not a release in MODULE_RELEASES")):
        refused(check_module_pins, [(root, block(source, comment))], needle=needle)
    assert check_module_pins([(root, block("../../modules/media-datastore", ""))]) == set()
    # #820: one release in every root.
    latest = block(f"{shared}?ref={MODULE_RELEASES[MODULE_RELEASE]}", f" # {MODULE_RELEASE}")
    assert check_module_pins([(root, latest), ("terraform/stacks/other", latest)], MODULE_RELEASE) == {
        root, "terraform/stacks/other"}
    refused(check_module_pins, [(root, latest), ("terraform/stacks/old", block(f"{shared}?ref={commit}", " # v1.4.0"))],
            MODULE_RELEASE, needle="others: {'v1.4.0': ['terraform/stacks/old']}")
    for source, comment in ((f"{shared}?ref=v1.3.0", " # v1.3.0"), (shared, ""), (f"{shared}?ref={commit}", ""),
                            ("terraform-aws-modules/vpc/aws", ""),
                            (f"git::https://example.org/other.git//modules/x?ref={commit}", " # v1.0.0")):
        refused(check_module_pins, [(root, block(source, comment))], needle=root)
    refused(check_inventory, {root}, load(ROOT / "services/renovate/coverage.yaml")["components"], needle="covers the root")
    refused(check_inventory, set(), [], needle="no coverage.yaml row")

    owned = {"guest_base"}
    for relative, content in (
            ("ansible/roles/guest_base/tasks/main.yml", "[]\n"),
            ("ansible/playbooks/roles/guest_base/tasks/main.yml", "[]\n"),
            ("ansible/playbooks/p.yml", "- hosts: all\n  roles: [guest_base]\n"),
            ("ansible/playbooks/p.yml", "- hosts: all\n  tasks:\n    - ansible.builtin.include_role: {name: guest_base}\n"),
            ("ansible/roles/r/tasks/main.yml", "- block:\n    - import_role: {name: guest_base}\n"),
            ("ansible/roles/r/meta/main.yml", "dependencies:\n  - role: guest_base\n")):
        with tempfile.TemporaryDirectory(prefix="guard-case-") as directory:
            target = Path(directory) / relative
            target.parent.mkdir(parents=True)
            target.write_text(content)
            refused(check_roles, owned, Path(directory), needle="guest_base")

    use = "from doku_netbox.client import NetBox\n"
    for files_of_case in ({"scripts/doku_netbox/client.py": ""}, {"scripts/doku_secrets.py": ""},
                          {"scripts/use.py": use, "scripts/netbox_client.py": "class NetBox:\n    pass\n"},
                          {"windmill/f/x/use.py": use + "\ndef NetBox():\n    pass\n"}):
        with tempfile.TemporaryDirectory(prefix="guard-case-") as directory:
            for relative, content in files_of_case.items():
                target = Path(directory) / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content)
            refused(check_package_copies, Path(directory), needle="package")


def test_no_new_copies():
    files = list(terraform_files())
    check_guests(files)
    check_inventory(check_module_pins(files, MODULE_RELEASE), load(ROOT / "services/renovate/coverage.yaml")["components"])
    check_package_copies()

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

    # Every role of the installed collection belongs to the collection only.
    owned = sorted(p.name for p in (NEW / "roles").iterdir() if p.is_dir())
    assert set(FORMER_ROLES) <= set(owned), owned
    check_roles(set(owned))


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
    test_git_sources()
    test_third_party_install_retries()
    test_nfs_server_files_byte_identical()
    test_headless_baseline_equivalent()
    test_guest_base_equivalent()
    test_forgejo_runner_inputs_pass_the_argument_spec()
    test_playbooks_use_the_collection()
    test_no_new_copies()
    test_exceptions_are_explained()
    test_guard_cases()
    print("PASS: doku.infra pinned and installed as released, reinstalled by every live target; the Galaxy install retried; nfs_server files byte-identical, "
          f"headless_baseline and guest_base equivalent to the former roles of {FORMER_ROLES_COMMIT[:7]} (0.3.0's documented "
          "changes only); the runner instances, checksum and shutdown timeout within forgejo_runner's argument spec; "
          "playbooks use the collection; no new local VM module, inline VM or container root, Proxmox or NetBox HTTP client, "
          "or role the collection owns; every module at a commit, every shared pin in Renovate's inventory, every exception with "
          "its reason and work package")


if __name__ == "__main__":
    main()
