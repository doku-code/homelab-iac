#!/usr/bin/env python3
"""Offline checks of the CI runners (TASK-033, TASK-078, ADR-025): ci-runner-01 is the trusted runner (the private
Homelab repositories and the publication process), the pool runners hold every registration a fork pull request
can reach; registrations only from the environment, no infrastructure credential, the general label `validation`
beside the old labels, the Podman socket only on the publication process, which is off unless asked for, its label
never a validation label, no publication credential in any runner configuration (TASK-113), every label image by digest
(a refused tag reference), the ci-base image built from checked downloads under a new version, capacity
from the runner's size, job limits in one memory slice, timeouts, the nightly clean-up, base images of trusted
builds pinned by digest, monitoring by scrape (no write path for the runners), the memory preflight of the pool's
plan, guarded Make targets, the Homepage card.

The playbook's own pre_tasks run on localhost for ci-runner-01 and ci-runner-02 with synthetic secrets, the role's
own templates render their result and the role's own loop expressions select what it would write, start, stop or
remove; the clean-up script runs against a fake podman, the preflight against a fake Proxmox API, and the anonymous
visibility read from Forgejo is replaced in the fixture by a task that registers the same shape from a file (the
production task is checked statically). No credentials, no network, no socket, nothing is installed."""
import contextlib
import concurrent.futures
import copy
import importlib.util
import io
import ipaddress
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from jinja2 import Environment

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tests/fixtures"))  # last: nothing there shadows another module
import budget  # noqa: E402 - the workers a pool may start: TEST_JOBS or the granted CPUs (TASK-118)
PLAYBOOK = ROOT / "ansible/playbooks/configure-ci-runner.yml"
ROLE = ROOT / "ansible/roles/forgejo_runner"
CI_BASE_NAME = "git.doku-lab.net/doku-code/ci-base"
SOCKET = "/run/podman/podman.sock"
OPTIONS = "--memory 2g --memory-swap 2g --cpus 2 --pids-limit 4096 --cgroup-parent=ci-jobs.slice"
RUNNER_01 = {f"{p}_CONNECTION_{f}" for p in ("CEM", "CUSTOM_THEME", "OSS_ARCHIVE") for f in ("UUID", "TOKEN")}
PUBLISH = {f"PUBLISH_HOMELAB_IAC_CONNECTION_{f}" for f in ("UUID", "TOKEN")}
RUNNER_02 = {f"CI_RUNNER_02_{p}_CONNECTION_{f}" for p in ("HOMELAB_IAC", "DOKU_AUTOMATION", "DOKU_PLATFORM") for f in ("UUID", "TOKEN")}
REGISTRY = {"REGISTRY_USERNAME", "REGISTRY_READ_TOKEN"}
ALL = REGISTRY | RUNNER_01 | PUBLISH | RUNNER_02
PINNED = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)+(:\d+)?/[a-z0-9._/-]+:[\w.-]+@sha256:[0-9a-f]{64}")
# The job image of every ci-base label, from the playbook (a digest reference), and the name Podman records for it.
CI_BASE = yaml.safe_load(PLAYBOOK.read_text())[0]["vars"]["ci_runner_ci_base_image"]
CI_BASE_KEPT = re.sub(r":[^:/@]+@", "@", CI_BASE)


def labels_of(connection):
    """A registration's labels as the runner gets them: the image variable substituted."""
    return [label.replace("{{ ci_runner_ci_base_image }}", CI_BASE) for label in connection["labels"]]


def static_checks(play, text):
    assert play["hosts"] == "ci_runner" and play["roles"] == ["doku.infra.headless_baseline", "forgejo_runner"]
    variables = play["vars"]
    connections, publish = variables["ci_runner_connections"], variables["ci_runner_publish_connections"]
    # Every label image by digest (audit A2-03), except the accepted tag references, a list that only shrinks.
    assert PINNED.fullmatch(CI_BASE) and CI_BASE.startswith(CI_BASE_NAME + ":"), CI_BASE
    accepted = variables["ci_runner_tag_images_accepted"]
    assert set(accepted) <= {"git.doku-lab.net/cem/cem-ci:1.0.3"}, accepted
    for name, connection in {**connections, **publish}.items():
        for label in connection["labels"]:
            assert "ci-base" not in label or label.endswith(":docker://{{ ci_runner_ci_base_image }}"), f"{name}: ci-base only through the variable"
        for label in labels_of(connection):
            image = label.split(":docker://", 1)[1]
            assert re.fullmatch(r"[a-z-]+:docker://\S+", label) and (PINNED.fullmatch(image) or image in accepted), f"pinned job image: {label}"
    # The general label: on every registration whose job image is ci-base, always that image; cem keeps its own.
    for name, connection in connections.items():
        names = {label.split(":", 1)[0]: label.split(":", 1)[1] for label in labels_of(connection)}
        if any(image == f"docker://{CI_BASE}" for image in names.values()):
            assert names.get("validation") == f"docker://{CI_BASE}", f"{name}: validation runs ci-base"
        else:
            assert "validation" not in names, f"{name}: validation always means ci-base"
    # Old labels keep working: each registration of TASK-033/049 keeps its label wherever it is served.
    old = {"homelab-iac": "homelab-iac", "cem": "cem", "forgejo-custom-theme": "forgejo-theme", "oss-archive": "oss-archive",
           "doku-automation": "doku-ci", "doku-platform": "doku-platform-ci"}
    for name, label in old.items():
        assert connections[name]["hosts"] and any(l.startswith(label + ":") for l in connections[name]["labels"]), name
    # Placement by trust: what a fork pull request can reach (public, Forgejo 17.0.1 on 2026-12-05) is on the pool,
    # the private Homelab repositories and publication on ci-runner-01.
    public = {name for name, c in connections.items() if c["public"] is True}
    assert public == {"homelab-iac", "doku-automation", "doku-platform"}, public
    assert {name for name, c in connections.items() if c["public"] is False} == {"cem", "forgejo-custom-theme", "oss-archive"}
    assert all(c["hosts"] == ["ci-runner-02"] for n, c in connections.items() if n in public)
    assert all(c["hosts"] == ["ci-runner-01"] for n, c in connections.items() if n not in public)
    assert list(publish) == ["homelab-iac"] and publish["homelab-iac"]["hosts"] == ["ci-runner-01"]
    assert [l.split(":", 1)[0] for l in publish["homelab-iac"]["labels"]] == ["homelab-publish"]
    assert not {l.split(":", 1)[0] for c in connections.values() for l in c["labels"]} & {"homelab-publish", "homelab-deploy"}
    assert variables["ci_runner_publish_enabled"] is False, "publication is off unless asked for"
    # No release process (TASK-113, review round 1): package uploads run from the workstation, never on a runner.
    assert not {k for k in variables if "release" in k}, "no runner process holds an upload credential"
    trusted = {l.split(":", 1)[0] for c in publish.values() for l in c["labels"]}
    validation = {l.split(":", 1)[0] for c in connections.values() for l in c["labels"]}
    assert trusted == {"homelab-publish"} and not trusted & validation, (trusted, validation)
    # Work caches: named volumes of the registration that uses them, never a host path.
    assert {n: c.get("volumes", []) for n, c in connections.items() if c.get("volumes")} == {"oss-archive": ["oss-archive-cache"]}

    # The validation process never offers the socket; the publication process offers nothing else and has no cache.
    assert variables["ci_runner_main_instance"]["valid_volumes"] == "{{ ci_runner_host_volumes }}"
    assert variables["ci_runner_publish_instance"]["valid_volumes"] == [SOCKET]
    assert variables["ci_runner_publish_instance"]["cache_enabled"] is False
    assert variables["ci_runner_publish_instance"]["enabled"] == "{{ ci_runner_publish_enabled | bool }}"
    assert variables["ci_runner_publish_instance"]["working_directory"] != variables["ci_runner_main_instance"]["working_directory"], \
        "own HOME: own cache database, no shared cache with validation jobs"
    assert variables["ci_runner_oom_score_adjust"] == -500
    assert variables["forgejo_runner_registry_auth_required"] is True

    # The runners execute code from any branch and from fork pull requests: no infrastructure credential (ADR-008).
    # No publication credential in a runner configuration either (TASK-113): no job environment, no upload token.
    for word in ("PROXMOX", "DEPLOY_", "KUBECONFIG", "PHASE_", "NETBOX", "REGISTRY_PUBLISH", "PACKAGE", "TWINE", "instance_envs"):
        assert word not in text, f"{word} must never reach a CI runner"
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", text), "no registration identity in Git"
    tasks = {task["name"]: task for task in play["pre_tasks"]}
    # The executed plays replace the visibility read (visibility_seam): the production task itself is held here. It is
    # the uri module, an anonymous GET of the API for each of the host's registrations, accepting only 200 and 404,
    # with the certificate checked, no .netrc and no credentials of any kind, registered for the next task.
    read = tasks[VISIBILITY_TASK]
    assert set(read) == {"name", "ansible.builtin.uri", "register", "loop", "loop_control", "delegate_to", "become", "when"}, read
    assert read["ansible.builtin.uri"] == {"url": "{{ ci_runner_forgejo_api }}/{{ item.value.scope }}", "method": "GET",
                                           "status_code": [200, 404], "validate_certs": True, "use_netrc": False,
                                           "force_basic_auth": False}, read
    assert read["register"] == "ci_runner_visibility" and read["loop"] == "{{ ci_runner_host_connections | dict2items }}", read
    assert read["when"] == "ci_runner_verify_visibility | bool" and read["delegate_to"] == "localhost" and read["become"] is False, read
    assert play["vars"]["ci_runner_verify_visibility"] is True and play["vars"]["ci_runner_forgejo_api"].startswith("https://"), play["vars"]
    # Nothing around the read may add to it: the play's keys are exactly these (no play-level module_defaults, which
    # could give uri a url_password or headers, and no environment), and no task or block of the play sets either.
    assert set(play) == {"name", "hosts", "become", "gather_facts", "force_handlers", "vars", "pre_tasks", "roles",
                         "tasks", "handlers"}, sorted(play)

    def keywords(tasks):
        for task in tasks or []:
            yield task
            for nested in ("block", "rescue", "always"):
                yield from keywords(task.get(nested))
    for section in ("pre_tasks", "tasks", "handlers"):
        for task in keywords(play[section]):
            assert not {"module_defaults", "environment"} & set(task), (section, task.get("name"))
    names = [task["name"] for task in play["pre_tasks"]]
    assert names[names.index(VISIBILITY_TASK) + 1] == "Require every registration's `public` to match what Forgejo shows an anonymous client"
    for name, task in tasks.items():
        if "lookup('ansible.builtin.env'" in json.dumps(task) and "REGISTRY_USERNAME" not in name:
            assert task.get("no_log") is True, name
    assert tasks["Require every registration this run writes and the registry login in the environment"]["no_log"] is True

    # The Make targets ask for exactly the names each runner reads; publication's only when it is turned on.
    makefile = (ROOT / "Makefile").read_text()
    assert set(re.search(r"^CI_RUNNER_SECRETS := (.*)$", makefile, re.M).group(1).split()) == REGISTRY | RUNNER_01
    assert set(re.search(r"^CI_RUNNER_PUBLISH_SECRETS := (.*)$", makefile, re.M).group(1).split()) == PUBLISH
    assert set(re.search(r"^CI_RUNNER_POOL_SECRETS := (.*)$", makefile, re.M).group(1).split()) == REGISTRY | RUNNER_02
    assert re.search(r"^CI_RUNNER_PUBLISH \?= disabled$", makefile, re.M)
    assert "-e ci_runner_publish_enabled=$(if $(filter enabled,$(CI_RUNNER_PUBLISH)),true,false) $(CI_RUNNER_ANSIBLE_ARGS)" in makefile
    assert "RELEASE" not in makefile.split("ci-runner-configure:", 1)[1].split("\n\n", 1)[0], "no release process"
    assert "configure-ci-runner.yml --diff $(CI_RUNNER_POOL_ANSIBLE_ARGS)" in makefile
    # Interim (operator, 2026-12-09): while the pool runner does not exist the configure passes a variables file that
    # keeps the public registrations on ci-runner-01. It is the playbook's table with only those hosts changed, holds
    # no publication registration, and the target refuses to turn publication on with it.
    interim = yaml.safe_load((ROOT / "ansible/vars/ci-runner-01-interim.yml").read_text())
    assert set(interim) == {"ci_runner_connections", "ci_runner_publish_connections", "ci_runner_pool_hosts", "ci_runner_egress_filter"}
    moved = {name: dict(c, hosts=["ci-runner-01"]) if c["public"] else c for name, c in connections.items()}
    assert interim["ci_runner_connections"] == moved, "the interim table is the playbook's, hosts of the public entries apart"
    assert interim["ci_runner_publish_connections"] == {} and interim["ci_runner_pool_hosts"] == ["ci-runner-01"]
    assert interim["ci_runner_egress_filter"] is False
    assert re.search(r"^CI_RUNNER_INTERIM \?= yes$", makefile, re.M)
    recipe = makefile.split("\nci-runner-configure:", 1)[1].split("\n\n", 1)[0]
    assert "$(if $(filter yes,$(CI_RUNNER_INTERIM)),-e @ansible/vars/ci-runner-01-interim.yml)" in recipe
    assert 'test "$(CI_RUNNER_INTERIM)" != yes || test "$(CI_RUNNER_PUBLISH)" != enabled ||' in recipe, "no publication beside public registrations"

    # Monitoring without a write path: the runners are not among the hosts that push (their job containers would push
    # too), the observability VM scrapes their node exporter, which answers that VM only.
    roots = re.search(r"^OBS_AGENT_ROOTS := (.*)$", makefile, re.M).group(1).split()
    assert not {"ci-runner", "ci-runner-pool"} & set(roots), "no Alloy agent on a runner"
    agents = yaml.safe_load((ROOT / "ansible/playbooks/configure-observability-agents.yml").read_text())[0]
    assert "ci_runner" not in agents["hosts"].split(":")
    edge = yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())
    for address in ("192.168.0.33", "192.168.0.34", "192.168.0.35"):
        assert not any(ipaddress.ip_address(address) in ipaddress.ip_network(n) for n in edge["edge_managed_hosts"]), address
    infra = (ROOT / "services/observability/infrastructure.alloy").read_text()
    assert '{"__address__" = "192.168.0.33:9100", "instance" = "ci-runner-01"}' in infra
    assert '{"__address__" = "192.168.0.34:9100", "instance" = "ci-runner-02"}' in infra
    assert variables["ci_runner_metrics_reader"] == "192.168.0.55"
    exporter = next(t for t in play["tasks"] if t["name"].startswith("Admit the observability VM"))["ansible.builtin.copy"]
    assert "ip saddr {{ ci_runner_metrics_reader }} tcp dport 9100 accept\n    tcp dport 9100 drop" in exporter["content"]
    assert "flush ruleset" not in exporter["content"] and exporter["validate"] == "/usr/sbin/nft -c -f %s"
    handler = next(h for h in play["handlers"] if h["name"] == "Load the exporter's firewall table")
    assert handler["ansible.builtin.command"]["argv"] == ["nft", "-f", "/etc/nftables.d/ci-runner-exporter.nft"], \
        "only the own table is loaded, never nftables.conf (its flush would drop Podman's rules)"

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
            triggers = yaml.safe_load(body)[True]
            assert "pull_request" not in triggers and "pull_request_target" not in triggers, f"{workflow.name}: no pull request on the trusted label"
    publish_workflow = (ROOT / ".forgejo/workflows/publish-ci-base.yml").read_text()
    assert "runs-on: homelab-publish" in publish_workflow and f"- {SOCKET}:/var/run/docker.sock" in publish_workflow
    trusted_images(variables)
    ci_base_image(publish_workflow)


def ci_base_image(publish_workflow):
    """ci-base (audit A2-03): a new version per publication, refused when the registry holds it already; every
    download in the Dockerfile checked against a committed sha256 (gitleaks equal to validate.yml's; helm), no installer
    script, no Infisical CLI (nothing in CI uses it)."""
    assert ":1.0.0" not in publish_workflow and "inputs.version" in publish_workflow, "no fixed tag in the workflow"
    steps = yaml.safe_load(publish_workflow)["jobs"]["publish"]["steps"]
    runs = [step.get("run", "") for step in steps]
    absent = next(i for i, run in enumerate(runs) if "scripts/ci-base-digest.sh --absent" in run)
    build = next(i for i, run in enumerate(runs) if "podman build" in run)
    assert absent < build, "the version is checked before anything is built"
    assert "--digestfile" in runs[build] and "org.opencontainers.image.version=" in runs[build]
    dockerfile = (ROOT / "services/ci-images/base/Dockerfile").read_text()
    assert "infisical" not in dockerfile.lower() and "| bash" not in dockerfile and "setup.deb.sh" not in dockerfile
    validate = (ROOT / ".forgejo/workflows/validate.yml").read_text()
    for name in ("GITLEAKS_VERSION", "GITLEAKS_SHA256"):
        pinned = re.search(rf'{name}: "?([0-9a-f.]+)"?', validate).group(1)
        assert re.search(rf"^ARG {name}={re.escape(pinned)}$", dockerfile, re.M), f"Dockerfile {name} differs from validate.yml"
    assert not download_problems(dockerfile), download_problems(dockerfile)
    assert "get.helm.sh" in dockerfile and "/gitleaks/releases/" in dockerfile, "the Dockerfile downloads gitleaks and helm"
    download_rule_cases(dockerfile)
    for name in ("GITLEAKS_VERSION", "HELM_VERSION"):
        assert re.search(rf"^ARG {name}=\d+\.\d+\.\d+$", dockerfile, re.M), name
    assert 'test "$(helm version --template \'{{.Version}}\')" = "v$HELM_VERSION"' in dockerfile, "the image asserts its helm"
    assert re.search(r"python3 python3-venv", dockerfile), "the SDK workflows' interpreter is in the image"
    install = re.search(r"apt-get install -y --no-install-recommends ([^&]*)&&", dockerfile.replace("\\\n", " ")).group(1)
    assert "age" in install.split() and re.search(r"&& age --version &&", dockerfile), "age, from Debian, checked in the image"
    # The digest helper: anonymous, refuses a malformed version before any network access.
    script = (ROOT / "scripts/ci-base-digest.sh").read_text()
    assert "Authorization: Bearer" in script and "-u " not in script and "netrc" not in script
    for bad in ("1.0", "v1.0.0", "1.0.0-rc1", ""):
        result = subprocess.run([str(ROOT / "scripts/ci-base-digest.sh"), "--absent", bad], capture_output=True, text=True,
                                env={"PATH": "/usr/bin:/bin", "CI_BASE_REGISTRY": "registry.invalid"})
        assert result.returncode == 2 and "usage" in result.stderr, (bad, result.stderr)


CURL_FLAGS = re.compile(r"-[fsSL]+|--fail|--silent|--show-error|--location")
DOWNLOADED_TOOLS = {"GITLEAKS": 1, "HELM": 1}  # the image downloads exactly these, once each


def _strict_check(tool: str, path: str) -> str:
    return f"printf '%s  %s\\n' \"${tool}_SHA256\" {path} | sha256sum --check --strict"


def download_problems(dockerfile: str) -> list[str]:
    """The image's download rule (TASK-134 reviews r3, r4). Every download is `curl <-fsSL flags> -o <path> <one URL
    containing ${<TOOL>_VERSION}>` (in either order), the very next `&&` command is `printf '%s  %s\\n'
    "$<TOOL>_SHA256" <path> | sha256sum --check --strict` of the same TOOL (GITLEAKS for the gitleaks release), no
    earlier command names the path, and the downloaded tools are exactly DOWNLOADED_TOOLS. The value the check reads is
    the committed one: <TOOL>_SHA256 occurs on exactly two instruction lines, its `ARG <TOOL>_SHA256=<64 hex>` and its
    check (no ENV, export or second ARG). Nothing can lose the check's failure or hide a download: a RUN that downloads
    has no `;`, `||`, `&` and no `|` but the check's own; no heredoc RUN, no `# escape=` directive (continuations are
    joined with blanks after the backslash allowed); no `://` on an instruction line but in the validated curl
    commands (the FROM reference has no scheme); no wget, no ADD of a URL, no `COPY --from=` naming an image; curl
    elsewhere only as `curl --version` or in the apt-get install line."""
    problems, seen, tools, urls_ok = [], [], {}, []
    if re.search(r"^#\s*escape\s*=", dockerfile, re.M | re.I):
        problems.append("a `# escape=` directive: the rule reads `\\` as the escape character")
    text = re.sub(r"\\[ \t]*\n", " ", dockerfile)
    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    stages = {m.lower() for m in re.findall(r"^FROM\s+\S+\s+AS\s+(\S+)", text, re.M | re.I)}
    for line in lines:
        instruction = line.split()[0].upper()
        if instruction in ("ADD", "COPY") and re.search(r"\b(https?|ftp)://", line, re.I):
            problems.append(f"a URL in {instruction}: download it with curl and check it")
        for source in re.findall(r"--from=(\S+)", line) if instruction in ("ADD", "COPY") else []:
            if source.lower() not in stages:
                problems.append(f"COPY --from={source}: not a stage of this file")
        if re.search(r"\bwget\b", line):
            problems.append(f"wget: {line.strip()[:80]}")
        if instruction == "RUN" and "<<" in line:
            problems.append(f"a heredoc RUN: {line.strip()[:80]}")
    for run in [line[4:] for line in lines if line.split()[0].upper() == "RUN"]:
        commands = [c.strip() for c in run.split("&&")]
        downloads = False
        for i, command in enumerate(commands):
            if not re.search(r"\bcurl\b", command):
                seen.append(command)
                continue
            if command == "curl --version" or re.match(r"apt-get install [^;|`$()<>]*$", command):
                seen.append(command)
                continue
            downloads = True
            try:
                words = shlex.split(command)
            except ValueError:
                words = []
            urls = [w for w in words if "://" in w]
            rest = [w for w in words[1:] if w not in urls]
            path = rest[rest.index("-o") + 1] if rest.count("-o") == 1 and rest.index("-o") + 1 < len(rest) else None
            flags = [w for w in rest if w not in ("-o", path)]
            version = re.search(r"\$\{([A-Z0-9]+)_VERSION\}", urls[0]) if len(urls) == 1 else None
            if (not words or words[0] != "curl" or len(urls) != 1 or not path or not version
                    or not all(CURL_FLAGS.fullmatch(f) for f in flags) or re.search(r"[|;<>`&]|\$\(", command)):
                problems.append(f"not `curl -fsSL -o <path> <one URL with ${{<TOOL>_VERSION}}>`: {command[:100]}")
                continue
            tool = version.group(1)
            tools[tool] = tools.get(tool, 0) + 1
            urls_ok.append(urls[0])
            if "gitleaks" in urls[0] and tool != "GITLEAKS":
                problems.append(f"the gitleaks download is versioned by {tool}_VERSION, not GITLEAKS_VERSION")
            following = commands[i + 1] if i + 1 < len(commands) else ""
            if following != _strict_check(tool, path):
                if "sha256sum" in following:
                    problems.append(f"{path}: not its strict check against ${tool}_SHA256: {following[:100]}")
                elif path in following:
                    problems.append(f"{path} is used before its strict check: {following[:100]}")
                else:
                    problems.append(f"{path}: the next command is not its strict check: {following[:100]}")
            if any(path in earlier for earlier in seen):
                problems.append(f"{path} is named before its download")
            seen.append(command)
            name = f"{tool}_SHA256"
            uses = sum(len(re.findall(rf"\b{name}\b", line)) for line in lines)
            if uses != 2 or not any(re.fullmatch(rf"ARG {name}=[0-9a-f]{{64}}", line.strip()) for line in lines):
                problems.append(f"{name} occurs {uses} times on instruction lines: exactly its ARG of 64 hex digits and "
                                "its check, so the check reads the committed value")
        if downloads:
            checks = [c for c in commands if c.endswith("| sha256sum --check --strict")]
            for command in commands:
                masked = command.replace("| sha256sum --check --strict", "") if command in checks else command
                if re.search(r"[;&|]", masked):
                    problems.append(f"`;`, `||`, `&` or a `|` other than the check's in a RUN that downloads: {command[:100]}")
    for line in lines:
        rest = line
        for url in urls_ok:
            rest = rest.replace(url, "")
        if "://" in rest:
            problems.append(f"a URL outside the validated downloads: {line.strip()[:100]}")
    if tools != DOWNLOADED_TOOLS:
        problems.append(f"the downloaded tools are {tools}, not exactly {DOWNLOADED_TOOLS}")
    return problems


def download_rule_cases(dockerfile: str) -> None:
    """Copies of the Dockerfile that break the rule, each one refused for its own reason."""
    helm = 'curl -fsSL "https://get.helm.sh/helm-v${HELM_VERSION}-linux-amd64.tar.gz" -o /tmp/helm.tar.gz'
    check = _strict_check("HELM", "/tmp/helm.tar.gz")
    run_helm = "RUN " + helm
    assert helm in dockerfile and check in dockerfile and run_helm in dockerfile
    url = '"https://get.helm.sh/helm-v${HELM_VERSION}-linux-amd64.tar.gz"'
    hexes = "0" * 64
    helm_block = dockerfile[dockerfile.index(run_helm):dockerfile.index("rm /tmp/helm.tar.gz") + len("rm /tmp/helm.tar.gz\n")]
    cases = {
        "curl piped to tar": (dockerfile.replace(helm, f"curl -fsSL {url} | tar -xz -C /tmp"), "not `curl -fsSL"),
        "--output": (dockerfile.replace(helm, f"curl -fsSL {url} --output /tmp/helm.tar.gz"), "not `curl -fsSL"),
        "-Lo": (dockerfile.replace(helm, f"curl -fsSLo /tmp/helm.tar.gz {url}"), "not `curl -fsSL"),
        "a second URL": (dockerfile.replace(helm, helm + " -O https://example.invalid/x"), "not `curl -fsSL"),
        "wget": (dockerfile.replace(helm, f"wget -q -O /tmp/helm.tar.gz {url}"), "wget:"),
        "ADD with a URL": (dockerfile.replace(run_helm, "ADD https://get.helm.sh/helm.tar.gz /tmp/x.tar.gz\n" + run_helm),
                           "a URL in ADD"),
        "another tool's ARG": (dockerfile.replace(check, check.replace("$HELM_SHA256", "$GITLEAKS_SHA256")),
                               "not its strict check against $HELM_SHA256"),
        "no --strict": (dockerfile.replace(check, check.replace(" --strict", "")), "not its strict check against $HELM_SHA256"),
        "gitleaks bound to another ARG": (dockerfile.replace('"$GITLEAKS_SHA256" /tmp/gitleaks.tar.gz', '"$HELM_SHA256" /tmp/gitleaks.tar.gz'),
                                          "not its strict check against $GITLEAKS_SHA256"),
        "bash <path> before the check": (dockerfile.replace(helm, helm + " && \\\n    bash /tmp/helm.tar.gz"),
                                         "/tmp/helm.tar.gz is used before its strict check"),
        "check not next": (dockerfile.replace(helm, helm + " && \\\n    true"), "the next command is not its strict check"),
        "named before its download": (dockerfile.replace(run_helm, "RUN ls /tmp/helm.tar.gz\n" + run_helm),
                                      "/tmp/helm.tar.gz is named before its download"),
        "gitleaks versioned by another variable": (dockerfile.replace("v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}",
                                                                      "v${HELM_VERSION}/gitleaks_${HELM_VERSION}"),
                                                   "versioned by HELM_VERSION, not GITLEAKS_VERSION"),
        "export of the checksum": (dockerfile.replace(run_helm, f"RUN export HELM_SHA256={hexes} && " + helm),
                                   "HELM_SHA256 occurs 3 times"),
        "ENV of the checksum": (dockerfile.replace(run_helm, f"ENV HELM_SHA256={hexes}\n" + run_helm),
                                "HELM_SHA256 occurs 3 times"),
        "a second ARG": (dockerfile.replace(run_helm, f"ARG HELM_SHA256={hexes}\n" + run_helm), "HELM_SHA256 occurs 3 times"),
        "; true masks the check": (dockerfile.replace("chmod 0755 /usr/local/bin/helm", "chmod 0755 /usr/local/bin/helm; true"),
                                   "in a RUN that downloads"),
        "|| true": (dockerfile.replace("chmod 0755 /usr/local/bin/helm", "chmod 0755 /usr/local/bin/helm || true"),
                    "in a RUN that downloads"),
        "a background &": (dockerfile.replace("chmod 0755 /usr/local/bin/helm", "chmod 0755 /usr/local/bin/helm &"),
                           "in a RUN that downloads"),
        "blanks after a backslash hide `; true`": (dockerfile.replace(check + " && \\\n", check + " && \\  \n    true; true && \\\n"),
                                                   "in a RUN that downloads"),
        "a heredoc RUN": (dockerfile.replace(run_helm, "RUN <<EOF\ncurl -fsSL https://get.helm.sh/x | tar -xz\nEOF\n" + run_helm),
                          "a heredoc RUN"),
        "an escape directive": ("# escape=`\n" + dockerfile, "`# escape=` directive"),
        "a URL elsewhere": (dockerfile.replace(run_helm, "RUN python3 -c \"import urllib.request as u; u.urlretrieve('https://x.invalid/t', '/t')\"\n"
                                               + run_helm), "a URL outside the validated downloads"),
        "COPY --from an image": (dockerfile.replace(run_helm, "COPY --from=docker.io/library/alpine:3 /bin/busybox /bin/\n" + run_helm),
                                 "COPY --from=docker.io/library/alpine:3: not a stage"),
        "a third download": (dockerfile + helm_block.replace("/tmp/helm.tar.gz", "/tmp/helm2.tar.gz"),
                             "the downloaded tools are {'GITLEAKS': 1, 'HELM': 2}"),
    }
    for name, (copy_, reason) in cases.items():
        assert copy_ != dockerfile, f"the case {name!r} changed nothing"
        found = download_problems(copy_)
        assert any(reason in problem for problem in found), f"the download rule's case {name!r}: {reason!r} not in {found}"


def trusted_images(variables):
    """Every image a trusted-label workflow runs or builds from is fully qualified and pinned by digest: the runner's
    Podman storage is shared with jobs that pull anything, so a short name or a bare tag could resolve to a plant."""
    trusted = 0
    for workflow in sorted((ROOT / ".forgejo/workflows").glob("*.yml")) + sorted((ROOT / ".gitea/workflows").glob("*.yml")):
        document = yaml.safe_load(workflow.read_text())
        for name, job in (document.get("jobs") or {}).items():
            if job.get("runs-on") != "homelab-publish":
                continue
            trusted += 1
            container = job.get("container")
            image = container.get("image") if isinstance(container, dict) else container
            assert image and PINNED.fullmatch(image), f"{workflow.name}/{name}: job image {image!r} is not qualified and pinned"
            for service, spec in (job.get("services") or {}).items():
                assert PINNED.fullmatch(spec["image"]), f"{workflow.name}/{name}: service {service} image not pinned"
            for step in job.get("steps") or []:
                for build in re.findall(r"podman build ([^\n]*)", (step.get("run") or "").replace("\\\n", " ")):
                    words = build.split()
                    assert "--pull=always" in words and "--no-cache" in words, f"{workflow.name}: build from the registry, no cache"
                    context = ROOT / words[-1]
                    for line in (context / "Dockerfile").read_text().splitlines():
                        if line.upper().startswith("FROM "):
                            assert PINNED.fullmatch(line.split()[1]), f"{context}/Dockerfile: {line}"
                    if "publish-ci-base" in workflow.name:
                        assert variables["ci_runner_publish_base_image"] == image, "the clean-up keeps the base image the build uses"
    assert trusted >= 1


def capacity_formula(play):
    """The slot formula, rendered with Jinja for the sizes ADR-025 names."""
    variables = play["vars"]
    env = Environment()
    for vcpus, assigned_gib, slots in ((4, 6, 3), (4, 5, 2), (4, 8, 4), (2, 4, 1), (2, 8, 2), (8, 16, 8)):
        seen_mb = assigned_gib * 1024 - 230  # the guest sees a little less than Proxmox assigns
        facts = {"processor_vcpus": vcpus, "memtotal_mb": seen_mb}
        memory = env.from_string(variables["ci_runner_memory_gib"]).render(ansible_facts=facts)
        rendered = env.from_string(variables["ci_runner_capacity"]).render(
            ansible_facts=facts, ci_runner_memory_gib=memory, ci_runner_reserved_mib=variables["ci_runner_reserved_mib"],
            ci_runner_slot_mib=variables["ci_runner_slot_mib"])
        assert int(rendered) == slots, (vcpus, assigned_gib, rendered)


def fixture(play, directory):
    """A localhost play: the role's defaults, the production vars and pre_tasks (the slice written to the directory),
    then tasks that write what the role would render and decide, and the clean-up files, to the directory."""
    variables = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    variables.update(copy.deepcopy(play["vars"]))
    variables["outdir"] = str(directory)
    variables["ci_runner_forgejo_api"] = "https://forgejo.invalid/api/v1"
    FORGEJO.write(Path(directory) / "forgejo-visibility.json",
                  {c["scope"] for c in variables["ci_runner_connections"].values()})
    pre_tasks = []
    for task in copy.deepcopy(play["pre_tasks"]):
        pre_tasks += visibility_seam(task, directory) if task["name"] == VISIBILITY_TASK else [task]
    # Which registrations were read: every one of the host's (the production loop, unchanged).
    pre_tasks.append({"name": "Record the scopes read", "when": "ci_runner_verify_visibility | bool",
                      "ansible.builtin.copy": {"dest": "{{ outdir }}/{{ inventory_hostname }}-visibility.read",
                                               "content": "{{ ci_runner_visibility.results | map(attribute='item.value.scope') | list | to_json }}",
                                               "mode": "0600"}})
    for task in pre_tasks:
        if task["name"] == "Cap the memory of every job container together":
            task["ansible.builtin.copy"].update(dest="{{ outdir }}/{{ inventory_hostname }}-{{ ci_runner_jobs_slice }}")
            for key in ("owner", "group"):
                task["ansible.builtin.copy"].pop(key)
        if task["name"] == "Load the job slice":
            task.pop("ansible.builtin.systemd_service")
            task["ansible.builtin.debug"] = {"msg": "daemon-reload"}
    prune = copy.deepcopy(next(t for t in play["tasks"] if t["name"].startswith("Install the nightly clean-up")))
    prune["ansible.builtin.copy"].update(dest="{{ outdir }}/{{ inventory_hostname }}-{{ item.key | basename }}", mode="0755")
    for key in ("owner", "group"):
        prune["ansible.builtin.copy"].pop(key)
    # The role's own decisions, from its tasks file: which configurations it writes, which it removes, and the
    # enabled/state it gives each service.
    role_tasks = {t["name"]: t for t in yaml.safe_load((ROLE / "tasks/main.yml").read_text())}
    service = role_tasks["Enable and set runner services to the requested state"]["ansible.builtin.systemd_service"]
    decide = {
        "name": "Write the role's decisions",
        "ansible.builtin.copy": {
            "dest": "{{ outdir }}/{{ inventory_hostname }}-role.json",
            "content": "{{ {'written': forgejo_runner_selected_instances_written | map(attribute='name') | list,"
                       " 'removed': forgejo_runner_selected_instances_removed | map(attribute='name') | list,"
                       " 'services': forgejo_runner_service_decisions,"
                       " 'egress_filter': ci_runner_egress_filtered | bool} | to_json }}",
            "mode": "0600",
        },
        "vars": {
            "forgejo_runner_selected_instances": "{{ forgejo_runner_instances }}",
            "forgejo_runner_selected_instances_written": role_tasks["Deploy runner configurations"]["loop"],
            "forgejo_runner_selected_instances_removed": role_tasks["Remove the configuration of disabled runner instances"]["loop"],
            "forgejo_runner_service_decisions": "{% set out = {} %}{% for item in forgejo_runner_instances %}"
                                                "{% set _ = out.update({item.name: {'enabled': (" + service["enabled"][3:-3] + ") | bool,"
                                                " 'state': " + service["state"][3:-3] + "}}) %}{% endfor %}{{ out }}",
        },
    }
    write = {
        "name": "Write the rendered configuration of each runner process",
        "ansible.builtin.copy": {
            "dest": "{{ outdir }}/{{ inventory_hostname }}-{{ runner_instance.name }}.json",
            "content": "{{ ({'enabled': false} if not (runner_instance.enabled | default(true) | bool) else"
                       " {'enabled': true, 'config': lookup('template', '" + str(ROLE / "templates/config.yml.j2") + "') | from_yaml,"
                       " 'unit': lookup('template', '" + str(ROLE / "templates/forgejo-runner.service.j2") + "'),"
                       " 'instance': runner_instance, 'capacity': ci_runner_capacity | int,"
                       " 'keep_images': ci_runner_prune_keep_images, 'keep_volumes': ci_runner_prune_keep_volumes,"
                       " 'processes': forgejo_runner_instances | map(attribute='name') | list}) | to_json }}",
            "mode": "0600",
        },
        "loop": "{{ forgejo_runner_instances }}",
        "loop_control": {"loop_var": "runner_instance"},
        "no_log": True,
    }
    # The play sizes capacity and the jobs slice from the host's memory and CPU facts. Where the test host hides them
    # (the merge gate's steps unit: ProcSubset=pid leaves no /proc/meminfo), the fixture supplies fixed ones as real
    # facts (cacheable: into ansible_facts); a host that has them keeps its own. The arithmetic itself is tested
    # with explicit facts above, whatever the host.
    facts = {"name": "Fixture: memory and CPU facts where the test host hides them",
             "ansible.builtin.set_fact": {"memtotal_mb": "{{ ansible_facts['memtotal_mb'] | default(8192) }}",
                                          "processor_vcpus": "{{ ansible_facts['processor_vcpus'] | default(4) }}",
                                          "cacheable": True}}
    return [{"hosts": "all", "connection": "local", "gather_facts": True, "vars": variables,
             "pre_tasks": [facts] + pre_tasks, "tasks": [write, decide, prune]}]


VISIBILITY_TASK = "Read each registration's visibility from Forgejo, anonymously"


class FakeForgejo:
    """What Forgejo shows an anonymous client: 200 for what is public, 404 for what is hidden (the private
    repositories); `status` forces one answer for every scope (the failure path). The fixture writes it to a file and
    reads it there in place of the production HTTP read (`fixture`), so no test case needs a socket."""

    def __init__(self):
        self.public = {"repos/Homelab/homelab-iac", "orgs/doku-automation", "orgs/doku-platform"}
        self.status = None

    def write(self, path, scopes):
        path.write_text(json.dumps({s: self.status or (200 if s in self.public else 404) for s in sorted(scopes)}))


def visibility_seam(task, directory):
    """The production read (ansible.builtin.uri per registration, registered as ci_runner_visibility) replaced by a
    task of the same name, loop and condition that registers the same shape, {results: [{item, status}]}, from the
    file FakeForgejo wrote; a status other than 200 or 404 fails it, as uri's status_code does."""
    answers = f"(lookup('ansible.builtin.file', '{directory}/forgejo-visibility.json') | from_json)"
    seam = {key: task[key] for key in ("name", "loop", "loop_control", "when")}
    seam["ansible.builtin.set_fact"] = {"ci_runner_visibility_answer": {
        "item": "{{ item }}", "status": "{{ " + answers + "[item.value.scope] | int }}",
        "url": "{{ ci_runner_forgejo_api }}/{{ item.value.scope }}"}}
    seam["register"] = task["register"]
    seam["failed_when"] = "(" + answers + "[item.value.scope] | int) not in " + json.dumps(task["ansible.builtin.uri"]["status_code"])
    # set_fact registers {ansible_facts: {...}} per item: the next task reads .status, so lift it to the result's top.
    lift = {"name": "Shape the seam's results as uri registers them", "when": task["when"],
            "ansible.builtin.set_fact": {task["register"]: "{{ {'results': " + task["register"] + ".results"
                                         " | map(attribute='ansible_facts.ci_runner_visibility_answer') | list} }}"}}
    return [seam, lift]


FORGEJO = FakeForgejo()


def play_command(play, directory, env, hosts="ci-runner-01,ci-runner-02,", extra=()):
    """The fixture written to the directory (with FakeForgejo's answers as they are now); subprocess.run's arguments."""
    # TMPDIR stays the caller's: Python 3.14's forkserver opens a Unix socket at $TMPDIR/pymp-*/sock-* (28 bytes more),
    # and a path below the checkout is longer than a socket path may be in the merge gate (107 bytes; its TMPDIR is
    # at most 77).
    path = Path(directory) / "play.yml"
    path.write_text(yaml.safe_dump(fixture(play, directory), sort_keys=False))
    return {"args": [str(ROOT / ".venv/bin/ansible-playbook"), "-i", hosts, str(path), *extra], "cwd": ROOT, "text": True,
            "capture_output": True, "env": {**env, "ANSIBLE_LOCAL_TEMP": str(directory), "ANSIBLE_PYTHON_INTERPRETER": sys.executable}}


def run_play(play, directory, env, hosts="ci-runner-01,ci-runner-02,", extra=()):
    return subprocess.run(**play_command(play, directory, env, hosts, extra))


def synthetic(names):
    values, number = {}, 0
    for name in sorted(names):
        if name.endswith("_UUID"):
            number += 1
            values[name] = f"{number:08x}-1111-4111-8111-111111111111"
        else:
            values[name] = "synthetic-" + name.lower()
    return values


def printed(result, secrets, lines=15, width=3000):
    """What a run printed, for an assertion's message: its exit code and the last lines of stdout and stderr, bounded,
    with the (synthetic) secret values blanked anyway."""
    def last(text):
        text = "\n".join((text or "").splitlines()[-lines:])[-width:]
        for value in secrets.values():
            text = text.replace(value, "[secret]")
        return text

    return f"exit {result.returncode}\n--- stdout (last {lines} lines)\n{last(result.stdout)}\n--- stderr\n{last(result.stderr)}"


def load(directory):
    return {path.stem: json.loads(path.read_text()) for path in Path(directory).glob("ci-runner-0*.json")}


def executed_checks(play):
    clean = {k: v for k, v in os.environ.items() if k not in ALL}
    secrets = synthetic(ALL)
    (ROOT / "tmp").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ci-runner-tests-", dir=ROOT / "tmp") as directory:
        # Default: publication off, and its registration not even needed.
        result = run_play(play, directory, {**clean, **{k: v for k, v in secrets.items() if k not in PUBLISH}})
        assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-2000:]
        rendered = load(directory)
        assert set(rendered) == {"ci-runner-01-main", "ci-runner-01-publish", "ci-runner-01-role",
                                 "ci-runner-02-main", "ci-runner-02-role"}, sorted(rendered)
        assert rendered["ci-runner-01-publish"] == {"enabled": False}
        role = rendered["ci-runner-01-role"]
        assert role["written"] == ["main"] and role["removed"] == ["publish"], role
        assert role["services"] == {"main": {"enabled": True, "state": "started"}, "publish": {"enabled": False, "state": "stopped"}}, role
        assert rendered["ci-runner-02-role"] == {"written": ["main"], "removed": [], "egress_filter": False,
                                                 "services": {"main": {"enabled": True, "state": "started"}}}
        assert role["egress_filter"] is False, "the filter is off everywhere until the operator decides"
        assert rendered["ci-runner-01-main"]["processes"] == ["main", "publish"] and rendered["ci-runner-02-main"]["processes"] == ["main"]

        for host in ("ci-runner-01", "ci-runner-02"):
            main = rendered[f"{host}-main"]
            config = main["config"]
            assert config["runner"]["capacity"] == main["capacity"] >= 1 and config["runner"]["timeout"] == "1h"
            assert config["runner"]["shutdown_timeout"] == "10m" and "TimeoutStopSec=11min" in main["unit"]
            assert config["container"]["docker_host"] == "-" and config["container"]["privileged"] is False
            assert config["container"]["options"] == OPTIONS
            assert "cache" not in config, "validation keeps the runner's cache server"
            assert "envs" not in config["runner"], "no job environment from a validation process"
            assert 'Environment="HOME=/var/lib/forgejo-runner"' in main["unit"] and "OOMScoreAdjust=-500" in main["unit"]
            for connection in config["server"]["connections"].values():
                assert connection["url"] == "https://git.doku-lab.net/"
                assert any(l == f"validation:docker://{CI_BASE}" for l in connection["labels"]) or connection["labels"][0].startswith("cem:")
            slice_unit = (Path(directory) / f"{host}-ci-jobs.slice").read_text()
            facts_mb = int(re.search(r"MemoryMax=(\d+)M", slice_unit).group(1)) + 1536
            assert "MemorySwapMax=0" in slice_unit and facts_mb > 1536, slice_unit
        # Work caches only where their registration is; no host path anywhere.
        assert rendered["ci-runner-01-main"]["config"]["container"]["valid_volumes"] == ["oss-archive-cache"]
        assert rendered["ci-runner-02-main"]["config"]["container"]["valid_volumes"] == [], "no volume a pool job may mount"
        assert rendered["ci-runner-02-main"]["keep_volumes"] == []
        first, second = rendered["ci-runner-01-main"]["config"]["server"]["connections"], rendered["ci-runner-02-main"]["config"]["server"]["connections"]
        assert set(first) == {"cem", "forgejo-custom-theme", "oss-archive"}
        assert set(second) == {"homelab-iac", "doku-automation", "doku-platform"}
        # Each runner its own registrations: ci-runner-01 keeps its store names, ci-runner-02 reads its own.
        assert first["cem"]["uuid"] == secrets["CEM_CONNECTION_UUID"] and first["cem"]["token"] == secrets["CEM_CONNECTION_TOKEN"]
        assert second["homelab-iac"]["uuid"] == secrets["CI_RUNNER_02_HOMELAB_IAC_CONNECTION_UUID"]
        assert second["doku-platform"]["token"] == secrets["CI_RUNNER_02_DOKU_PLATFORM_CONNECTION_TOKEN"]
        assert rendered["ci-runner-02-main"]["keep_images"] == [CI_BASE_KEPT], rendered["ci-runner-02-main"]["keep_images"]
        node = play["vars"]["ci_runner_publish_base_image"]
        node_by_digest = re.sub(r":[^:/@]+@", "@", node)
        assert rendered["ci-runner-01-main"]["keep_images"] == sorted({CI_BASE_KEPT, "git.doku-lab.net/cem/cem-ci:1.0.3", node_by_digest})

        prune_check(Path(directory) / "ci-runner-01-ci-runner-prune", rendered["ci-runner-01-main"], node_by_digest)
        unit = (Path(directory) / "ci-runner-01-ci-runner-prune.service").read_text()
        assert "ExecStart=/usr/local/sbin/ci-runner-prune" in unit

        # Publication turned on (-e ci_runner_publish_enabled=true, as `make … CI_RUNNER_PUBLISH=enabled` passes it).
        for stale in Path(directory).glob("ci-runner-0*.json"):
            stale.unlink()
        result = run_play(play, directory, {**clean, **secrets}, "ci-runner-01,", ("-e", "ci_runner_publish_enabled=true"))
        assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-2000:]
        rendered = load(directory)
        role = rendered["ci-runner-01-role"]
        assert role["written"] == ["main", "publish"] and role["removed"] == [] and role["services"]["publish"] == {"enabled": True, "state": "started"}
        publish = rendered["ci-runner-01-publish"]
        assert publish["config"]["container"]["valid_volumes"] == [SOCKET] and publish["config"]["runner"]["capacity"] == 1
        assert publish["config"]["cache"] == {"enabled": False}
        assert publish["config"]["container"]["docker_host"] == "-", "mounted only by a workflow that asks for it"
        assert publish["config"]["container"]["options"] == OPTIONS
        assert list(publish["config"]["server"]["connections"]) == ["homelab-iac"]
        assert publish["config"]["server"]["connections"]["homelab-iac"]["labels"] == [f"homelab-publish:docker://{CI_BASE}"]
        assert publish["config"]["server"]["connections"]["homelab-iac"]["uuid"] == secrets["PUBLISH_HOMELAB_IAC_CONNECTION_UUID"]
        assert 'Environment="HOME=/var/lib/forgejo-runner/publish"' in publish["unit"] and "Description=Forgejo Actions runner (publish)" in publish["unit"]
        assert "-c /etc/forgejo-runner/publish.yml" in publish["unit"] and "OOMScoreAdjust=-500" in publish["unit"]
        assert "envs" not in publish["config"]["runner"], "no job environment from the publication process"

        # The operator's decision taken (-e ci_runner_egress_filter=true): it covers the pool host only; ci-runner-01's
        # private jobs and the publication build stay unfiltered (review 078b, finding 2).
        for stale in Path(directory).glob("ci-runner-0*.json"):
            stale.unlink()
        result = run_play(play, directory, {**clean, **{k: v for k, v in secrets.items() if k not in PUBLISH}},
                          extra=("-e", "ci_runner_egress_filter=true"))
        assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-2000:]
        rendered = load(directory)
        assert rendered["ci-runner-02-role"]["egress_filter"] is True and rendered["ci-runner-01-role"]["egress_filter"] is False

        # Refusals.
        placement = "Require registrations for this runner, trusted placement and the publication label on ci-runner-01 only"
        environment = "Require every registration this run writes and the registry login in the environment"
        distinct = "Require one distinct registration per connection, and the socket on the publication process only"
        public_beside_publish = copy.deepcopy(play)
        public_beside_publish["vars"]["ci_runner_connections"]["homelab-iac"]["hosts"] = ["ci-runner-01", "ci-runner-02"]
        no_flag = copy.deepcopy(play)
        del no_flag["vars"]["ci_runner_connections"]["cem"]["public"]
        host_path = copy.deepcopy(play)
        host_path["vars"]["ci_runner_connections"]["oss-archive"]["volumes"] = ["/"]
        filter_trusted = copy.deepcopy(play)
        filter_trusted["vars"]["ci_runner_pool_hosts"] = ["ci-runner-01", "ci-runner-02"]
        filter_missing = copy.deepcopy(play)
        filter_missing["vars"]["ci_runner_pool_hosts"] = []
        enabled = ("-e", "ci_runner_publish_enabled=true")
        trusted_validation = copy.deepcopy(play)
        trusted_validation["vars"]["ci_runner_connections"]["doku-automation"]["labels"].append("homelab-publish:docker://{{ ci_runner_ci_base_image }}")
        trusted_validation_elsewhere = copy.deepcopy(play)
        trusted_validation_elsewhere["vars"]["ci_runner_connections"]["cem"]["labels"].append("homelab-publish:docker://{{ ci_runner_ci_base_image }}")
        by_tag = copy.deepcopy(play)
        by_tag["vars"]["ci_runner_ci_base_image"] = CI_BASE_NAME + ":1.1.0"
        not_accepted = copy.deepcopy(play)
        not_accepted["vars"]["ci_runner_tag_images_accepted"] = []
        digests = "Require every label image by digest (a tag can be pushed again)"
        visibility = "Require every registration's `public` to match what Forgejo shows an anonymous client"
        # Every registration of both runners was read (anonymously: the production task, checked in static_checks).
        scopes = {s for path in Path(directory).glob("ci-runner-0*-visibility.read") for s in json.loads(path.read_text())}
        assert scopes == {c["scope"] for c in play["vars"]["ci_runner_connections"].values()}, scopes
        # Each refusal is written in turn (its play and FakeForgejo's answers, into a directory of its own), then the
        # ansible-playbook runs go side by side; the assertions read them in the order listed.
        refusals = []
        for label, variant, env, hosts, extra, task in (
            ("missing publication token when publication is on", play,
             {k: v for k, v in secrets.items() if k != "PUBLISH_HOMELAB_IAC_CONNECTION_TOKEN"}, "ci-runner-01,", enabled, environment),
            ("blank pool UUID", play, {**secrets, "CI_RUNNER_02_DOKU_AUTOMATION_CONNECTION_UUID": " "}, "ci-runner-02,", (), environment),
            ("missing registry login", play, {k: v for k, v in secrets.items() if k != "REGISTRY_READ_TOKEN"}, "ci-runner-02,", (), environment),
            ("one registration twice", play, {**secrets, "CI_RUNNER_02_DOKU_PLATFORM_CONNECTION_UUID": secrets["CI_RUNNER_02_HOMELAB_IAC_CONNECTION_UUID"].upper()},
             "ci-runner-02,", (), distinct),
            ("publication and validation share a registration", play, {**secrets, "PUBLISH_HOMELAB_IAC_CONNECTION_UUID": secrets["OSS_ARCHIVE_CONNECTION_UUID"]},
             "ci-runner-01,", enabled, distinct),
            ("a public registration beside the publication process", public_beside_publish, secrets, "ci-runner-01,", (), placement),
            ("the publication label also a validation label (pool)", trusted_validation, secrets, "ci-runner-02,", (), placement),
            ("a trusted label also a validation label (another runner's)", trusted_validation_elsewhere, secrets, "ci-runner-02,", (), placement),
            ("ci-base by tag on the pool", by_tag, secrets, "ci-runner-02,", (), digests),
            ("ci-base by tag on the trusted runner", by_tag, secrets, "ci-runner-01,", enabled, digests),
            ("a tag reference no longer accepted", not_accepted, secrets, "ci-runner-01,", (), digests),
            ("a registration that does not say whether it is public", no_flag, secrets, "ci-runner-01,", (), placement),
            ("a host path as a work cache", host_path, secrets, "ci-runner-01,", (), placement),
            ("unknown runner", play, secrets, "ci-runner-09,", (), placement),
            ("the egress filter's hosts include ci-runner-01", filter_trusted, secrets, "ci-runner-01,", (), placement),
            ("a pool host missing from the egress filter's hosts", filter_missing, secrets, "ci-runner-02,", (), placement),
            ("a private repository Forgejo shows publicly", "cem-public", secrets, "ci-runner-01,", (), visibility),
            ("a public organization Forgejo hides (typo or stale scope)", "platform-hidden", secrets, "ci-runner-02,", (), visibility),
            ("Forgejo answers with an error", "forgejo-error", secrets, "ci-runner-02,", (), VISIBILITY_TASK),
        ):
            if variant == "cem-public":
                FORGEJO.public.add("repos/Homelab/cem")
            elif variant == "platform-hidden":
                FORGEJO.public.discard("orgs/doku-platform")
            elif variant == "forgejo-error":
                FORGEJO.status = 500
            if isinstance(variant, str):
                variant = play
            own = tempfile.mkdtemp(prefix="refusal-", dir=directory)
            refusals.append((label, task, play_command(variant, own, {**clean, **env}, hosts, extra)))
            FORGEJO.public.discard("repos/Homelab/cem")
            FORGEJO.public.add("orgs/doku-platform")
            FORGEJO.status = None
        jobs = budget.jobs(len(refusals))
        with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
            results = list(pool.map(lambda refusal: subprocess.run(**refusal[2]), refusals))
        for (label, task, _), refused in zip(refusals, results):
            assert refused.returncode != 0, f"{label}: not refused\n{printed(refused, secrets)}"
            started = re.findall(r"^TASK \[(.*?)\]", refused.stdout.split("fatal:")[0], re.M)
            assert started, f"{label}: no task started before the failure\n{printed(refused, secrets)}"
            failed = started[-1]
            assert failed == task, f"{label}: stopped at {failed!r}, not at {task!r}\n{printed(refused, secrets)}"
            assert "synthetic-" not in refused.stdout + refused.stderr, f"{label}: a secret reached the output"
            print(f"PASS: refused, {label}")


def prune_check(script, rendered, node_by_digest):
    """The clean-up keeps this runner's job images, the publication base image (pulled by digest, no tag) and the
    named work cache; removes the rest nothing uses; does nothing while the publication process runs."""
    images = {  # id: names podman reports (RepoTags, RepoDigests)
        "a1": [CI_BASE_KEPT],  # pulled by name:tag@digest: Podman records the digest name only
        "a2": ["git.doku-lab.net/cem/cem-ci:1.0.3"],
        "a3": [node_by_digest],
        "a4": ["docker.io/library/node:22-bookworm", "docker.io/library/node@sha256:" + "2" * 64],
        "a5": ["git.doku-lab.net/doku-code/ci-base:0.9.0"],
        # the label's tag, but another digest (the tag was pushed again): not kept
        "a6": [CI_BASE.split("@")[0], CI_BASE_NAME + "@sha256:" + "1" * 64],
    }
    # podman image inspect --format <format> <id>: the id is the fifth argument.
    cases = "".join(f"      {i}) printf '%s ' {' '.join(names)} ;;\n" for i, names in images.items())
    for publishing in (False, True):
        with tempfile.TemporaryDirectory(prefix="prune-", dir=ROOT / "tmp") as bindir:
            log = Path(bindir) / "calls"
            fake = Path(bindir) / "podman"
            fake.write_text("#!/bin/sh\n"
                            f"echo \"$*\" >> {log}\n"
                            "case \"$1 $2\" in\n"
                            "  'images --quiet') printf '%s\\n' a1 a2 a3 a4 a5 a6 a1 ;;\n"
                            "  'image inspect')\n"
                            "    case \"$5\" in\n" + cases + "    esac ;;\n"
                            "  'volume ls') printf '%s\\n' oss-archive-cache act-1234-env act-1234-workdir ;;\n"
                            "esac\n")
            systemctl = Path(bindir) / "systemctl"
            systemctl.write_text(f"#!/bin/sh\nexit {0 if publishing else 3}\n")
            for tool in (fake, systemctl):
                tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
            result = subprocess.run(["sh", str(script)], env={"PATH": f"{bindir}:/usr/bin:/bin"}, capture_output=True, text=True)
            assert result.returncode == 0, result.stderr
            calls = log.read_text().splitlines() if log.exists() else []
        if publishing:
            assert calls == [] and "skipped" in result.stderr, "nothing is removed during a publication"
            continue
        removed = {c.split()[-1] for c in calls if c.startswith(("rmi ", "volume rm "))}
        assert removed == {"a4", "a5", "a6", "act-1234-env", "act-1234-workdir"}, removed
        assert "oss-archive-cache" not in removed and node_by_digest in rendered["keep_images"]
        assert "container prune --force --filter until=24h" in calls and "image prune --force" in calls
        assert "volume ls --quiet --filter dangling=true --filter until=24h" in calls, "only volumes no container uses, older than a day"


def preflight_checks():
    """The pool plan's memory preflight: sums every guest's configured maximum, the disposable slots at 2 GiB and the
    planned runner against the node less the reserve; reads the plan's runners; never prints the token."""
    spec = importlib.util.spec_from_file_location("preflight", ROOT / "scripts/ci-runner-pool-preflight.py")
    preflight = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(preflight)
    gib = 1024 ** 3
    # pve-lab as the repository's examples describe it: k3s-server-03 6, infra-identity-01 4, pg-02 4, dns-02 1 GiB.
    guests = [{"vmid": 312, "name": "k3s-server-03", "maxmem": 6 * gib}, {"vmid": 354, "name": "infra-identity-01", "maxmem": 4 * gib},
              {"vmid": 362, "name": "pg-02", "maxmem": 4 * gib}, {"vmid": 371, "name": "dns-02", "maxmem": 1 * gib},
              {"vmid": 902, "name": "lab-disp-02", "maxmem": 1 * gib}]
    ok, lines = preflight.assess("pve-lab", 32 * gib, guests, [("pve-lab", 304, 5120, "ci-runner-02")], 3072)
    assert ok and "28672 MiB of 29696 MiB" in lines[-1], lines  # 15 + 8 slots (the slot guest replaced) + 5 = 28 GiB
    ok, lines = preflight.assess("pve-lab", 28 * gib, guests, [("pve-lab", 304, 6144, "ci-runner-02")], 3072)
    assert not ok and "REFUSED, 4096 MiB over" in lines[-1], lines
    # A runner that exists already counts once, at its planned size.
    # Stopped guests the operator keeps stopped may be excluded, explicitly and visibly; a running or absent one never.
    core = [{"vmid": 311, "name": "k3s-server-02", "maxmem": 8 * gib, "status": "running"},
            {"vmid": 700, "name": "old-a", "maxmem": 8 * gib, "status": "stopped"},
            {"vmid": 701, "name": "old-b", "maxmem": 8 * gib, "status": "stopped"}]
    runner = [("pve-core", 304, 5120, "ci-runner-02")]
    ok, lines = preflight.assess("pve-core", 31 * gib, core, runner, 3072)
    assert not ok and "29696 MiB of 28672 MiB" in lines[-1], lines
    ok, lines = preflight.assess("pve-core", 31 * gib, core, runner, 3072, {700, 701})
    assert ok and "13312 MiB of 28672 MiB" in lines[-1], lines
    assert sum("excluded (stopped, onboot=0, not under HA, --exclude-stopped)" in line for line in lines) == 2, lines
    # A stopped guest that may start by itself is refused too (review 078b, finding 6).
    core += [{"vmid": 702, "name": "boots", "maxmem": gib, "status": "stopped", "onboot": 1},
             {"vmid": 703, "name": "ha-guest", "maxmem": gib, "status": "stopped", "onboot": 0, "ha": "stopped"}]
    for bad, message in (({311}, "is running"), ({999}, "not on this node"), ({702}, "onboot=1"), ({703}, "managed by HA")):
        try:
            preflight.assess("pve-core", 31 * gib, core, runner, 3072, bad)
        except preflight.ExcludeError as error:
            assert message in str(error), error
        else:
            raise AssertionError(f"excluding {bad} must be refused")
    ok, _ = preflight.assess("pve-core", 31 * gib, guests + [{"vmid": 304, "name": "ci-runner-02", "maxmem": 64 * gib}],
                             [("pve-core", 304, 5120, "ci-runner-02")], 3072)
    assert ok
    plan = {"variables": {"proxmox_endpoint": {"value": "https://192.168.0.10:8006/"}}, "resource_changes": [
        {"type": "proxmox_virtual_environment_vm", "address": 'module.runner["ci-runner-02"].proxmox_virtual_environment_vm.this',
         "change": {"actions": ["create"], "after": {"node_name": "pve-lab", "vm_id": 304, "name": "ci-runner-02", "memory": [{"dedicated": 5120}]}}},
        {"type": "proxmox_virtual_environment_vm", "address": "x", "change": {"actions": ["no-op"], "after": {}}},
        {"type": "proxmox_virtual_environment_download_file", "address": "y", "change": {"actions": ["create"], "after": {}}}]}
    assert preflight.planned_runners(plan) == [("pve-lab", 304, 5120, "ci-runner-02")]

    token = "automation@pve!ci=" + "f" * 36

    class FakeClient:
        seen = []

        def __init__(self, endpoint, secret, cafile):
            assert secret == token and endpoint == "https://192.168.0.10:8006/"

        def get(self, path):
            FakeClient.seen.append(path)
            return {"/nodes/pve-lab/status": {"memory": {"total": 32 * gib}}, "/nodes/pve-lab/qemu": guests, "/nodes/pve-lab/lxc": [],
                    "/nodes/pve-core/status": {"memory": {"total": 64 * gib}},
                    "/nodes/pve-core/qemu": [{"vmid": 700, "name": "old-a", "maxmem": 8 * gib, "status": "stopped"},
                                             {"vmid": 704, "name": "boots", "maxmem": gib, "status": "stopped"},
                                             {"vmid": 706, "name": "no-ha-field", "maxmem": gib, "status": "stopped"}],
                    "/nodes/pve-core/lxc": [{"vmid": 705, "name": "ha-ct", "maxmem": gib, "status": "stopped"}],
                    "/nodes/pve-core/qemu/700/config": {"onboot": 0}, "/nodes/pve-core/qemu/704/config": {"onboot": 1},
                    "/nodes/pve-core/lxc/705/config": {},
                    "/nodes/pve-lab/qemu/312/config": {},
                    "/nodes/pve-lab/qemu/312/status/current": {"ha": {"managed": 0}},
                    "/nodes/pve-core/qemu/700/status/current": {"ha": {"managed": 0}},
                    "/nodes/pve-core/qemu/704/status/current": {"ha": {"managed": 0}},
                    "/nodes/pve-core/qemu/706/config": {"onboot": 0}, "/nodes/pve-core/qemu/706/status/current": {"status": "stopped"},
                    "/nodes/pve-core/lxc/705/status/current": {"ha": {"managed": 1, "state": "stopped"}}}[path]

    preflight.Client = FakeClient
    os.environ["PROXMOX_VE_API_TOKEN"] = token
    try:
        with tempfile.TemporaryDirectory(dir=ROOT / "tmp") as directory:
            path = Path(directory) / "plan.json"
            path.write_text(json.dumps(plan))
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = preflight.main(["--plan-json", str(path)])
            assert code == 0 and "fits" in out.getvalue(), out.getvalue() + err.getvalue()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = preflight.main(["--runner", "pve-lab:304:8192"])
            assert code == 1 and "refused" in err.getvalue()
            err = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = preflight.main(["--runner", "pve-lab:304:5120", "--exclude-stopped", "312"])
            assert code == 1 and "only a stopped guest may be excluded" in err.getvalue(), err.getvalue()
            # Several nodes at once: each exclusion applies to its node, one found on none of them is refused.
            two = ["--runner", "pve-lab:304:5120", "--runner", "pve-core:305:5120"]
            for extra, code_expected, needle in ((["--exclude-stopped", "700"], 0, "record it, with the reason"),
                                                  (["--exclude-stopped", "700,999"], 1, "999 are on none of the nodes checked"),
                                                  (["--exclude-stopped", "704"], 1, "starts at boot (onboot=1)"),
                                                  (["--exclude-stopped", "705"], 1, "managed by HA (stopped)"),
                                                  # A status without the HA field is unknown, never "not under HA".
                                                  (["--exclude-stopped", "706"], 1, "its status reports no HA field")):
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = preflight.main(two + extra)
                assert code == code_expected and needle in out.getvalue() + err.getvalue(), (extra, out.getvalue(), err.getvalue())
            assert token not in out.getvalue() + err.getvalue()
            path.write_text(json.dumps({"resource_changes": []}))
            with contextlib.redirect_stdout(out):
                assert preflight.main(["--plan-json", str(path)]) == 0
    finally:
        del os.environ["PROXMOX_VE_API_TOKEN"]
    assert set(FakeClient.seen) == {"/nodes/pve-lab/status", "/nodes/pve-lab/qemu", "/nodes/pve-lab/lxc", "/nodes/pve-lab/qemu/312/config",
                                    "/nodes/pve-core/status", "/nodes/pve-core/qemu", "/nodes/pve-core/lxc",
                                    "/nodes/pve-lab/qemu/312/status/current",
                                    "/nodes/pve-core/qemu/700/config", "/nodes/pve-core/qemu/704/config", "/nodes/pve-core/qemu/706/config",
                                    "/nodes/pve-core/lxc/705/config", "/nodes/pve-core/qemu/700/status/current",
                                    "/nodes/pve-core/qemu/704/status/current", "/nodes/pve-core/qemu/706/status/current",
                                    "/nodes/pve-core/lxc/705/status/current"}, (
        "GET only; a guest's configuration and status only when it is excluded; nothing that needs Sys.Audit on /")
    makefile = (ROOT / "Makefile").read_text()
    plan_target = makefile.split("\nci-runner-pool-plan:")[1].split("\n\n")[0]
    assert "scripts/ci-runner-pool-preflight.py --plan-json" in plan_target and "ci-runner-pool.refused.tfplan" in plan_target
    assert plan_target.index("ci-runner-pool-preflight.py") < plan_target.index("shasum -a 256"), "no checksum for a refused plan"


def egress_filter(play):
    """The job containers' egress rule (ADR-025, an open operator decision): off by default, rendered as the runner's
    own table that drops forwarded traffic from the Podman bridges to the LAN except DNS and the edge's 443."""
    variables = play["vars"]
    assert variables["ci_runner_egress_filter"] is False, "the operator's decision, not ours"
    env = Environment(trim_blocks=True)
    table = env.from_string(variables["ci_runner_egress_table"]).render(**variables)
    lines = [line.strip() for line in table.splitlines() if line.strip() and not line.strip().startswith("#")]
    assert lines[:3] == ["table inet ci_runner_egress", "delete table inet ci_runner_egress", "table inet ci_runner_egress {"]
    assert "type filter hook forward priority -10; policy accept;" in lines
    rules = [line for line in lines if line.startswith("iifname")]
    assert rules == ['iifname "podman*" ip daddr 192.168.0.20 udp dport 53 accept',
                     'iifname "podman*" ip daddr 192.168.0.20 tcp dport 53 accept',
                     'iifname "podman*" ip daddr 192.168.0.21 tcp dport 443 accept',
                     'iifname "podman*" ip daddr 192.168.0.0/24 drop'], rules
    assert "flush" not in table and "hook input" not in table, "the runner's own cache server (input) is untouched"
    # Pool hosts only (review 078b, finding 2); the "off" branch is the exact complement.
    assert variables["ci_runner_pool_hosts"] == ["ci-runner-02"]
    assert variables["ci_runner_egress_filtered"] == "{{ ci_runner_egress_filter | bool and inventory_hostname in ci_runner_pool_hosts }}"
    tasks = {t["name"]: t for t in play["tasks"]}
    install = tasks["Filter the job containers' traffic to the LAN (ci_runner_egress_filter, pool hosts only)"]
    assert install["when"] == "ci_runner_egress_filtered | bool" and install["ansible.builtin.copy"]["validate"] == "/usr/sbin/nft -c -f %s"
    # Loaded on every run with the filter on, so a table missing from the live ruleset comes back (finding 5c).
    load = tasks["Load the egress table (ci_runner_egress_filter on a pool host)"]
    assert load["when"] == "ci_runner_egress_filtered | bool" and "notify" not in install
    assert load["ansible.builtin.command"]["argv"] == ["nft", "-f", "/etc/nftables.d/ci-runner-egress.nft"]
    assert tasks["No egress table when the filter is off or the host is not a pool host"]["when"] == "not ci_runner_egress_filtered | bool"
    remove = tasks["Remove the loaded egress table when the filter is off"]
    assert remove["when"] == "not ci_runner_egress_filtered | bool"
    assert remove["ansible.builtin.command"]["argv"] == ["nft", "delete", "table", "inet", "ci_runner_egress"]
    assert "Load the egress table" not in [h["name"] for h in play["handlers"]]
    nft_check(table)


def nft_check(table):
    """`nft -c` on the rendered table where the tool exists. Without CAP_NET_ADMIN nft still parses the file and
    reports syntax errors before it fails to open its netlink cache; that partial check is reported as such."""
    nft = shutil.which("nft") or ("/usr/sbin/nft" if Path("/usr/sbin/nft").exists() else None)
    if not nft:
        print("SKIP: nft -c on the egress table (nft not installed)")
        return
    with tempfile.NamedTemporaryFile("w", suffix=".nft", dir=ROOT / "tmp") as handle:
        handle.write(table)
        handle.flush()
        result = subprocess.run([nft, "-c", "-f", handle.name], capture_output=True, text=True)
    if result.returncode == 0:
        print("PASS: nft -c accepts the egress table")
        return
    errors = [line for line in result.stderr.splitlines() if "Error:" in line]
    assert errors and all("cache initialization failed: Operation not permitted" in line for line in errors), result.stderr
    print("PASS (partial): nft -c parsed the egress table without a syntax error; its netlink check was skipped (no CAP_NET_ADMIN)")


def restart_selection():
    """The role restarts only what changed (review round 2, F) and remembers a pending restart across a failed run
    (review 078b, finding 1): a marker per instance is written before the services are touched and removed only after
    the restart. The role's own tasks run in Ansible against a temporary marker directory; the systemd tasks are
    replaced by their registered results."""
    role_tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    tasks = {t["name"]: t for t in role_tasks}
    order = [t["name"] for t in role_tasks]
    notified = {t.get("notify") for t in tasks.values()} - {None}
    assert notified == {"Restart Podman socket"}, notified
    assert [h["name"] for h in yaml.safe_load((ROLE / "handlers/main.yml").read_text())] == ["Restart Podman socket"]
    # Finding 1a: a disabled instance's registration is removed right after the service task, before any restart.
    sequence = ["Select the runner instances whose configuration changed",
                "Mark the runner instances whose configuration changed for a restart",
                "Enable and set runner services to the requested state",
                "Remove the configuration of disabled runner instances",
                "Remove the restart markers of disabled runner instances",
                "Find the runner instances marked for a restart",
                "Select the runner instances to restart",
                "Restart the runner instances whose configuration changed",
                "Clear the restart markers once the instances run the current configuration"]
    assert order[order.index(sequence[0]):order.index(sequence[-1]) + 1] == sequence, order
    mark = dict(tasks[sequence[1]])
    mark["ansible.builtin.copy"] = {k: v for k, v in mark["ansible.builtin.copy"].items() if k not in ("owner", "group")}
    main_, publish = {"name": "main"}, {"name": "publish", "enabled": True}
    off = {"name": "publish", "enabled": False}

    def run(instances, config=(), unit=(), binary=False, active=("main",), flipped=(), fails=False, expected=None):
        return {"instances": instances, "config": set(config), "unit": set(unit), "binary": binary,
                "active": set(active), "flipped": set(flipped), "fails": fails, "expected": expected}

    scenarios = (
        ("publication turned on: only publish starts, nothing restarts",
         [run([main_, publish], config={"publish"}, unit={"publish"}, expected=[])]),
        ("publication turned off: main untouched", [run([main_, off], active=("main", "publish"), expected=[])]),
        ("main's configuration changed", [run([main_, off], config={"main"}, expected=["main"])]),
        ("publish's unit changed while it runs",
         [run([main_, publish], unit={"publish"}, active=("main", "publish"), expected=["publish"])]),
        ("new binary: every running instance", [run([main_, publish], binary=True, active=("main", "publish"),
                                                    expected=["main", "publish"])]),
        ("new binary, publish off", [run([main_, off], binary=True, expected=["main"])]),
        ("enabled flipped while running and the configuration changed",
         [run([main_, off], config={"main"}, flipped={"main"}, expected=["main"])]),
        ("changed earlier, unchanged now: the failed run's restart happens on the next run",
         [run([main_, off], config={"main"}, fails=True), run([main_, off], expected=["main"]),
          run([main_, off], expected=[])]),
    )
    with tempfile.TemporaryDirectory(dir=ROOT / "tmp") as directory:
        plays, checks = [], []
        for number, (label, runs) in enumerate(scenarios):
            markers = Path(directory) / f"markers-{number}"
            markers.mkdir()
            for attempt, case in enumerate(runs):
                names = [i["name"] for i in case["instances"]]
                enabled = [i["name"] for i in case["instances"] if i.get("enabled", True)]
                capture = f"{directory}/{number}-{attempt}.json"
                steps = [tasks[sequence[0]], mark]
                if not case["fails"]:
                    steps += [tasks[sequence[5]], tasks[sequence[6]],
                              {"ansible.builtin.copy": {"dest": capture, "content": "{{ forgejo_runner_restart_names | to_json }}"}},
                              tasks[sequence[8]]]
                    checks.append((f"{label} (run {attempt + 1})", capture, case["expected"]))
                plays.append({"hosts": "localhost", "connection": "local", "gather_facts": False, "vars": {
                    "forgejo_runner_selected_instances": case["instances"], "forgejo_runner_service_state": "started",
                    "forgejo_runner_restart_marker_dir": str(markers),
                    "forgejo_runner_registry_auth_result": {"changed": False},
                    "forgejo_runner_binary_result": {"changed": case["binary"]},
                    "forgejo_runner_config_results": {"results": [
                        {"changed": n in case["config"], "instance": {"name": n}} for n in enabled]},
                    "forgejo_runner_unit_results": {"results": [
                        {"changed": n in case["unit"], "instance": {"name": n}} for n in names]},
                    # status is what systemctl show reported before the task changed anything
                    "forgejo_runner_service_results": {"results": [
                        {"changed": (n in case["flipped"]) or (n in enabled) != (n in case["active"]), "item": {"name": n},
                         "status": {"ActiveState": "active" if n in case["active"] else "inactive"}} for n in names]}},
                    "tasks": steps})
        path = Path(directory) / "play.yml"
        path.write_text(yaml.safe_dump(plays, sort_keys=False))
        result = subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "-i", "localhost,", str(path)], cwd=ROOT,
                                text=True, capture_output=True,
                                env={**os.environ, "ANSIBLE_LOCAL_TEMP": directory, "ANSIBLE_PYTHON_INTERPRETER": sys.executable})
        assert result.returncode == 0, result.stdout[-3000:]
        for label, capture, expected in checks:
            got = json.loads(Path(capture).read_text())
            assert got == expected, f"{label}: restarts {got}, expected {expected}"


def homepage_card():
    """The operational card: its status line counts the runner VMs that report (scraped by the observability VM)."""
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("homelab_metrics", ROOT / "services/homepage/metrics/server.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    check = json.loads((ROOT / "services/homepage/metrics/sources.json").read_text())["services"]["runners"]
    play = yaml.safe_load(PLAYBOOK.read_text())[0]
    hosts = {h for c in play["vars"]["ci_runner_connections"].values() for h in c["hosts"]}
    # A runner the playbook names but nothing has deployed yet is not watched (tests/service-integration.py PENDING,
    # TASK-133): the card lists every other runner, and the change that deploys one adds it in both places.
    spec = importlib.util.spec_from_file_location("service_integration", ROOT / "tests/service-integration.py")
    integration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(integration)
    deployed = hosts - set(integration.PENDING)
    assert check["kind"] == "hosts" and set(check["instances"]) == deployed, "the card lists every deployed runner of the playbook"
    assert deployed, "no runner left on the card"
    check = {**check, "instances": sorted(hosts)}  # the state function, with both runners whatever is deployed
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
    clean = {k: v for k, v in os.environ.items() if k not in ALL}
    for target, approval, secret in (("ci-runner-configure", "CI_RUNNER_CONFIGURE_APPROVED", "OSS_ARCHIVE_CONNECTION_UUID"),
                                     ("ci-runner-pool-configure", "CI_RUNNER_POOL_CONFIGURE_APPROVED", "CI_RUNNER_02_HOMELAB_IAC_CONNECTION_UUID")):
        refused = subprocess.run(["make", target], cwd=ROOT, capture_output=True, text=True, env=clean)
        assert refused.returncode != 0 and approval in refused.stderr, target
        partial = {**clean, **synthetic(REGISTRY)}
        refused = subprocess.run(["make", target, f"{approval}=yes"], cwd=ROOT, capture_output=True, text=True, env=partial)
        assert refused.returncode != 0 and "Set " in refused.stderr, (target, refused.stderr)
        everything_but = {**clean, **{k: v for k, v in synthetic(ALL).items() if k != secret}}
        refused = subprocess.run(["make", target, f"{approval}=yes"], cwd=ROOT, capture_output=True, text=True, env=everything_but)
        assert refused.returncode != 0 and secret in refused.stderr, (target, refused.stderr)
    # Publication: its registration is required only when it is turned on; anything but enabled|disabled is refused.
    no_publish = {**clean, **{k: v for k, v in synthetic(ALL).items() if k not in PUBLISH}}
    # With the interim placement (the default) publication is refused outright: public registrations are on the runner.
    refused = subprocess.run(["make", "ci-runner-configure", "CI_RUNNER_CONFIGURE_APPROVED=yes", "CI_RUNNER_PUBLISH=enabled"],
                             cwd=ROOT, capture_output=True, text=True, env=no_publish)
    assert refused.returncode != 0 and "No publication beside the public registrations" in refused.stderr, refused.stderr
    refused = subprocess.run(["make", "ci-runner-configure", "CI_RUNNER_CONFIGURE_APPROVED=yes", "CI_RUNNER_PUBLISH=enabled", "CI_RUNNER_INTERIM=no"],
                             cwd=ROOT, capture_output=True, text=True, env=no_publish)
    assert refused.returncode != 0 and "PUBLISH_HOMELAB_IAC_CONNECTION_UUID" in refused.stderr and "/forgejo-runner/publish" in refused.stderr, refused.stderr
    refused = subprocess.run(["make", "ci-runner-configure", "CI_RUNNER_CONFIGURE_APPROVED=yes", "CI_RUNNER_PUBLISH=yes"],
                             cwd=ROOT, capture_output=True, text=True, env=no_publish)
    assert refused.returncode != 0 and "CI_RUNNER_PUBLISH is enabled or disabled" in refused.stderr, refused.stderr
    refused = subprocess.run(["make", "ci-base-digest"], cwd=ROOT, capture_output=True, text=True, env=clean)
    assert refused.returncode != 0 and "CI_BASE_VERSION" in refused.stderr, refused.stderr
    # A misspelt pass-through is refused before anything runs (the Makefile's *_ARGS guard).
    refused = subprocess.run(["make", "ci-runner-configure", "CI_RUNNER_ARGS=--check"], cwd=ROOT, capture_output=True, text=True, env=clean)
    assert refused.returncode != 0 and "read by no target" in refused.stderr, refused.stderr
    for target, variable in (("ci-runner-plan", "CI_RUNNER_ALLOCATION_REVIEWED"), ("ci-runner-apply", "CI_RUNNER_APPLY_APPROVED"),
                             ("ci-runner-pool-plan", "CI_RUNNER_POOL_ALLOCATION_REVIEWED"), ("ci-runner-pool-apply", "CI_RUNNER_POOL_APPLY_APPROVED"),
                             ("ci-runner-pool-preflight", "CI_RUNNER_POOL_RUNNER")):
        result = subprocess.run(["make", target], cwd=ROOT, capture_output=True, text=True, env=clean)
        assert result.returncode != 0 and variable in result.stderr, target
    result = subprocess.run(["make", "ci-runner-pool-apply", "CI_RUNNER_POOL_APPLY_APPROVED=yes"], cwd=ROOT, capture_output=True, text=True, env=clean)
    assert result.returncode != 0 and "CI_RUNNER_POOL_PLAN_SHA256" in result.stderr
    for args in (["ci-runner-pool-plan", "CI_RUNNER_POOL_ALLOCATION_REVIEWED=yes"], ["ci-runner-pool-preflight", "CI_RUNNER_POOL_RUNNER=pve-lab:304:5120"]):
        result = subprocess.run(["make", *args], cwd=ROOT, capture_output=True, text=True, env=clean)
        assert result.returncode != 0 and "MGMT_INPUT_SOURCE" in result.stderr, args


def role_defaults_unchanged():
    """Other users of the role (CT301's migration play) render as before: one slot, three hours, no shutdown wait,
    no cache section, no OOM adjustment, every instance enabled."""
    env = Environment(keep_trailing_newline=True)
    env.filters["to_json"] = json.dumps
    env.filters["dict2items"] = lambda d: [{"key": k, "value": v} for k, v in d.items()]
    env.filters["bool"] = bool
    source = (ROLE / "templates/config.yml.j2").read_text()
    default = yaml.safe_load(env.from_string(source).render(
        forgejo_runner_container_network="", forgejo_runner_container_privileged=False,
        runner_instance={"name": "main", "container_options": "", "valid_volumes": [], "connections": {}}, forgejo_runner_connection_tokens={}))
    assert default["runner"]["capacity"] == 1 and default["runner"]["timeout"] == "3h" and "shutdown_timeout" not in default["runner"]
    assert "cache" not in default
    unit = env.from_string((ROLE / "templates/forgejo-runner.service.j2").read_text()).render(
        forgejo_runner_registry_auth_required=False, forgejo_runner_binary="/usr/local/bin/forgejo-runner", forgejo_runner_home="/var/lib/forgejo-runner",
        runner_instance={"name": "main", "user": "runner", "group": "runner", "supplementary_groups": ["podman"], "podman_socket": "unix:///run/podman/podman.sock",
                         "working_directory": "/var/lib/forgejo-runner", "config_file": "/etc/forgejo-runner/config.yml"})
    assert "TimeoutStopSec" not in unit and "OOMScoreAdjust" not in unit and 'Environment="HOME=/var/lib/forgejo-runner"' in unit
    tasks = (ROLE / "tasks/main.yml").read_text()
    assert "item.enabled | default(true) | bool" in tasks and "item.state | default(forgejo_runner_service_state)" in tasks


def static_refusals(play, text):
    """static_checks refuses a play-level or task-level module_defaults or environment (they could add a credential
    or a proxy to the anonymous visibility read)."""
    for keyword in ("module_defaults", "environment"):
        for where in ("play", "task"):
            bad = copy.deepcopy(play)
            target = bad if where == "play" else bad["pre_tasks"][0]
            target[keyword] = {"ansible.builtin.uri": {"url_password": "x"}} if keyword == "module_defaults" else {"NETRC": "/x"}
            try:
                static_checks(bad, text)
            except AssertionError:
                print(f"PASS: refused, a {where}-level {keyword}")
                continue
            raise AssertionError(f"a {where}-level {keyword} passed the static checks")


def main():
    text = PLAYBOOK.read_text()
    (play,) = yaml.safe_load(text)
    static_checks(play, text)
    static_refusals(play, text)
    capacity_formula(play)
    role_defaults_unchanged()
    homepage_card()
    (ROOT / "tmp").mkdir(exist_ok=True)
    preflight_checks()
    make_guards()
    egress_filter(play)
    restart_selection()
    executed_checks(play)
    print("PASS: trusted placement (public registrations on the pool, publication on ci-runner-01 only, "
          "off by default, its label never a validation label, no publication credential in a runner configuration), label images by digest, ci-base from checked downloads "
          "under a new version, registrations from the environment only, no infrastructure credential, validation label beside "
          "the old ones, the socket only on the publication process, capacity from size, job limits in one slice, "
          "clean-up keeps job images and work caches, trusted base images pinned, monitoring by scrape, memory "
          "preflight, Make guards, Homepage card")


if __name__ == "__main__":
    main()
