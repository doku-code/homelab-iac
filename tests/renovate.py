#!/usr/bin/env python3
"""Renovate on k3s (TASK-054): render services/renovate and check the CronJob (one run at a time, no retry, no
Kubernetes credentials, image pinned by digest), the global configuration (Forgejo, explicit repositories,
onboarding through the shared preset, nothing executed, only Forgejo named as internal host, no secret value),
the Argo CD application, the Make guards, and homelab-iac's own renovate.json (OpenTofu registry for the
OpenTofu roots, legacy Terraform roots disabled, annotated Ansible pins that the regex manager reads).
Nothing anywhere may turn on automerge.

Needs `kubectl` (for kustomize); `node`, when present, also evaluates config.js. No cluster or network access.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "services/renovate"
REPOSITORIES = ["Homelab/homelab-iac", "doku-automation/doku-secrets-sdk", "doku-automation/doku-netbox-sdk",
                "doku-platform/renovate-config"]
# Pinned to a tag: a commit to the presets repository cannot change every repository at once (review-054).
PRESET = "local>doku-platform/renovate-config#v1.3.0"
FORGEJO = "git.doku-lab.net"


def render():
    return [d for d in yaml.safe_load_all(subprocess.check_output(["kubectl", "kustomize", str(DIR)], text=True)) if d]


def automerge_free(value, where):
    """No key named like automerge may be true, at any depth."""
    if isinstance(value, dict):
        for key, item in value.items():
            assert not ("automerge" in key.lower() and item not in (False, None)), f"{where}: {key} = {item}"
            automerge_free(item, where)
    elif isinstance(value, list):
        for item in value:
            automerge_free(item, where)


def cronjob():
    objects = render()
    assert sorted(o["kind"] for o in objects) == ["ConfigMap", "CronJob", "Namespace"], [o["kind"] for o in objects]
    assert all(o["metadata"].get("namespace") == "renovate" for o in objects if o["kind"] != "Namespace")
    assert "Secret" not in [o["kind"] for o in objects], "the token Secret is written by make renovate-deploy"
    (job,) = [o for o in objects if o["kind"] == "CronJob"]
    spec = job["spec"]
    assert spec["concurrencyPolicy"] == "Forbid", "never two runs at once"
    assert re.fullmatch(r"\d+ \*/\d+ \* \* \*", spec["schedule"]), spec["schedule"]
    run = spec["jobTemplate"]["spec"]
    assert run["backoffLimit"] == 0 and run["activeDeadlineSeconds"] == 3600, "one attempt, at most an hour"
    pod = run["template"]["spec"]
    assert pod["restartPolicy"] == "Never"
    assert pod["automountServiceAccountToken"] is False, "Renovate needs no Kubernetes API"
    assert "serviceAccountName" not in pod and "hostNetwork" not in pod
    assert pod["securityContext"]["runAsNonRoot"] is True and pod["securityContext"]["runAsUser"] != 0
    # Renovate is the init container; the container versions runs only after it exited 0 (TASK-131).
    (container,) = pod["initContainers"]
    assert container["name"] == "renovate" and "restartPolicy" not in container, "a plain init container, not a sidecar"
    assert re.fullmatch(r"ghcr\.io/renovatebot/renovate:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}", container["image"]), \
        "the image is pinned by version and digest"
    security = container["securityContext"]
    assert security["allowPrivilegeEscalation"] is False and security["capabilities"] == {"drop": ["ALL"]}
    assert not security.get("privileged")
    resources = container["resources"]
    assert resources["requests"]["cpu"] and resources["requests"]["memory"] and resources["limits"]["memory"]
    # Placement (2026-12-08): the request is what a run takes (the scheduler counts it), and the pod never shares a
    # node with OpenProject's web pod, by a required rule whose selector names that pod in its own namespace.
    mebibytes = {"Mi": 1, "Gi": 1024}
    request, limit = (int(v[:-2]) * mebibytes[v[-2:]] for v in (resources["requests"]["memory"], resources["limits"]["memory"]))
    assert 1280 <= request == limit, "the memory request covers a real run and is its ceiling: killed alone, never the node"
    (term,) = pod["affinity"]["podAntiAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"]
    assert term["topologyKey"] == "kubernetes.io/hostname" and term["namespaces"] == ["openproject"], term
    assert term["labelSelector"] == {"matchLabels": {"app.kubernetes.io/name": "openproject",
                                                      "app.kubernetes.io/component": "web"}}, term
    assert "preferredDuringSchedulingIgnoredDuringExecution" not in pod["affinity"]["podAntiAffinity"], "required, not preferred"
    env = {e["name"]: e["value"] for e in container["env"]}
    assert env["LOG_FORMAT"] == "json"
    assert container["envFrom"] == [{"secretRef": {"name": "renovate-token"}}], "the token comes only from the Secret"
    assert not any("TOKEN" in name or "PASSWORD" in name for name in env), "no credential as a plain value"
    mounts = {m["name"]: m["mountPath"] for m in container["volumeMounts"]}
    volumes = {v["name"]: v for v in pod["volumes"]}
    assert set(mounts) == set(volumes) == {"config", "work", "report"}
    assert volumes["config"]["configMap"]["name"] == "renovate-config"
    assert env["RENOVATE_CONFIG_FILE"] == f"{mounts['config']}/config.js"
    assert "emptyDir" in volumes["work"], "the cache lives with the pod; no host path, no Docker socket"
    assert not any("hostPath" in v or "persistentVolumeClaim" in v for v in volumes.values())
    (versions,) = pod["containers"]
    assert versions["name"] == "versions" and versions["command"] == ["python", "-B", f"{mounts['config']}/versions.py"]
    assert re.fullmatch(r"docker\.io/library/python:[0-9.]+-alpine[0-9.]+@sha256:[0-9a-f]{64}", versions["image"])
    assert "env" not in versions and "envFrom" not in versions, "no token, no environment: it reads two files and pushes"
    assert not set(versions) & {"serviceAccountName", "volumeDevices", "ports"} and pod["automountServiceAccountToken"] is False
    own = versions["securityContext"]
    assert own["allowPrivilegeEscalation"] is False and own["readOnlyRootFilesystem"] is True and own["capabilities"] == {"drop": ["ALL"]}
    # The report alone is shared (TASK-131 review): Renovate's base directory (clones, cache) never reaches versions.
    assert {m["name"]: (m["mountPath"], m.get("readOnly")) for m in versions["volumeMounts"]} == {
        "config": (mounts["config"], True), "report": (mounts["report"], True)}, "reads the report, writes nothing"
    assert env["RENOVATE_BASE_DIR"].startswith(mounts["work"]) and not mounts["report"].startswith(mounts["work"])
    assert volumes["report"] == {"name": "report", "emptyDir": {"sizeLimit": "64Mi"}}
    assert f"reportPath: '{mounts['report']}/report.json'," in (DIR / "config.js").read_text()
    assert versions["resources"]["limits"]["memory"]
    (config,) = [o for o in objects if o["kind"] == "ConfigMap"]
    assert config["metadata"]["name"] == "renovate-config" and set(config["data"]) == {"config.js", "versions.py", "components.json"}
    for name in config["data"]:
        assert config["data"][name] == (DIR / name).read_text()
    automerge_free(objects, "services/renovate")
    return mounts["work"]


def evaluated_config():
    """config.js as Renovate reads it, when node is available (synthetic token)."""
    if not shutil.which("node"):
        return None
    script = "process.stdout.write(JSON.stringify(require(process.argv[1])))"
    out = subprocess.check_output(["node", "-e", script, str(DIR / "config.js")], text=True,
                                  env={**os.environ, "RENOVATE_TOKEN": "synthetic-test-token"})
    return json.loads(out)


def global_config(work):
    text = (DIR / "config.js").read_text()
    # No secret value: the token is read from the environment only.
    assert text.count("process.env.") == 1 and "process.env.RENOVATE_TOKEN" in text
    assert not re.search(r"\b[0-9a-f]{40}\b", text) and "password: '" not in text and "token: '" not in text
    assert "automerge" not in text.lower()
    assert "platform: 'forgejo'" in text and "endpoint: `https://${forgejo}/api/v1/`" in text
    assert f"const forgejo = '{FORGEJO}';" in text
    config = evaluated_config()
    if config is None:  # without node: the literal parts that matter
        listed = re.search(r"repositories: \[(.*?)\]", text, re.S).group(1)
        assert re.findall(r"'([^']+)'", listed) == REPOSITORIES
        for literal in ("autodiscover: false", "onboarding: true", "requireConfig: 'required'", "allowedCommands: []",
                        "repositoryCache: 'enabled'", f"extends: ['{PRESET}']"):
            assert literal in text, literal
        print("note: node not found, config.js checked textually")
        return
    assert config["platform"] == "forgejo" and config["endpoint"] == f"https://{FORGEJO}/api/v1/"
    assert config["autodiscover"] is False and config["repositories"] == REPOSITORIES, "explicit onboarding only"
    assert config["onboarding"] is True and config["requireConfig"] == "required"
    assert config["onboardingConfig"]["extends"] == [PRESET]
    assert config["allowedCommands"] == [], "nothing from a repository is executed"
    assert config["repositoryCache"] == "enabled" and config["cacheDir"].startswith(work + "/")
    assert re.fullmatch(r"doku-renovate <[^<>\s]+@[^<>\s]+>", config["gitAuthor"])
    rules = config["hostRules"]
    assert {r["hostType"] for r in rules} == {"forgejo", "pypi", "docker"}
    for rule in rules:
        assert FORGEJO in rule["matchHost"] and rule["allowInternal"] is True, "Forgejo is the only internal host"
        assert "synthetic-test-token" in (rule.get("token"), rule.get("password")), rule["hostType"]
    automerge_free(config, "config.js")


def application():
    (app,) = [d for d in yaml.safe_load_all((ROOT / "services/argocd/apps/renovate.yaml").read_text()) if d]
    spec = app["spec"]
    assert spec["project"] == "platform" and spec["destination"]["namespace"] == "renovate"
    assert [s["path"] for s in spec["sources"]] == ["services/renovate"]
    assert spec["syncPolicy"]["automated"] == {"prune": False, "selfHeal": True}
    projects = {d["metadata"]["name"]: d for d in yaml.safe_load_all((ROOT / "services/argocd/access.yaml").read_text())
                if d and d["kind"] == "AppProject"}
    assert {"server": "https://kubernetes.default.svc", "namespace": "renovate"} in projects["platform"]["spec"]["destinations"]


def make_guards():
    make = (ROOT / "Makefile").read_text()
    env = {k: v for k, v in os.environ.items() if not k.startswith("RENOVATE_")}
    for target, guard in (("renovate-secret", "RENOVATE_SECRET_APPROVED"), ("renovate-deploy", "RENOVATE_DEPLOY_APPROVED")):
        recipe = re.search(rf"^{target}:.*?(?=^\S)", make, re.M | re.S).group(0)
        assert recipe.split("\n")[1].startswith(f'\t@test "$({guard})" = yes'), f"{target}: the guard comes first"
        refused = subprocess.run(["make", "-C", str(ROOT), target], capture_output=True, text=True, env=env)
        assert refused.returncode != 0 and "Approve" in refused.stderr + refused.stdout, target
    secret = re.search(r"^renovate-secret:.*?(?=^\S)", make, re.M | re.S).group(0)
    assert "scripts/secrets.py run /renovate --" in secret and "--dry-run=client -o yaml" in secret
    assert not re.search(r"echo[^;|]*\$\$\{?(RENOVATE_TOKEN|GITHUB_COM_TOKEN)", secret), "the token is never printed"
    assert "renovate-secret RENOVATE_SECRET_APPROVED=yes" in make


def lock_registries():
    tofu, legacy = [], []
    for lock in sorted([*ROOT.glob("terraform/stacks/*/.terraform.lock.hcl"), *ROOT.glob("terraform/examples/*/.terraform.lock.hcl")]):
        root = lock.parent.relative_to(ROOT).as_posix() + "/**"
        text = lock.read_text()
        assert ("registry.opentofu.org" in text) != ("registry.terraform.io" in text), f"{root}: one registry per root"
        (tofu if "registry.opentofu.org" in text else legacy).append(root)
    return tofu, legacy


def js_to_python_regex(pattern):
    return re.sub(r"\(\?<([a-zA-Z]+)>", r"(?P<\1>", pattern)


def repository_config():
    config = json.loads((ROOT / "renovate.json").read_text())
    assert config["extends"] == [PRESET], "the shared presets, nothing else"
    automerge_free(config, "renovate.json")
    # Argo CD applications: the pattern covers every file of services/argocd/apps.
    (pattern,) = config["argocd"]["managerFilePatterns"]
    apps = re.compile(pattern.strip("/"))
    assert all(apps.search(p.relative_to(ROOT).as_posix()) for p in (ROOT / "services/argocd/apps").glob("*.yaml"))

    # Plain manifests (the Renovate image itself among them): kubernetes manager, not the files of other managers.
    (pattern,) = config["kubernetes"]["managerFilePatterns"]
    manifests = re.compile(pattern.strip("/"))
    assert manifests.search("services/renovate/cronjob.yaml") and manifests.search("services/homepage/deployment.yaml")
    assert not manifests.search("services/example/compose.yml"), "Compose files belong to docker-compose"
    (owned,) = [r for r in config["packageRules"] if r.get("matchManagers") == ["kubernetes"]]
    assert owned["enabled"] is False and set(owned["matchFileNames"]) == {"services/argocd/apps/**", "**/values.yaml"}, \
        "Argo CD applications and Helm values belong to the argocd and helm-values managers"

    rules = config["packageRules"]
    tofu, legacy = lock_registries()
    (registry,) = [r for r in rules if r.get("registryUrls")]
    assert registry["registryUrls"] == ["https://registry.opentofu.org"]
    assert registry["matchDatasources"] == ["terraform-provider", "terraform-module"]
    assert sorted(registry["matchFileNames"]) == sorted(tofu), "every OpenTofu root, no legacy root, not the shared module"
    disabled = [r for r in rules if r.get("enabled") is False]
    (legacy_rule,) = [r for r in disabled if r.get("matchFileNames") and r["matchFileNames"][0].startswith("terraform/stacks/")
                      and not r.get("matchPackageNames")]
    assert sorted(legacy_rule["matchFileNames"]) == sorted(legacy), "every legacy Terraform root is left alone"
    # The shared module pins the provider exactly and is used by legacy roots too: Renovate leaves it, and the
    # provider of every OpenTofu root that uses it (it moves with the module, TASK-057).
    # The vendored agent harness changes in its own upstream repository only (pull request 4 of 2026-12-07 pinned
    # its PyYAML and pytest here): no manager touches it.
    (harness,) = [r for r in disabled if r.get("matchFileNames") == ["tools/agent-harness/**"]]
    assert set(harness) == {"description", "matchFileNames", "enabled"}, "every manager and every package"
    assert (ROOT / "tools/agent-harness/pyproject.toml").is_file()
    (module,) = [r for r in disabled if r.get("matchFileNames") == ["terraform/modules/**"]]
    assert rules.index(module) > rules.index(registry), "the module rule wins over the registry rule"
    # The local copy or the released doku-tofu-modules, a VM or a container module (all pin bpg/proxmox exactly).
    uses_module = re.compile(r'^\s*source\s*=\s*"(?:[./]*modules/headless-vm"|git::https://[^"]*/doku-tofu-modules\.git//modules/'
                             r'(?:headless-vm|lxc-container))',
                             re.M)
    consumers = sorted(root for root in tofu
                       if any(uses_module.search(tf.read_text()) for tf in (ROOT / root[:-3]).glob("*.tf")))
    (held,) = [r for r in disabled if r.get("matchPackageNames") == ["bpg/proxmox"]]
    assert sorted(held["matchFileNames"]) == consumers and consumers, "every OpenTofu root using the shared module"
    (group,) = [r for r in rules if r.get("groupName") == "bpg/proxmox provider"]
    assert rules.index(held) > rules.index(group) and "terraform/modules/**" not in group["matchFileNames"]
    assert any(r.get("matchDepTypes") == ["required_version"] for r in disabled), "engine ranges are not Terraform releases"
    (infisical,) = [r for r in disabled if r.get("matchPackageNames") and not r.get("matchFileNames")]
    names = re.compile(infisical["matchPackageNames"][0].strip("/"))
    assert names.search("infisicalsdk") and names.search("infisical.vault") and not names.search("ansible.posix")
    assert rules.index(legacy_rule) > rules.index(registry), "the legacy rule wins over the registry rule"
    # Compose files of deleted guests (TASK-130): no update for what nothing deploys. The deployers are found as they
    # are written: any playbook or role that names the service's directory (a directory copy, a `{{ item }}` loop, the
    # file itself), and any Makefile or *.mk recipe line that names the Compose file. A Compose file is in the rule
    # exactly when every playbook that deploys it targets a host group of a deleted guest and no recipe uses it.
    gones = [r for r in disabled if r.get("description", "").startswith("Compose files of deleted guests")]
    # The host groups of the guests deleted from the old host on 2026-11-21 (monitoring VM 208, Windmill CT210; the
    # handoff records it). A fact of this test, not read from the handoff's prose.
    deleted_groups = {"monitoring", "windmill"}
    assert hosts_of({"hosts": ["monitoring", "windmill"]}) == deleted_groups == hosts_of({"hosts": "monitoring:windmill"})

    def undeployed_compose(root):
        recipes = [line for path in [root / "Makefile", *sorted(root.glob("services/*/*.mk"))] if path.exists()
                   for line in path.read_text().splitlines() if not line.lstrip().startswith("#")]
        found = []
        for compose in sorted(root.glob("services/*/compose.yml")):
            relative, directory = compose.relative_to(root).as_posix(), f"services/{compose.parent.name}/"
            playbooks = [p for p in sorted(root.glob("ansible/**/*.yml")) if directory in p.read_text()]
            groups = set()
            for playbook in playbooks:
                plays = yaml.safe_load(playbook.read_text())
                assert isinstance(plays, list) and all("hosts" in play for play in plays), \
                    f"{playbook.relative_to(root)} names {directory} and is not a playbook: follow it to its playbook"
                groups |= {group for play in plays for group in hosts_of(play)}
            if not any(relative in line for line in recipes) and groups <= deleted_groups:
                found.append(relative)
        return found

    # canary (#826 review): with no such file left in the repository, the detection must still find one in a fixture,
    # so a detection that finds nothing cannot pass silently; a Compose file with a live deployer is not found
    with tempfile.TemporaryDirectory(prefix="renovate-test-") as directory:
        fixture = Path(directory)
        for name, group in (("gone", "monitoring"), ("live", "k3s_cluster")):
            (fixture / "services" / name).mkdir(parents=True)
            (fixture / "services" / name / "compose.yml").write_text("services: {}\n")
            (fixture / "ansible/playbooks").mkdir(parents=True, exist_ok=True)
            (fixture / "ansible/playbooks" / f"deploy-{name}.yml").write_text(
                f"- hosts: {group}\n  tasks:\n    - copy: {{src: services/{name}/, dest: /opt/{name}/}}\n")
        (fixture / "services/recipe").mkdir()
        (fixture / "services/recipe/compose.yml").write_text("services: {}\n")
        (fixture / "Makefile").write_text("recipe:\n\tdocker compose -f services/recipe/compose.yml up -d\n")
        assert undeployed_compose(fixture) == ["services/gone/compose.yml"], undeployed_compose(fixture)
    undeployed = undeployed_compose(ROOT)
    # services/monitoring (VM 208) was the last such file, retired with its playbooks by #826: the rule exists exactly
    # while a Compose file is left that nothing deploys.
    if undeployed:
        (gone,) = gones
        assert gone["matchFileNames"] == undeployed and set(gone) == {"description", "matchFileNames", "enabled"}, undeployed
    else:
        assert not gones, "a rule for Compose files of deleted guests, but none is left: remove the rule"

    # Ansible pins: every annotation is read by the regex manager, with the variable right below it.
    (manager,) = [m for m in config["customManagers"] if any("ansible" in p for p in m["managerFilePatterns"])]
    files = re.compile("|".join(p.strip("/") for p in manager["managerFilePatterns"]))
    match, make_form, image_form = manager["matchStrings"]
    match = re.compile(js_to_python_regex(match))
    image_form = re.compile(js_to_python_regex(image_form))
    # The image form ends at the end of the value: a tag followed by a digest is not read as a tag (Renovate would
    # write a new tag next to the old digest).
    fixture = "# renovate: datasource=docker\nx_image: \"ghcr.io/o/x:1.2{}\"\n"
    assert image_form.search(fixture.format(""))["currentValue"] == "1.2"
    assert not image_form.search(fixture.format("@sha256:" + "0" * 64)) and not image_form.search(fixture.format("-rc1@x"))
    assert not match.search((ROOT / "Makefile").read_text()) and not re.search(js_to_python_regex(make_form), (ROOT / "ansible/roles/k3s/defaults/main.yml").read_text()), \
        "each form reads its own kind of file only"
    found = {}
    for path in sorted(ROOT.glob("ansible/**/*.yml")):
        relative = path.relative_to(ROOT).as_posix()
        if relative.startswith("ansible/collections/"):
            continue  # installed releases (ignored by Git): their pins are the collection repository's
        text = path.read_text()
        annotations = text.count("# renovate:")
        if not annotations:
            continue
        assert files.search(relative), f"{relative}: annotated but not read by the manager"
        deps = [m.groupdict() for m in match.finditer(text)]
        # A whole image reference (TASK-130): the depName and tag Renovate reads are exactly the value Ansible uses.
        images = list(image_form.finditer(text))
        values = {}

        def collect(node):
            if isinstance(node, dict):
                for item in node.values():
                    collect(item)
            elif isinstance(node, str):
                values[node] = True

        collect(yaml.safe_load(text))
        for image in images:
            assert f"{image['depName']}:{image['currentValue']}" in values, f"{relative}: {image.group(0)!r} is not a whole value"
        deps += [m.groupdict() for m in images]
        assert len(deps) == annotations, f"{relative}: every annotation sits right above its variable"
        for dep in deps:
            assert dep["datasource"] in ("github-releases", "github-tags", "docker", "forgejo-releases", "helm", "node-version"), dep
            found.setdefault(dep["depName"], set()).add(dep["currentValue"])
    for name in ("k3s-io/k3s", "opentofu/opentofu", "traefik/traefik", "ghcr.io/goauthentik/server", "forgejo/runner",
                 # TASK-130: pins no manager read before
                 "cilium", "ghcr.io/kube-vip/kube-vip", "docker.io/vaultwarden/server", "docker.io/phasehq/backend",
                 "docker.io/victoriametrics/victoria-metrics", "docker.io/victoriametrics/vmalert", "docker.io/prom/alertmanager",
                 "docker.io/grafana/loki", "docker.io/grafana/grafana", "AdguardTeam/AdGuardHome", "seerr-team/seerr",
                 "Radarr/Radarr", "Sonarr/Sonarr", "Prowlarr/Prowlarr", "node"):
        assert name in found, f"{name}: pin not annotated"
    assert len(found["k3s-io/k3s"]) == 1, "both k3s pins move together (tests/k3s-cluster.py)"
    assert len(found["forgejo/runner"]) == 1, "the CI and deployment runners move together (tests/deploy-runner.py)"
    (notes,) = [r for r in rules if r.get("matchManagers") == ["custom.regex"]]
    assert notes["pinDigests"] is False, "the annotated pins have no digest"
    assert "no CI" in notes["prBodyNotes"][0] and "-check" in notes["prBodyNotes"][0], "the reviewer runs the offline check"


def wiki_image():
    """The Wiki.js image is a dependency Renovate reads (TASK-128), pinned by tag and digest, and moves in one pull
    request with the chart, at the same version. Renovate's own extraction rules, applied here: its helm-values manager
    (45.14.1, lib/modules/manager/helm-values/extract.ts) reads `repository` with `tag` only, so the digest is read by a
    regex manager, and helm-values is switched off for that file (it would move the tag and leave the digest)."""
    config = json.loads((ROOT / "renovate.json").read_text())
    values_path = "services/wiki/values.yaml"
    values_text = (ROOT / values_path).read_text()
    (manager,) = [m for m in config["customManagers"] if any(re.search(p.strip("/"), values_path) for p in m["managerFilePatterns"])]
    assert manager["datasourceTemplate"] == "docker" and manager["versioningTemplate"] == "docker"
    (pattern,) = manager["matchStrings"]
    pattern = re.compile(js_to_python_regex(pattern))
    (dep,) = [m.groupdict() for m in pattern.finditer(values_text)]
    image = yaml.safe_load(values_text)["image"]
    assert dep == {"depName": "ghcr.io/requarks/wiki", "currentValue": image["tag"], "currentDigest": image["digest"]}, \
        "the image is extractable: repository, tag and digest exactly as the chart reads them"
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", dep["currentDigest"]), "pinned by digest, never an unpinned tag"
    # The chart and the image: the same version (the chart's appVersion is the release, dev/chart/Chart.yaml).
    application = yaml.safe_load((ROOT / "services/argocd/apps/wiki.yaml").read_text())
    chart = application["spec"]["sources"][0]
    assert chart["repoURL"] == "ghcr.io/requarks/charts" and chart["chart"] == "wiki"
    assert chart["targetRevision"] == dep["currentValue"], "chart and image versions drifted apart"
    # What Renovate writes back (autoReplaceStringTemplate) is read again by the same manager, with the new values.
    template = manager["autoReplaceStringTemplate"]
    match = pattern.search(values_text)
    written = (template.replace("{{{depName}}}", dep["depName"]).replace("{{{newValue}}}", "3.8.1")
               .replace("{{{newDigest}}}", "sha256:" + "6" * 64))
    updated = values_text[:match.start()] + written + values_text[match.end():]
    (again,) = [m.groupdict() for m in pattern.finditer(updated)]
    assert again == {"depName": "ghcr.io/requarks/wiki", "currentValue": "3.8.1", "currentDigest": "sha256:" + "6" * 64}
    assert yaml.safe_load(updated)["image"] == {"repository": "ghcr.io/requarks/wiki", "tag": "3.8.1", "digest": "sha256:" + "6" * 64}
    # The helm-values heuristic (`image` with `repository` and `tag`) matches this file: that manager is off for it,
    # and only for it.
    rules = config["packageRules"]
    (off,) = [r for r in rules if r.get("matchManagers") == ["helm-values"]]
    assert off["enabled"] is False and off["matchFileNames"] == [values_path] and set(off) == {"description", "matchManagers", "matchFileNames", "enabled"}
    # One pull request, these two packages only: the chart's package name as the argocd manager writes it
    # (ghcr.io/requarks/charts + "/" + chart) and the image's.
    (group,) = [r for r in rules if r.get("groupName") == "Wiki.js chart and image"]
    assert group["matchPackageNames"] == [f"{chart['repoURL']}/{chart['chart']}", dep["depName"]]
    assert set(group) == {"description", "matchPackageNames", "groupName", "prBodyNotes"}, "a group, nothing switched on or off"
    assert "upgrade section" in group["prBodyNotes"][0]


def makefile_charts():
    """The chart pins of the Makefile (TASK-130) are what the install targets and the offline tests use beside the Argo
    CD applications (tests/argocd.py PINS). Renovate read only the applications, so a chart update left the Makefile
    behind (pull request 6, kube-state-metrics 9.1.0 -> 9.1.1, passes CI: tests/argocd.py is not in validate.yml).
    Every chart pin is now annotated with the chart and repository of its application: the same depName gives the
    same branch, so the two move in one pull request; and their versions are equal here, in CI."""
    config = json.loads((ROOT / "renovate.json").read_text())
    (manager,) = [m for m in config["customManagers"] if "/^Makefile$/" in m["managerFilePatterns"]]
    form = re.compile(js_to_python_regex(manager["matchStrings"][1]))
    makefile = (ROOT / "Makefile").read_text()
    deps = {m["depName"]: m.groupdict() for m in form.finditer(makefile)}
    assert len(deps) == makefile.count("# renovate:"), "every Makefile annotation sits right above its variable"
    pins = re.findall(r"^([A-Z0-9_]+_CHART(?:_VERSION)?) := (\S+)$", makefile, re.M)
    assert {value for _, value in pins} <= {d["currentValue"] for d in deps.values()} and len(pins) == len(deps), \
        "every chart pin of the Makefile is annotated"

    def make_var(name):
        return re.search(rf"^{name} := (\S+)$", makefile, re.M).group(1)

    for dep in deps.values():
        assert dep["datasource"] == "helm" and dep["registryUrl"] in {make_var(v) for v in re.findall(r"^([A-Z0-9_]+_REPO) :=", makefile, re.M)}
    # Where Argo CD runs the chart: an application source, or the helmCharts of a kustomization it applies.
    deployed = {}
    for path in sorted((ROOT / "services/argocd/apps").glob("*.yaml")):
        spec = yaml.safe_load(path.read_text())["spec"]
        for source in spec.get("sources", [spec.get("source")]):
            if source and source.get("chart"):
                deployed[source["chart"]] = (source["repoURL"], source["targetRevision"])
    for path in sorted((ROOT / "services").glob("*/kustomization.yaml")):
        for chart in yaml.safe_load(path.read_text()).get("helmCharts", []):
            deployed[chart["name"]] = (chart["repo"], chart["version"])
    for name, dep in deps.items():
        if name == "argo-cd":
            continue  # installed by `make argocd-deploy`, not by itself: the Makefile is its only pin
        assert deployed.get(name) == (dep["registryUrl"], dep["currentValue"]), f"{name}: Makefile and Argo CD differ: {deployed.get(name)}"


def postgresql_client():
    """The OpenProject seeder's PostgreSQL image (pg_isready only) has the shared cluster's major (TASK-130): Renovate
    proposed 19 while the cluster runs 18. Majors of that image are off; the tag's major is the cluster's."""
    config = json.loads((ROOT / "renovate.json").read_text())
    (rule,) = [r for r in config["packageRules"] if r.get("matchPackageNames") == ["docker.io/postgres"]]
    assert rule == {**rule, "matchFileNames": ["services/openproject/values.yaml"], "matchUpdateTypes": ["major"], "enabled": False}
    values = yaml.safe_load((ROOT / "services/openproject/values.yaml").read_text())
    assert values["dbInit"]["image"]["repository"] == "postgres"
    cluster = yaml.safe_load((ROOT / "ansible/roles/patroni_postgresql/defaults/main.yml").read_text())["patroni_postgresql_version"]
    assert values["dbInit"]["image"]["tag"].split(".")[0] == str(cluster), "the client's major is the cluster's"


# What moves the platform's base, and what moves it: a merge is approved only together with that step (TASK-130;
# docs/guides/engineering-orchestration.md, "Renovate pull requests").
GATED = {
    "argo-cd": "make argocd-deploy",
    "k3s-io/k3s": "make k3s-cluster-configure, make stage-a-configure",
    "cilium": "make k3s-cluster-configure",
    "ghcr.io/kube-vip/kube-vip": "make k3s-cluster-configure",
    "cert-manager": "Argo CD (ingress) on merge",
    "csi-driver-nfs": "Argo CD (storage) on merge",
    "traefik/traefik": "make edge-configure",
    "ghcr.io/goauthentik/server": "make authentik-deploy",
    "docker.io/postgres": "Argo CD (openproject) on merge",
    "natrontech/pbs-exporter": "make pbs-configure",
}


def approval(rules, package, update_type):
    """dependencyDashboardApproval after renovate.json's rules, for rules matching by exact package name and update
    type (the only forms the test admits for a rule that sets it). The preset (v1.2.0) adds approvals of its own (every
    major; a minor of the control plane, Cilium or Authentik): they only add to what is resolved here."""
    value = False
    for rule in rules:
        if "dependencyDashboardApproval" not in rule:
            continue
        assert set(rule) <= {"description", "matchPackageNames", "matchUpdateTypes", "dependencyDashboardApproval"}, rule
        names, types = rule.get("matchPackageNames"), rule.get("matchUpdateTypes")
        assert names is None or not any(n.startswith(("/", "!")) or re.search(r"[*?{]", n) for n in names), \
            f"an approval rule matches by pattern; the test resolves exact names only: {rule}"
        if (names is None or package in names) and (types is None or update_type in types):
            value = rule["dependencyDashboardApproval"]
    return value


def approval_gates():
    """Every major waits for the operator's tick on the Dependency Dashboard; every update of a GATED package too.
    Each gated name is the dependency Renovate extracts (services/renovate/coverage.yaml and the extraction snapshot)."""
    rules = json.loads((ROOT / "renovate.json").read_text())["packageRules"]
    coverage = yaml.safe_load((ROOT / "services/renovate/coverage.yaml").read_text())
    facts = json.loads((ROOT / "services/renovate/coverage-facts.json").read_text())
    extracted = {d["depName"] for d in facts["extraction"]["deps"]}
    for package in GATED:
        assert any(row.get("dep") == package for row in coverage["components"]), f"{package}: no inventory row"
        assert package in extracted, f"{package}: Renovate does not extract it under that name"
        for update_type in ("major", "minor", "patch", "digest", "pinDigest"):
            assert approval(rules, package, update_type), f"{package} {update_type}: not behind the dashboard approval"
    for package in ("docker.io/grafana/grafana", "kube-state-metrics", "paramiko"):
        assert approval(rules, package, "major") and not approval(rules, package, "patch"), package
    guide = (ROOT / "docs/guides/engineering-orchestration.md").read_text()
    for package, target in GATED.items():
        assert f"`{package}`" in guide and all(t.split(" (")[0] in guide for t in target.split(", ")), \
            f"the guide names {package} and {target}"


def galaxy_requirements():
    """Every galaxy requirements file reads, line by line, as Renovate's ansible-galaxy manager reads it (45.14.1,
    lib/modules/manager/ansible-galaxy/util.ts): the first line of an entry takes the rest of the line as its value,
    so a trailing comment became part of the collection name and the lookup failed (Dependency Dashboard of
    2026-12-08: `netbox.netbox # dynamic inventory ...`); a later line must end after its value, or it is not read.
    A comment goes on a line of its own."""
    new_block = re.compile(r"^\s*-\s*(?:(?P<key>\w+):\s*(?P<value>.*))$")
    block_line = re.compile(r"^\s*(?:(?P<key>\w+):\s*(?P<value>\S+))\s*$")
    for relative in ("collections/requirements.yml", "ansible/requirements.yml"):
        text = (ROOT / relative).read_text()
        entries, current = [], None
        for line in text.splitlines():
            if not line.strip() or line.lstrip().startswith("#") or line in ("---", "collections:"):
                continue
            first = new_block.match(line)
            if first:
                current = {first["key"]: first["value"].replace('"', "").replace("'", "")}
                entries.append(current)
                continue
            later = block_line.match(line)
            assert later and current is not None, f"{relative}: Renovate does not read the line {line!r}"
            current[later["key"]] = later["value"].replace('"', "").replace("'", "")
        parsed = [{key: str(value) for key, value in entry.items()} for entry in yaml.safe_load(text)["collections"]]
        assert parsed == entries, f"{relative}: Renovate reads other values than YAML does: {entries}"


def hosts_of(play):
    """The host groups or patterns a play targets: `hosts` is a string (one name, or a pattern joined with `:` or
    `,`) or a list of them."""
    hosts = play["hosts"]
    names = hosts if isinstance(hosts, list) else [hosts]
    assert all(isinstance(name, str) for name in names), f"hosts: {hosts!r}"
    return {part.strip() for name in names for part in re.split(r"[:,]", name) if part.strip()}


def module_pins():
    """#820: doku-tofu-modules, pinned by commit with its tag in a comment, is read by a regex manager (Renovate's
    terraform manager refuses a commit ref, invalid-value): every shared pin of every OpenTofu root is extracted with
    the commit as its digest and the tag as its version, from the git-tags datasource of the repository; the default
    replacement (the version and the digest replaced in the matched text) gives a pin the module check still accepts.
    The legacy roots stay disabled (their rule covers every manager)."""
    config = json.loads((ROOT / "renovate.json").read_text())
    (manager,) = [m for m in config["customManagers"] if m.get("depNameTemplate") == "doku-automation/doku-tofu-modules"]
    assert manager["datasourceTemplate"] == "git-tags" and manager["versioningTemplate"] == "semver"
    assert "autoReplaceStringTemplate" not in manager, "the default replacement: version and digest in place"
    (files,) = manager["managerFilePatterns"]
    files = re.compile(files.strip("/"))
    (pattern,) = manager["matchStrings"]
    pattern = re.compile(js_to_python_regex(pattern))
    pin = re.compile(r'source\s*=\s*"git::https://git\.doku-lab\.net/doku-automation/doku-tofu-modules\.git//modules/[a-z0-9-]+'
                     r'\?ref=([0-9a-f]{40})" # (v\d+\.\d+\.\d+)')
    tofu, legacy = lock_registries()
    found = 0
    for tf in sorted((ROOT / "terraform/stacks").glob("*/*.tf")):
        relative = tf.relative_to(ROOT).as_posix()
        text = tf.read_text()
        pins = pin.findall(text)
        if not pins:
            assert not pattern.search(text), relative
            continue
        assert files.search(relative), f"{relative}: a shared pin outside the manager's files"
        assert any(relative.startswith(root[:-3]) for root in tofu), f"{relative}: a shared pin in a legacy root"
        deps = [m.groupdict() for m in pattern.finditer(text)]
        assert deps == [{"packageName": "https://git.doku-lab.net/doku-automation/doku-tofu-modules.git",
                         "currentDigest": commit, "currentValue": tag} for commit, tag in pins], relative
        found += len(pins)
        # Renovate's replacement, then the same extraction and the shape tests/collection-adoption.py requires.
        match = pattern.search(text)
        written = match.group(0).replace(match["currentDigest"], "f" * 40).replace(match["currentValue"], "v9.0.0")
        assert pattern.search(written).groupdict()["currentValue"] == "v9.0.0" and pin.search(f'source = "{written}"').groups() == ("f" * 40, "v9.0.0")
    assert found >= 17, f"{found} shared pins read"


def main():
    work = cronjob()
    global_config(work)
    application()
    make_guards()
    repository_config()
    wiki_image()
    module_pins()
    galaxy_requirements()
    makefile_charts()
    postgresql_client()
    approval_gates()
    print("PASS: Renovate CronJob (Forbid, no retry, no automount, digest-pinned image, token from the Secret only), "
          "explicit repositories onboarded through the shared preset, Forgejo the only internal host, guarded Make "
          "targets, OpenTofu roots on the OpenTofu registry, legacy roots disabled, annotated Ansible pins, the Wiki.js image extractable by tag and digest and grouped with its chart at "
          "the same version, galaxy requirements read by Renovate as YAML reads them, the doku-tofu-modules pins read by "
          "commit and tag (#820), no automerge")


if __name__ == "__main__":
    main()
