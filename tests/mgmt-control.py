"""Offline tests of what the OpenTofu roots share: auth guard, discovery logic and Make guards.

No credentials, no network: Make targets run in a temporary copy with fake terraform/tofu
binaries that only record how they were called.
"""

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True  # loading scripts/ must not leave __pycache__ in the repository
TOKEN = "tofu@pve!mgmt=00000000-0000-0000-0000-000000000000"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_auth_guard():
    guard = load("pve_auth_guard", "scripts/pve-auth-guard.py")
    assert guard.check({"PROXMOX_VE_API_TOKEN": TOKEN}) == []
    assert guard.check({}), "missing token must be refused"
    assert guard.check({"PROXMOX_VE_API_TOKEN": "root@pam!x=1"}), "root@pam token must be refused"
    assert guard.check({"PROXMOX_VE_API_TOKEN": "not-a-token"})
    assert guard.check({"PROXMOX_VE_API_TOKEN": TOKEN, "PROXMOX_VE_PASSWORD": "x"}), "password auth must be refused"
    assert guard.check({"PROXMOX_VE_API_TOKEN": TOKEN, "PROXMOX_VE_INSECURE": "true"}), "insecure TLS must be refused"
    assert guard.check({"PROXMOX_VE_API_TOKEN": TOKEN, "TF_LOG": "DEBUG"}), "debug logging must be refused"
    env = guard.child_env({"PROXMOX_VE_API_TOKEN": TOKEN, "INFISICAL_CLIENT_SECRET": "x", "PATH": "/bin"})
    assert "INFISICAL_CLIENT_SECRET" not in env and env["PROXMOX_VE_API_TOKEN"] == TOKEN
    # Problems never echo the secret part of a token.
    for problem in guard.check({"PROXMOX_VE_API_TOKEN": "root@pam!x=SUPERSECRETVALUE"}):
        assert "SUPERSECRETVALUE" not in problem


def test_discovery_logic():
    discover = load("pve_discover", "scripts/pve-discover.py")
    required = discover.required_privileges("pve-management", "local", "local-lvm", "vmbr0")
    assert set(required) == {"/vms", "/nodes/pve-management", "/storage/local", "/storage/local-lvm",
                             "/sdn/zones/localnetwork/vmbr0"}
    assert "Sys.AccessNetwork" in required["/nodes/pve-management"]
    assert "Sys.Modify" not in sum(required.values(), []), "download-url must not require Sys.Modify on /"
    full = {path: {priv: 1 for priv in privs} for path, privs in required.items()}
    assert discover.missing_privileges(required, full) == {}
    partial = dict(full, **{"/vms": {"VM.Audit": 1}})
    assert "VM.Allocate" in discover.missing_privileges(required, partial)["/vms"]
    report = discover.summarize(
        {"version": "9.1.1"}, [{"node": "pve-management", "status": "online"}],
        [{"storage": "local", "type": "dir", "content": "iso,import,vztmpl", "active": 1, "avail": 1},
         {"storage": "local-lvm", "type": "lvmthin", "content": "images,rootdir", "active": 1, "avail": 1}],
        [{"iface": "vmbr0"}], [{"vmid": 101}], "100")
    assert report["standalone"] and report["storages_with_import"] == ["local"] and report["bridges"] == ["vmbr0"]
    assert not discover.summarize({}, [{"node": "pve-core"}, {"node": "pve-lab"}], [], [], [], "100")["standalone"]
    test_discovery_main(discover, required)


def test_discovery_main(discover, required):
    """Drive main() against a mocked API: query parameters, refused endpoints and exit codes."""
    import io
    import json
    import urllib.error
    import urllib.parse
    from unittest import mock

    full = {path: {priv: 1 for priv in privs} for path, privs in required.items()}
    seen = []

    def fake_urlopen(request, context=None, timeout=None):
        assert context is not None and context.verify_mode != 0, "TLS verification must stay enabled"
        assert request.unredirected_hdrs.get("Authorization") == f"PVEAPIToken={TOKEN}", "the token never follows a redirect (#823)"
        assert "Authorization" not in request.headers, "never an ordinary header (#823 review)"
        url = urllib.parse.urlparse(request.full_url)
        query = dict(urllib.parse.parse_qsl(url.query))
        api = url.path.split("/api2/json", 1)[1]
        seen.append((api, query))
        if api == "/cluster/status":
            raise urllib.error.HTTPError(request.full_url, 403, "Permission check failed", {}, None)
        data = {
            "/version": {"version": "9.2.26"},
            "/nodes": [{"node": "pve-management"}],
            "/nodes/pve-management/storage": [{"storage": "local", "content": "import,iso"}],
            "/nodes/pve-management/network": [{"iface": "vmbr0"}],
            "/cluster/resources": [],
            "/cluster/nextid": "100",
            "/nodes/pve-management/status": {"cpuinfo": {"model": "Mock CPU", "sockets": 1, "cores": 8, "cpus": 16},
                                             "memory": {"total": 32 * 1024 ** 3, "free": 30 * 1024 ** 3}},
            "/access/permissions": {query.get("path"): full.get(query.get("path"), {})},
        }[api]
        return io.BytesIO(json.dumps({"data": data}).encode())

    argv = ["pve-discover.py", "--endpoint", "https://pve.invalid:8006/", "--image-datastore", "local",
            "--disk-datastore", "local-lvm", "--bridge", "vmbr0"]
    out = io.StringIO()
    with mock.patch.object(sys, "argv", argv), mock.patch.dict(os.environ, {"PROXMOX_VE_API_TOKEN": TOKEN}), \
            mock.patch("proxmox_read.ProxmoxReader._open", lambda self, request: fake_urlopen(request, self.context, self.timeout)), \
            mock.patch("sys.stdout", out):
        assert discover.main() == 0, out.getvalue()
    report = json.loads(out.getvalue())
    assert report["standalone"] and report["missing_privileges"] == {} and report["refused_requests"] == {}
    assert ("/access/permissions", {"path": "/vms"}) in seen
    assert ("/cluster/status", {}) not in seen, "standalone check must not need Sys.Audit on /"
    assert report["host"]["cpu_threads"] == 16 and report["host"]["memory_total_gib"] == 32.0
    assert TOKEN not in out.getvalue()


def make_sandbox(base):
    shutil.copyfile(ROOT / "Makefile", base / "Makefile")
    (base / "services/windmill").mkdir(parents=True)
    shutil.copyfile(ROOT / "services/windmill/targets.mk", base / "services/windmill/targets.mk")
    (base / "scripts").mkdir()
    shutil.copyfile(ROOT / "scripts/pve-auth-guard.py", base / "scripts/pve-auth-guard.py")
    shutil.copyfile(ROOT / "scripts/legacy-endpoint-guard.py", base / "scripts/legacy-endpoint-guard.py")
    (base / ".venv/bin").mkdir(parents=True)
    (base / ".venv/bin/python").symlink_to(sys.executable)
    (base / ".infisical.json").write_text('{"workspaceId": "offline"}')
    fake = base / "fake-bin"
    fake.mkdir()
    for tool in ("terraform", "tofu"):
        script = fake / tool
        script.write_text(f'#!/bin/sh\necho "{tool} $*" >> "{base}/calls.log"\n')
        script.chmod(0o755)
    for stack in ("pve-lab-controller", "pve-compute-forgejo-runner", "deploy-runner"):
        (base / "terraform/stacks" / stack).mkdir(parents=True)
    return fake


def run_make(base, fake, *args, extra_env=None):
    env = {"PATH": f"{fake}:/usr/bin:/bin", "HOME": str(base)}
    env.update(extra_env or {})
    return subprocess.run(["make", "--no-print-directory", *args], cwd=base, env=env,
                          capture_output=True, text=True)


def calls(base):
    log = base / "calls.log"
    return log.read_text() if log.exists() else ""


HARMLESS = 'proxmox_endpoint = "https://192.0.2.10:8006/"\n'
PROVIDER = 'provider "proxmox" {\n  endpoint = var.proxmox_endpoint\n}\nvariable "proxmox_endpoint" {\n  type = string\n}\n'


def test_legacy_endpoint_guard(base, fake):
    """#821 review: the legacy endpoint guard fails closed. A target passes only when the root's own tfvars names a
    literal IPv4 address outside the cluster and nothing else can decide the endpoint; Terraform is never reached
    otherwise."""
    controller = base / "terraform/stacks/pve-lab-controller"
    (controller / "main.tf").write_text(PROVIDER)

    def plan(extra_env=None):
        log = base / "calls.log"
        if log.exists():
            log.unlink()
        result = run_make(base, fake, "controller-plan", "CONTROLLER_ALLOCATION_REVIEWED=yes", extra_env=extra_env)
        return result, calls(base)

    def refused(why, extra_env=None):
        result, called = plan(extra_env)
        assert result.returncode != 0 and "refused by the legacy endpoint guard" in result.stderr and why in result.stderr, \
            (why, result.stderr)
        assert called == "", (why, called)

    def write(name, text):
        (controller / name).write_text(text)

    write("terraform.tfvars", HARMLESS)
    result, called = plan()
    assert "refused" not in result.stderr and "terraform" in called, (result.stderr, called)   # the one way through
    for host in ("10", "11", "12", "14", "16"):
        write("terraform.tfvars", f'proxmox_endpoint = "https://192.168.0.{host}:8006/"\n')
        refused(f"new-cluster address 192.168.0.{host}")
    (controller / "terraform.tfvars").unlink()
    write("terraform.tfvars.json", '{"proxmox_endpoint": "https://192.168.0.11:8006/"}')
    refused("new-cluster address 192.168.0.11")
    write("terraform.tfvars.json", '{"proxmox_endpoint": "https://192.0.2.10:8006/"}')
    result, called = plan()   # past the guard; controller-plan itself then wants its terraform.tfvars
    assert "refused" not in result.stderr and "Missing private reviewed profile" in result.stdout + result.stderr, result
    write("terraform.tfvars", HARMLESS)
    refused("both terraform.tfvars and terraform.tfvars.json exist")
    (controller / "terraform.tfvars.json").unlink()
    # not positively read: an empty tfvars, a host name, another form, two lines, an interpolation, a heredoc
    for text, why in (("", "does not hold exactly one plain line"),
                      ('proxmox_endpoint = "https://pve-lab.doku-lab.net:8006/"\n', "a host name or another form"),
                      ('proxmox_endpoint = "https://pve-core:8006/"\n', "a host name or another form"),
                      ('proxmox_endpoint = "http://192.0.2.10:8006/"\n', "a host name or another form"),
                      # userinfo: the host is pve-core, not the address in front of the @
                      ('proxmox_endpoint = "https://192.0.2.10@pve-core:8006/"\n', "a host name or another form"),
                      ('proxmox_endpoint = "https://192.0.2.10:8006@192.168.0.11/"\n', "a host name or another form"),
                      (HARMLESS + 'proxmox_endpoint = "https://192.168.0.16:8006/"\n', "exactly one plain line"),
                      ('proxmox_endpoint = "${var.x}"\n', "exactly one plain line"),
                      ('proxmox_endpoint = <<EOT\nhttps://192.168.0.16:8006/\nEOT\n', "exactly one plain line")):
        write("terraform.tfvars", text)
        refused(why)
    (controller / "terraform.tfvars").unlink()
    refused("no terraform.tfvars names proxmox_endpoint")
    write("terraform.tfvars", HARMLESS)
    # anything else that could decide it: the environment, auto tfvars, JSON configuration
    refused("TF_VAR_proxmox_endpoint is set", {"TF_VAR_proxmox_endpoint": "https://192.0.2.10:8006/"})
    refused("TF_CLI_ARGS_plan set", {"TF_CLI_ARGS_plan": "-var-file=/elsewhere.tfvars"})
    for name in ("x.auto.tfvars", "x.auto.tfvars.json", "variables.tf.json"):
        write(name, "{}")
        refused(f"{name} can set the endpoint")
        (controller / name).unlink()
    # the provider: a literal endpoint, another variable, no provider block, braces it cannot follow
    for text, why in (('provider "proxmox" {\n  endpoint = "https://192.0.2.99:8006/"\n}\n', "not var.proxmox_endpoint alone"),
                      ('provider proxmox {\n  endpoint = var.pve\n}\n', "(var.pve)"),
                      ('variable "proxmox_endpoint" {}\n', "(no provider block found)"),
                      ('provider "proxmox" { endpoint = var.proxmox_endpoint }\n', "<unreadable>"),
                      ('provider "proxmox" {\n  endpoint = var.proxmox_endpoint\n', "<unreadable>")):
        write("main.tf", text)
        refused(why)
    # a cluster address anywhere in the root's *.tf files (a default, a literal), whatever the tfvars hold
    for text in (PROVIDER + 'variable "x" {\n  default = "https://192.168.0.11:8006/"\n}\n',
                 PROVIDER.replace("type = string", 'default = "https://192.168.0.16:8006/"')):
        write("main.tf", text)
        refused("main.tf writes a new-cluster address")
    write("main.tf", PROVIDER + 'variable "x" {\n  default = "https://192.168.0.110:8006/"\n}\n')
    assert "terraform" in plan()[1], "192.168.0.110 is not .11"
    # a root that cannot be read is a refusal too
    write("main.tf", PROVIDER)
    (controller / "terraform.tfvars").write_bytes(b"\xff\xfe proxmox_endpoint")
    refused("could not read the root (UnicodeDecodeError)")
    for name in ("main.tf", "terraform.tfvars"):
        (controller / name).unlink()

    # The real files of the four roots refused whatever their tfvars hold (each writes pve-core's address), through
    # their own targets with a harmless tfvars beside them; and the real roots that pass with one.
    targets = {"pve-core-windmill": ("windmill-plan", "windmill-apply"), "pve-core-garage": ("garage-plan", "garage-apply"),
               "pve-core-tfstate": ("tfstate-plan", "tfstate-apply"), "pve-tailscale-routers": ("tailscale-plan", "tailscale-apply")}
    for name, names in targets.items():
        copy = base / "terraform/stacks" / name
        copy.mkdir(parents=True, exist_ok=True)
        for source in (ROOT / "terraform/stacks" / name).glob("*.tf"):
            shutil.copyfile(source, copy / source.name)
        (copy / "terraform.tfvars").write_text(HARMLESS)
        for target in names:
            log = base / "calls.log"
            if log.exists():
                log.unlink()
            result = run_make(base, fake, target, "TFSTATE_APPLY_APPROVED=yes", "GARAGE_APPLY_APPROVED=yes",
                              "TAILSCALE_APPLY_APPROVED=yes")
            assert result.returncode != 0 and "writes a new-cluster address" in result.stderr and calls(base) == "", \
                (name, target, result.stderr)
        shutil.rmtree(copy)
    guard = load("legacy_endpoint_guard", "scripts/legacy-endpoint-guard.py")
    for name in ("pve-lab-controller", "pve-lab-workstations", "pve-lab-k3s"):
        with tempfile.TemporaryDirectory() as other:
            for source in (ROOT / "terraform/stacks" / name).glob("*.tf"):
                shutil.copyfile(source, Path(other) / source.name)
            (Path(other) / "terraform.tfvars").write_text(HARMLESS)
            assert guard.check(Path(other), {}) == "https://192.0.2.10:8006/", name

    # #821: every target in services/windmill/targets.mk refuses before anything below it, with the approvals set and
    # no private input; the recipe order is read from the file (the lines below the refusal are never reached), and
    # scripts/windmill-configure.sh refuses on its own first lines.
    (base / "terraform/stacks/pve-core-windmill").mkdir(parents=True, exist_ok=True)
    for target in ("windmill-plan", "windmill-apply", "windmill-configure", "windmill-address", "windmill-access"):
        result = run_make(base, fake, target, "WINDMILL_CONFIGURE_APPROVED=yes", extra_env={"WINDMILL_APPLY_APPROVED": "yes"})
        assert result.returncode != 0 and "refused" in result.stderr and calls(base) == "", (target, result.stderr)
    recipes = (ROOT / "services/windmill/targets.mk").read_text()
    for target in ("windmill-configure", "windmill-address", "windmill-access"):
        assert recipes.split(f"\n{target}:\n", 1)[1].splitlines()[0] == "\t$(WINDMILL_REFUSED)", target
    for target in ("windmill-plan", "windmill-apply"):
        assert recipes.split(f"\n{target}:\n", 1)[1].splitlines()[:2] == [
            "\t$(call LEGACY_ENDPOINT_GUARD,$(WINDMILL_DIR))", "\t$(WINDMILL_REFUSED)"], target
    script = ROOT / "scripts/windmill-configure.sh"
    ran = subprocess.run(["bash", str(script), "address"], cwd=base, env={"PATH": f"{fake}:/usr/bin:/bin"},
                         capture_output=True, text=True)
    assert ran.returncode == 1 and "Refused (work package 821)" in ran.stderr and calls(base) == "", ran
    first = script.read_text().splitlines()[:5]
    code = [line for line in first if not line.startswith("#")]
    assert first[4] == "exit 1" and code[0].startswith("echo ") and len(code) == 2, first   # nothing runs before the exit


def recipe(makefile, target):
    return makefile.split(f"\n{target}:\n", 1)[1].split("\n\n", 1)[0]


def check_plan_digests(base, fake, mgmt):
    """#827 (review G1): a pasted plan digest reaches no shell, and no Make expansion, unless it is 64 lower-case hex
    digits; the approval is still asked for first."""
    import hashlib
    import re
    (mgmt / "deploy-runner.tfplan").write_text("synthetic plan")
    good = hashlib.sha256(b"synthetic plan").hexdigest()
    pwned = base / "PWNED"
    env = {"PROXMOX_VE_API_TOKEN": TOKEN}
    # 64 "words" with a character that is no hex digit beside one: the length alone does not refuse them.
    for bad in ("", "abc", good[:-1], good + "0", good.upper(), f"g{good}", f"{good[:32]}-{good[32:]}", f"{good[:-2]}'x", f"x'; touch {pwned}; echo '",
                f"$(shell touch {pwned})", f"{good[:-4]}$(X)", f"{good} {good}", f"`touch {pwned}`"):
        for log in (base / "calls.log",):
            log.unlink(missing_ok=True)
        result = run_make(base, fake, "deploy-runner-apply", "DEPLOY_RUNNER_APPLY_APPROVED=yes", f"DEPLOY_RUNNER_PLAN_SHA256={bad}",
                          "MGMT_INPUT_SOURCE=env", extra_env=env)
        assert result.returncode != 0 and calls(base) == "" and not pwned.exists(), (bad, result.stderr, calls(base))
        assert "Set DEPLOY_RUNNER_PLAN_SHA256 to the 64 lower-case hexadecimal digits" in result.stderr, (bad, result.stderr)
    # No approval: that is what is said first, whatever the digest.
    result = run_make(base, fake, "deploy-runner-apply", "DEPLOY_RUNNER_PLAN_SHA256=abc", "MGMT_INPUT_SOURCE=env", extra_env=env)
    assert result.returncode != 0 and "DEPLOY_RUNNER_PLAN_SHA256" not in result.stderr and calls(base) == "", result.stderr
    # The real digest passes and reaches the apply.
    result = run_make(base, fake, "deploy-runner-apply", "DEPLOY_RUNNER_APPLY_APPROVED=yes", f"DEPLOY_RUNNER_PLAN_SHA256={good}",
                      "MGMT_INPUT_SOURCE=env", extra_env=env)
    assert " apply " in calls(base), (result.stdout, result.stderr)
    (base / "calls.log").unlink(missing_ok=True)

    # Every digest in the Makefile goes through the two macros, the check before the first use in its recipe, and none
    # is exported to a recipe's environment.
    makefile = (ROOT / "Makefile").read_text()
    code = "\n".join(line for line in makefile.splitlines() if not line.lstrip().startswith("#"))
    assert not re.search(r"\$\([A-Z0-9_]*PLAN_SHA256\)", code), "a digest expanded outside PLAN_SHA256_OF"
    assert "unexport $(filter %PLAN_SHA256,$(.VARIABLES))" in makefile
    targets = re.findall(r"^([a-z0-9-]+):\n(?:(?!\n\n).)*?PLAN_SHA256_OF,", makefile, re.M | re.S)
    assert len(targets) >= 20, targets
    for target in targets:
        body = recipe(makefile, target)
        variables = set(re.findall(r"PLAN_SHA256_OF,([A-Z0-9_]+)\)", body))
        for variable in variables:
            required = body.find(f"$(call PLAN_SHA256_REQUIRED,{variable})")
            assert 0 <= required < body.find(f"PLAN_SHA256_OF,{variable}"), (target, variable)


def check_hostkey_targets(base, fake):
    """#827 (review G2): one node map, the same as proxmox-hosts.yml; a guest on a node it lacks is refused before the
    first host key is pinned."""
    import json
    import re
    import yaml
    makefile = (ROOT / "Makefile").read_text()
    nodes = json.loads(re.search(r"^PVE_NODE_ADDRESSES := (.*)$", makefile, re.M).group(1))
    inventory = yaml.safe_load((ROOT / "ansible/inventories/proxmox-hosts.yml").read_text())
    hosts = inventory["all"]["children"]["proxmox_hosts"]["hosts"]
    assert nodes == {name: host["ansible_host"] for name, host in hosts.items()}, nodes
    code = [line for line in makefile.splitlines() if "pin-guest-hostkey.sh" in line and not line.lstrip().startswith("#")]
    assert len(code) == 2 and "bash -n" in code[0] + code[1], code   # the macro and the syntax check, nothing else
    targets = re.findall(r"^([a-z0-9-]+-hostkeys):\n\t\$\(call PIN_GUEST_HOSTKEYS,", makefile, re.M)
    assert len(targets) == 16, targets

    (base / "scripts/pin-guest-hostkey.sh").write_text(f'#!/bin/sh\necho "pin $*" >> "{base}/calls.log"\n')
    (base / "scripts/pin-guest-hostkey.sh").chmod(0o755)
    outputs = base / "tofu-output.json"
    tofu = fake / "tofu"
    original = tofu.read_text()
    tofu.write_text(f'#!/bin/sh\ncat "{outputs}"\n')
    try:
        def hostkeys(hosts, target="storage-hostkeys", group="storage"):
            (base / "calls.log").unlink(missing_ok=True)
            outputs.write_text(json.dumps({"all": {"children": {group: {"hosts": hosts}}}}))
            return run_make(base, fake, target)

        guest = lambda node, vmid: {"proxmox_node": node, "vm_id": vmid, "ansible_host": f"192.0.2.{vmid - 300}"}
        result = hostkeys({"s1": guest("pve-management", 301), "s2": guest("pve-lab", 302)})
        assert result.returncode == 0 and calls(base) == "pin 192.168.0.10 301 192.0.2.1\npin 192.168.0.16 302 192.0.2.2\n", \
            (result.stderr, calls(base))
        # storage knew only pve-core and pve-compute, media only pve-infra and pve-lab: every node now, in every target.
        result = hostkeys({"m1": guest("pve-management", 371)}, "media-hostkeys", "media")
        assert calls(base) == "pin 192.168.0.10 371 192.0.2.71\n", (result.stderr, calls(base))
        for bad, why in (({"s1": guest("pve-core", 301), "s2": guest("pve-gone", 302)}, "s2: unknown Proxmox node pve-gone"),
                         ({"s1": {"vm_id": 301, "ansible_host": "192.0.2.1"}}, "s1: unknown Proxmox node null")):
            result = hostkeys(bad)
            assert result.returncode != 0 and why in result.stderr and calls(base) == "", (result.stderr, calls(base))
        assert hostkeys({}).returncode == 0 and calls(base) == ""
        # a group the output lacks is a wrong path, not a root without guests (review round 1: `// {}` made it a success)
        result = hostkeys({"s1": guest("pve-core", 301)}, group="storage_typo")
        assert result.returncode != 0 and ".all.children.storage.hosts: no such group in the output" in result.stderr \
            and calls(base) == "", (result.stderr, calls(base))
    finally:
        tofu.write_text(original)
        (base / "calls.log").unlink(missing_ok=True)


def test_terraform_validate_matches_ci():
    """#827 (review F): the documented terraform-validate command validates exactly the roots validate.yml does, in the
    same order: harness.yaml's, and AGENTS.md's copy of it. AGENTS.md's list is kept by hand inside the harness block
    (`harness update` would render another, auto-detected list), so the test compares the two."""
    import re
    import yaml
    validate = yaml.safe_load((ROOT / ".forgejo/workflows/validate.yml").read_text())
    (step,) = [s for job in validate["jobs"].values() for s in job["steps"]
               if s.get("name") == "Validate Terraform formatting and configuration"]
    ci = [line.strip().rstrip("\\").strip() for line in
          re.search(r"for root in \\\n(.*?); do", step["run"], re.S).group(1).splitlines()]
    commands = yaml.safe_load((ROOT / "harness.yaml").read_text())["verification"]["commands"]
    (documented,) = [c["run"] for c in commands if c["name"] == "terraform-validate"]
    roots = re.search(r"for r in (.*?); do", documented).group(1).split()
    assert roots == ci and len(ci) == 11, (roots, ci)
    assert "case " not in documented and "*" not in documented, "an allowlist, not a pattern with exceptions"
    agents = [line for line in (ROOT / "AGENTS.md").read_text().splitlines() if line.endswith(" — terraform-validate")]
    assert agents == [f"- `{documented}` — terraform-validate"], "AGENTS.md's terraform-validate is not harness.yaml's"
    # #971: the documented command stays offline and leaves nothing behind: no backend, a throwaway data directory
    # per root under one mktemp directory removed on exit, for init and validate alike.
    for needed in ('d="$(mktemp -d)"', "trap 'rm -rf \"$d\"' EXIT", 'n="$d/$(basename "$r")"',
                   'TF_DATA_DIR="$n" terraform -chdir="$r" init -backend=false -input=false -lockfile=readonly',
                   'TF_DATA_DIR="$n" terraform -chdir="$r" validate'):
        assert needed in documented, f"the documented terraform-validate lost {needed!r}"


STACK = re.compile(r"terraform/stacks/[A-Za-z0-9._-]+")


def validated_by(text):
    """The directories a shell text runs `validate` on: `-chdir=<dir> validate` directly, or through a loop variable
    (`for r in <dirs>; do … -chdir=$r validate`), the way validate.yml's steps and the check targets' recipes do."""
    text = text.replace("\\\n", " ")
    found = set(re.findall(r"-chdir=\"?([A-Za-z0-9._/-]+)\"?\s+validate\b", text))
    for variable, words in re.findall(r"\bfor (\w+) in ([^;]*?);\s*do\b", text):
        if re.search(r"-chdir=\"?\$\$?\{?%s\}?\"?\s+validate\b" % variable, text):
            found.update(words.split())
    return found


def unvalidated(roots, steps, dry_run):
    """The roots no validate.yml step validates. A root counts when the legacy Terraform step's list validates it,
    or when a step whose name names the root validates it, in its own run text or in the recipe of a `make` target it
    runs (dry_run(target) gives the recipe as `make -n` prints it, variables expanded)."""
    covered = set()
    for step in steps:
        run = step.get("run", "")
        texts = [run] + [dry_run(target) for target in re.findall(r"^\s*make\s+([A-Za-z0-9_.-]+)\s*$", run, re.M)]
        done = set().union(*map(validated_by, texts))
        if step.get("name") == "Validate Terraform formatting and configuration":
            covered |= done
            continue
        named = set(STACK.findall(step.get("name", "")))
        covered |= done & named
    return sorted(set(roots) - covered)


def test_every_root_is_validated():
    """#971: every root under terraform/stacks (a tracked directory holding *.tf) is validated by a validate.yml step,
    the legacy Terraform list or a step named after it. A root validated nowhere fails with its name; no workflow step
    is added here (a gate change is the lead's)."""
    import yaml
    files = subprocess.run(["git", "-C", str(ROOT), "ls-files", "terraform/stacks"], capture_output=True, text=True,
                           check=True).stdout.split()
    roots = sorted({"/".join(Path(f).parts[:3]) for f in files if f.endswith(".tf")})
    assert len(roots) >= 30, roots
    validate = yaml.safe_load((ROOT / ".forgejo/workflows/validate.yml").read_text())
    steps = [s for job in validate["jobs"].values() for s in job["steps"]]
    recipes = {}

    def dry_run(target):
        if target not in recipes:
            result = subprocess.run(["make", "-n", "-s", "--no-print-directory", target], cwd=ROOT, capture_output=True,
                                    text=True, env={**os.environ, "MAKEFLAGS": ""})
            assert result.returncode == 0, (target, result.stderr)
            recipes[target] = result.stdout
        return recipes[target]

    assert unvalidated(roots, steps, dry_run) == [], "roots that no validate.yml step validates"

    # The check finds what it is for: a new root without a step; a root dropped from the legacy list while its
    # directory stays; a step that names a root but no longer validates it; a root validated under another step's name.
    assert unvalidated(roots + ["terraform/stacks/new-root"], steps, dry_run) == ["terraform/stacks/new-root"]
    legacy = [dict(s) for s in steps]
    (index,) = [i for i, s in enumerate(legacy) if s.get("name") == "Validate Terraform formatting and configuration"]
    assert "terraform/stacks/pve-core-garage \\\n" in legacy[index]["run"]
    legacy[index]["run"] = legacy[index]["run"].replace("terraform/stacks/pve-core-garage \\\n", "")
    assert unvalidated(roots, legacy, dry_run) == ["terraform/stacks/pve-core-garage"]
    (k3s,) = [s for s in steps if s.get("name", "").startswith("Validate OpenTofu root terraform/stacks/k3s,")]
    assert unvalidated(roots, steps, lambda t: "" if t == "k3s-cluster-check" else dry_run(t)) == ["terraform/stacks/k3s"]
    renamed = [dict(s, name=s["name"].replace("terraform/stacks/k3s", "the cluster")) if s is k3s else s for s in steps]
    assert unvalidated(roots, renamed, dry_run) == ["terraform/stacks/k3s"]
    # A name that only begins like another root's (ci-runner, ci-runner-pool) is not that root.
    assert STACK.findall("roots terraform/stacks/ci-runner and terraform/stacks/ci-runner-pool,") == \
        ["terraform/stacks/ci-runner", "terraform/stacks/ci-runner-pool"]
    assert validated_by('for r in a b; do \\\n  TF_DATA_DIR="$d" tofu -chdir=$r validate; done') == {"a", "b"}
    assert validated_by("for r in a b; do tofu -chdir=$r init; done; tofu -chdir=c validate") == {"c"}


def test_make_guards():
    with tempfile.TemporaryDirectory(prefix="mgmt-control-") as directory:
        base = Path(directory)
        fake = make_sandbox(base)

        test_legacy_endpoint_guard(base, fake)

        # Roots recorded on retired pve-compute refuse live operations outright.
        result = run_make(base, fake, "runner-live-plan")
        assert result.returncode != 0 and "retired pve-compute" in result.stderr
        assert calls(base) == ""

        mgmt = base / "terraform/stacks/deploy-runner"
        (mgmt / "terraform.tfvars").write_text('proxmox_endpoint = "https://192.168.0.10:8006/"\n')

        # Plan requires reviewed allocation and an explicit credential source.
        assert run_make(base, fake, "deploy-runner-plan").returncode != 0
        result = run_make(base, fake, "deploy-runner-plan", "DEPLOY_RUNNER_ALLOCATION_REVIEWED=yes")
        assert result.returncode != 0 and "MGMT_INPUT_SOURCE" in result.stderr
        assert calls(base) == ""

        # Without the local state, planning refuses: the VM exists, an empty state would create another.
        result = run_make(base, fake, "deploy-runner-plan", "DEPLOY_RUNNER_ALLOCATION_REVIEWED=yes", "MGMT_INPUT_SOURCE=env",
                          extra_env={"PROXMOX_VE_API_TOKEN": TOKEN})
        assert result.returncode != 0 and "terraform.tfstate" in result.stderr and calls(base) == ""
        (mgmt / "terraform.tfstate").write_text('{"version": 4, "resources": []}\n')

        # A root@pam token is refused by the guard: tofu init may run, tofu plan never does.
        result = run_make(base, fake, "deploy-runner-plan", "DEPLOY_RUNNER_ALLOCATION_REVIEWED=yes", "MGMT_INPUT_SOURCE=env",
                          extra_env={"PROXMOX_VE_API_TOKEN": "root@pam!x=1"})
        assert result.returncode != 0 and "dedicated automation identity" in result.stderr, result.stderr
        assert " plan " not in calls(base)

        # With a dedicated token, the plan is saved to a file for exact-plan approval.
        result = run_make(base, fake, "deploy-runner-plan", "DEPLOY_RUNNER_ALLOCATION_REVIEWED=yes", "MGMT_INPUT_SOURCE=env",
                          extra_env={"PROXMOX_VE_API_TOKEN": TOKEN})
        assert f"-chdir=terraform/stacks/deploy-runner plan -input=false -out=deploy-runner.tfplan" in calls(base)
        assert "PROXMOX_VE_API_TOKEN" not in result.stdout + result.stderr and TOKEN not in result.stdout + result.stderr

        # Apply needs explicit approval and the matching plan hash; nothing reaches tofu apply otherwise.
        assert run_make(base, fake, "deploy-runner-apply", "MGMT_INPUT_SOURCE=env").returncode != 0
        (mgmt / "deploy-runner.tfplan").write_text("synthetic plan")
        result = run_make(base, fake, "deploy-runner-apply", "DEPLOY_RUNNER_APPLY_APPROVED=yes", "DEPLOY_RUNNER_PLAN_SHA256=" + "0" * 64,
                          "MGMT_INPUT_SOURCE=env", extra_env={"PROXMOX_VE_API_TOKEN": TOKEN})
        assert result.returncode != 0 and " apply " not in calls(base)
        check_plan_digests(base, fake, mgmt)
        check_hostkey_targets(base, fake)


def test_root_node_lists():
    """#1115: the nodes a root may place a guest on, and a node a variable defaults to, are nodes of the cluster
    (PVE_NODE_ADDRESSES, the same as proxmox-hosts.yml): a node that left it (pve-infra, 2026-12-30) is refused by
    every root, and none defaults to it."""
    import json
    import re
    makefile = (ROOT / "Makefile").read_text()
    nodes = set(json.loads(re.search(r"^PVE_NODE_ADDRESSES := (.*)$", makefile, re.M).group(1)))
    assert "pve-infra" not in nodes and len(nodes) == 4, nodes
    lists, outside = set(), []
    for tf in sorted((ROOT / "terraform/stacks").glob("*/*.tf")):
        text = tf.read_text()
        for match in re.finditer(r'contains\(\[([^\]]*)\]', text):
            items = re.findall(r'"([^"]*)"', match.group(1))
            if items and all(item.startswith("pve-") for item in items):
                lists.add(tf.parent.name)
                outside += [f"{tf.relative_to(ROOT)}: {item}" for item in items if item not in nodes]
        outside += [f"{tf.relative_to(ROOT)}: default {m}" for m in re.findall(r'default\s*=\s*"(pve-[^"]*)"', text) if m not in nodes]
    assert not outside, outside
    assert {"authentik", "ci-runner", "ci-runner-pool", "dns", "k3s", "phase", "postgresql", "vaultwarden", "pve-media"} <= lists, sorted(lists)


def main():
    test_root_node_lists()
    test_auth_guard()
    test_discovery_logic()
    test_make_guards()
    test_terraform_validate_matches_ci()
    test_every_root_is_validated()
    print("PASS: pve-management auth guard, discovery logic, Make guards")


if __name__ == "__main__":
    main()
