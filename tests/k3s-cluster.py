#!/usr/bin/env python3
"""Offline tests for the doku-lab k3s cluster (M004): role, playbook, templates, host-key pinning, Make guards.

No infrastructure calls: templates render on localhost, Make runs in a sandbox with a fake tofu.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ansible/roles/k3s"
TOKEN = "a" * 64


def render(template, extra_vars, env=None, source=None):
    with tempfile.TemporaryDirectory() as directory:
        out = Path(directory) / "out"
        play = Path(directory) / "render.yml"
        if source is not None:  # a variant of the template's text, rendered the same way
            (Path(directory) / template).write_text(source)
        src = Path(directory) / template if source is not None else ROLE / "templates" / template
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False, "vars_files": [str(ROLE / "defaults/main.yml")],
            "tasks": [{"ansible.builtin.template": {"src": str(src), "dest": str(out)}}]}]))
        result = subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "-i", "localhost,", "-c", "local",
                                 "-e", json.dumps(extra_vars), str(play)],
                                capture_output=True, text=True,
                                env={**os.environ, "ANSIBLE_NOCOLOR": "1", "K3S_TOKEN": TOKEN, **(env or {})})
        assert result.returncode == 0, result.stdout + result.stderr
        return out.read_text()


def test_config_template():
    base = {"ansible_host": "192.168.0.40", "k3s_init_node": "localhost", "k3s_role": "server"}
    init = yaml.safe_load(render("config.yaml.j2", base))
    assert init["cluster-init"] is True and "server" not in init, "the first server initialises embedded etcd"
    assert init["token"] == TOKEN and init["node-ip"] == "192.168.0.40" and init["tls-san"] == ["192.168.0.40", "192.168.0.45"]
    assert yaml.safe_load(render("config.yaml.j2", {**base, "k3s_vip": ""}))["tls-san"] == ["192.168.0.40"], "no shared address: only its own"
    assert init["write-kubeconfig-mode"] == "0600" and "disable" not in init, "Traefik and ServiceLB stay (M004)"
    assert init["cluster-cidr"] == "10.42.0.0/16" and init["service-cidr"] == "10.43.0.0/16"
    # People sign in through Authentik (ADR-017): the API accepts tokens of the client `headlamp`, and what a
    # token says is prefixed, so it can never name a built-in identity.
    assert init["kube-apiserver-arg"] == [
        "oidc-issuer-url=https://auth.doku-lab.net/application/o/headlamp/", "oidc-client-id=headlamp",
        "oidc-username-claim=preferred_username", "oidc-username-prefix=oidc:",
        "oidc-groups-claim=groups", "oidc-groups-prefix=oidc:"]
    assert "kube-apiserver-arg" not in yaml.safe_load(render("config.yaml.j2", {**base, "k3s_oidc_issuer": ""}))

    # A later server joins the first one through its API (hostvars of the init node).
    join = yaml.safe_load(render("config.yaml.j2", {**base, "k3s_init_node": "other",
                                                    "k3s_api_url": "https://192.168.0.40:6443",
                                                    "ansible_host": "192.168.0.41"}))
    assert "cluster-init" not in join and join["server"] == "https://192.168.0.40:6443"
    agent = yaml.safe_load(render("config.yaml.j2", {**base, "k3s_role": "agent", "k3s_init_node": "other",
                                                     "k3s_api_url": "https://192.168.0.40:6443"}))
    assert agent["server"] == "https://192.168.0.40:6443" and "tls-san" not in agent and "kube-apiserver-arg" not in agent
    assert join["kube-apiserver-arg"] == init["kube-apiserver-arg"], "every API server accepts the same tokens"

    # The shared address: held by one control-plane node at a time, API only (ServiceLB keeps the Services), pinned image.
    vip = list(yaml.safe_load_all(render("kube-vip.yaml.j2", base)))
    assert [d["kind"] for d in vip] == ["ServiceAccount", "ClusterRole", "ClusterRoleBinding", "DaemonSet"]
    pod = vip[3]["spec"]["template"]["spec"]
    env = {e["name"]: e["value"] for e in pod["containers"][0]["env"]}
    assert env["address"] == "192.168.0.45" and env["vip_interface"] == "eth0" and env["vip_arp"] == env["cp_enable"] == env["vip_leaderelection"] == "true"
    assert env["svc_enable"] == "false" and env["port"] == "6443" and pod["hostNetwork"] is True
    assert re.fullmatch(r"ghcr\.io/kube-vip/kube-vip:v\d+\.\d+\.\d+", pod["containers"][0]["image"]), "pinned release"
    assert pod["affinity"]["nodeAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"]["nodeSelectorTerms"][0]["matchExpressions"][0]["key"] == "node-role.kubernetes.io/control-plane"
    assert not any("secrets" in rule["resources"] for rule in vip[1]["rules"]), "it reads no Secret"
    tasks = (ROOT / "ansible/roles/k3s/tasks/main.yml").read_text()
    assert "manifests/kube-vip.yaml" in tasks and "default_ipv4.interface == k3s_vip_interface" in tasks

    traefik = yaml.safe_load(yaml.safe_load(render("traefik-config.yaml.j2", base))["spec"]["valuesContent"])
    assert traefik["service"]["spec"]["externalTrafficPolicy"] == "Local", "ingress allow-lists need the client address"
    assert traefik["service"]["spec"]["internalTrafficPolicy"] == "Local", "Cilium serves the shared address on its holder only when both policies agree"
    assert traefik["service"]["spec"]["externalIPs"] == ["192.168.0.45"], "also on the shared address"
    assert traefik["deployment"]["kind"] == "DaemonSet", "with the Local policy every node needs its own Traefik"
    assert traefik["ports"]["websecure"]["transport"]["respondingTimeouts"]["readTimeout"] == "1800s", "uploads longer than a minute must pass"

    unit = render("k3s.service.j2", base)
    assert "ExecStart=/usr/local/bin/k3s server --config /etc/rancher/k3s/config.yaml" in unit and "Type=notify" in unit


ETCD_KEY_ID = "GK" + "1" * 24
ETCD_SECRET = "2" * 64


def test_etcd_snapshots_to_garage():
    """#723: the copy of the etcd snapshots to Garage is prepared and off; off, the configuration file is what it was."""
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert defaults["k3s_etcd_s3"] is False, "off until the maintenance window: turning it on restarts every server"
    base = {"ansible_host": "192.168.0.40", "k3s_init_node": "localhost", "k3s_role": "server"}
    keys = {"K3S_ETCD_SNAPSHOTS_ACCESS_KEY_ID": ETCD_KEY_ID, "K3S_ETCD_SNAPSHOTS_SECRET_ACCESS_KEY": ETCD_SECRET}
    template = (ROLE / "templates/config.yaml.j2").read_text()
    block = re.search(r"\{% if k3s_etcd_s3 \| bool %\}.*?\{% endif %\}\n", template, re.S)
    assert block and "etcd-s3" not in template.replace(block.group(0), ""), "every etcd-s3 line inside the one switch"
    off = render("config.yaml.j2", base, env=keys)
    assert off == render("config.yaml.j2", base, env=keys, source=template.replace(block.group(0), "")), \
        "off, the rendered file is byte for byte the one without the switch: merging restarts nothing"
    assert "etcd-s3" not in off and ETCD_SECRET not in off
    # -e k3s_etcd_s3=false arrives as a string: the template and the key check read it as the boolean it names.
    assert render("config.yaml.j2", {**base, "k3s_etcd_s3": "false"}, env=keys) == off, "the string false is off"
    assert "etcd-s3: true" in render("config.yaml.j2", {**base, "k3s_etcd_s3": "true"}, env=keys)

    on = yaml.safe_load(render("config.yaml.j2", {**base, "k3s_etcd_s3": True}, env=keys))
    assert {k: v for k, v in on.items() if k.startswith("etcd-s3")} == {
        "etcd-s3": True, "etcd-s3-endpoint": "s3.doku-lab.net", "etcd-s3-bucket": "k3s-etcd-snapshots",
        "etcd-s3-folder": "doku-lab", "etcd-s3-region": "garage", "etcd-s3-bucket-lookup-type": "path",
        "etcd-s3-retention": 42, "etcd-s3-access-key": ETCD_KEY_ID, "etcd-s3-secret-key": ETCD_SECRET}
    assert "://" not in on["etcd-s3-endpoint"], "k3s takes a host (HTTPS by default), not a URL"
    assert on["token"] == TOKEN and on["etcd-expose-metrics"] is True, "the rest of the file unchanged"
    agent = yaml.safe_load(render("config.yaml.j2", {**base, "k3s_etcd_s3": True, "k3s_role": "agent", "k3s_init_node": "other",
                                                     "k3s_api_url": "https://192.168.0.40:6443"}, env=keys))
    assert not any(k.startswith("etcd-s3") for k in agent), "an agent runs no etcd"

    tasks = {t["name"]: t for t in yaml.safe_load((ROLE / "tasks/main.yml").read_text())}
    guard = tasks["Require the etcd snapshot key from the environment when the copy to Garage is on"]
    assert guard.get("no_log") is True and "k3s_etcd_s3 | bool" in guard["when"] and "server" in guard["when"]
    names = list(tasks)
    assert names.index(guard["name"]) < names.index("Write the k3s configuration (cluster token)")
    read, approve = ("Read whether this server's configuration uploads etcd snapshots today",
                     "Require the approval of the restart that switches the copy to Garage on or off")
    assert names.index(read) < names.index(approve) < names.index("Install k3s host prerequisites"), "refused before anything is written"
    assert defaults["k3s_etcd_s3_switch_approved"] is False
    check_switch_approval([tasks[read], tasks[approve]])
    assert tasks["Write the k3s configuration (cluster token)"]["notify"] == "Restart k3s", "turning it on restarts k3s"

    # The check: one server, the key in k3s's environment only (never on its command line), output shown, no file.
    plays = yaml.safe_load((ROOT / "ansible/playbooks/k3s-etcd-snapshot-s3-check.yml").read_text())
    play = plays[0]
    assert play["hosts"] == "k3s_cluster" and play["vars_files"] == ["../roles/k3s/defaults/main.yml"]
    check = {t["name"]: t for t in play["tasks"]}
    assert "ansible_play_hosts_all | length == 1" in check["Check one server only"]["ansible.builtin.assert"]["that"]
    save = "Save an on-demand snapshot to the bucket (S3 options on the command line only)"
    for name in (save, "List the bucket's snapshots from this server"):
        task = check[name]
        assert task["no_log"] is True and task["ansible.builtin.command"]["stdin"] == "{{ k3s_etcd_s3_check_stdin }}", name
        assert "secret" not in task["ansible.builtin.command"]["argv"] and "access" not in task["ansible.builtin.command"]["argv"], name
    assert not any(flag for flag in play["vars"]["k3s_etcd_s3_check_flags"] if "key" in flag)
    text = (ROOT / "ansible/playbooks/k3s-etcd-snapshot-s3-check.yml").read_text()
    # Ansible's environment: keyword puts the value in front of the module's command (sudo's command line, the
    # journal): no task of the check may use it (#723 review).
    assert not re.search(r"^\s*environment:", text, re.M), "the key goes in on standard input, never through environment:"
    check_key_path(play, check[save])
    for module in ("ansible.builtin.template", "ansible.builtin.copy", "ansible.builtin.systemd", "ansible.builtin.lineinfile"):
        assert module not in text, f"the check writes no file and restarts nothing ({module})"


def check_switch_approval(tasks):
    """The role's two switch tasks as committed, the configuration path pointed at a temporary file: a run that turns
    the copy on or off is refused without k3s_etcd_s3_switch_approved, any other run passes."""
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        config = base / "config.yaml"
        text = yaml.safe_dump(tasks)
        assert text.count("/etc/rancher/k3s/config.yaml") == 1
        play = base / "switch.yml"
        play.write_text(yaml.safe_dump([{"hosts": "localhost", "gather_facts": False, "vars_files": [str(ROLE / "defaults/main.yml")],
                                         "tasks": yaml.safe_load(text.replace("/etc/rancher/k3s/config.yaml", str(config)))}]))

        def run(today, wanted, approved=None):
            if today is None:
                config.unlink(missing_ok=True)
            else:
                config.write_text("token: x\n" + ("etcd-s3: true\netcd-s3-bucket: b\n" if today else "etcd-expose-metrics: true\n"))
            extra = {"k3s_role": "server", "k3s_etcd_s3": wanted}
            if approved is not None:
                extra["k3s_etcd_s3_switch_approved"] = approved
            result = subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "-i", "localhost,", "-c", "local",
                                     "-e", json.dumps(extra), str(play)], capture_output=True, text=True,
                                    env={**os.environ, "ANSIBLE_NOCOLOR": "1", "K3S_TOKEN": TOKEN})
            return result.returncode == 0, result.stdout + result.stderr

        for today, wanted in ((False, True), (True, False), (True, "false"), (False, "true")):
            ok, out = run(today, wanted)
            assert not ok and "K3S_ETCD_S3_SWITCH_APPROVED=yes" in out, (today, wanted, out)
            assert run(today, wanted, approved="yes")[0], (today, wanted)
        for today, wanted in ((False, False), (True, True), (False, "false"), (None, True), (None, False)):
            assert run(today, wanted)[0], (today, wanted)


def check_key_path(play, task):
    """Run the check's save task as committed on localhost, with only k3s replaced by a recorder: the key reaches
    k3s's environment, and neither its argv nor any ancestor's command line holds it."""
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        fake = base / "k3s"
        fake.write_text("#!/bin/sh\n"
                        'printf "%s\\n" "$AWS_ACCESS_KEY_ID" "$AWS_SECRET_ACCESS_KEY" > "$REC/env"\n'
                        'printf "%s\\n" "$0" "$@" > "$REC/argv"\n'
                        'pid=$$; : > "$REC/cmdlines"\n'
                        'while [ "$pid" -gt 1 ]; do tr "\\000" " " < /proc/$pid/cmdline >> "$REC/cmdlines"; echo >> "$REC/cmdlines"; '
                        "pid=$(awk '/^PPid:/ {print $2}' /proc/$pid/status); done\n")
        fake.chmod(0o755)
        variables = dict(play["vars"])
        assert variables["k3s_etcd_s3_check_exec"].count("/usr/local/bin/k3s") == 1
        variables["k3s_etcd_s3_check_exec"] = [str(fake) if a == "/usr/local/bin/k3s" else a for a in variables["k3s_etcd_s3_check_exec"]]
        run = {k: v for k, v in task.items() if k not in ("no_log", "failed_when")}
        local = base / "check.yml"
        local.write_text(yaml.safe_dump([{"hosts": "localhost", "gather_facts": False,
                                          "vars_files": [str(ROLE / "defaults/main.yml")], "vars": variables, "tasks": [run]}]))
        result = subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "-i", "localhost,", "-c", "local", str(local)],
                                capture_output=True, text=True,
                                env={**os.environ, "ANSIBLE_NOCOLOR": "1", "REC": str(base), "K3S_TOKEN": TOKEN,
                                     "K3S_ETCD_SNAPSHOTS_ACCESS_KEY_ID": ETCD_KEY_ID,
                                     "K3S_ETCD_SNAPSHOTS_SECRET_ACCESS_KEY": ETCD_SECRET})
        assert result.returncode == 0, result.stdout + result.stderr
        assert (base / "env").read_text().splitlines() == [ETCD_KEY_ID, ETCD_SECRET], "the key reaches k3s's environment"
        argv = (base / "argv").read_text().splitlines()
        assert argv[1:5] == ["etcd-snapshot", "save", "--name", "s3-check"] and "--etcd-s3" in argv, argv
        cmdlines = (base / "cmdlines").read_text()
        assert cmdlines.count("\n") >= 3, cmdlines
        for value in (ETCD_KEY_ID, ETCD_SECRET):
            assert value not in "\n".join(argv) and value not in cmdlines, "no command line holds the key"


def test_pod_network():
    """Cilium is the pod network (ADR-019): k3s brings neither Flannel nor its policy controller, the chart is
    pinned and installed by k3s itself, and both files agree on the ranges and on who does kube-proxy's work."""
    base = {"ansible_host": "192.168.0.40", "k3s_init_node": "localhost", "k3s_role": "server"}
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert defaults["k3s_cni"] == "cilium" and re.fullmatch(r"\d+\.\d+\.\d+", defaults["k3s_cilium_version"]), "pinned release"
    assert defaults["k3s_files_only"] is False

    config = yaml.safe_load(render("config.yaml.j2", base))
    assert config["flannel-backend"] == "none" and config["disable-network-policy"] is True, "never two pod networks"
    assert config["disable-kube-proxy"] is True, "Cilium does kube-proxy's work: k3s must not start one beside it"
    chart = yaml.safe_load(render("cilium.yaml.j2", base))
    assert chart["kind"] == "HelmChart" and chart["metadata"] == {"name": "cilium", "namespace": "kube-system"}
    spec = chart["spec"]
    assert spec["bootstrap"] is True, "installed on the host network, before any pod has an address"
    assert spec["repo"] == "https://helm.cilium.io/" and spec["version"] == defaults["k3s_cilium_version"]
    values = yaml.safe_load(spec["valuesContent"])
    assert (values["k8sServiceHost"], values["k8sServicePort"]) == ("127.0.0.1", 6444), "k3s' own API load balancer"
    assert values["routingMode"] == "native" and values["autoDirectNodeRoutes"] is True
    assert values["ipv4NativeRoutingCIDR"] == config["cluster-cidr"] == values["ipam"]["operator"]["clusterPoolIPv4PodCIDRList"][0]
    assert values["ipam"]["mode"] == "cluster-pool" and values["ipam"]["operator"]["clusterPoolIPv4MaskSize"] == 24
    assert values["kubeProxyReplacement"] is True and values["bpf"] == {"masquerade": True}
    assert "cni" not in values, "no port-mapping plugin: it is not on the nodes (rehearsal of 2026-12-01)"
    assert values["operator"]["replicas"] == 1, "one replica per service"
    assert values["hubble"]["relay"]["enabled"] is values["hubble"]["ui"]["enabled"] is True
    assert values["hubble"]["tls"]["auto"]["method"] == "cronJob", "certificates renew without cert-manager"
    # The flow metric names the workload on each side (#428), never a pod or an address: bounded by the pairs seen.
    flow = [m for m in values["hubble"]["metrics"]["enabled"] if m.split(":")[0] == "flow"]
    context = "workload-name|reserved-identity"
    assert flow == [f"flow:sourceContext={context};destinationContext={context}"], flow

    # Flannel remains selectable (a rebuild from an old revision): then k3s is left exactly as bundled.
    flannel = yaml.safe_load(render("config.yaml.j2", {**base, "k3s_cni": "flannel"}))
    assert not {"flannel-backend", "disable-network-policy", "disable-kube-proxy"} & set(flannel)

    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    by_name = {t["name"]: t for t in tasks}
    manifest = by_name["Hand the pod network to k3s' Helm controller (Cilium)"]
    assert manifest["ansible.builtin.template"]["dest"] == "/var/lib/rancher/k3s/server/manifests/cilium.yaml"
    assert manifest["when"] == "k3s_role == 'server' and k3s_cni == 'cilium'"
    # Files only: nothing starts, restarts or waits, so every server can take the change at the same moment.
    for name in ("Enable and start k3s", "Wait for the API and the datastore", "Wait until this node is Ready"):
        assert "not k3s_files_only" in by_name[name]["when"], name
    handler = yaml.safe_load((ROLE / "handlers/main.yml").read_text())[0]
    assert handler["name"] == "Restart k3s" and handler["when"] == "not k3s_files_only"


def test_role():
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    legacy = yaml.safe_load((ROOT / "ansible/vars/k3s-stage-a.yml").read_text())
    assert defaults["k3s_version"] == legacy["k3s_version"] and defaults["k3s_sha256"] == legacy["k3s_sha256"]
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    by_name = {t["name"]: t for t in tasks}
    for name in ("Require the cluster token from the environment", "Write the k3s configuration (cluster token)"):
        assert by_name[name].get("no_log") is True, name
    config = by_name["Write the k3s configuration (cluster token)"]["ansible.builtin.template"]
    assert config["mode"] == "0600" and config["dest"] == "/etc/rancher/k3s/config.yaml"
    binary = by_name["Install the pinned k3s binary, verified by SHA256 (no upstream install script)"]["ansible.builtin.get_url"]
    assert binary["checksum"] == "sha256:{{ k3s_sha256 }}"
    assert "get.k3s.io" not in (ROLE / "tasks/main.yml").read_text()


def test_playbook():
    plays = yaml.safe_load((ROOT / "ansible/playbooks/configure-k3s.yml").read_text())
    nodes, kubeconfig = plays
    assert nodes["hosts"] == "k3s_cluster" and nodes["serial"] == 1 and nodes["order"] == "sorted"
    assert nodes["roles"] == ["doku.infra.headless_baseline", "k3s"] and nodes["any_errors_fatal"] is True
    tasks = kubeconfig["tasks"]
    assert tasks[0]["ansible.builtin.meta"] == "end_host" and "k3s_init_node" in tasks[0]["when"]
    write = tasks[-1]
    assert write["ansible.builtin.copy"]["mode"] == "0600" and write["no_log"] is True
    assert write["delegate_to"] == "localhost" and write["become"] is False
    assert "https://127.0.0.1:6443" in write["ansible.builtin.copy"]["content"], "the API is rewritten to the node IP"

    # Run the playbook's exact transform over a k3s-shaped kubeconfig: every reference must be renamed,
    # including the "- name: default" list items (a missed user makes kubectl prompt for a username).
    sample = ("apiVersion: v1\nclusters:\n- cluster:\n    certificate-authority-data: Q0E=\n"
              "    server: https://127.0.0.1:6443\n  name: default\ncontexts:\n- context:\n    cluster: default\n"
              "    user: default\n  name: default\ncurrent-context: default\nkind: Config\npreferences: {}\n"
              "users:\n- name: default\n  user:\n    client-certificate-data: Q0VSVA==\n    client-key-data: S0VZ\n")
    expression = write["ansible.builtin.copy"]["content"]
    with tempfile.TemporaryDirectory() as directory:
        out = Path(directory) / "kubeconfig"
        play = Path(directory) / "render.yml"
        play.write_text(yaml.safe_dump([{
            "hosts": "localhost", "gather_facts": False, "vars": kubeconfig["vars"],
            "tasks": [{"ansible.builtin.copy": {"dest": str(out), "content": expression}}]}]))
        extra = {"ansible_host": "192.168.0.40", "k3s_vip": "192.168.0.45",
                 "k3s_admin_kubeconfig": {"content": __import__("base64").b64encode(sample.encode()).decode()}}
        result = subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "-i", "localhost,", "-c", "local",
                                 "-e", json.dumps(extra), str(play)], capture_output=True, text=True,
                                env={**os.environ, "ANSIBLE_NOCOLOR": "1"})
        assert result.returncode == 0, result.stdout + result.stderr
        config = yaml.safe_load(out.read_text())
    assert config["current-context"] == "doku-lab"
    assert config["clusters"][0]["name"] == "doku-lab" and config["clusters"][0]["cluster"]["server"] == "https://192.168.0.45:6443", "the shared address, not one node"
    assert config["contexts"][0] == {"name": "doku-lab", "context": {"cluster": "doku-lab", "user": "doku-lab"}}
    assert config["users"][0]["name"] == "doku-lab" and config["users"][0]["user"]["client-key-data"] == "S0VZ"


CLASSES = {"doku-high", "doku-medium", "doku-low"}


def test_priority_classes():
    """Three classes below the system ones, kept by Argo CD; doku-medium is the default of every pod that names none
    (there is no per-namespace default), so a chart without the value never ranks below doku-low."""
    classes = list(yaml.safe_load_all((ROOT / "services/scheduling/priority-classes.yaml").read_text()))
    assert [c["kind"] for c in classes] == ["PriorityClass"] * 3
    by_name = {c["metadata"]["name"]: c for c in classes}
    assert set(by_name) == CLASSES
    assert by_name["doku-high"]["value"] > by_name["doku-medium"]["value"] > by_name["doku-low"]["value"] > 0
    assert by_name["doku-high"]["value"] < 1_000_000_000, "user classes stay below the system classes"
    assert [n for n, c in by_name.items() if c["globalDefault"]] == ["doku-medium"], "one default, the middle class"
    assert by_name["doku-low"]["preemptionPolicy"] == "Never"
    assert all("preemptionPolicy" not in by_name[n] for n in ("doku-high", "doku-medium"))
    (app,) = yaml.safe_load_all((ROOT / "services/argocd/apps/scheduling.yaml").read_text())
    assert app["spec"]["project"] == "infrastructure", "cluster-wide objects"
    assert app["spec"]["sources"] == [{"repoURL": "https://git.doku-lab.net/Homelab/homelab-iac.git",
                                       "targetRevision": "main", "path": "services/scheduling"}]
    # The kustomization applies the classes (and the descheduler, tests/node-placement.py).
    assert "priority-classes.yaml" in yaml.safe_load((ROOT / "services/scheduling/kustomization.yaml").read_text())["resources"]
    # Argo CD runs in doku-high and is what syncs the classes: its deployment creates them when they are missing.
    recipe = re.search(r"^argocd-deploy:.*?(?=^\S)", (ROOT / "Makefile").read_text(), re.M | re.S).group(0)
    create = "get priorityclass doku-high >/dev/null 2>&1 || kubectl --context doku-lab create -f services/scheduling/priority-classes.yaml"
    assert create in recipe and recipe.index(create) < recipe.index("helm upgrade")


def test_hostkey_script_refuses_other_hosts():  # only the five nodes of doku-lab (pve-compute is .14 since 2026-11-24)
    script = ROOT / "scripts/pin-guest-hostkey.sh"
    for args in (["192.168.0.13", "310", "192.168.0.40"], ["192.168.0.16", "31x", "192.168.0.40"],
                 ["192.168.0.16", "310", "10.0.0.1"]):
        result = subprocess.run([str(script), *args], capture_output=True, text=True)
        assert result.returncode == 2 and "refused" in result.stderr, args


def test_hostkey_script_waits_for_the_key_on_disk():
    """The disk is read without the journal: an empty or stale read is retried until it agrees with the network key;
    it is final (nothing pinned) only at the last attempt."""
    script = ROOT / "scripts/pin-guest-hostkey.sh"
    key, stale = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGoodGoodGoodGoodGoodGoodGoodGoodGoodGoodGood", "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIStaleStaleStaleStaleStaleStaleStaleStaleSta"
    with tempfile.TemporaryDirectory(prefix="pin-") as directory:
        base = Path(directory)
        stubs = base / "bin"
        stubs.mkdir()
        (stubs / "ssh-keyscan").write_text(f'#!/bin/sh\necho "192.168.0.40 {key}"\n')
        (stubs / "sleep").write_text(f'#!/bin/sh\necho "$1" >> "{base}/sleeps"\n')
        # ssh: one line of the reads file per call (empty line: nothing readable; "fail": the node did not answer).
        (stubs / "ssh").write_text(f'#!/bin/sh\ncat > /dev/null\nn=$(cat "{base}/n"); n=$((n + 1)); echo "$n" > "{base}/n"\n'
                                   f'line=$(sed -n "${{n}}p" "{base}/reads")\n[ "$line" = fail ] && exit 255\necho "$line"\n')
        for stub in stubs.iterdir():
            stub.chmod(0o755)

        def pin(reads, attempts="4"):
            (base / "n").write_text("0\n")
            (base / "reads").write_text("\n".join(reads) + "\n")
            (base / "known_hosts").write_text("192.168.0.40 ssh-ed25519 OLD\n192.168.0.41 ssh-ed25519 OTHER\n")
            result = subprocess.run([str(script), "192.168.0.16", "310", "192.168.0.40"], capture_output=True, text=True,
                                    env={"PATH": f"{stubs}:/usr/bin:/bin", "HOME": str(base), "PIN_DISK_ATTEMPTS": attempts,
                                         "KNOWN_HOSTS": str(base / "known_hosts")})
            return result, int((base / "n").read_text()), (base / "known_hosts").read_text()

        result, reads, hosts = pin(["", "fail", stale, key, key])
        assert result.returncode == 0 and "pinned 192.168.0.40" in result.stdout, result
        assert reads == 4 and f"192.168.0.40 {key}\n" in hosts and "OLD" not in hosts and "OTHER" in hosts, (reads, hosts)
        result, reads, hosts = pin([key])
        assert result.returncode == 0 and reads == 1, "an immediate agreement costs one read"
        result, reads, hosts = pin([stale] * 6)
        assert result.returncode == 1 and "MISMATCH" in result.stderr and reads == 4 and "OLD" in hosts, result
        result, reads, hosts = pin(["", "fail", "", ""])
        assert result.returncode == 1 and "could not read the host key" in result.stderr and "OLD" in hosts, result
        result, reads, hosts = pin([key], attempts="0")
        assert result.returncode == 2 and reads == 0


def test_make_guards():
    with tempfile.TemporaryDirectory(prefix="k3s-make-") as directory:
        base = Path(directory)
        shutil.copyfile(ROOT / "Makefile", base / "Makefile")
        (base / "services/windmill").mkdir(parents=True)
        shutil.copyfile(ROOT / "services/windmill/targets.mk", base / "services/windmill/targets.mk")
        (base / "scripts").mkdir()
        shutil.copyfile(ROOT / "scripts/pve-auth-guard.py", base / "scripts/pve-auth-guard.py")
        (base / ".venv/bin").mkdir(parents=True)
        (base / ".venv/bin/python").symlink_to(sys.executable)
        (base / ".venv/bin/ansible-playbook").write_text(f'#!/bin/sh\necho "ansible $*" >> "{base}/calls.log"\n')
        (base / ".venv/bin/ansible-playbook").chmod(0o755)
        (base / ".infisical.json").write_text('{"workspaceId": "offline"}')
        fake = base / "fake-bin"
        fake.mkdir()
        (fake / "tofu").write_text(f'#!/bin/sh\necho "tofu $*" >> "{base}/calls.log"\necho "{{}}"\n')
        (fake / "tofu").chmod(0o755)
        root = base / "terraform/stacks/k3s"
        root.mkdir(parents=True)

        def make(*args, env=None):
            # The live target reinstalls the verified doku.infra release first; offline, the step only records the call.
            step = f'COLLECTIONS_STEP=echo "make collections" >> "{base}/calls.log"'
            return subprocess.run(["make", "--no-print-directory", *args, step], cwd=base, capture_output=True, text=True,
                                  env={"PATH": f"{fake}:/usr/bin:/bin", "HOME": str(base), **(env or {})})

        def calls():
            log = base / "calls.log"
            return log.read_text() if log.exists() else ""

        workstation = {"PROXMOX_VE_API_TOKEN": "tofu@pve!mgmt=00000000-0000-0000-0000-000000000000"}
        reviewed = ("k3s-cluster-plan", "K3S_CLUSTER_ALLOCATION_REVIEWED=yes", "MGMT_INPUT_SOURCE=env")
        assert make("k3s-cluster-plan").returncode != 0
        assert "terraform.tfvars" in make(*reviewed, env=workstation).stderr
        (root / "terraform.tfvars").write_text('proxmox_endpoint = "https://192.168.0.10:8006/"\n')
        result = make(*reviewed, env=workstation)
        assert result.returncode != 0 and "K3S_CLUSTER_NEW_STATE=yes" in result.stderr and calls() == ""
        result = make(*reviewed, "K3S_CLUSTER_NEW_STATE=yes", env=workstation)
        assert "-chdir=terraform/stacks/k3s plan -input=false -out=k3s.tfplan" in calls(), result.stderr
        assert "-replace" not in calls()
        # Rebuild: exactly one named VM; anything else is refused before tofu runs.
        bad = make(*reviewed, "K3S_CLUSTER_NEW_STATE=yes", "K3S_CLUSTER_REPLACE=mgmt-control-01", env=workstation)
        assert bad.returncode != 0 and "K3S_CLUSTER_REPLACE" in bad.stderr
        make(*reviewed, "K3S_CLUSTER_NEW_STATE=yes", "K3S_CLUSTER_REPLACE=k3s-server-01", env=workstation)
        assert '-replace=module.node["k3s-server-01"].proxmox_virtual_environment_vm.this' in calls()

        assert "K3S_CLUSTER_APPLY_APPROVED" in make("k3s-cluster-apply").stderr
        assert "K3S_CLUSTER_PLAN_SHA256" in make("k3s-cluster-apply", "K3S_CLUSTER_APPLY_APPROVED=yes").stderr
        assert "apply" not in calls().split("plan")[-1]

        assert "K3S_CLUSTER_CONFIGURE_APPROVED" in make("k3s-cluster-configure").stderr
        result = make("k3s-cluster-configure", "K3S_CLUSTER_CONFIGURE_APPROVED=yes")
        assert result.returncode != 0 and "K3S_TOKEN" in result.stderr and "ansible" not in calls()
        result = make("k3s-cluster-configure", "K3S_CLUSTER_CONFIGURE_APPROVED=yes", env={"K3S_TOKEN": TOKEN})
        assert "ansible -i" in calls() and "configure-k3s.yml" in calls(), result.stderr
        assert calls().index("make collections") < calls().index("configure-k3s.yml"), "verified collection first"
        assert TOKEN not in result.stdout + result.stderr
        assert "k3s_files_only" not in calls(), "a normal run starts and checks k3s"
        make("k3s-cluster-configure", "K3S_CLUSTER_CONFIGURE_APPROVED=yes", "K3S_CLUSTER_FILES_ONLY=yes", env={"K3S_TOKEN": TOKEN})
        assert calls().rstrip().endswith("-e k3s_files_only=true")
        assert "k3s_etcd_s3_switch_approved" not in calls(), "the etcd-s3 switch is approved on its own only"
        make("k3s-cluster-configure", "K3S_CLUSTER_CONFIGURE_APPROVED=yes", "K3S_ETCD_S3_SWITCH_APPROVED=yes", env={"K3S_TOKEN": TOKEN})
        assert re.search(r"configure-k3s.yml --diff +-e k3s_etcd_s3_switch_approved=true$", calls().rstrip()), calls()

        # The etcd snapshot check (#723): approval, exactly one server, the key in the environment; then one limited run.
        (base / "calls.log").unlink()
        keys = {"K3S_ETCD_SNAPSHOTS_ACCESS_KEY_ID": ETCD_KEY_ID, "K3S_ETCD_SNAPSHOTS_SECRET_ACCESS_KEY": ETCD_SECRET}
        assert "K3S_ETCD_S3_CHECK_APPROVED" in make("k3s-etcd-snapshot-s3-check", env=keys).stderr
        for server in ("", "k3s-agent-01", "k3s-server-01,k3s-server-02", "all", "k3s-server-1"):
            result = make("k3s-etcd-snapshot-s3-check", "K3S_ETCD_S3_CHECK_APPROVED=yes", f"K3S_ETCD_S3_SERVER={server}", env=keys)
            assert result.returncode != 0 and "K3S_ETCD_S3_SERVER" in result.stderr, server
        result = make("k3s-etcd-snapshot-s3-check", "K3S_ETCD_S3_CHECK_APPROVED=yes", "K3S_ETCD_S3_SERVER=k3s-server-01")
        assert result.returncode != 0 and "K3S_ETCD_SNAPSHOTS_SECRET_ACCESS_KEY" in result.stderr
        assert calls() == "", "nothing runs before the guards pass"
        result = make("k3s-etcd-snapshot-s3-check", "K3S_ETCD_S3_CHECK_APPROVED=yes", "K3S_ETCD_S3_SERVER=k3s-server-02", env=keys)
        assert result.returncode == 0, result.stderr
        run = [line for line in calls().splitlines() if line.startswith("ansible")]
        assert len(run) == 1 and run[0].endswith("--limit k3s-server-02 ansible/playbooks/k3s-etcd-snapshot-s3-check.yml"), run
        assert ETCD_SECRET not in calls() + result.stdout + result.stderr and ETCD_KEY_ID not in calls()


def main():
    test_config_template()
    test_etcd_snapshots_to_garage()
    test_pod_network()
    test_role()
    test_playbook()
    test_priority_classes()
    test_hostkey_script_refuses_other_hosts()
    test_hostkey_script_waits_for_the_key_on_disk()
    test_make_guards()
    print("PASS: k3s config/unit templates, pod network (Cilium), pinned binary and no_log, kubeconfig hand-off, priority classes, host-key refusals, Make guards")


if __name__ == "__main__":
    main()
