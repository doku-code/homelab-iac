#!/usr/bin/env python3
"""Offline checks of the CI runner pool (TASK-033, TASK-078, ADR-024): ci-runner-01 and the pool runners in one
playbook, registrations only from the environment, no infrastructure credential, the general label `validation`
beside the old labels, the Podman socket only on the trusted publication process of ci-runner-01, capacity from
the runner's size, job limits and timeouts, the nightly clean-up, guarded Make targets, the Homepage card.

The playbook's own pre_tasks run on localhost for ci-runner-01 and ci-runner-02 with synthetic secrets, and the
role's own templates render their result; the clean-up script runs against a fake podman. No credentials, no
network, nothing is installed."""
import copy
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from jinja2 import Environment

ROOT = Path(__file__).resolve().parents[1]
PLAYBOOK = ROOT / "ansible/playbooks/configure-ci-runner.yml"
ROLE = ROOT / "ansible/roles/forgejo_runner"
CI_BASE = "git.doku-lab.net/doku-code/ci-base:1.0.0"
SOCKET = "/run/podman/podman.sock"
RUNNER_01 = {f"{p}_CONNECTION_{f}" for p in ("HOMELAB_IAC", "CEM", "CUSTOM_THEME", "OSS_ARCHIVE", "DOKU_AUTOMATION", "DOKU_PLATFORM",
                                               "PUBLISH_HOMELAB_IAC") for f in ("UUID", "TOKEN")}
RUNNER_02 = {f"CI_RUNNER_02_{p}_CONNECTION_{f}" for p in ("HOMELAB_IAC", "DOKU_AUTOMATION", "DOKU_PLATFORM") for f in ("UUID", "TOKEN")}
REGISTRY = {"REGISTRY_USERNAME", "REGISTRY_READ_TOKEN"}


def static_checks(play, text):
    assert play["hosts"] == "ci_runner" and play["roles"] == ["doku.infra.headless_baseline", "forgejo_runner"]
    variables = play["vars"]
    connections, publish = variables["ci_runner_connections"], variables["ci_runner_publish_connections"]
    for name, connection in {**connections, **publish}.items():
        for label in connection["labels"]:
            assert re.fullmatch(r"[a-z-]+:docker://git\.doku-lab\.net/[a-z-]+/[a-z-]+:\d+\.\d+\.\d+", label), f"pinned job image: {label}"
    # The general label: on every registration whose job image is ci-base, always that image; cem keeps its own.
    for name, connection in connections.items():
        names = {label.split(":", 1)[0]: label.split(":", 1)[1] for label in connection["labels"]}
        if any(image == f"docker://{CI_BASE}" for image in names.values()):
            assert names.get("validation") == f"docker://{CI_BASE}", f"{name}: validation runs ci-base"
        else:
            assert "validation" not in names, f"{name}: validation always means ci-base"
    # Old labels keep working: each registration of TASK-033/049 still has its label on ci-runner-01.
    old = {"homelab-iac": "homelab-iac", "cem": "cem", "forgejo-custom-theme": "forgejo-theme", "oss-archive": "oss-archive",
           "doku-automation": "doku-ci", "doku-platform": "doku-platform-ci"}
    for name, label in old.items():
        assert "ci-runner-01" in connections[name]["hosts"] and any(l.startswith(label + ":") for l in connections[name]["labels"]), name
    # The pool serves homelab-iac and both organizations; the publication label exists once.
    pool = {name for name, c in connections.items() if "ci-runner-02" in c["hosts"]}
    assert pool == {"homelab-iac", "doku-automation", "doku-platform"}, pool
    assert list(publish) == ["homelab-iac"] and publish["homelab-iac"]["hosts"] == ["ci-runner-01"]
    assert [l.split(":", 1)[0] for l in publish["homelab-iac"]["labels"]] == ["homelab-publish"]
    assert not {l.split(":", 1)[0] for c in connections.values() for l in c["labels"]} & {"homelab-publish", "homelab-deploy"}

    # The validation process never offers the socket; the publication process offers nothing else.
    assert SOCKET not in variables["ci_runner_main_instance"]["valid_volumes"]
    assert variables["ci_runner_publish_instance"]["valid_volumes"] == [SOCKET]
    assert variables["ci_runner_main_instance"]["valid_volumes"] == ["oss-archive-cache"]
    assert variables["ci_runner_publish_instance"]["working_directory"] != variables["ci_runner_main_instance"]["working_directory"], \
        "own HOME: own cache database, no shared cache with validation jobs"
    assert variables["ci_runner_container_options"] == "--memory 2g --memory-swap 2g --cpus 2 --pids-limit 4096"
    assert variables["forgejo_runner_registry_auth_required"] is True

    # The runners execute code from any branch and from fork pull requests: no infrastructure credential (ADR-008).
    for word in ("PROXMOX", "DEPLOY_", "KUBECONFIG", "PHASE_", "NETBOX", "REGISTRY_PUBLISH"):
        assert word not in text, f"{word} must never reach a CI runner"
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", text), "no registration identity in Git"
    tasks = {task["name"]: task for task in play["pre_tasks"]}
    for name, task in tasks.items():
        if "lookup('ansible.builtin.env'" in json.dumps(task) and "REGISTRY_USERNAME" not in name:
            assert task.get("no_log") is True, name
    assert tasks["Require every registration and the registry login in the environment"]["no_log"] is True

    # The Make targets ask for exactly the names each runner reads.
    makefile = (ROOT / "Makefile").read_text()
    assert set(re.search(r"^CI_RUNNER_SECRETS := (.*)$", makefile, re.M).group(1).split()) == REGISTRY | RUNNER_01
    assert set(re.search(r"^CI_RUNNER_POOL_SECRETS := (.*)$", makefile, re.M).group(1).split()) == REGISTRY | RUNNER_02
    assert "ci-runner ci-runner-pool" in re.search(r"^OBS_AGENT_ROOTS := (.*)$", makefile, re.M).group(1), "both runner roots are monitored"
    agents = yaml.safe_load((ROOT / "ansible/playbooks/configure-observability-agents.yml").read_text())[0]
    assert "ci_runner" in agents["hosts"].split(":")

    # This repository's workflows: every label they ask for is served for homelab-iac; a job that mounts the socket
    # runs on homelab-publish, which no pull_request workflow may use.
    served = {l.split(":", 1)[0] for c in (connections["homelab-iac"], publish["homelab-iac"]) for l in c["labels"]}
    for workflow in (ROOT / ".forgejo/workflows").glob("*.yml"):
        body = workflow.read_text()
        asked = set(re.findall(r"^\s+runs-on: (\S+)$", body, re.M))
        assert asked - {"homelab-deploy"} <= served, (workflow.name, asked - served)
        if "podman.sock" in body or "docker.sock" in body:
            assert asked == {"homelab-publish"}, f"{workflow.name}: mounts the socket, so it runs on homelab-publish only"
        if "homelab-publish" in asked:
            assert "pull_request" not in yaml.safe_load(body)[True], f"{workflow.name}: no pull_request on the trusted label"
    publish_workflow = (ROOT / ".forgejo/workflows/publish-ci-base.yml").read_text()
    assert "runs-on: homelab-publish" in publish_workflow and f"- {SOCKET}:/var/run/docker.sock" in publish_workflow


def capacity_formula(play):
    """The slot formula, rendered with Jinja for the sizes ADR-024 names."""
    variables = play["vars"]
    env = Environment()
    for vcpus, assigned_gib, slots in ((4, 6, 3), (4, 8, 4), (2, 4, 1), (2, 8, 2), (8, 16, 8)):
        seen_mb = assigned_gib * 1024 - 230  # the guest sees a little less than Proxmox assigns
        facts = {"processor_vcpus": vcpus, "memtotal_mb": seen_mb}
        memory = env.from_string(variables["ci_runner_memory_gib"]).render(ansible_facts=facts)
        rendered = env.from_string(variables["ci_runner_capacity"]).render(
            ansible_facts=facts, ci_runner_memory_gib=memory, ci_runner_reserved_mib=variables["ci_runner_reserved_mib"],
            ci_runner_slot_mib=variables["ci_runner_slot_mib"])
        assert int(rendered) == slots, (vcpus, assigned_gib, rendered)


def fixture(play, directory):
    """A localhost play: the role's defaults, the production vars and pre_tasks, then tasks that write what the
    role would render and the clean-up files to the directory instead of the system."""
    variables = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    variables.update(copy.deepcopy(play["vars"]))
    variables["outdir"] = str(directory)
    prune = copy.deepcopy(next(t for t in play["tasks"] if t["name"].startswith("Install the nightly clean-up")))
    prune["ansible.builtin.copy"].update(dest="{{ outdir }}/{{ inventory_hostname }}-{{ item.key | basename }}", mode="0755")
    for key in ("owner", "group"):
        prune["ansible.builtin.copy"].pop(key)
    write = {
        "name": "Write the rendered configuration of each runner process",
        "ansible.builtin.copy": {
            "dest": "{{ outdir }}/{{ inventory_hostname }}-{{ runner_instance.name }}.json",
            "content": "{{ {'config': lookup('template', '" + str(ROLE / "templates/config.yml.j2") + "') | from_yaml,"
                       " 'unit': lookup('template', '" + str(ROLE / "templates/forgejo-runner.service.j2") + "'),"
                       " 'instance': runner_instance, 'capacity': ci_runner_capacity | int,"
                       " 'keep_images': ci_runner_prune_keep_images, 'keep_volumes': ci_runner_prune_keep_volumes,"
                       " 'processes': forgejo_runner_instances | map(attribute='name') | list} | to_json }}",
            "mode": "0600",
        },
        "loop": "{{ forgejo_runner_instances }}",
        "loop_control": {"loop_var": "runner_instance"},
        "no_log": True,
    }
    return [{"hosts": "all", "connection": "local", "gather_facts": True, "vars": variables,
             "pre_tasks": play["pre_tasks"], "tasks": [write, prune]}]


def run_play(play, directory, env, hosts="ci-runner-01,ci-runner-02,"):
    path = Path(directory) / "play.yml"
    path.write_text(yaml.safe_dump(fixture(play, directory), sort_keys=False))
    return subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "-i", hosts, str(path)], cwd=ROOT, text=True,
                          capture_output=True, env={**env, "ANSIBLE_LOCAL_TEMP": str(directory), "TMPDIR": str(directory),
                                                    "ANSIBLE_PYTHON_INTERPRETER": sys.executable})


def synthetic(names):
    values, number = {}, 0
    for name in sorted(names):
        if name.endswith("_UUID"):
            number += 1
            values[name] = f"{number:08x}-1111-4111-8111-111111111111"
        else:
            values[name] = "synthetic-" + name.lower()
    return values


def executed_checks(play):
    clean = {k: v for k, v in os.environ.items() if k not in REGISTRY | RUNNER_01 | RUNNER_02}
    secrets = synthetic(REGISTRY | RUNNER_01 | RUNNER_02)
    (ROOT / "tmp").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ci-runner-tests-", dir=ROOT / "tmp") as directory:
        result = run_play(play, directory, {**clean, **secrets})
        assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-2000:]
        rendered = {path.stem: json.loads(path.read_text()) for path in Path(directory).glob("ci-runner-0*.json")}
        assert set(rendered) == {"ci-runner-01-main", "ci-runner-01-publish", "ci-runner-02-main"}, sorted(rendered)
        assert rendered["ci-runner-01-main"]["processes"] == ["main", "publish"] and rendered["ci-runner-02-main"]["processes"] == ["main"]

        for host in ("ci-runner-01", "ci-runner-02"):
            main = rendered[f"{host}-main"]
            config = main["config"]
            assert config["runner"]["capacity"] == main["capacity"] >= 1 and config["runner"]["timeout"] == "1h"
            assert config["runner"]["shutdown_timeout"] == "10m" and "TimeoutStopSec=11min" in main["unit"]
            assert config["container"]["valid_volumes"] == ["oss-archive-cache"], "no socket for validation jobs"
            assert config["container"]["docker_host"] == "-" and config["container"]["privileged"] is False
            assert config["container"]["options"] == "--memory 2g --memory-swap 2g --cpus 2 --pids-limit 4096"
            assert 'Environment="HOME=/var/lib/forgejo-runner"' in main["unit"]
            assert main["keep_volumes"] == ["oss-archive-cache"]
            for connection in config["server"]["connections"].values():
                assert connection["url"] == "https://git.doku-lab.net/"
                assert any(l == f"validation:docker://{CI_BASE}" for l in connection["labels"]) or connection["labels"][0].startswith("cem:")
        first, second = rendered["ci-runner-01-main"]["config"]["server"]["connections"], rendered["ci-runner-02-main"]["config"]["server"]["connections"]
        assert set(first) == {"homelab-iac", "cem", "forgejo-custom-theme", "oss-archive", "doku-automation", "doku-platform"}
        assert set(second) == {"homelab-iac", "doku-automation", "doku-platform"}
        # Each runner its own registrations: ci-runner-01 keeps its store names, ci-runner-02 reads its own.
        assert first["homelab-iac"]["uuid"] == secrets["HOMELAB_IAC_CONNECTION_UUID"] and first["homelab-iac"]["token"] == secrets["HOMELAB_IAC_CONNECTION_TOKEN"]
        assert second["homelab-iac"]["uuid"] == secrets["CI_RUNNER_02_HOMELAB_IAC_CONNECTION_UUID"]
        assert second["doku-platform"]["token"] == secrets["CI_RUNNER_02_DOKU_PLATFORM_CONNECTION_TOKEN"]
        assert rendered["ci-runner-02-main"]["keep_images"] == [CI_BASE]
        assert rendered["ci-runner-01-main"]["keep_images"] == sorted({CI_BASE, "git.doku-lab.net/cem/cem-ci:1.0.3"})

        publish = rendered["ci-runner-01-publish"]
        assert publish["config"]["container"]["valid_volumes"] == [SOCKET] and publish["config"]["runner"]["capacity"] == 1
        assert publish["config"]["container"]["docker_host"] == "-", "mounted only by a workflow that asks for it"
        assert list(publish["config"]["server"]["connections"]) == ["homelab-iac"]
        assert publish["config"]["server"]["connections"]["homelab-iac"]["labels"] == [f"homelab-publish:docker://{CI_BASE}"]
        assert publish["config"]["server"]["connections"]["homelab-iac"]["uuid"] == secrets["PUBLISH_HOMELAB_IAC_CONNECTION_UUID"]
        assert 'Environment="HOME=/var/lib/forgejo-runner/publish"' in publish["unit"] and "Description=Forgejo Actions runner (publish)" in publish["unit"]
        assert "-c /etc/forgejo-runner/publish.yml" in publish["unit"]

        prune_check(Path(directory) / "ci-runner-01-ci-runner-prune", rendered["ci-runner-01-main"])
        unit = (Path(directory) / "ci-runner-01-ci-runner-prune.service").read_text()
        assert "ExecStart=/usr/local/sbin/ci-runner-prune" in unit

        # Refusals: a missing or blank secret, two connections with one registration, a host without registrations.
        environment = "Require every registration and the registry login in the environment"
        distinct = "Require one distinct registration per connection, and the socket on the publication process only"
        for label, env, hosts, task in (
            ("missing publication token", {k: v for k, v in secrets.items() if k != "PUBLISH_HOMELAB_IAC_CONNECTION_TOKEN"}, "ci-runner-01,", environment),
            ("blank pool UUID", {**secrets, "CI_RUNNER_02_DOKU_AUTOMATION_CONNECTION_UUID": " "}, "ci-runner-02,", environment),
            ("missing registry login", {k: v for k, v in secrets.items() if k != "REGISTRY_READ_TOKEN"}, "ci-runner-02,", environment),
            ("one registration twice", {**secrets, "CI_RUNNER_02_DOKU_PLATFORM_CONNECTION_UUID": secrets["CI_RUNNER_02_HOMELAB_IAC_CONNECTION_UUID"].upper()},
             "ci-runner-02,", distinct),
            ("publication and validation share a registration", {**secrets, "PUBLISH_HOMELAB_IAC_CONNECTION_UUID": secrets["HOMELAB_IAC_CONNECTION_UUID"]},
             "ci-runner-01,", distinct),
            ("unknown runner", secrets, "ci-runner-09,", "Require registrations for this runner, and the publication label on ci-runner-01 only"),
        ):
            refused = run_play(play, directory, {**clean, **env}, hosts)
            assert refused.returncode != 0, label
            failed = re.findall(r"^TASK \[(.*?)\]", refused.stdout.split("fatal:")[0], re.M)[-1]
            assert failed == task, f"{label}: stopped at {failed!r}, not at {task!r}"
            assert "synthetic-" not in refused.stdout + refused.stderr, f"{label}: a secret reached the output"
            print(f"PASS: refused, {label}")


def prune_check(script, rendered):
    """The clean-up keeps this runner's job images and the named work cache; removes the rest nothing uses."""
    with tempfile.TemporaryDirectory(prefix="prune-", dir=ROOT / "tmp") as bindir:
        log = Path(bindir) / "calls"
        fake = Path(bindir) / "podman"
        fake.write_text("#!/bin/sh\n"
                        f"echo \"$*\" >> {log}\n"
                        "case \"$1 $2\" in\n"
                        f"  'images --format') printf '%s\\n' '{CI_BASE}' 'git.doku-lab.net/cem/cem-ci:1.0.3' 'docker.io/library/node:22-bookworm' 'git.doku-lab.net/doku-code/ci-base:0.9.0' ;;\n"
                        "  'volume ls') printf '%s\\n' oss-archive-cache act-1234-env act-1234-workdir ;;\n"
                        "esac\n")
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
        result = subprocess.run(["sh", str(script)], env={"PATH": f"{bindir}:/usr/bin:/bin"}, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        calls = log.read_text().splitlines()
    removed = {c.split()[-1] for c in calls if c.startswith(("rmi ", "volume rm "))}
    assert removed == {"docker.io/library/node:22-bookworm", "git.doku-lab.net/doku-code/ci-base:0.9.0", "act-1234-env", "act-1234-workdir"}, removed
    assert not set(rendered["keep_images"]) & removed and "oss-archive-cache" not in removed
    assert "container prune --force --filter until=24h" in calls and "image prune --force" in calls
    assert "volume ls --quiet --filter dangling=true --filter until=24h" in calls, "only volumes no container uses, older than a day"


def homepage_card():
    """The operational card: its status line counts the runner VMs whose agents report."""
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("homelab_metrics", ROOT / "services/homepage/metrics/server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    check = json.loads((ROOT / "services/homepage/metrics/sources.json").read_text())["services"]["runners"]
    play = yaml.safe_load(PLAYBOOK.read_text())[0]
    hosts = {h for c in play["vars"]["ci_runner_connections"].values() for h in c["hosts"]}
    assert check["kind"] == "hosts" and set(check["instances"]) == hosts, "the card lists every runner of the playbook"
    ok = server.hosts_state(check, {"ci-runner-01": 0.4, "ci-runner-02": 1.25})
    assert (ok["online"], ok["reporting"], ok["total"], ok["load"], ok["missing"]) == (True, 2, 2, 1.25, [])
    silent = server.hosts_state(check, {"ci-runner-01": 0.4})
    assert (silent["online"], silent["missing"]) == (False, ["ci-runner-02"])
    assert server.hosts_state(check, {})["online"] is False
    assert server.check_hosts({"label": "x", "instances": ['a"}']}, "http://unused.invalid")["error"] == "invalid instance names"

    def unreachable(*_args):
        raise OSError("no network in tests")

    server.prom = unreachable
    assert server.check_hosts(check, "http://unused.invalid")["error"].startswith("Prometheus")


def make_guards():
    clean = {k: v for k, v in os.environ.items() if k not in REGISTRY | RUNNER_01 | RUNNER_02}
    for target, approval, secret in (("ci-runner-configure", "CI_RUNNER_CONFIGURE_APPROVED", "PUBLISH_HOMELAB_IAC_CONNECTION_UUID"),
                                     ("ci-runner-pool-configure", "CI_RUNNER_POOL_CONFIGURE_APPROVED", "CI_RUNNER_02_HOMELAB_IAC_CONNECTION_UUID")):
        refused = subprocess.run(["make", target], cwd=ROOT, capture_output=True, text=True, env=clean)
        assert refused.returncode != 0 and approval in refused.stderr, target
        partial = {**clean, **synthetic(REGISTRY)}
        refused = subprocess.run(["make", target, f"{approval}=yes"], cwd=ROOT, capture_output=True, text=True, env=partial)
        assert refused.returncode != 0 and "Set " in refused.stderr, (target, refused.stderr)
        everything_but = {**clean, **{k: v for k, v in synthetic(REGISTRY | RUNNER_01 | RUNNER_02).items() if k != secret}}
        refused = subprocess.run(["make", target, f"{approval}=yes"], cwd=ROOT, capture_output=True, text=True, env=everything_but)
        assert refused.returncode != 0 and secret in refused.stderr, (target, refused.stderr)
    for target, variable in (("ci-runner-plan", "CI_RUNNER_ALLOCATION_REVIEWED"), ("ci-runner-apply", "CI_RUNNER_APPLY_APPROVED"),
                             ("ci-runner-pool-plan", "CI_RUNNER_POOL_ALLOCATION_REVIEWED"), ("ci-runner-pool-apply", "CI_RUNNER_POOL_APPLY_APPROVED")):
        result = subprocess.run(["make", target], cwd=ROOT, capture_output=True, text=True, env=clean)
        assert result.returncode != 0 and variable in result.stderr, target
    result = subprocess.run(["make", "ci-runner-pool-apply", "CI_RUNNER_POOL_APPLY_APPROVED=yes"], cwd=ROOT, capture_output=True, text=True, env=clean)
    assert result.returncode != 0 and "CI_RUNNER_POOL_PLAN_SHA256" in result.stderr
    result = subprocess.run(["make", "ci-runner-pool-plan", "CI_RUNNER_POOL_ALLOCATION_REVIEWED=yes"], cwd=ROOT, capture_output=True, text=True, env=clean)
    assert result.returncode != 0 and "MGMT_INPUT_SOURCE" in result.stderr


def role_defaults_unchanged():
    """Other users of the role (CT301's migration play) render as before: one slot, three hours, no shutdown wait."""
    env = Environment(keep_trailing_newline=True)
    env.filters["to_json"] = json.dumps
    env.filters["dict2items"] = lambda d: [{"key": k, "value": v} for k, v in d.items()]
    env.filters["bool"] = bool
    source = (ROLE / "templates/config.yml.j2").read_text()
    default = yaml.safe_load(env.from_string(source).render(
        forgejo_runner_container_network="", forgejo_runner_container_privileged=False,
        runner_instance={"name": "main", "container_options": "", "valid_volumes": [], "connections": {}}, forgejo_runner_connection_tokens={}))
    assert default["runner"]["capacity"] == 1 and default["runner"]["timeout"] == "3h" and "shutdown_timeout" not in default["runner"]
    unit = env.from_string((ROLE / "templates/forgejo-runner.service.j2").read_text()).render(
        forgejo_runner_registry_auth_required=False, forgejo_runner_binary="/usr/local/bin/forgejo-runner", forgejo_runner_home="/var/lib/forgejo-runner",
        runner_instance={"name": "main", "user": "runner", "group": "runner", "supplementary_groups": ["podman"], "podman_socket": "unix:///run/podman/podman.sock",
                         "working_directory": "/var/lib/forgejo-runner", "config_file": "/etc/forgejo-runner/config.yml"})
    assert "TimeoutStopSec" not in unit and 'Environment="HOME=/var/lib/forgejo-runner"' in unit


def main():
    text = PLAYBOOK.read_text()
    (play,) = yaml.safe_load(text)
    static_checks(play, text)
    capacity_formula(play)
    role_defaults_unchanged()
    homepage_card()
    make_guards()
    executed_checks(play)
    print("PASS: one playbook for the pool, registrations from the environment only, no infrastructure credential, "
          "validation label beside the old ones, the socket only on ci-runner-01's publication process, capacity from "
          "size, job limits and timeouts, clean-up keeps job images and work caches, Make guards, Homepage card")


if __name__ == "__main__":
    main()
