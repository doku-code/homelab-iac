#!/usr/bin/env python3
"""Offline tests of the shared installation media's guards (TASK-067).

- scripts/tofu-plan-policy.py: a plan that deletes or replaces a download, or that changes the storage definition, is
  refused; plans that only add downloads, or show no change, pass.
- terraform/stacks/pve-media-storage/media-storage.json keeps the operator's decisions, and the printed `pvesm add`
  command is the one in the guide.
- terraform/stacks/pve-media/retired-images.yaml is well formed.
- The Make targets run the plan policy before every apply and the definition root only as a controlled operation.
"""

import copy
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


policy = load("tofu_plan_policy", "scripts/tofu-plan-policy.py")
storage = load("pve_media_storage", "scripts/pve-media-storage.py")


def change(address, kind, *actions):
    return {"address": address, "type": kind, "change": {"actions": list(actions)}}


def plan(*changes):
    return {"format_version": "1.2", "resource_changes": list(changes)}


def run_policy(document, *args):
    out, err = io.StringIO(), io.StringIO()
    code = policy.main(["-", *args], stdin=io.StringIO(json.dumps(document)), out=out, err=err)
    return code, out.getvalue() + err.getvalue()


def test_plan_policy_downloads():
    rule = ("--forbid-delete", "proxmox_download_file")
    add = change('proxmox_download_file.image["debian-13"]', "proxmox_download_file", "create")
    keep = change('proxmox_download_file.image["tmpl"]', "proxmox_download_file", "no-op")
    assert run_policy(plan(add, keep), *rule) == (0, "plan policy: ok\n")
    assert run_policy(plan(), *rule)[0] == 0
    dropped = change('proxmox_download_file.image["old"]', "proxmox_download_file", "delete")
    code, text = run_policy(plan(add, dropped), *rule)
    assert code == 3 and 'proxmox_download_file.image["old"]: delete refused' in text and "debian-13" not in text, text
    for actions in (("delete", "create"), ("create", "delete")):
        code, text = run_policy(plan(change('proxmox_download_file.image["x"]', "proxmox_download_file", *actions)), *rule)
        assert code == 3 and "replace refused" in text, text
    # The rule is per type: another type's delete is not this rule's business.
    assert run_policy(plan(change("terraform_data.x", "terraform_data", "delete")), *rule)[0] == 0


def test_plan_policy_definition_reconciles_only():
    assert run_policy(plan(change("proxmox_storage_nfs.media", "proxmox_storage_nfs", "no-op")), "--no-change")[0] == 0
    for actions in (("create",), ("update",), ("delete",), ("delete", "create")):
        code, text = run_policy(plan(change("proxmox_storage_nfs.media", "proxmox_storage_nfs", *actions)), "--no-change")
        assert code == 3 and "change it with pvesm as root" in text, (actions, text)


def test_plan_policy_input_and_secrecy():
    assert run_policy(plan(), )[0] == 2, "no rule given"
    out, err = io.StringIO(), io.StringIO()
    assert policy.main(["-", "--no-change"], stdin=io.StringIO("not json"), out=out, err=err) == 2
    assert policy.main(["-", "--no-change"], stdin=io.StringIO("[]"), out=out, err=err) == 2
    secret = plan(change("proxmox_storage_nfs.media", "proxmox_storage_nfs", "update"))
    secret["resource_changes"][0]["change"]["after"] = {"password": "s3cret-value"}
    assert "s3cret-value" not in run_policy(secret, "--no-change")[1]


def test_definition_keeps_the_decisions():
    definition = json.loads((ROOT / "terraform/stacks/pve-media-storage/media-storage.json").read_text())
    assert storage.check(definition) == []
    assert "snippets" not in definition["content"], "no snippets until a consumer needs them (TASK-083 may)"
    for key, value in (("content", ["iso", "images"]), ("content", ["iso", "snippets"]), ("nodes", ["pve-core"]),
                       ("options", "vers=4.2,soft"), ("options", "vers=4.2"), ("server", "192.168.0.14"),
                       ("export", "/mnt/tank/plex_media"), ("path", "/srv/media")):
        broken = copy.deepcopy(definition)
        broken[key] = value
        assert storage.check(broken), (key, value)


def test_printed_command_is_the_guide_command():
    definition = storage.load()
    command = storage.add_command(definition)
    assert command == ("pvesm add nfs media --server 192.168.0.13 --export /mnt/backup-pool/media --path /mnt/pve/media "
                       "--options vers=4.2,hard,timeo=600,retrans=2 --content import,iso,vztmpl "
                       "--nodes pve-compute,pve-core,pve-infra,pve-lab,pve-management")
    guide = (ROOT / "docs/guides/proxmox-installation-media.md").read_text()
    assert command in guide, "the guide shows the command the script prints"
    verify = storage.verify_commands(definition)
    assert len(verify) == 5 and all("pvesm status --storage media" in v and "findmnt" in v for v in verify)
    assert [v.split("@")[1].split(" ")[0] for v in verify] == ["192.168.0.10", "192.168.0.11", "192.168.0.12", "192.168.0.14", "192.168.0.16"]
    result = subprocess.run(["python3", str(ROOT / "scripts/pve-media-storage.py"), "command"], capture_output=True, text=True)
    assert result.returncode == 0 and result.stdout.strip() == command
    assert subprocess.run(["python3", str(ROOT / "scripts/pve-media-storage.py"), "run"], capture_output=True).returncode == 2


def test_retired_record():
    record = yaml.safe_load((ROOT / "terraform/stacks/pve-media/retired-images.yaml").read_text())
    assert isinstance(record.get("retired"), list)
    for entry in record["retired"]:
        assert set(entry) == {"key", "volume", "retired", "reason", "state_rm", "file_removed"}, entry
        assert re.match(r"^media:(iso|vztmpl|import)/[A-Za-z0-9._-]+$", entry["volume"]) and "state rm" in entry["state_rm"]
    example = (ROOT / "terraform/stacks/pve-media/terraform.tfvars.example").read_text()
    for entry in record["retired"]:
        assert f"{entry['key']} =" not in example, f"retired key {entry['key']} is still in the example"


EXAMPLE_TEST = """mock_provider "proxmox" {}
variables {
  media_observed = [{ id = "media", active = true, shared = true, content_types = ["iso", "vztmpl", "import"] }]
}
run "the_example_plans" {
  command = plan
  assert {
    condition     = length(proxmox_download_file.image) >= 1 && alltrue([for k, f in proxmox_download_file.image : f.datastore_id == "media"])
    error_message = "The example holds at least one image, downloaded into media."
  }
}
"""


def test_tfvars_example_is_complete():
    """The checklist copies the example as the first terraform.tfvars: it must carry the endpoint and real images,
    and satisfy every validation of the root (planned against a mocked provider, the example as terraform.tfvars)."""
    example = (ROOT / "terraform/stacks/pve-media/terraform.tfvars.example").read_text()
    assert re.search(r'^proxmox_endpoint\s*=\s*"https://192\.168\.0\.10:8006/"', example, flags=re.M), "endpoint"
    checksums = re.findall(r'checksum\s*=\s*"([0-9a-f]+)"', example)
    assert len(checksums) >= 1 and all(len(c) == 128 for c in checksums), "at least one image, each with its sha512"
    assert len(re.findall(r'checksum_algorithm\s*=\s*"sha512"', example)) == len(checksums)
    tofu = shutil.which("tofu")
    assert tofu, "tofu is needed to check the example against the root's validations"
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp)
        for part in ("terraform/stacks/pve-media", "terraform/modules/media-datastore"):
            shutil.copytree(ROOT / part, tree / part, ignore=shutil.ignore_patterns(".terraform", "terraform.tfvars", "*.tfstate*", "*.tfplan"))
        root = tree / "terraform/stacks/pve-media"
        shutil.rmtree(root / "tests")
        (root / "tests").mkdir()
        (root / "tests/example.tftest.hcl").write_text(EXAMPLE_TEST)
        (root / "terraform.tfvars").write_text(example)
        env = {**os.environ, "TF_DATA_DIR": str(tree / "data"), "TF_IN_AUTOMATION": "1"}
        init = subprocess.run([tofu, f"-chdir={root}", "init", "-backend=false", "-input=false", "-lockfile=readonly", "-no-color"],
                              env=env, capture_output=True, text=True)
        assert init.returncode == 0, init.stderr
        result = subprocess.run([tofu, f"-chdir={root}", "test", "-no-color"], env=env, capture_output=True, text=True)
        assert result.returncode == 0 and "1 passed, 0 failed" in result.stdout, result.stdout + result.stderr


def test_host_metrics_skip_the_media_mount():
    """A stalled NAS must not stall the hosts' collector: the filesystem collector never stats an NFS mount or a
    Proxmox storage mount (node_exporter filters by type and mount point before statfs)."""
    import jinja2  # the controller environment's own (Ansible renders the role with it)

    template = (ROOT / "ansible/roles/alloy_agent/templates/config.alloy.j2").read_text()
    defaults = yaml.safe_load((ROOT / "ansible/roles/alloy_agent/defaults/main.yml").read_text())
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)
    env.filters["bool"] = bool
    # The two lines are rendered, not cut out of the text: they carry the workstation's variant (TASK-125) as Jinja
    lines = {name: re.search(rf'^\s*{name}\s*=\s*(".*")\s*$', template, re.M).group(1) for name in ("fs_types_exclude", "mount_points_exclude")}
    for workstation in (False, True):
        types, points = (env.from_string(lines[name]).render(**{**defaults, "alloy_agent_workstation": workstation}).strip('"')
                         for name in ("fs_types_exclude", "mount_points_exclude"))
        assert re.search(types, "nfs") and re.search(types, "nfs4") and not re.search(types, "ext4"), (workstation, types)
        assert bool(re.search(types, "tmpfs")) is not workstation, "tmpfs is measured on the workstation only"
        assert re.search(points, "/mnt/pve/media") and re.search(points, "/mnt/pve") and not re.search(points, "/"), (workstation, points)
        assert not re.search(points, "/var/lib/vz") and not re.search(points, "/mnt/data"), (workstation, points)
        assert bool(re.search(points, "/srv/agent-work/x")) is workstation and bool(re.search(points, "/home/ubuntu")) is workstation
    assert "filesystem" in yaml.safe_load((ROOT / "ansible/roles/alloy_agent/defaults/main.yml").read_text())["alloy_agent_collectors"]


def target(makefile, name):
    match = re.search(rf"^{re.escape(name)}:.*?(?=^\S|\Z)", makefile, flags=re.S | re.M)
    assert match, name
    return match.group(0)


def test_make_targets():
    makefile = (ROOT / "Makefile").read_text()
    for name in ("pve-media-plan", "pve-media-apply"):
        body = target(makefile, name)
        assert "tofu-plan-policy.py" in body and "--forbid-delete proxmox_download_file" in body, name
    apply = target(makefile, "pve-media-apply")
    assert apply.index("tofu-plan-policy.py") < apply.index(" apply "), "the policy runs before the apply"
    for name in ("pve-media-storage-import", "pve-media-storage-plan"):
        body = target(makefile, name)
        assert body.split("\n")[1].strip() == "$(PVE_MEDIA_STORAGE_REQUIRE_GRANT)", f"{name}: the grant gate comes first"
    gate = re.search(r"^define PVE_MEDIA_STORAGE_REQUIRE_GRANT\n(.*?)^endef", makefile, flags=re.S | re.M).group(1)
    assert '"$(PVE_MEDIA_STORAGE_GRANT)" = temporary' in gate and "exit 1" in gate
    assert "--no-change" in target(makefile, "pve-media-storage-plan")
    assert not re.search(r"^pve-media-storage-apply:", makefile, flags=re.M), "the definition root is never applied"
    assert "pve-media-storage.py command" in target(makefile, "pve-media-storage-command")


def remote_part():
    text = (ROOT / "scripts/haos-image.sh").read_text()
    return text.split("<<'REMOTE'\n", 1)[1].rsplit("\nREMOTE", 1)[0]


def test_haos_image_refusals_on_the_node():
    """The node-side part of haos-image.sh, run locally with fake pvesm/pvesh: every refusal is printed (set -e must
    not end the script silently) and nothing is downloaded."""
    healthy = '[{"storage":"local","shared":0,"content":"iso,import"},{"storage":"media","shared":1,"content":"import,iso,vztmpl","type":"nfs"}]'
    cases = {
        "missing": ("exit 2", "[]", "is not active"),
        "inactive": ("echo 'media nfs inactive 0 0 0 0%'", healthy, "is not active"),
        "not shared": ("echo 'media nfs active 1 1 1 1%'", healthy.replace('"shared":1', '"shared":0'), "is not shared"),
        "no import": ("echo 'media nfs active 1 1 1 1%'", healthy.replace("import,iso,vztmpl", "iso,vztmpl"), "has no import content type"),
    }
    for label, (status, listing, message) in cases.items():
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            fakes = {
                "pvesm": f'if [ "$1" = status ]; then {status}; else echo "unexpected pvesm $*" >&2; exit 9; fi',
                "pvesh": f"echo '{listing}'",
                "hostname": "echo pve-management",
                "curl": "echo downloaded > \"$(dirname \"$0\")/../curl-ran\"; exit 9",
            }
            for name, body in fakes.items():
                path = bin_dir / name
                path.write_text("#!/bin/bash\n" + body + "\n")
                path.chmod(path.stat().st_mode | stat.S_IXUSR)
            env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
            result = subprocess.run(["bash", "-s", "--", "18.4", "a" * 64, "media"], input=remote_part(), env=env,
                                    capture_output=True, text=True)
            assert result.returncode == 3 and message in result.stderr, (label, result.returncode, result.stderr)
            assert not (Path(tmp) / "curl-ran").exists(), label


def test_plan_policy_containers():
    """#820: the container roots (edge, vaultwarden, media) refuse a plan that deletes or replaces a container, in
    either order of a replacement, with the reason to look for the forcing input; an update in place passes. Fixtures
    in tests/fixtures/plan-policy/ (the replacement #805 fixed, a moved rootfs, a dropped key, an update)."""
    rule = ("--forbid-delete", "proxmox_virtual_environment_container")
    fixtures = ROOT / "tests/fixtures/plan-policy"
    for name, expected in (("container-replace-ssh-key.json", 'module.container["fixture-ct-01"].proxmox_virtual_environment_container.this: replace refused'),
                           ("container-replace-datastore.json", 'module.container["fixture-ct-02"].proxmox_virtual_environment_container.this: replace refused'),
                           ("container-delete.json", 'module.container["fixture-ct-03"].proxmox_virtual_environment_container.this: delete refused')):
        code, text = run_policy(json.loads((fixtures / name).read_text()), *rule)
        assert code == 3 and expected in text and "rootfs and data would be lost" in text, (name, text)
        assert "9001" not in text, "no attribute value printed"
    assert run_policy(json.loads((fixtures / "container-update-in-place.json").read_text()), *rule) == (0, "plan policy: ok\n")
    # The download rule keeps its own advice; an unknown type gets the generic line.
    assert "retire with `tofu state rm`" in run_policy(plan(change("proxmox_download_file.x", "proxmox_download_file", "delete")),
                                                         "--forbid-delete", "proxmox_download_file")[1]
    assert "forbidden by this root plan policy" in run_policy(plan(change("x.y", "x", "delete")), "--forbid-delete", "x")[1]


def test_plan_policy_container_create():
    """#1101: a container moved by hand between nodes is planned as a create (the provider finds none on the node its
    state names); edge and media refuse that create as they refuse a delete. A name given with --allow-create may be
    created; an update, a forget or a create of another type passes; the options are checked."""
    moved = json.loads((ROOT / "tests/fixtures/plan-policy/container-create-after-move.json").read_text())
    rule = ("--forbid-delete", "proxmox_virtual_environment_container", "--forbid-create", "proxmox_virtual_environment_container")
    code, text = run_policy(moved, *rule)
    assert code == 3 and 'module.edge["fixture-ct-04"].proxmox_virtual_environment_container.this: create refused' in text, text
    assert "moved by hand" in text and "9004" not in text and "fixture-node" not in text, text
    assert run_policy(moved, "--forbid-delete", "proxmox_virtual_environment_container")[0] == 0, "the delete rule alone lets it through (#1101)"
    assert run_policy(moved, *rule, "--allow-create", "fixture-ct-04") == (0, "plan policy: ok\n")
    assert run_policy(moved, *rule, "--allow-create", "fixture-ct-0")[0] == 3, "a name matches a whole key, never a prefix"
    assert run_policy(moved, *rule, "--allow-create", "fixture-ct-05")[0] == 3
    ct = "proxmox_virtual_environment_container"
    for actions in (("update",), ("no-op",), ("forget",)):
        assert run_policy(plan(change('module.service["a"].x.this', ct, *actions)), *rule)[0] == 0, actions
    assert run_policy(plan(change("proxmox_download_file.x", "proxmox_download_file", "create")), *rule)[0] == 0
    # A replacement stays a replacement, whatever is allowed to be created.
    code, text = run_policy(plan(change('module.service["a"].x.this', ct, "create", "delete")), *rule, "--allow-create", "a")
    assert code == 3 and "replace refused" in text, text
    assert run_policy(moved, "--forbid-delete", ct, "--allow-create", "fixture-ct-04")[0] == 2, "--allow-create needs --forbid-create"
    assert run_policy(moved, *rule, "--allow-create", "x;y")[0] == 2 and run_policy(moved, *rule, "--allow-create", "")[0] == 2
    assert run_policy(plan(), "--forbid-create", ct)[0] == 0


def container_macros(variables, state=False):
    """The container roots' macros of the Makefile, expanded by make in a scratch makefile with the given variables."""
    makefile = (ROOT / "Makefile").read_text()
    block = makefile[makefile.index("comma := ,"):makefile.index("# ─────────────────────────────────────────────\n# Edge proxy pair")]
    with tempfile.TemporaryDirectory() as tmp:
        if state:
            (Path(tmp) / "terraform.tfstate").write_text("{}")
        scratch = Path(tmp) / "macros.mk"
        scratch.write_text(block + "\nshow:\n\t@: $(info POLICY=$(call CONTAINER_POLICY,EDGE))$(info OPTIONS=$(call CONTAINER_PLAN_OPTIONS,EDGE))\n"
                           "step:\n\t$(call CONTAINER_PLAN_STEP,EDGE)\n")
        args = [f"{k}={v}" for k, v in {"EDGE_DIR": tmp, **variables}.items()]
        shown = subprocess.run(["make", "-s", "-f", str(scratch), "show", *args], capture_output=True, text=True)
        step = subprocess.run(["make", "-s", "-f", str(scratch), "step", *args], capture_output=True, text=True)
    assert shown.returncode == 0, shown.stderr
    lines = dict(line.split("=", 1) for line in shown.stdout.splitlines())
    return lines["POLICY"], lines["OPTIONS"], step


def test_container_roots_macros():
    """#1101: the create rule holds unless the root starts from an empty state on purpose or names the container; the
    adoption is two plans (refresh-only, then the import), never both at once, and a refresh needs the state."""
    deny = " --forbid-create proxmox_virtual_environment_container"
    policy_line, options, step = container_macros({}, state=True)
    assert policy_line == "--forbid-delete proxmox_virtual_environment_container" + deny and options == "" and step.returncode == 0
    assert container_macros({"EDGE_NEW_STATE": "yes"})[0] == "--forbid-delete proxmox_virtual_environment_container", "first creation"
    assert container_macros({"EDGE_NEW_STATE": "yes"}, state=True)[0].endswith(deny), "a state exists: NEW_STATE allows no create"
    assert container_macros({"EDGE_CREATE": "infra-edge-03"}, state=True)[0].endswith(deny + " --allow-create 'infra-edge-03'")
    assert container_macros({"EDGE_REFRESH_ONLY": "yes"}, state=True)[1] == " -refresh-only"
    # What the shell hands OpenTofu: one argument, the list as HCL.
    assert shlex.split(container_macros({"EDGE_ADOPT": "infra-edge-01"}, state=True)[1]) == ['-var=adopt=["infra-edge-01"]']
    assert shlex.split(container_macros({"EDGE_ADOPT": " jellyfin  seerr "}, state=True)[1]) == ['-var=adopt=["jellyfin","seerr"]']
    both = container_macros({"EDGE_REFRESH_ONLY": "yes", "EDGE_ADOPT": "infra-edge-01"}, state=True)[2]
    assert both.returncode != 0 and "two plans" in both.stderr, both.stderr
    no_state = container_macros({"EDGE_REFRESH_ONLY": "yes"})[2]
    assert no_state.returncode != 0 and "needs the state" in no_state.stderr, no_state.stderr


def test_container_roots_make_targets():
    """#820: each container root's plan runs the policy right after the plan, deleting the plan file it refuses (so no
    SHA256 is printed and nothing can be applied), before the allocation check; its apply runs it again on the saved
    plan before applying. #1101: edge and media also refuse a create (CONTAINER_POLICY), plan with the adoption options
    and check them first; vaultwarden keeps the delete rule alone."""
    makefile = (ROOT / "Makefile").read_text()
    for root, var in (("edge", "EDGE"), ("vaultwarden", "VAULTWARDEN"), ("media", "MEDIA")):
        rule = ("scripts/tofu-plan-policy.py - --forbid-delete proxmox_virtual_environment_container" if root == "vaultwarden"
                else f"scripts/tofu-plan-policy.py - $(call CONTAINER_POLICY,{var})")
        plan_body, apply_body = target(makefile, f"{root}-plan"), target(makefile, f"{root}-apply")
        line = f'@$(TOFU) -chdir=$({var}_DIR) show -json $({var}_PLAN) | $(VENV)/bin/python {rule} || {{ rm -f "$({var}_DIR)/$({var}_PLAN)"; exit 1; }}'
        assert line in plan_body, root
        if root != "vaultwarden":
            assert plan_body.index(f"$(call CONTAINER_PLAN_STEP,{var})") < plan_body.index(f"plan -input=false$(call CONTAINER_PLAN_OPTIONS,{var}) -out="), root
        assert plan_body.index(" plan -input=false") < plan_body.index(rule) < plan_body.index("NETBOX_ALLOCATION") < plan_body.index("shasum"), root
        assert apply_body.index("shasum -a 256 -c") < apply_body.index(rule) < apply_body.index(" apply -input=false"), root


def main():
    for name, test in sorted(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print(f"ok {name}")
    print("pve-media: all checks passed")


if __name__ == "__main__":
    main()
