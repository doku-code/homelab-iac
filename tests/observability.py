#!/usr/bin/env python3
"""Lean observability (TASK-020): render the pinned charts with our values and check the allow-lists, the
access rules and that every dashboard and alert query uses a metric that is actually collected.

Needs `helm` and the chart downloads; no cluster access.
"""
import configparser
import hashlib
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(Path(__file__).resolve().parent))  # tests/vm_module.py
from vm_module import assert_protected_vm  # noqa: E402

OBS = ROOT / "services/observability"
ROLE = ROOT / "ansible/roles/alloy_agent"
VM_ROLE = ROOT / "ansible/roles/observability"
MAKEFILE = (ROOT / "Makefile").read_text()


def make_var(name):
    match = re.search(rf"^{name} := (.+)$", MAKEFILE, re.M)
    assert match, name
    return match.group(1).strip()


# Download failures only (no network, as in the merge gate's steps unit); any other helm error fails the test.
UNREACHABLE = re.compile(r"no such host|dial tcp|connection refused|i/o timeout|network is unreachable|failed to do request|"
                         r"temporary failure in name resolution|TLS handshake timeout|could not find protocol handler", re.I)


def internet_reachable():
    """Whether this machine reaches the Internet at all. A download error where it does (a wrong repository name, say)
    is a real failure, not a SKIPPED: only an environment without a way out (the merge gate's steps unit) skips."""
    try:
        socket.create_connection(("github.com", 443), timeout=5).close()
        return True
    except OSError:
        return False


class ChartsUnavailable(Exception):
    """helm is not installed, or the pinned chart cannot be downloaded: the checks from the first rendering on are skipped."""


def render(release, chart, repo_var, version_var, values):
    version = make_var(version_var)
    assert re.fullmatch(r"\d+\.\d+\.\d+", version), f"{chart} chart is pinned"
    if not shutil.which("helm"):
        assert os.environ.get("CHART_RENDER_REQUIRED") != "1", "helm is not installed, and CHART_RENDER_REQUIRED=1 requires it"  # tests/chart_render.py
        raise ChartsUnavailable("helm is not installed")
    result = subprocess.run(["helm", "template", release, chart, "--repo", make_var(repo_var), "--version", version,
                             "--namespace", "monitoring", "-f", str(OBS / values)], capture_output=True, text=True)
    if result.returncode != 0 and UNREACHABLE.search(result.stderr) and not internet_reachable():
        assert os.environ.get("CHART_RENDER_REQUIRED") != "1", "the chart could not be downloaded, and CHART_RENDER_REQUIRED=1 requires the rendering (the runner needs egress to the chart repository): " + result.stderr.strip()[-300:]  # tests/chart_render.py
        raise ChartsUnavailable(f"the chart could not be downloaded: {result.stderr.strip()[-160:]}")
    assert result.returncode == 0, result.stderr
    return [d for d in yaml.safe_load_all(result.stdout) if d], result.stdout


def render_agent(host, **host_vars):
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
        (base / "inventory.json").write_text(json.dumps({"all": {"vars": {**defaults, "ansible_connection": "local", "role_path": str(ROLE)}, "children": {
            "postgresql": {"hosts": {"pg-01": {"ansible_host": "192.168.0.61"}}},
            "storage": {"hosts": {"storage-01": {"ansible_host": "192.168.0.50", **host_vars}}},
            "k3s_cluster": {"hosts": {"k3s-server-03": {"ansible_host": "192.168.0.42"}}},
            "observability": {"hosts": {"infra-observability-01": {"ansible_host": "192.168.0.55"}}}}}}))
        (base / "render.yml").write_text(yaml.safe_dump([{"hosts": host, "gather_facts": False, "tasks": [
            {"ansible.builtin.template": {"src": str(ROLE / "templates/config.alloy.j2"), "dest": str(base / "out")}}]}]))
        result = subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "-i", str(base / "inventory.json"), str(base / "render.yml")],
                                capture_output=True, text=True, env={**os.environ, "ANSIBLE_NOCOLOR": "1"})
        assert result.returncode == 0, result.stdout + result.stderr
        return (base / "out").read_text()


def render_vm(name):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, trim_blocks=True)
    values = yaml.safe_load((VM_ROLE / "defaults/main.yml").read_text())
    values["ansible_facts"] = {"default_ipv4": {"interface": "eth0", "address": "192.168.0.55"}}
    return env.from_string((VM_ROLE / "templates" / name).read_text()).render(**values)


def keep_regexes(text):
    return [m.group(1) for m in re.finditer(r'regex\s*=\s*"([^"]+)"\s*\n\s*action\s*=\s*"keep"', text)]


def keep_blocks(text):
    """The component that holds each keep rule, in file order: `<component>.<label>`."""
    heads = list(re.finditer(r'^([a-z][a-z.]*) "([^"]+)" \{', text, re.M))
    return [next(f"{h.group(1)}.{h.group(2)}" for h in reversed(heads) if h.start() < m.start())
            for m in re.finditer(r'regex\s*=\s*"([^"]+)"\s*\n\s*action\s*=\s*"keep"', text)]


def collector_counts():
    """The collectors' keep rules, without helm (#1042: this ran after the first chart rendering, so CI, which has no
    helm, skipped it and missed Penpot's rule of #683): every keep rule named by its component, so that a rule added or
    removed changes this list on purpose."""
    cluster = (OBS / "cluster.alloy").read_text()
    infra = (OBS / "infrastructure.alloy").read_text()
    assert "/proxy/" not in cluster
    assert keep_blocks(cluster) == [
        "prometheus.relabel.kubelet", "prometheus.relabel.cadvisor", "prometheus.relabel.truenas", "prometheus.relabel.wiki",
        "prometheus.relabel.probes", "prometheus.relabel.etcd", "prometheus.relabel.apiserver", "prometheus.relabel.coredns",
        "discovery.relabel.traefik", "discovery.relabel.traefik", "prometheus.relabel.traefik",
        "discovery.relabel.cilium", "discovery.relabel.cilium", "prometheus.relabel.cilium",
        "prometheus.relabel.vulnerability_lookup", "prometheus.relabel.penpot"], keep_blocks(cluster)
    assert keep_blocks(infra) == [
        "prometheus.relabel.switch", "prometheus.relabel.access_point", "prometheus.relabel.access_point",
        "prometheus.relabel.pfsense", "prometheus.relabel.ci_runners", "prometheus.relabel.probes",
        "prometheus.relabel.edge", "prometheus.relabel.garage", "prometheus.relabel.pbs",
        "prometheus.relabel.obs_victoria_metrics", "prometheus.relabel.obs_vmalert", "prometheus.relabel.obs_alertmanager",
        "prometheus.relabel.obs_loki", "prometheus.relabel.obs_grafana", "prometheus.relabel.obs_alloy"], keep_blocks(infra)
    assert len(keep_regexes(cluster)) == 16 and len(keep_regexes(infra)) == 15
    # The pod network (Cilium, ADR-019): state and drops only, no histogram, and the observed workload pairs (#428).
    # Its keep-list by name: it is no longer the file's last since Vulnerability-Lookup (#543) and Penpot (#683).
    cilium_keep = keep_regexes(cluster.split('prometheus.relabel "cilium"')[1].split("\n}\n")[0])[0]
    assert "_bucket" not in cilium_keep and "|flows_processed_total)" in cilium_keep, cilium_keep


def ci_runners(infra):
    """The CI runners push nothing (ADR-025): this VM scrapes their node exporters, node series only, no histogram."""
    for address, instance in (("192.168.0.33:9100", "ci-runner-01"), ("192.168.0.34:9100", "ci-runner-02")):
        assert f'{{"__address__" = "{address}", "instance" = "{instance}"}}' in infra
    block = infra.split('prometheus.relabel "ci_runners"')[1].split("}\n}")[0]
    assert 'job_name        = "ci-runners"' in infra and 'action        = "keep"' in block and "_bucket" not in block
    assert "node_load" in block, "the Homepage card counts node_load1"


def pfsense(infra):
    """The firewall is only read: one scrape of its own exporter, a short list of metric families."""
    assert '{"__address__" = "192.168.0.1:9100", "instance" = "pfsense"}' in infra and 'job_name        = "pfsense"' in infra
    block = infra.split('prometheus.relabel "pfsense"')[1].split("}\n}")[0]
    assert 'action        = "keep"' in block and "node_(network|cpu|memory|load|boot_time|uname|filesystem)_.+" in block


def truenas(cluster, rules):
    """The NAS: its Graphite stream reduced to named metrics without serial numbers, its state read through the
    API with a key that is only a Secret, and every query of its dashboard and alerts answered by one of the two."""
    docs = list(yaml.safe_load_all((OBS / "truenas.yaml").read_text()))
    by = {(d["kind"], d["metadata"]["name"]): d for d in docs}
    assert all(d["metadata"]["namespace"] == "monitoring" for d in docs)
    assert all(d["spec"]["replicas"] == 1 for d in docs if d["kind"] == "Deployment"), "one replica per service"
    door = by["Service", "truenas-graphite-ingest"]["spec"]
    assert door["type"] == "LoadBalancer" and door["loadBalancerSourceRanges"] == ["192.168.0.13/32"], "only the NAS may push"
    for deployment in ("truenas-graphite", "truenas-exporter"):
        (container,) = by["Deployment", deployment]["spec"]["template"]["spec"]["containers"]
        assert re.search(r":v?\d+\.\d+", container["image"]) and "latest" not in container["image"], "pinned image"
        assert container["securityContext"]["readOnlyRootFilesystem"] and container["securityContext"]["capabilities"] == {"drop": ["ALL"]}
    (exporter,) = by["Deployment", "truenas-exporter"]["spec"]["template"]["spec"]["containers"]
    env = {e["name"]: e for e in exporter["env"]}
    assert env["TRUENAS_API_KEY"]["valueFrom"]["secretKeyRef"] == {"name": "truenas-api", "key": "api-key"}, "the key is never in Git"
    assert env["TRUENAS_URL"]["value"].startswith("wss://"), "TrueNAS revokes a key sent without TLS"
    source = (OBS / "truenas-exporter.py").read_text()
    called = set(re.findall(r'session\.call\("([a-z_.]+)"', source))
    assert called == {"auth.login_with_api_key", "system.info", "pool.query", "pool.dataset.query", "disk.query", "disk.temperatures", "app.query", "alert.list",
                      "pool.snapshottask.query", "replication.query", "pool.snapshot.query",
                      "cronjob.query", "filesystem.listdir", "filesystem.stat"}, "read-only calls"
    mapping = yaml.safe_load((OBS / "truenas-mapping.yml").read_text())["mappings"]
    assert mapping[-1] == {"match": ".", "match_type": "regex", "action": "drop", "name": "dropped"}, "what is not named is dropped"
    assert all(set(m.get("labels", {})) <= {"disk_id", "direction"} for m in mapping if "serial" in m["match"]), "of a serial line only the WWN is kept"
    assert not any(re.search(r"\$\d\w", value) for m in mapping for value in m.get("labels", {}).values()), "write ${2}s: $2s is another variable"
    samples = {"truenas.scale.truenas_disk_stats._devicename_sda.reads": "truenas_disk_io_kibibytes_per_second",
               "truenas.scale.truenas_disk_stats.ops._devicename_sda.write_ops": "truenas_disk_operations_per_second",
               "truenas.scale.truenas_disk_stats.busy._devicename_sda.busy": "truenas_disk_busy_percent",
               "truenas.scale.truenas_disk_stats._serial_lunid_SERIAL_1_5000c5000000abcd.reads": "truenas_disk_io_kibibytes_per_second", "truenas.scale.net.bond0.sent": "truenas_net_kilobits_per_second",
               "truenas.scale.net.veth0a1b2c3.sent": "dropped", "truenas.scale.truenas_cpu_usage.cpu.cpu2": "truenas_cpu_usage_percent"}
    for line, expected in samples.items():  # what the NAS was seen to send on 2026-11-27
        first = next(m for m in mapping if (re.fullmatch(m["match"], line) if m.get("match_type") == "regex" and m["match"] != "." else m["match"] in (line, ".")))
        assert first["name"] == expected, (line, first["name"])
    known = {m["name"] for m in mapping[:-1]} | set(re.findall(r'metric\("(truenas_[a-z_]+)"', source)) | {"truenas_exporter_up"}
    dashboard = json.loads((OBS / "dashboards/Infrastructure/truenas.json").read_text())
    queries = [t["expr"] for panel in dashboard["panels"] for t in panel.get("targets", [])]
    own = [rule for rule in rules if rule["alert"].startswith("TrueNAS")]
    assert len(own) == 25 and len(queries) >= 15
    protection_rules(own)
    capacity = {rule["alert"]: rule for rule in own if re.fullmatch(r"TrueNAS(Pool|Quota)(Filling|NearlyFull)", rule["alert"])}
    assert {name: (rule["expr"].rsplit("> ", 1)[1], rule["labels"]["severity"]) for name, rule in capacity.items()} == {
        "TrueNASPoolFilling": ("0.8", "warning"), "TrueNASPoolNearlyFull": ("0.9", "critical"),
        "TrueNASQuotaFilling": ("0.8", "warning"), "TrueNASQuotaNearlyFull": ("0.9", "critical")}, "TASK-065: 80 % and 90 %"
    assert all("truenas_dataset_available_bytes" in rule["expr"] for name, rule in capacity.items() if "Pool" in name), "reservations count"
    assert 'd["id"] in quotas' in source, "every dataset with a quota is exported, whatever its depth"
    used = {name for query in queries + [rule["expr"] for rule in own] for name in re.findall(r"\btruenas_[a-z0-9_]+", query)}
    assert used <= known, sorted(used - known)
    assert all('job="truenas"' in query for query in queries + [rule["expr"] for rule in own])
    assert keep_regexes(cluster)[2] == "up|truenas_.+" and cluster.count('"instance" = "truenas"') == 2 and "truenas-graphite.monitoring.svc:9108" in cluster and "truenas-exporter.monitoring.svc:9110" in cluster
    generator = {g["name"]: g["files"] for g in yaml.safe_load((OBS / "kustomization.yaml").read_text())["configMapGenerator"]}
    assert generator["truenas-graphite-mapping"] == ["truenas-mapping.yml"] and generator["truenas-exporter"] == ["truenas-exporter.py"]
    # #756: the ConfigMap keeps its name, so the pod rolls on a changed script only through the script's digest in
    # its template (seen on 2026-12-22: a three-day-old pod still ran the previous script).
    template = by["Deployment", "truenas-exporter"]["spec"]["template"]["metadata"]
    digest = hashlib.sha256((OBS / "truenas-exporter.py").read_bytes()).hexdigest()
    assert template["annotations"]["doku-lab.net/truenas-exporter-sha256"] == digest, \
        f"truenas-exporter.py changed: set the Deployment's annotation doku-lab.net/truenas-exporter-sha256 to {digest}"
    assert (OBS / "dashboards/Infrastructure/truenas.json").is_file()


def garage(infra, rules):
    """Garage (TASK-068), outside k3s: scraped on its admin port from the observability VM, probed on /health, and the
    alerts ask only for what the keep-list lets through."""
    assert '{"__address__" = "192.168.0.13:30190", "instance" = "garage"}' in infra and 'job_name        = "garage"' in infra
    keep = keep_regexes(infra.split('prometheus.relabel "garage"')[1])[0]
    assert "_bucket" not in keep and "duration" not in keep, "no histogram"
    assert re.search(r'name\s*=\s*"garage"\s*address\s*=\s*"http://192.168.0.13:30190/health"\s*module\s*=\s*"http"', infra)
    garage_rules = [r for r in rules if r["alert"].startswith("Garage")]
    assert {r["alert"] for r in garage_rules} == {"GarageDown", "GarageUnhealthy", "GarageAlmostFull", "GarageBlockErrors"}
    for rule in garage_rules:
        assert 'job="garage"' in rule["expr"], rule["alert"]
        for metric in re.findall(r"\b([a-z_]+)\{", rule["expr"]):
            assert re.fullmatch(keep, metric), f"{rule['alert']}: {metric} is dropped by the keep-list"
    assert next(r for r in garage_rules if r["alert"] == "GarageDown")["labels"]["severity"] == "critical"
    # /metrics needs Garage's metrics token: the role writes it from the environment (store path /garage) for Alloy
    # alone, and the scrape sends it; the token is never in Git.
    block = re.search(r'prometheus.scrape "garage" \{.*?\n\}', infra, re.S).group(0)
    assert 'type             = "Bearer"' in block and 'credentials_file = "/etc/alloy-garage/metrics-token"' in block
    tasks = {t["name"]: t for t in yaml.safe_load((ROOT / "ansible/roles/alloy_agent/tasks/main.yml").read_text())}
    written = tasks["Write Garage's metrics token"]
    assert written["no_log"] is True and written["ansible.builtin.copy"]["mode"] == "0640" and written["ansible.builtin.copy"]["group"] == "alloy"
    assert "lookup('ansible.builtin.env', 'GARAGE_METRICS_TOKEN')" in written["ansible.builtin.copy"]["content"]
    assert all(tasks[n]["when"] == "alloy_agent_infrastructure | bool" for n in (
        "Require Garage's metrics token for the infrastructure scrape", "Create the directory of Garage's metrics token", "Write Garage's metrics token"))
    app = yaml.safe_load((ROOT / "services/truenas/apps/garage.yaml").read_text())["values"]["garage"]["additional_envs"]
    assert {"name": "GARAGE_METRICS_TOKEN", "value": "${GARAGE_METRICS_TOKEN}"} in app, "the same token, set on Garage"


def resolver_probe():
    """TASK-091: every agent asks its own host's resolver for an internal name that also has a public address, and an
    alert distinct from ServiceNotAnswering names the host when the answer is missing or not a LAN address."""
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert defaults["alloy_agent_resolver_probe"] is True and defaults["alloy_agent_resolver_probe_name"] == "git.doku-lab.net"
    rewrites = yaml.safe_load((ROOT / "ansible/vars/dns.yml").read_text())["adguard_rewrites"]
    answer = next(r["answer"] for r in rewrites if r["domain"] == defaults["alloy_agent_resolver_probe_name"])
    plain = render_agent("storage-01")
    block = plain.split('prometheus.exporter.blackbox "resolver" {')[1].split("\n}\n")[0]
    # Without facts (this render) the stub of systemd-resolved; with facts the first nameserver of /etc/resolv.conf.
    assert 'address = "127.0.0.53:53"' in block and 'name    = "internal-name"' in block
    assert 'address = "[fd00::53]:53"' in render_agent("storage-01", alloy_agent_resolver_address="fd00::53")
    module = yaml.safe_load(re.search(r'config = "([^"\n]+)"', block).group(1))["modules"]["internal_name"]
    assert module["prober"] == "dns" and module["dns"]["query_name"] == "git.doku-lab.net" and module["dns"]["query_type"] == "A"
    (regex,) = module["dns"]["validate_answer_rrs"]["fail_if_none_matches_regexp"]
    python_regex = regex.replace("[[:space:]]", r"\s")  # Go's POSIX class, as the exporter reads it
    assert re.search(python_regex, f"git.doku-lab.net.\t60\tIN\tA\t{answer}"), "the LAN answer passes"
    assert not re.search(python_regex, "git.doku-lab.net.\t300\tIN\tA\t104.21.80.1"), "a public answer fails"
    relabel = plain.split('prometheus.relabel "resolver" {')[1].split("\n}\n")[0]
    assert "forward_to = [prometheus.relabel.host.receiver]" in relabel, "the series carries the host's name as instance"
    (keep,) = keep_regexes(relabel)
    assert "_bucket" not in keep and all(re.fullmatch(keep, m) for m in ("probe_success", "probe_dns_query_succeeded", "probe_dns_answer_rrs"))
    assert "prometheus.exporter.blackbox" not in render_agent("storage-01", alloy_agent_resolver_probe=False)
    infra = (OBS / "infrastructure.alloy").read_text()
    assert '"resolver"' not in infra, "no component name shared with the observability VM's own collector"
    rules = {r["alert"]: r for group in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in group["rules"]}
    alert, services = rules["InternalNamesNotResolving"], rules["ServiceNotAnswering"]
    assert alert["expr"] == 'probe_success{job="integrations/blackbox/internal-name"} == 0' and alert["for"] == "5m"
    assert "{{ $labels.instance }}" in alert["annotations"]["summary"] and "name-resolution-on-guests" in alert["annotations"]["summary"]
    assert all(re.fullmatch(keep, m) for m in re.findall(r"\bprobe_[a-z_]+", alert["expr"]))
    # Distinct series: the web probes carry instance="prometheus.exporter.blackbox.web", the resolver probe the host's name.
    assert 'instance="prometheus.exporter.blackbox.web"' in services["expr"] and "internal-name" not in services["expr"]
    assert (ROOT / "docs/guides/name-resolution-on-guests.md").is_file()
    # Alertmanager keeps reaching Discord with both DNS guests down (ADR-026): its own list, public entry last, and a
    # resolver timeout above Docker's 4 s per upstream times the two internal ones.
    alertmanager = yaml.safe_load(render_vm("compose.yml.j2"))["services"]["alertmanager"]
    assert alertmanager["dns"] == ["192.168.0.70", "192.168.0.71", "9.9.9.9"] and alertmanager["dns_opt"] == ["timeout:10"]
    others = yaml.safe_load(render_vm("compose.yml.j2"))["services"]
    assert [name for name, service in others.items() if "dns" in service] == ["alertmanager"], "nothing else gets a public resolver"


def balanced(expr):
    depth = 0
    for char in re.sub(r'"[^"]*"', '""', expr):
        depth += {"(": 1, ")": -1, "[": 1, "]": -1, "{": 1, "}": -1}.get(char, 0)
        if depth < 0:
            return False
    return depth == 0


class PromQL:
    """The subset of PromQL the fixture rules use, evaluated offline over fixture series (no PromQL engine is installed
    where the tests run): selectors with matchers, offset and ranges; count/sum/max/min [by]; comparisons as filters;
    + - * /; and/or/unless [on]; group_left; absent, vector, lag (MetricsQL: the seconds from the window's newest sample to
    the evaluation time), count_over_time, max_over_time, min_over_time, last_over_time (the
    newest sample of the window), avg_over_time, sum_over_time, absent_over_time, quantile_over_time (linear interpolation
    between ranks, as Prometheus), label_replace, time, predict_linear (least squares over the window, the value `horizon` seconds after the
    evaluation time, as Prometheus), rate (the increase between the first and last sample of the
    window, resets counted from 0, over their distance: no extrapolation to the window's edges). Staleness: an
    instant selector takes the newest sample of the last 5 minutes, as VictoriaMetrics' -search.maxStalenessInterval."""
    TOKEN = re.compile(r'\s*(?:(?P<dur>\d+[smhd])(?![a-zA-Z0-9_])|(?P<num>\d+(?:\.\d+)?)|(?P<str>"(?:[^"\\]|\\.)*")'
                       r'|(?P<op>==|!=|<=|>=|=~|!~|[-+*/<>(){}\[\],=])|(?P<id>[A-Za-z_:][A-Za-z0-9_:]*))')
    COMPARE = {"==": lambda a, b: a == b, "!=": lambda a, b: a != b, "<": lambda a, b: a < b,
               ">": lambda a, b: a > b, "<=": lambda a, b: a <= b, ">=": lambda a, b: a >= b}
    ARITH = {"+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b, "/": lambda a, b: a / b if b else float("nan")}
    AGGREGATIONS = {"count": len, "sum": sum, "max": max, "min": min}
    STALENESS = 300

    def __init__(self, expr):
        self.tokens, position = [], 0
        while position < len(expr.rstrip()):
            match = self.TOKEN.match(expr, position)
            assert match and match.end() > position, f"cannot read {expr[position:]!r}"
            kind = match.lastgroup
            self.tokens.append((kind, match.group(kind)))
            position = match.end()
        self.at = 0
        self.tree = self.binary(0)
        assert self.at == len(self.tokens), f"unread: {self.tokens[self.at:]}"

    # Parsing, lowest precedence first: or; and, unless; comparisons; + -; * /.
    LEVELS = [("or",), ("and", "unless"), ("==", "!=", "<", ">", "<=", ">="), ("+", "-"), ("*", "/")]

    def peek(self):
        return self.tokens[self.at][1] if self.at < len(self.tokens) else None

    def take(self, expected=None):
        kind, value = self.tokens[self.at]
        assert expected is None or value == expected, f"expected {expected}, read {value}"
        self.at += 1
        return value

    def labels(self):
        self.take("(")
        names = []
        while self.peek() != ")":
            names.append(self.take())
            if self.peek() == ",":
                self.take(",")
        self.take(")")
        return names

    def binary(self, level):
        if level == len(self.LEVELS):
            return self.primary()
        left = self.binary(level + 1)
        while self.peek() in self.LEVELS[level]:
            op, on, group = self.take(), None, None
            if self.peek() == "on":
                self.take()
                on = self.labels()
            if self.peek() == "group_left":
                self.take()
                group = self.labels() if self.peek() == "(" else []
            left = ("binary", op, left, self.binary(level + 1), on, group)
        return left

    def duration(self):
        text = self.take()
        return int(text[:-1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[text[-1]]

    def primary(self):
        kind, value = self.tokens[self.at]
        if kind == "num":
            self.take()
            return ("num", float(value))
        if value == "(":
            self.take("(")
            inner = self.binary(0)
            self.take(")")
            return inner
        if value in self.AGGREGATIONS:
            self.take()
            by = self.labels() if self.peek() == "by" and self.take() else None
            self.take("(")
            inner = self.binary(0)
            self.take(")")
            return ("aggregate", value, by, inner)
        if value in ("absent", "vector", "count_over_time", "max_over_time", "min_over_time", "avg_over_time", "sum_over_time", "last_over_time", "absent_over_time",
                     "quantile_over_time", "label_replace", "time", "rate", "increase_prometheus", "predict_linear", "lag"):
            self.take()
            self.take("(")
            args = []
            while self.peek() != ")":
                args.append(self.take()[1:-1] if self.tokens[self.at][0] == "str" else self.binary(0))
                if self.peek() == ",":
                    self.take(",")
            self.take(")")
            return ("call", value, args)
        name = self.take() if value != "{" else None
        matchers = [("__name__", "=", name)] if name else []
        if self.peek() == "{":
            self.take("{")
            while self.peek() != "}":
                label, op, text = self.take(), self.take(), self.take()
                matchers.append((label, op, text[1:-1]))
                if self.peek() == ",":
                    self.take(",")
            self.take("}")
        window = None
        if self.peek() == "[":
            self.take("[")
            window = self.duration()
            self.take("]")
        offset = 0
        if self.peek() == "offset":
            self.take()
            offset = self.duration()
        return ("selector", matchers, window, offset)

    # Evaluation: a vector is a list of (labels, value); labels a dict with __name__ until an operation drops it.
    @staticmethod
    def matches(labels, matchers):
        for label, op, text in matchers:
            value = labels.get(label, "")
            hit = re.fullmatch(text, value) is not None if op in ("=~", "!~") else value == text
            if hit != (op in ("=", "=~")):
                return False
        return True

    @staticmethod
    def key(labels, on):
        return tuple(sorted((k, v) for k, v in labels.items() if k != "__name__" and (on is None or k in on)))

    def evaluate(self, series, at):
        return self.eval(self.tree, series, at)

    def eval(self, node, series, at):
        kind = node[0]
        if kind == "num":
            return node[1]
        if kind == "selector":
            _, matchers, window, offset = node
            result, end = [], at - offset
            for labels, samples in series:
                if not self.matches(labels, matchers):
                    continue
                if window is None:
                    recent = [v for t, v in samples if end - self.STALENESS < t <= end]
                    if recent:
                        result.append((dict(labels), recent[-1]))
                else:
                    inside = [v for t, v in samples if end - window < t <= end]
                    if inside:
                        result.append((dict(labels), inside))
            return result
        if kind == "aggregate":
            _, name, by, inner = node
            groups = {}
            for labels, value in self.eval(inner, series, at):
                groups.setdefault(self.key(labels, by or []), []).append(value)
            return [(dict(k), float(self.AGGREGATIONS[name](values))) for k, values in groups.items()]
        if kind == "call":
            _, name, args = node
            if name == "time":
                return float(at)
            if name == "predict_linear":
                _, matchers, window, offset = args[0]
                horizon, result, end = self.eval(args[1], series, at), [], at - offset
                for labels, samples in series:
                    inside = [(t - at, v) for t, v in samples if end - window < t <= end]
                    if self.matches(labels, matchers) and len(inside) >= 2:
                        n = len(inside)
                        mean_t, mean_v = sum(t for t, _ in inside) / n, sum(v for _, v in inside) / n
                        slope = sum((t - mean_t) * (v - mean_v) for t, v in inside) / sum((t - mean_t) ** 2 for t, _ in inside)
                        intercept = mean_v - slope * mean_t
                        result.append(({k: v for k, v in labels.items() if k != "__name__"}, intercept + slope * horizon))
                return result
            if name == "lag":  # MetricsQL: seconds since the newest sample inside the window (none: no result)
                _, matchers, window, offset = args[0]
                result, end = [], at - offset
                for labels, samples in series:
                    inside = [t for t, _ in samples if end - window < t <= end]
                    if self.matches(labels, matchers) and inside:
                        result.append(({k: v for k, v in labels.items() if k != "__name__"}, float(end - inside[-1])))
                return result
            if name in ("rate", "increase_prometheus"):  # increase_prometheus: the rise over the window, resets counted
                _, matchers, window, offset = args[0]
                result, end = [], at - offset
                for labels, samples in series:
                    inside = [(t, v) for t, v in samples if end - window < t <= end]
                    if self.matches(labels, matchers) and len(inside) >= 2:
                        rise = sum(b - a if b >= a else b for (_, a), (_, b) in zip(inside, inside[1:]))
                        result.append(({k: v for k, v in labels.items() if k != "__name__"},
                                       rise / (inside[-1][0] - inside[0][0]) if name == "rate" else rise))
                return result
            if name == "vector":
                return [({}, self.eval(args[0], series, at))]
            if name == "count_over_time":
                return [({k: v for k, v in labels.items() if k != "__name__"}, float(len(values))) for labels, values in self.eval(args[0], series, at)]
            if name == "last_over_time":
                return [({k: v for k, v in labels.items() if k != "__name__"}, float(values[-1])) for labels, values in self.eval(args[0], series, at) if values]
            if name == "absent_over_time":
                if self.eval(args[0], series, at):
                    return []
                equal = {l: t for l, op, t in args[0][1] if op == "=" and l != "__name__"}
                return [(equal, 1.0)]
            if name == "max_over_time":
                return [({k: v for k, v in labels.items() if k != "__name__"}, float(max(values))) for labels, values in self.eval(args[0], series, at) if values]
            if name == "min_over_time":
                return [({k: v for k, v in labels.items() if k != "__name__"}, float(min(values))) for labels, values in self.eval(args[0], series, at) if values]
            if name == "sum_over_time":
                return [({k: v for k, v in labels.items() if k != "__name__"}, float(sum(values))) for labels, values in self.eval(args[0], series, at) if values]
            if name == "avg_over_time":
                return [({k: v for k, v in labels.items() if k != "__name__"}, sum(values) / len(values)) for labels, values in self.eval(args[0], series, at) if values]
            if name == "quantile_over_time":
                q = self.eval(args[0], series, at)
                result = []
                for labels, values in self.eval(args[1], series, at):
                    ordered, rank = sorted(values), q * (len(values) - 1)
                    low = int(rank)
                    high = min(low + 1, len(ordered) - 1)
                    value = ordered[low] + (ordered[high] - ordered[low]) * (rank - low)
                    result.append(({k: v for k, v in labels.items() if k != "__name__"}, float(value)))
                return result
            if name == "absent":
                if self.eval(args[0], series, at):
                    return []
                inner = args[0]
                equal = {l: t for l, op, t in inner[1] if op == "=" and l != "__name__"} if inner[0] == "selector" else {}
                return [(equal, 1.0)]
            if name == "label_replace":
                vector, target, replacement, source, regex = args[0], *args[1:]
                result = []
                for labels, value in self.eval(vector, series, at):
                    match = re.fullmatch(regex, labels.get(source, ""))
                    labels = dict(labels)
                    if match:
                        labels[target] = re.sub(r"\$(\d+)", lambda m: match.group(int(m.group(1))), replacement)
                    result.append((labels, value))
                return result
        _, op, left_node, right_node, on, group = node
        left, right = self.eval(left_node, series, at), self.eval(right_node, series, at)
        if op in ("and", "or", "unless"):
            right_keys = {self.key(l, on) for l, _ in right}
            left_keys = {self.key(l, on) for l, _ in left}
            if op == "and":
                return [(l, v) for l, v in left if self.key(l, on) in right_keys]
            if op == "unless":
                return [(l, v) for l, v in left if self.key(l, on) not in right_keys]
            return left + [(l, v) for l, v in right if self.key(l, on) not in left_keys]
        function = self.COMPARE.get(op) or self.ARITH[op]
        compare = op in self.COMPARE
        if not isinstance(left, list) and not isinstance(right, list):
            return function(left, right)
        if not isinstance(right, list) or not isinstance(left, list):
            vector, scalar, flipped = (left, right, False) if isinstance(left, list) else (right, left, True)
            result = []
            for labels, value in vector:
                outcome = function(scalar, value) if flipped else function(value, scalar)
                if compare:
                    if outcome:
                        result.append((labels, value))
                else:
                    result.append(({k: v for k, v in labels.items() if k != "__name__"}, outcome))
            return result
        index = {}
        for labels, value in right:
            index.setdefault(self.key(labels, on), []).append((labels, value))
        result = []
        for labels, value in left:
            partners = index.get(self.key(labels, on), [])
            assert len(partners) <= 1, f"many-to-many match on {on}"
            if not partners:
                continue
            other_labels, other = partners[0]
            outcome = function(value, other)
            if compare:
                if outcome:
                    result.append((labels, value))
                continue
            merged = {k: v for k, v in labels.items() if k != "__name__"}
            for name in group or []:
                if name in other_labels:
                    merged[name] = other_labels[name]
            result.append((merged, outcome))
        return result


def firing(rule, series, at):
    """The label sets vmalert has firing at `at`: active at every one-minute evaluation over the rule's `for`."""
    wait = PromQL.TOKEN.match(rule["for"]).group("dur")
    seconds = int(wait[:-1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[wait[-1]]
    query = PromQL(rule["expr"])
    active = None
    for step in range(at - seconds, at + 1, 60 if seconds <= 3600 else seconds // 60):  # coarser past an hour
        now = {PromQL.key(labels, None) for labels, _ in query.evaluate(series, step)}
        active = now if active is None else active & now
    return active


def duration(text):
    return int(text[:-1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[text[-1]]


def alert_states(rule, series, start, end, step=600):
    """{label key: (state, activeAt)} at `end`, evaluating every `step` seconds from `start` as vmalert does: active ->
    pending at activeAt; pending -> firing once active for `for`; pending and no longer active -> gone; firing and no
    longer active -> still firing until it has been inactive for keep_firing_for (0 without), then gone. activeAt is
    kept while firing."""
    query, wait, keep = PromQL(rule["expr"]), duration(rule["for"]), duration(rule.get("keep_firing_for", "0s"))
    states = {}  # key -> [state, activeAt, last time active]
    for at in range(start, end + 1, step):
        active = {PromQL.key(labels, None) for labels, _ in query.evaluate(series, at)}
        for key in active:
            state = states.setdefault(key, ["pending", at, at])
            state[2] = at
            if state[0] == "pending" and at - state[1] >= wait:
                state[0] = "firing"
        for key in list(states):
            if key not in active and (states[key][0] == "pending" or at - states[key][2] >= keep):
                del states[key]
    return {key: (state, since) for key, (state, since, _) in states.items()}


def inhibited(alerts, rules):
    """Alertmanager's inhibition: a target is held while a different firing alert matches the rule's source matchers
    and has the same values (absent is empty) for every `equal` label."""
    def match(alert, matchers):
        for matcher in matchers:
            label, op, text = re.fullmatch(r'(\w+)(=~|!~|!=|=)"([^"]*)"', matcher).groups()
            if not PromQL.matches(alert, [(label, op, text)]):
                return False
        return True
    held = []
    for target in alerts:
        for rule in rules:
            if match(target, rule["target_matchers"]) and any(
                    source is not target and match(source, rule["source_matchers"])
                    and all(source.get(l, "") == target.get(l, "") for l in rule.get("equal", []))
                    for source in alerts):
                held.append(target)
                break
    return held


def series_of(start, end, labels, value=1.0, gaps=(), step=30):
    """One series sampled every `step` seconds from start to end, without the samples inside each (from, to) gap;
    value may be a function of the time."""
    samples = [(t, value(t) if callable(value) else value) for t in range(start, end + 1, step)
               if not any(a <= t < b for a, b in gaps)]
    return (labels, samples)


def hm(text):
    """Seconds of 2026-12-07 UTC for an HH:MM[:SS] time of the outage."""
    parts = [int(p) for p in text.split(":")] + [0]
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


# Counts and sums compared to a number, and what makes them fire with nothing to count (the empty case), or why
# empty is right for them. tests: every count(/sum( comparison of alerts.yml is in one of the two.
EMPTY_FIRES = {"PostgresNoPrimary", "PostgresMemberMissing", "PostgresSingleMember", "KubernetesControlPlaneDegraded",
               "KubernetesNodesLost", "EtcdMembersMissing", "EtcdQuorumAtRisk", "PBSWeeklyBackupSeriesMissing",
               "KubernetesMetricsSourceMissing", "ObservabilityComponentNotScraped"}
EMPTY_IS_SILENT = {
    "PenpotBackendCPUThrottled": "a rate of throttled periods: none is the healthy case; no cadvisor series is "
                                 "KubernetesMetricsSourceMissing",
    "TrueNASNewCriticalAlert": "a rise of the count; no TrueNAS series is TrueNASSilent / TrueNASMetricsMissing",
    "EtcdWalFsyncSlow": "a latency per member; no etcd series is KubernetesMetricsSourceMissing",
    "EtcdWalFsyncVerySlow": "a latency per member; no etcd series is KubernetesMetricsSourceMissing",
    "EtcdBackendCommitSlow": "a latency per member; no etcd series is KubernetesMetricsSourceMissing",
    "PodNotReady": "a count of bad pods per pod: none is the healthy case",
    "KubernetesMemoryNotN1": "a demand: no request series is KubernetesMetricsSourceMissing (kube-state-metrics)",
    "KubernetesMemoryNotN1ByUse": "a use: no working-set series is KubernetesMetricsSourceMissing (cadvisor)",
    "CiliumPolicyDrops": "a rate of drops: none is the healthy case",
    "PenpotSessionReadinessFailing": "a rise of a session's failures; no series is PenpotSessionMetricsAbsent",
    "PenpotSessionSignInRefused": "a rise of a session's refusals; no series is PenpotSessionMetricsAbsent",
    "PostgreSQLWALArchiveUnreported": "an expectation the members export, unless the archiver's series are counted: "
                                      "with no member reporting at all there is no expectation, which is "
                                      "PostgreSQLBackupUnobserved's case",
    "ObservabilityNotIngesting": "a rate of the platform's own counter: no series is ObservabilityComponentNotScraped",
    "ObservabilityLogsNotIngesting": "a rate of Loki's own counter: no series is ObservabilityComponentNotScraped",
    "ObservabilityRemoteWriteFailing": "a rate of failures: none is the healthy case",
    "ObservabilityLogsDropped": "a count of dropped lines: none is the healthy case",
    "ObservabilityLokiRulerFailing": "a count of failed evaluations: none is the healthy case",
    "ObservabilityAlertDeliveryFailing": "a count of failed notifications: none is the healthy case",
    "ObservabilityLogVolumeJump": "a ratio of the platform's own counter: no series is ObservabilityComponentNotScraped",
    "OsPatchRebootPendingLong": "a count of hosts per class waiting for a reboot: none is the healthy case; no report "
                                "at all is OsPatchReportStale",
    "K3sEtcdSnapshotS3ServerMissing": "a server without an upload, counted only once scheduled uploads exist: none "
                                      "before the rollout of #723 is the healthy case; uploads that vanish are "
                                      "K3sEtcdSnapshotUnobserved",
    "KioskRestartingOften": "a count of the kiosk's restarts: none is the healthy case; no series at all is the "
                            "guest's silence (HostSilent) or KioskSupervisionStale",
}


def fixture_rules():
    """Point 6 of the lead's review and the 2026-12-07 sequences, evaluated: counts of nothing fire; the etcd sequence
    that EtcdNoLeader never saw is EtcdQuorumAtRisk's; a second failure on another host reaches the channel while
    the silent Proxmox host holds only the redundancy warnings."""
    rules = {r["alert"]: r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in g["rules"]}
    counted = {name for name, r in rules.items() if re.search(r"\b(count|sum)(\s+by\s*\([^)]*\))?\s*\(", r["expr"])}
    assert counted == EMPTY_FIRES | set(EMPTY_IS_SILENT), sorted(counted ^ (EMPTY_FIRES | set(EMPTY_IS_SILENT)))
    noon = hm("12:00")
    for name in sorted(EMPTY_FIRES):
        assert firing(rules[name], [], noon), f"{name} is silent when nothing reports"
    # ... and quiet when all is well: three members, three Ready servers reporting, one primary, the k3s backups,
    # every in-cluster source.
    healthy = [series_of(0, noon, {"__name__": "up", "job": "etcd", "node": f"k3s-server-0{n}"}) for n in (1, 2, 3)]
    healthy += [series_of(0, noon, {"__name__": "node_load1", "instance": f"k3s-server-0{n}"}) for n in (1, 2, 3)]
    healthy += [series_of(0, noon, {"__name__": "kube_node_status_condition", "condition": "Ready", "status": "true",
                                    "node": f"k3s-server-0{n}"}) for n in (1, 2, 3)]
    healthy += [series_of(0, noon, {"__name__": "patroni_postgres_running", "instance": f"pg-0{n}"}) for n in (1, 2, 3)]
    healthy += [series_of(0, noon, {"__name__": "patroni_primary", "instance": f"pg-0{n}"}, 1.0 if n == 1 else 0.0) for n in (1, 2, 3)]
    healthy += [series_of(0, noon, {"__name__": "pbs_snapshot_vm_last_timestamp", "job": "pbs", "namespace": "doku-lab/k3s",
                                    "vm_id": str(n)}) for n in (1, 2, 3)]
    healthy += [series_of(0, noon, {"__name__": "up", "job": job}) for job in ("kube-state-metrics", "cilium")]
    healthy += [series_of(0, noon, {"__name__": "up", "job": job}) for job in ("victoria-metrics", "vmalert", "alertmanager", "loki", "grafana", "alloy")]
    healthy += [series_of(0, noon, {"__name__": name}) for name in ("kubelet_running_pods", "container_memory_working_set_bytes")]
    for name in sorted(EMPTY_FIRES):
        assert not firing(rules[name], healthy, noon), f"{name} fires when all is well"
    # A source gone names itself: kube-state-metrics' scrape failing, the kubelet's series absent.
    gone = [s for s in healthy if s[0].get("job") != "kube-state-metrics" and s[0]["__name__"] != "kubelet_running_pods"]
    gone.append(series_of(0, noon, {"__name__": "up", "job": "kube-state-metrics"}, 0.0))
    assert firing(rules["KubernetesMetricsSourceMissing"], gone, noon) == {(("job", "kube-state-metrics"),), (("job", "kubelet"),)}

    # 2026-12-07 (lead's reading of VictoriaMetrics): pve-core, with k3s-server-02, down 11:13-13:38; k3s-server-03's
    # scrapes failed 13:19-13:34 (stalled); k3s on k3s-server-01 down 13:18:11-13:35:39; every has_leader collected read 1.
    def etcd_day(failed_scrape_is_absent):
        day = []
        outages = {"k3s-server-01": [(hm("13:18:11"), hm("13:35:39"))], "k3s-server-02": [(hm("11:13"), hm("13:38"))],
                   "k3s-server-03": [(hm("13:19"), hm("13:34"))]}
        for node, gaps in outages.items():
            labels = {"job": "etcd", "node": node}
            day.append(series_of(hm("10:00"), hm("14:00"), {"__name__": "etcd_server_has_leader", **labels}, gaps=gaps))
            if failed_scrape_is_absent:
                day.append(series_of(hm("10:00"), hm("14:00"), {"__name__": "up", **labels}, gaps=gaps))
            else:
                day.append(series_of(hm("10:00"), hm("14:00"), {"__name__": "up", **labels},
                                     lambda t, g=gaps: 0.0 if any(a <= t < b for a, b in g) else 1.0))
        return day
    for absent in (False, True):
        day = etcd_day(absent)
        minutes = range(hm("11:00"), hm("13:59"), 60)
        assert not any(firing(rules["EtcdNoLeader"], day, t) for t in minutes), "EtcdNoLeader saw nothing that day"
        quorum = [t for t in minutes if firing(rules["EtcdQuorumAtRisk"], day, t)]
        # up 0 counts out at once; a series that ends counts out when its last sample is 5 minutes old.
        assert quorum and hm("13:20") <= quorum[0] <= hm("13:28" if absent else "13:23") and hm("13:34") <= quorum[-1] <= hm("13:40"), [t // 60 for t in quorum[:1] + quorum[-1:]]
        assert firing(rules["EtcdMembersMissing"], day, hm("12:00")), "one member missing from 11:13"
        old = dict(rules["EtcdQuorumAtRisk"], expr='count(up{job="etcd"} == 1) < 2')
        assert not firing(old, day, hm("13:25")), "the count of nothing: the old rule was silent with no member up"
    # The second failure on another host: KubernetesNodesLost from the agents alone (kube-state-metrics was away).
    agents = [series_of(hm("10:00"), hm("14:00"), {"__name__": "node_load1", "instance": f"k3s-server-0{n}"}, gaps=gaps)
              for n, gaps in ((1, []), (2, [(hm("11:13"), hm("13:38"))]), (3, [(hm("13:19"), hm("13:34"))]))]
    lost = [t for t in range(hm("11:00"), hm("13:59"), 60) if firing(rules["KubernetesNodesLost"], agents, t)]
    assert lost and hm("13:24") <= lost[0] <= hm("13:30") and lost[-1] <= hm("13:40"), [t // 60 for t in lost[:1] + lost[-1:]]

    # What reaches the channel at 13:28 that day, and with a second PostgreSQL member lost on another host.
    inhibit = yaml.safe_load(render_vm("alertmanager.yml.j2"))["inhibit_rules"]

    def alert(name, **labels):
        return {"alertname": name, "severity": rules[name]["labels"]["severity"], **labels}
    day = [alert("ProxmoxHostSilent", instance="pve-core")]
    day += [alert("HostSilent", instance=g) for g in ("k3s-server-02", "pg-01", "dns-01", "infra-edge-02", "ts-router-01", "k3s-server-03")]
    day += [alert("KubernetesNodeNotReady", node="k3s-server-02", status="unknown"), alert("KubernetesNodeNotReady", node="k3s-server-01", status="unknown"),
            alert("KubernetesControlPlaneDegraded"), alert("KubernetesNodesLost"), alert("EtcdMembersMissing"), alert("EtcdQuorumAtRisk"),
            alert("LanDnsNotRedundant", job="integrations/blackbox/dns-01"), alert("EdgeNotRedundant", job="integrations/blackbox/edge-02"),
            alert("CiliumNodeUnreachable", node="k3s-server-01"), alert("CiliumAgentDown", node="k3s-server-02"),
            alert("PostgresMemberMissing"), alert("PodNotReady", namespace="monitoring", pod="kube-state-metrics-x"),
            alert("MemoryThrashing", instance="k3s-server-03"), alert("MemoryStalling", instance="k3s-server-03"),
            alert("HostOomKill", instance="k3s-server-03"), alert("KubernetesApiDown"), alert("K3sServiceNotActive", instance="k3s-server-01")]
    held = {(a["alertname"], a.get("instance") or a.get("node") or a.get("job", "")) for a in inhibited(day, inhibit)}
    assert held == {("LanDnsNotRedundant", "integrations/blackbox/dns-01"), ("EdgeNotRedundant", "integrations/blackbox/edge-02"),
                    ("CiliumNodeUnreachable", "k3s-server-01"), ("KubernetesControlPlaneDegraded", ""), ("EtcdMembersMissing", ""),
                    ("MemoryStalling", "k3s-server-03"), ("CiliumAgentDown", "k3s-server-02")}, sorted(held)
    second = [alert("ProxmoxHostSilent", instance="pve-core"), alert("HostSilent", instance="pg-01"), alert("HostSilent", instance="pg-02"),
              alert("PostgresMemberMissing"), alert("PostgresSingleMember")]
    reached = {(a["alertname"], a.get("instance", "")) for a in second if a not in inhibited(second, inhibit)}
    assert reached == {("ProxmoxHostSilent", "pve-core"), ("HostSilent", "pg-01"), ("HostSilent", "pg-02"), ("PostgresSingleMember", "")}, sorted(reached)
    # A Proxmox host never holds an alert that names a guest, a node, a pod or a member, nor a critical.
    proxmox = next(i for i in inhibit if i["source_matchers"] == ['alertname="ProxmoxHostSilent"'])
    held_names = re.search(r'"([^"]+)"', proxmox["target_matchers"][0]).group(1).split("|")
    assert all(rules[n]["labels"]["severity"] == "warning" for n in held_names)
    assert not {"HostSilent", "PostgresMemberMissing", "KubernetesNodeNotReady", "CiliumAgentDown", "PodNotReady"} & set(held_names)


# The outage of 2026-12-07 (docs/guides/alerts.md): rule -> severity, for, and the fragments that make its shape.
OUTAGE_RULES = {
    "HostSilent": ("critical", "5m", ['max by (instance) (lag(node_load1{lifecycle!="disposable",instance!~"', '"}[7d])) > 300']),
    "ProxmoxHostSilent": ("critical", "2m", ['count_over_time(node_load1{instance=~"pve-.+",instance!~"' + "|".join(
        p["host"] for p in yaml.safe_load((ROOT / "services/parked-hosts.yaml").read_text())["parked"])
        + '"}[7d] offset 5m) unless count_over_time(node_load1{instance=~"pve-.+"}[5m])']),
    "MemoryAvailableLow": ("warning", "10m", ["avg_over_time(node_memory_MemAvailable_bytes[10m]) / node_memory_MemTotal_bytes < 0.15"]),
    "MemoryAvailableCritical": ("critical", "5m", ["avg_over_time(node_memory_MemAvailable_bytes[5m]) / node_memory_MemTotal_bytes < 0.10"]),
    "MemoryStalling": ("warning", "5m", ["rate(node_pressure_memory_waiting_seconds_total[5m]) > 0.10"]),
    "MemoryThrashing": ("critical", "5m", ["rate(node_pressure_memory_waiting_seconds_total[5m]) > 0.30"]),
    "HostOomKill": ("warning", "0m", ["increase_prometheus(node_vmstat_oom_kill[10m]) > 0"]),
    "KubernetesApiDown": ("critical", "2m", ['probe_success{job="integrations/blackbox/k3s-api-vip"} == 0']),
    "KubernetesApiServerNotAnswering": ("warning", "3m", ['probe_success{job=~"integrations/blackbox/k3s-api-server-0."} == 0']),
    "K3sServiceRestarted": ("warning", "0m", ['increase_prometheus(node_systemd_service_restart_total{name="k3s.service"}[15m]) > 0']),
    "K3sServiceNotActive": ("warning", "3m", ['node_systemd_unit_state{name="k3s.service", state="active"} == 0']),
    "KubernetesNodeNotReady": ("warning", "3m", ['kube_node_status_condition{condition="Ready", status!="true"} == 1']),
    "KubernetesControlPlaneDegraded": ("warning", "5m", ['(count(kube_node_status_condition{condition="Ready", status="true", node=~"k3s-server-.+"} == 1) or vector(0)) < 3']),
    "EtcdNoLeader": ("critical", "1m", ['etcd_server_has_leader{job="etcd"} == 0']),
    "EtcdLeaderChangesFrequent": ("warning", "5m", ['increase(max(etcd_server_leader_changes_seen_total{job="etcd"})[15m:1m]) >= 4']),
    "EtcdMembersMissing": ("warning", "5m", ['(count(up{job="etcd"} == 1) or vector(0)) < 3']),
    "EtcdQuorumAtRisk": ("critical", "3m", ['(count(up{job="etcd"} == 1) or vector(0)) < 2']),
    "KubernetesNodesLost": ("critical", "3m", ['(count(count_over_time(node_load1{instance=~"k3s-server-.+", lifecycle!="disposable"}[5m])) or vector(0)) < 2',
                                               'or count(kube_node_status_condition{condition="Ready", status="true", node=~"k3s-server-.+"} == 1) < 2']),
    "PostgresNoPrimary": ("critical", "2m", ["(sum(patroni_primary) or vector(0)) != 1"]),
    "PostgresMemberMissing": ("warning", "10m", ["(count(patroni_postgres_running == 1) or vector(0)) < 3"]),
    "PostgresSingleMember": ("critical", "3m", ["(count(patroni_postgres_running == 1) or vector(0)) < 2"]),
    "EtcdWalFsyncSlow": ("warning", "10m", ["histogram_quantile(0.99, sum by (node, le) (rate(etcd_disk_wal_fsync_duration_seconds_bucket", ") > 0.5"]),
    "EtcdWalFsyncVerySlow": ("critical", "10m", ["histogram_quantile(0.99, sum by (node, le) (rate(etcd_disk_wal_fsync_duration_seconds_bucket", ") > 1"]),
    "EtcdBackendCommitSlow": ("warning", "10m", ["histogram_quantile(0.99, sum by (node, le) (rate(etcd_disk_backend_commit_duration_seconds_bucket", ") > 0.25"]),
    "PodRestarting": ("warning", "5m", ["increase(kube_pod_container_status_restarts_total[30m]) > 3"]),
    "PodContainerRestarted": ("warning", "0m", ["(increase(kube_pod_container_status_restarts_total[15m]) >= 1) * on (namespace, pod, container) group_left (reason)",
                                                "kube_pod_container_status_last_terminated_reason == 1", "or on (namespace, pod, container) (increase("]),
    "PodTerminatingStuck": ("warning", "5m", ["time() - kube_pod_deletion_timestamp > 600"]),
    "WorkloadReplicasUnavailable": ("warning", "15m", ["kube_deployment_spec_replicas - kube_deployment_status_replicas_available > 0",
                                                       "or kube_statefulset_replicas - kube_statefulset_status_replicas_ready > 0"]),
    "KubernetesMemoryNotN1": ("warning", "30m", ['kube_pod_container_resource_requests{resource="memory"}', 'kube_pod_status_phase{phase=~"Pending|Running"} == 1',
                                                 'unless on (namespace, pod, container) kube_pod_container_resource_requests{resource="memory"}) or vector(0)',
                                                 '> sum(kube_node_status_allocatable{resource="memory"}) - max(kube_node_status_allocatable{resource="memory"})']),
    "KubernetesMetricsSourceMissing": ("warning", "5m", ['sum by (job) (up{job=~"kube-state-metrics|etcd|cilium"}) == 0']),
    "PostgreSQLTimelineChanged": ("warning", "0m", ["max(patroni_postgres_timeline) > max(patroni_postgres_timeline offset 30m)"]),
    "AutomationJobUnobserved": ("warning", "1h", ['absent_over_time(homelab_job_last_success_timestamp_seconds{job="netbox-autosync"}[7d])',
                                                  'absent_over_time(homelab_job_last_success_timestamp_seconds{job="wiki-publication"}[7d])']),
}


def outage_rules():
    """The outage of 2026-12-07: pve-core down 2.5 hours, etcd without a leader, k3s exited on two servers, k3s-server-03
    thrashing with OOM kills, kube-state-metrics away, and no alert for any of it. Offline: rule shapes, the collection
    each rule needs, the in-cluster sources watched, the inhibitions, the guide; no helm, no network, no listener."""
    rules = [r for group in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in group["rules"]]
    by_name = {r["alert"]: r for r in rules}
    assert len(by_name) == len(rules), "alert names are unique"
    assert "MemoryPressure" not in by_name, "replaced by the two-level available-memory rules"
    for name, (severity, wait, fragments) in OUTAGE_RULES.items():
        rule = by_name[name]
        assert rule["labels"]["severity"] == severity and rule["for"] == wait, (name, rule["labels"], rule["for"])
        for fragment in fragments:
            assert fragment in rule["expr"], f"{name}: {fragment!r} not in {rule['expr']!r}"
    for rule in rules:
        assert balanced(rule["expr"]), f"{rule['alert']}: unbalanced brackets"
        assert "timestamp(" not in rule["expr"] and rule["annotations"]["summary"], rule["alert"]
        # An absence rule on a host keeps firing for as long as the host is silent: a window of days, not an hour.
        windows = re.findall(r"lag\(node_load1\{[^}]*\}\[(\w+)\]|count_over_time\(node_load1\{[^}]*\}\[(\w+)\] offset", rule["expr"])
        assert all((a or b).endswith("d") for a, b in windows), rule["alert"]

    # Collection: what each rule asks for is collected (allow-lists and collectors read here, without the charts).
    ksm = set(yaml.safe_load((OBS / "kube-state-metrics.yaml").read_text())["metricAllowlist"])
    cluster, infra = (OBS / "cluster.alloy").read_text(), (OBS / "infrastructure.alloy").read_text()
    etcd_keep = keep_regexes(cluster.split('prometheus.relabel "etcd"')[1].split("\n}\n")[0])[0]
    cluster_keeps = keep_regexes(cluster)
    for rule in rules:
        for metric in re.findall(r"\b(?:kube|etcd|kubelet|container)_[a-z0-9_]+", rule["expr"]):
            if metric.startswith("kube_"):
                assert metric in ksm, f"{rule['alert']}: {metric} is not in the kube-state-metrics allow-list"
            elif metric.startswith("etcd_"):
                base = re.sub(r"_bucket$", "", metric)
                assert re.fullmatch(etcd_keep, metric) or re.fullmatch(etcd_keep, base + "_bucket"), f"{rule['alert']}: {metric} is dropped"
            else:
                assert any(re.fullmatch(regex, metric) for regex in cluster_keeps), f"{rule['alert']}: {metric} is dropped"
    # The API probes: from the observability VM, the address and each server, a module that takes a 401 as an answer.
    net = infra.split('prometheus.exporter.blackbox "net" {')[1].split("\n}\n")[0]
    module = yaml.safe_load(re.search(r'config = "([^"\n]+)"', net).group(1))["modules"]["k3s_api"]
    assert module["prober"] == "http" and module["http"]["valid_status_codes"] == [200, 401] and "403" not in str(module)
    targets = dict(re.findall(r'name    = "(k3s-api-[^"]+)"\n\s*address = "([^"]+)"\n\s*module  = "k3s_api"', net))
    k3s = yaml.safe_load((ROOT / "ansible/roles/k3s/defaults/main.yml").read_text())
    assert targets == {"k3s-api-vip": f"https://{k3s['k3s_vip']}:6443/readyz", **{f"k3s-api-server-0{n}": f"https://192.168.0.{39 + n}:6443/readyz" for n in (1, 2, 3)}}
    probes_keep = re.search(r'prometheus.relabel "probes".*?regex\s*=\s*"([^"]+)"', infra, re.S).group(1)
    assert re.fullmatch(probes_keep, "probe_success")
    for name in ("KubernetesApiDown", "KubernetesApiServerNotAnswering"):
        jobs = re.search(r'job=~?"integrations/blackbox/([^"]+)"', by_name[name]["expr"]).group(1)
        assert [t for t in targets if re.fullmatch(jobs, t)], name
    assert 'job=~"integrations/blackbox/k3s-api-server-0."' in by_name["KubernetesApiServerNotAnswering"]["expr"]
    # The agents: the OOM kill counter everywhere (one vmstat field), k3s.service's state and restarts on the k3s servers only.
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert "vmstat" in defaults["alloy_agent_collectors"] and len(defaults["alloy_agent_collectors"]) <= 10
    plain, server = render_agent("storage-01"), render_agent("k3s-server-03")
    for text in (plain, server):
        assert '"vmstat"' in text and 'fields = "^oom_kill$"' in text
    assert "systemd {" not in plain and '"systemd"' not in plain
    assert '"systemd"' in server and 'unit_include    = "k3s\\\\.service"' in server and "enable_restarts = true" in server, server

    # Every in-cluster source a rule depends on has its absence alert, and the guide says which rules go blind without it.
    sources = {"kube_": "kube-state-metrics", "etcd_": "etcd", "cilium_": "cilium", "kubelet_": "kubelet", "container_": "cadvisor"}
    missing = by_name["KubernetesMetricsSourceMissing"]["expr"]
    for rule in rules:
        for prefix, job in sources.items():
            if re.search(rf"\b{prefix}[a-z]", rule["expr"]) or (job == "etcd" and 'job="etcd"' in rule["expr"]):
                assert job in missing, f"{rule['alert']} reads {job}, whose absence no rule sees"
    guide = (ROOT / "docs/guides/alerts.md").read_text()
    kubernetes = [r["alert"] for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"]
                  if g["name"] in ("kubernetes", "kubernetes-control-plane") for r in g["rules"]]
    for name in kubernetes:
        assert f"| `{name}` |" in guide, f"the guide's table says nothing of {name} without kube-state-metrics"
    for name in OUTAGE_RULES:
        assert f"`{name}`" in guide, f"the guide does not explain {name}"

    # Inhibitions: every name exists; a service that is gone is never held; the delivery test's series is never held.
    alerting = yaml.safe_load(render_vm("alertmanager.yml.j2"))
    inhibit = alerting["inhibit_rules"]
    never_held = {"KubernetesApiDown", "EtcdNoLeader", "EtcdQuorumAtRisk", "EdgeDown", "LanDnsDown", "PostgresNoPrimary",
                  "ServiceNotAnswering", "HostOomKill", "MemoryAvailableCritical", "MemoryThrashing", "K3sServiceRestarted", "ProxmoxHostSilent",
                  "KubernetesNodesLost", "PostgresSingleMember", "HostSilent", "KubernetesNodeNotReady"}
    for item in inhibit:
        assert set(item) <= {"source_matchers", "target_matchers", "equal"}
        names = []
        for side in ("source_matchers", "target_matchers"):
            matcher, *others = item[side]
            # Plain equalities; besides a bare value, one exact name of the access probes (TASK-104: host="auth.doku-lab.net"
            # for Authentik's own paths), never a regex or a negation.
            assert all(re.fullmatch(r'[a-z_]+="[a-z-]+"', o) or re.fullmatch(r'host="[a-z0-9-]+\.doku-lab\.net"', o) for o in others), others
            match = re.fullmatch(r'alertname(=~?)"([^"]+)"', matcher)
            assert match, matcher
            side_names = match.group(2).split("|") if match.group(1) == "=~" else [match.group(2)]
            assert all(re.fullmatch(r"[A-Za-z0-9]+", n) and n in by_name for n in side_names), (side, side_names)
            names.append(side_names)
        source, target = names
        assert not set(source) & set(target) and not set(target) & never_held, (source, target)
    proxmox = next(i for i in inhibit if i["source_matchers"] == ['alertname="ProxmoxHostSilent"'])
    assert "equal" not in proxmox and set(re.search(r'"([^"]+)"', proxmox["target_matchers"][0]).group(1).split("|")) == {
        "LanDnsNotRedundant", "EdgeNotRedundant", "CiliumNodeUnreachable", "KubernetesControlPlaneDegraded", "EtcdMembersMissing"}
    assert alerting["route"]["group_by"] == ["alertname", "severity"]

    # The jobs AutomationJobUnobserved expects are the ones that push.
    unobserved = re.findall(r'job="([^"]+)"', by_name["AutomationJobUnobserved"]["expr"])
    assert unobserved == ["netbox-autosync", "wiki-publication"]
    assert "job-success-metric.py netbox-autosync" in (ROOT / "services/netbox/autosync/netbox-autosync.service").read_text()
    assert 'job="wiki-publication"' in (ROOT / "windmill/f/wiki/freshness.py").read_text()
    # The delivery test pushes node_vmstat_oom_kill{instance="alert-delivery-test"}: HostOomKill must not filter it out.
    assert "{" not in by_name["HostOomKill"]["expr"] and 'instance="alert-delivery-test"' in guide
    # The critical one pushes etcd_server_has_leader{job="etcd",node="alert-delivery-test"}: EtcdNoLeader takes it, and
    # neither synthetic metric is on a dashboard (they never show on a panel).
    assert by_name["EtcdNoLeader"]["expr"] == 'etcd_server_has_leader{job="etcd"} == 0' and 'node="alert-delivery-test"} 0' in guide
    boards = " ".join(p.read_text() for p in (OBS / "dashboards").glob("*/*.json")) + (ROOT / "scripts/grafana-dashboards.py").read_text()
    assert "node_vmstat_oom_kill" not in boards and "etcd_server_has_leader" not in boards, "a delivery test series would show on a dashboard"


def memory_rules():
    """The memory rules of #717, replayed on fixtures: the cluster on 2026-12-21 (16.2 GiB used, 15.9 GiB left without
    the largest node, requests still fitting), a child process killed at its container's limit (no restart), a
    container at 95 % of its limit on a thrashing node and on a calm one. No existing rule weakened: the requests rule
    and HostOomKill keep their expressions."""
    rules = {r["alert"]: r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in g["rules"]}
    groups = {r["alert"]: g["name"] for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in g["rules"]}
    gib = 2 ** 30
    start, at = hm("12:00"), hm("14:00")
    # One hour for the use rule: it sits within 2 % of its threshold after rollout, and must not flap (review of #725).
    for name, wait in (("KubernetesMemoryNotN1ByUse", "1h"), ("ContainerOomKilled", "0m"), ("ContainerMemoryNearLimit", "15m")):
        assert groups[name] == "kubernetes" and rules[name]["for"] == wait and rules[name]["labels"] == {"severity": "warning"}, name
    assert 'container!=""' in rules["KubernetesMemoryNotN1ByUse"]["expr"] and 'container!=""' in rules["ContainerOomKilled"]["expr"], \
        "the pod-level cgroup series would count every container twice"
    assert "kube_pod_container_resource_requests" in rules["KubernetesMemoryNotN1"]["expr"], "the requests rule stays"
    assert rules["HostOomKill"]["expr"] == "increase_prometheus(node_vmstat_oom_kill[10m]) > 0"
    text = (OBS / "alerts.yml").read_text()
    assert "a container killed at its own limit is PodContainerRestarted" not in text, "the wrong comment about OOM and restarts"

    # N-1 by use: 31.8 GiB allocatable on three nodes, 15.9 GiB of it left without the largest (the report's figures).
    def cluster(used):
        nodes = [series_of(start, at, {"__name__": "kube_node_status_allocatable", "resource": "memory", "node": n}, size * gib)
                 for n, size in (("k3s-server-01", 15.9), ("k3s-server-02", 7.95), ("k3s-server-03", 7.95))]
        pods = [series_of(start, at, {"__name__": "container_memory_working_set_bytes", "namespace": "a", "pod": "p", "container": "c",
                                      "node": "k3s-server-01"}, used * gib),
                # the pod-level series (container="") of the same pod: never summed
                series_of(start, at, {"__name__": "container_memory_working_set_bytes", "namespace": "a", "pod": "p", "container": "",
                                      "node": "k3s-server-01"}, used * gib)]
        return nodes + pods
    assert firing(rules["KubernetesMemoryNotN1ByUse"], cluster(16.2), at) == {()}, "16.2 GiB used, 15.9 left: one node down does not fit"
    assert not firing(rules["KubernetesMemoryNotN1ByUse"], cluster(9.0), at), "9 GiB fits twice over (counted once, not twice)"
    assert not firing(rules["KubernetesMemoryNotN1ByUse"], [], at), "no series: the source alert's case"

    # A child process killed at the limit: the counter rises by one, the container never restarts.
    labels = {"__name__": "container_oom_events_total", "namespace": "monitoring", "pod": "alloy-0", "container": "alloy", "node": "k3s-server-02"}
    child = [series_of(start, at, labels, lambda t: 0.0 if t < hm("13:55") else 1.0),
             series_of(start, at, {**labels, "container": ""}, lambda t: 0.0 if t < hm("13:55") else 1.0)]
    expected = {tuple(sorted((k, v) for k, v in labels.items() if k != "__name__"))}
    assert firing(rules["ContainerOomKilled"], child, at) == expected, "one alert per container, not one more for the pod's cgroup"
    assert not firing(rules["ContainerOomKilled"], child, hm("14:10")), "an old kill is no new kill"
    first_seen = [series_of(hm("13:58"), at, labels, 3.0)]
    assert not firing(rules["ContainerOomKilled"], first_seen, at), "a counter collected for the first time above zero is no kill"

    # A container at 95 % of its 512 MiB limit; its node stalls 20 % of the time, 7 % (below MemoryStalling's 10 %, the
    # same threshold here), or 1 %.
    def near(node_share):
        def counter(t):
            return node_share * (t - start)
        c = {"namespace": "monitoring", "pod": "alloy-0", "container": "alloy"}
        return [series_of(start, at, {"__name__": "container_memory_working_set_bytes", **c, "node": "k3s-server-02"}, 0.95 * 512 * 2 ** 20),
                series_of(start, at, {"__name__": "container_memory_working_set_bytes", **c, "container": "", "node": "k3s-server-02"}, 0.95 * 512 * 2 ** 20),
                series_of(start, at, {"__name__": "kube_pod_container_resource_limits", **c, "resource": "memory", "node": "k3s-server-02"}, 512 * 2 ** 20),
                series_of(start, at, {"__name__": "node_pressure_memory_waiting_seconds_total", "instance": "k3s-server-02"}, counter),
                series_of(start, at, {"__name__": "node_pressure_memory_waiting_seconds_total", "instance": "k3s-server-01"}, lambda t: 0.5 * (t - start))]
    fired = firing(rules["ContainerMemoryNearLimit"], near(0.20), at)
    assert fired == {(("container", "alloy"), ("namespace", "monitoring"), ("node", "k3s-server-02"), ("pod", "alloy-0"))}, fired
    assert not firing(rules["ContainerMemoryNearLimit"], near(0.01), at), "near the limit on a calm node: not this rule (another node's pressure does not count)"
    assert not firing(rules["ContainerMemoryNearLimit"], near(0.07), at), "a slight stall of the node, below MemoryStalling's 10 %"
    assert "> 0.10" in rules["ContainerMemoryNearLimit"]["expr"] and "> 0.10" in rules["MemoryStalling"]["expr"], "one pressure threshold"
    for name in ("ContainerOomKilled", "ContainerMemoryNearLimit"):
        assert not firing(rules[name], [], at), f"{name}: no series, no alert"
    guide = (ROOT / "docs/guides/alerts.md").read_text()
    for name in ("KubernetesMemoryNotN1ByUse", "ContainerOomKilled", "ContainerMemoryNearLimit"):
        assert f"| `{name}` |" in guide, f"the guide's table does not explain {name}"


def memory_dashboards():
    """The dashboard corrections of #717: container series without the pod-level duplicate, the memory terms and the
    cluster row, the VM board's scope (the scraped runners and the validation guest), TrueNAS's ARC counted as
    reclaimable beside the raw figure."""
    def board(name):
        (path,) = (OBS / "dashboards").glob(f"*/{name}.json")
        return json.loads(path.read_text())

    def queries(b):
        return [t["expr"] for panel in b["panels"] for t in panel.get("targets", [])]
    for name in ("kubernetes", "rack-kubernetes", "homelab-overview"):
        for query in queries(board(name)):
            for selector in re.findall(r"\bcontainer_[a-z_]+(\{[^}]*\})?", query):
                # container!~"|POD" (KubernetesMemoryNotN1's own selector, anchored) leaves out the pod-level series too
                assert 'container!=""' in selector or 'container!~"|POD"' in selector, f"{name}: {query} merges the pod-level series with its containers"
    kubernetes = board("kubernetes")
    titles = [p["title"] for p in kubernetes["panels"]]
    for title in ("Memory: the cluster (all namespaces)", "Allocatable", "Allocated (requests)", "Observed use (pods)", "Estimated available (nodes)",
                  "Cache (nodes)", "Pressure (worst node)", "One node lost: what must fit", "Memory: per node", "Observed memory use per namespace",
                  "Observed memory use, top 10 pods", "Containers nearest their memory limit"):
        assert title in titles, title
    # The N-1 graph shows what each rule compares (review of #725): its requests line is KubernetesMemoryNotN1's left side.
    rules = {r["alert"]: r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in g["rules"]}
    n1 = {t["legendFormat"]: t["expr"] for t in next(p for p in kubernetes["panels"] if p["title"] == "One node lost: what must fit")["targets"]}
    need = n1["requests, plus the use of containers that request none"]
    assert rules["KubernetesMemoryNotN1"]["expr"].startswith(f"({need}) > "), "the graph's line differs from the rule's sum"
    assert rules["KubernetesMemoryNotN1ByUse"]["expr"].startswith(f'{n1["observed use (pods)"]} > ')
    capacity = n1["allocatable without the largest node"]
    assert rules["KubernetesMemoryNotN1"]["expr"].endswith(f" > {capacity}") and rules["KubernetesMemoryNotN1ByUse"]["expr"].endswith(f" > {capacity}")
    nearest = next(p for p in kubernetes["panels"] if p["title"] == "Containers nearest their memory limit")
    assert "max" not in nearest["fieldConfig"]["defaults"], "a ratio above 1 is shown, not clipped"
    terms = next(p for p in kubernetes["panels"] if p["title"] == "Terms")["options"]["content"]
    assert all(f"**{term}**" in terms for term in ("Allocated", "Observed use", "Estimated available", "Cache", "Pressure"))
    assert {link["url"] for link in kubernetes["links"]} == {"/d/virtual-machines", "/d/proxmox-hosts"}, "drill-down to guest and host"
    infra = (OBS / "infrastructure.alloy").read_text()
    jobs = set(re.findall(r'job_name\s*=\s*"(ci-runners|validation-guest)"', infra))
    vms = board("virtual-machines")
    variable = vms["templating"]["list"][0]["query"]["query"]
    assert jobs == {"ci-runners", "validation-guest"} and all(job in variable for job in jobs), variable
    assert all(job in query for query in queries(vms) if "$host" in query for job in jobs), "every panel of the VM board covers the scraped guests"
    runner_keep = re.search(r'prometheus.relabel "ci_runners".*?regex\s*=\s*"([^"]+)"', infra, re.S).group(1).replace("\\\\", "\\")
    for query in queries(vms):
        if "$host" in query and "node_disk_" not in query:
            for metric in re.findall(r"\bnode_[A-Za-z0-9_]+", query):
                assert re.fullmatch(runner_keep, metric), f"{metric}: not collected from the runners"
    truenas = next(p for p in board("truenas")["panels"] if p["title"] == "Memory")
    legends = {t["legendFormat"]: t["expr"] for t in truenas["targets"]}
    reclaimable = legends["estimated available, ARC counted as reclaimable"]
    assert 'kind="available"' in reclaimable and 'truenas_arc_bytes{job="truenas",kind="size"}' in reclaimable and "ignoring (kind)" in reclaimable
    assert legends["available, ARC counted as used (raw)"] == 'truenas_memory_bytes{job="truenas",kind="available"}', "the raw figure stays beside it"


def workstation_rules():
    """CPU pressure and swap (TASK-120), replayed: the workstation on 2026-12-07 (TASK-118's record: 12 CPUs saturated,
    load above 20, steal 11 to 12 %, 4 GiB of swap full, rebooted at 21:04), an ordinary day under the CPU budget, a
    host without swap; and the disk rule at the root filesystem's 76 % of that day and at 90 %. The pressure figures
    are not in the record (the host sent no metrics): saturation is modelled as a runnable task waiting 97 % of the
    time, the budgeted day as 30 % with one merge-gate unit at 80 % for 25 minutes (the host's pressure under the
    budget was not measured: TASK-120's open item)."""
    rules = {r["alert"]: r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in g["rules"]}
    expected = {"CpuPressureHigh": ("warning", "30m", "rate(node_pressure_cpu_waiting_seconds_total[5m]) > 0.60"),
                "CpuSaturated": ("critical", "15m", "rate(node_pressure_cpu_waiting_seconds_total[5m]) > 0.90"),
                "SwapFilling": ("warning", "30m", "(node_memory_SwapTotal_bytes - node_memory_SwapFree_bytes) / (node_memory_SwapTotal_bytes > 0) > 0.75"),
                "SwapNearlyFull": ("critical", "10m", "(node_memory_SwapTotal_bytes - node_memory_SwapFree_bytes) / (node_memory_SwapTotal_bytes > 0) > 0.95"),
                "DiskAlmostFull": ("warning", "15m", "(1 - node_filesystem_avail_bytes / node_filesystem_size_bytes) > 0.85")}
    # (DiskAlmostFull unchanged by TASK-125; disk_rules replays the new disk warnings)
    for name, (severity, wait, expr) in expected.items():
        assert (rules[name]["labels"]["severity"], rules[name]["for"], rules[name]["expr"]) == (severity, wait, expr), name
    # the collectors the rules read: pressure and meminfo on every agent, filesystem too
    collectors = yaml.safe_load((ROLE / "defaults/main.yml").read_text())["alloy_agent_collectors"]
    assert {"pressure", "meminfo", "filesystem"} <= set(collectors)
    host = {"instance": "mgmt-control-01"}
    gib = 2 ** 30

    def pressure(share_at):
        """A PSI counter (seconds waited) whose rate at t is share_at(t), sampled every 30 s."""
        def counter(t):
            return sum(share_at(s) * 30 for s in range(hm("12:00"), t, 30))
        return counter

    saturated = lambda t: 0.97 if hm("19:00") <= t < hm("21:04") else 0.20  # noqa: E731
    swap_free = lambda t: 4 * gib if t < hm("19:30") else max(0.0, 4 * gib * (1 - (t - hm("19:30")) / 1800))  # noqa: E731
    day = [series_of(hm("12:00"), hm("21:03"), {"__name__": "node_pressure_cpu_waiting_seconds_total", **host}, pressure(saturated)),
           series_of(hm("12:00"), hm("21:03"), {"__name__": "node_memory_SwapTotal_bytes", **host}, 4 * gib),
           series_of(hm("12:00"), hm("21:03"), {"__name__": "node_memory_SwapFree_bytes", **host}, swap_free)]
    at = hm("20:55")
    for name in ("CpuPressureHigh", "CpuSaturated", "SwapFilling", "SwapNearlyFull"):
        assert firing(rules[name], day, at) == {(("instance", "mgmt-control-01"),)}, f"{name} silent on 2026-12-07"
    assert not firing(rules["CpuSaturated"], day, hm("19:10")), "15 minutes first"
    # an ordinary day under the budget: pressure 30 %, one gate unit at 80 % for 25 minutes; swap 1 of 4 GiB
    gate = lambda t: 0.80 if hm("14:00") <= t < hm("14:25") else 0.30  # noqa: E731
    ordinary = [series_of(hm("12:00"), hm("18:00"), {"__name__": "node_pressure_cpu_waiting_seconds_total", **host}, pressure(gate)),
                series_of(hm("12:00"), hm("18:00"), {"__name__": "node_memory_SwapTotal_bytes", **host}, 4 * gib),
                series_of(hm("12:00"), hm("18:00"), {"__name__": "node_memory_SwapFree_bytes", **host}, 3 * gib)]
    for minute in range(hm("13:00"), hm("18:00"), 300):
        for name in ("CpuPressureHigh", "CpuSaturated", "SwapFilling", "SwapNearlyFull"):
            assert not firing(rules[name], ordinary, minute), f"{name} fires on an ordinary day at {minute}"
    # a host without swap: no series, no alert
    noswap = [series_of(hm("12:00"), hm("14:00"), {"__name__": n, "instance": "k3s-server-01"}, 0.0)
              for n in ("node_memory_SwapTotal_bytes", "node_memory_SwapFree_bytes")]
    assert not firing(rules["SwapNearlyFull"], noswap, hm("14:00")) and not firing(rules["SwapFilling"], noswap, hm("14:00"))
    # the disk: the workstation's root at 76 % (28 GB free) does not fire DiskAlmostFull (over 85 % for 15 minutes); 90 % does
    root = {"instance": "mgmt-control-01", "mountpoint": "/", "fstype": "ext4"}
    size = 117 * 10 ** 9

    def disk(used):
        return [series_of(hm("12:00"), hm("13:00"), {"__name__": "node_filesystem_size_bytes", **root}, size),
                series_of(hm("12:00"), hm("13:00"), {"__name__": "node_filesystem_avail_bytes", **root}, size * (1 - used))]
    assert not firing(rules["DiskAlmostFull"], disk(0.76), hm("13:00"))
    assert firing(rules["DiskAlmostFull"], disk(0.90), hm("13:00")) == {tuple(sorted(root.items()))}
    # the critical level holds the warning of the same host
    inhibit = yaml.safe_load(render_vm("alertmanager.yml.j2"))["inhibit_rules"]
    for source, target in (("CpuSaturated", "CpuPressureHigh"), ("SwapNearlyFull", "SwapFilling")):
        assert {"source_matchers": [f'alertname="{source}"'], "target_matchers": [f'alertname="{target}"'], "equal": ["instance"]} in inhibit
    guide = (ROOT / "docs/guides/alerts.md").read_text()
    for name in ("CpuPressureHigh", "CpuSaturated", "SwapFilling", "SwapNearlyFull"):
        assert f"| `{name}` |" in guide, f"the guide's table does not explain {name}"


def pgbackrest_rules():
    """The pgBackRest rules of #722, evaluated on what the members' textfile collector exports (every member the same
    repository series, the primary alone the archiver's): the age of each backup type, the stale archive at 45
    minutes, the waiting segments, the repository's own missing segments per timeline, the unreadable repository at
    30 minutes and the listing that failed."""
    rules = {r["alert"]: r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in g["rules"]}
    at, day = hm("12:00") + 30 * 86400, 86400

    def members(name, value, labels=None, start=None, only=("pg-01", "pg-02", "pg-03")):
        return [series_of(start if start is not None else at - 2 * day, at, {"__name__": name, "instance": member, **(labels or {})},
                          value, step=60) for member in only]

    def backups(full_age, diff_age):
        return (members("pgbackrest_backup_last_completed_timestamp_seconds", at - full_age, {"stanza": "doku-pg", "type": "full"})
                + members("pgbackrest_backup_last_completed_timestamp_seconds", at - diff_age, {"stanza": "doku-pg", "type": "diff"}))
    full, diff = rules["PostgreSQLFullBackupTooOld"], rules["PostgreSQLDifferentialBackupTooOld"]
    assert firing(full, backups(8 * day + 2 * 3600, 3600), at) == {()}, "the Sunday full missed: 8 days and 2 hours"
    assert not firing(full, backups(7 * day + 6 * 3600, 3600), at), "a full every Sunday"
    assert firing(diff, backups(3 * day, 2 * day + 2 * 3600), at) == {()}, "two differentials missed"
    assert not firing(diff, backups(3 * day, day + 3600), at) and not firing(diff, backups(day, day * 2 + 1800), at), \
        "a day's differential, and a late Monday's run within its hour"
    assert not firing(full, [], at) and not firing(diff, backups(3 * day, 3600)[:3], at), "a type never taken: NeverCompleted's"
    # The archiver, from the primary: 45 minutes without a segment (three archive_timeout) and its 15 minutes.
    stale = rules["PostgreSQLWALArchiveStale"]
    assert firing(stale, members("pgbackrest_archive_last_archived_timestamp_seconds", at - 3700, only=("pg-02",)), at) == {()}
    assert not firing(stale, members("pgbackrest_archive_last_archived_timestamp_seconds", at - 3000, only=("pg-02",)), at), \
        "50 minutes now, under 45 minutes 15 minutes ago"
    waiting = rules["PostgreSQLWALArchiveWaiting"]
    for count, since, fires in ((4, 11, True), (12, 30, True), (3, 60, False), (4, 5, False)):
        series = members("pgbackrest_archive_ready_segments", 0, only=("pg-02",))[0]
        series = (series[0], [(t, float(count) if t >= at - since * 60 else 0.0) for t, _ in series[1]])
        assert bool(firing(waiting, [series], at)) == fires, (count, since)
    # Missing segments per timeline: the timeline named, one alert each; a member's 0 does not hide another's count.
    missing = rules["PostgreSQLWALSegmentsMissing"]
    figures = (members("pgbackrest_archive_missing_segments", 0, {"timeline": "00000017"}, only=("pg-02",))
               + members("pgbackrest_archive_missing_segments", 2, {"timeline": "00000018"}, only=("pg-02",))
               + members("pgbackrest_archive_missing_segments", 0, {"timeline": "00000018"}, only=("pg-01",)))
    assert firing(missing, figures, at) == {(("timeline", "00000018"),)}, firing(missing, figures, at)
    assert not firing(missing, figures[:1], at) and not firing(missing, [], at)
    # The repository: unreadable for 30 minutes on every member; one member reading it is enough.
    unreadable = rules["PostgreSQLBackupRepositoryUnreadable"]
    assert firing(unreadable, members("pgbackrest_info_success", 0, start=at - 31 * 60), at) == {()}
    assert not firing(unreadable, members("pgbackrest_info_success", 0, start=at - 25 * 60), at), "under 30 minutes"
    readable = members("pgbackrest_info_success", 0, only=("pg-01", "pg-03")) + members("pgbackrest_info_success", 1, only=("pg-02",))
    assert not firing(unreadable, readable, at)
    unlisted = rules["PostgreSQLWALArchiveUnlisted"]
    assert firing(unlisted, members("pgbackrest_archive_listing_success", 0, only=("pg-02",)), at) == {()}
    assert not firing(unlisted, members("pgbackrest_archive_listing_success", 1, only=("pg-02",)), at)
    # The dashboard plots the failures per hour, not the cumulative counter since the statistics reset.
    board = json.loads((OBS / "dashboards/Maintenance/backups.json").read_text())
    exprs = [target["expr"] for panel in board["panels"] for target in panel.get("targets", [])]
    assert any("increase(pgbackrest_archive_failed_count[1h])" in e for e in exprs), exprs
    assert not [e for e in exprs if "pgbackrest_archive_failed_count" in e and "increase(" not in e], "never the raw counter"
    print("PASS: pgBackRest rules (#722): full backup late after 8 days, differential after 2, the archive stale at 45 "
          "minutes, 4 segments waiting for 10 minutes, missing segments per timeline, the repository unreadable for 30 "
          "minutes, the listing failed; failed archive pushes plotted per hour")


def penpot_copy_capacity_rules():
    """#748 (#743: the copy's quota 50 -> 25 GiB, the bucket's 20 once plus 5): PenpotAssetsRemovedLarge fires when the
    bytes the copy keeps in removed/ outgrow the bucket's and 1 GiB (the floor: a small bucket stays quiet), on the one
    sample per run each figure has; and the copy's
    dataset at 80 % of its 25 GiB raises TrueNASQuotaFilling, which covers every dataset with a quota."""
    rules = {r["alert"]: r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in g["rules"]}
    rule = rules["PenpotAssetsRemovedLarge"]
    assert rule["labels"] == {"severity": "warning"} and rule["for"] == "1h"
    job = {"job": "penpot-assets-copy"}
    start, at = hm("00:20"), hm("12:20")
    MiB = 1024 ** 2

    def runs(source, removed, until=at):
        hours = range(start, until + 1, 3600)
        return [({"__name__": "homelab_penpot_assets_copy_source_bytes", **job}, [(t, float(source(t))) for t in hours]),
                ({"__name__": "homelab_penpot_assets_copy_removed_bytes", **job}, [(t, float(removed(t))) for t in hours])]
    # removed/ grows 150 MiB a run, passes the bucket's 1200 MiB at 09:20 and stays past it: fires an hour later.
    growing = runs(lambda t: 1200 * MiB, lambda t: (t - start) // 3600 * 150 * MiB)
    assert firing(rule, growing, at) == {(("job", "penpot-assets-copy"),)}, "removed/ larger than the bucket"
    assert not firing(rule, growing, hm("09:50")) and firing(rule, growing, hm("10:20")), "after its hour, not before"
    assert not firing(rule, runs(lambda t: 1200 * MiB, lambda t: 1190 * MiB), at), "as large as the bucket at most"
    # The floor: a bucket of 1 MiB (today's size) with a deleted project of 2 MiB, or of 900 MiB, stays quiet; past 1 GiB
    # of removed/ the comparison counts again.
    assert not firing(rule, runs(lambda t: 1 * MiB, lambda t: 2 * MiB), at), "a small removal under the floor"
    assert not firing(rule, runs(lambda t: 1 * MiB, lambda t: 1024 * MiB), at), "1 GiB exactly is not above the floor"
    assert firing(rule, runs(lambda t: 1 * MiB, lambda t: 1100 * MiB), at), "past the floor and the bucket"
    # Samples an hour apart: the comparison holds between runs, and still two hours after the last one.
    assert firing(rule, runs(lambda t: 2048 * MiB, lambda t: 3072 * MiB, until=hm("10:20")), at), "between the hourly samples"
    assert not firing(rule, [], at) and not firing(rule, runs(lambda t: 1 * MiB, lambda t: 2048 * MiB)[1:], at), "both sizes needed"
    script = (ROOT / "services/penpot/assets-backup.yaml").read_text()
    for metric in ("homelab_penpot_assets_copy_source_bytes", "homelab_penpot_assets_copy_removed_bytes"):
        assert metric.split("homelab_penpot_assets_copy_")[1] in script and metric in rule["expr"], metric
    filling = rules["TrueNASQuotaFilling"]
    GiB = 1024 ** 3
    dataset = {"job": "truenas", "dataset": "backup-pool/backups/penpot-assets"}

    def nas(used):
        minutes = range(at - 7200, at + 1, 60)
        return [({"__name__": "truenas_dataset_used_bytes", **dataset}, [(t, float(used)) for t in minutes]),
                ({"__name__": "truenas_dataset_quota_bytes", **dataset}, [(t, float(25 * GiB)) for t in minutes])]
    assert firing(filling, nas(21 * GiB), at) == {(("dataset", dataset["dataset"]), ("job", "truenas"))}, "84 % of 25 GiB"
    assert not firing(filling, nas(20 * GiB), at), "80 %: the bucket full once, nothing removed"
    print("PASS: Penpot's copy at 25 GiB (#748): removed/ larger than the bucket fires after an hour on the hourly "
          "figures, both sizes needed; the dataset at 84 % of its quota raises TrueNASQuotaFilling, at 80 % not")


def relabel(block, labels):
    """The rules of one prometheus.relabel block applied to one series' labels, as Alloy does: keep, drop, replace (a
    full match of the joined source labels, separator ";"), labeldrop. None when the series is dropped."""
    labels = dict(labels)
    for rule in re.findall(r"rule \{(.*?)\n\t\}", block, re.S):
        fields = dict(re.findall(r'(\w+)\s*=\s*("(?:[^"\\]|\\.)*"|\[[^\]]*\])', rule))
        regex = json.loads(fields.get("regex", '"(.*)"'))  # Alloy's default
        action = json.loads(fields.get("action", '"replace"'))
        sources = json.loads(fields.get("source_labels", "[]"))
        joined = ";".join(labels.get(s, "") for s in sources)
        if action == "keep" and not re.fullmatch(regex, joined):
            return None
        if action == "drop" and re.fullmatch(regex, joined):
            return None
        if action == "replace" and re.fullmatch(regex, joined):
            labels[json.loads(fields["target_label"])] = json.loads(fields["replacement"])
        if action == "labeldrop":
            labels = {k: v for k, v in labels.items() if not re.fullmatch(regex, k)}
    return labels


def access_point():
    """The access point (TP-Link EAP720, #1044), checked without helm: what is asked over SNMP v2c (the interface table,
    the clients' count and nothing else of TP-Link's tree), what is kept, the community written by the role and never in
    Git, the two alerts replayed, the dashboard asking only for what is kept, NetBox and the deployment command."""
    snmp = yaml.safe_load((OBS / "snmp.yml").read_text())
    module = snmp["modules"]["eap_if"]
    clients = "1.3.6.1.4.1.11863.10.1.1.1.0"
    assert all(oid.startswith("1.3.6.1.2.1.2.2.1.") for oid in module["walk"]) and module["get"] == ["1.3.6.1.2.1.1.3.0", clients]
    # Of TP-Link's tree only the count itself: the table below it holds the clients' addresses, never read or stored.
    vendor = re.findall(r"1\.3\.6\.1\.4\.1\.11863[0-9.]*", yaml.safe_dump(module))
    assert set(vendor) == {clients, clients[:-2]} and not any(o.startswith("1.3.6.1.4.1") for o in module["walk"]), vendor
    ifdescr = "1.3.6.1.2.1.2.2.1.2"
    assert ifdescr in module["walk"], "the interfaces by name"
    interface = [m for m in module["metrics"] if m["oid"].startswith("1.3.6.1.2.1.2.2.1.")]
    assert {m["oid"] for m in interface} | {ifdescr} == set(module["walk"])
    assert all(m["lookups"] == [{"labels": ["ifIndex"], "labelname": "ifDescr", "oid": ifdescr, "type": "DisplayString"}] for m in interface)
    names = {m["name"] for m in module["metrics"]}
    assert names == {"sysUpTime", "eapClientCount", "ifSpeed", "ifOperStatus", "ifInOctets", "ifOutOctets", "ifInUcastPkts",
                     "ifOutUcastPkts", "ifInDiscards", "ifOutDiscards", "ifInErrors", "ifOutErrors"}, names
    assert "auths" not in (OBS / "snmp.yml").read_text().replace("# ", "") and "community" not in yaml.safe_dump(snmp), "no sign-in in Git"
    # The collector: its own component and sign-in file, once a minute, every metric of the module kept, the four
    # interfaces by name, the series without an interface kept, the radios' duplicates and the rest dropped.
    infra = (OBS / "infrastructure.alloy").read_text()
    exporter = infra.split('prometheus.exporter.snmp "access_point" {')[1].split("\n}\n")[0]
    assert 'config_files = ["/etc/alloy/snmp.yml", "/etc/alloy-snmp/access-point.yml"]' in exporter
    assert 'address = "192.168.0.2"' in exporter and 'module  = "eap_if"' in exporter and 'auth    = "access_point_v2c"' in exporter
    scrape = infra.split('prometheus.scrape "access_point" {')[1].split("\n}\n")[0]
    assert 'scrape_interval = "60s"' in scrape and "prometheus.relabel.access_point.receiver" in scrape
    block = infra.split('prometheus.relabel "access_point" {')[1].split("\n}\n")[0]
    base = {"instance": "access_point", "job": "prometheus.scrape.access_point"}
    for name in sorted(names | {"up"}):
        kept = relabel(block, {"__name__": name, **base, **({"ifIndex": "11", "ifDescr": "wifi0"} if name.startswith("if") else {})})
        assert kept is not None and kept["job"] == kept["instance"] == "access-point", name
    for descr, kept in (("eth0", True), ("br0", True), ("wifi0", True), ("wifi1", True), ("ath0", False), ("ath10", False), ("lo", False)):
        assert (relabel(block, {"__name__": "ifOutOctets", **base, "ifIndex": "1", "ifDescr": descr}) is not None) == kept, descr
    assert relabel(block, {"__name__": "snmp_scrape_duration_seconds", **base}) is None
    # The community: from the store's environment, through a script, into a file Alloy alone reads; never logged.
    tasks = {t["name"]: t for t in yaml.safe_load((ROLE / "tasks/main.yml").read_text())}
    write = tasks["Write the access point's community"]
    copy = write["ansible.builtin.copy"]
    assert write["no_log"] is True and (copy["dest"], copy["owner"], copy["group"], copy["mode"]) == ("/etc/alloy-snmp/access-point.yml", "root", "alloy", "0640")
    assert "scripts/access-point-snmp-auth.py" in copy["content"] and write["notify"] == "Restart Alloy"
    require = tasks["Require the access point's community for the infrastructure probes"]
    assert "'SNMP_COMMUNITY'" in require["ansible.builtin.assert"]["that"] and "/access-point" in require["ansible.builtin.assert"]["fail_msg"]
    assert all(tasks[n]["when"] == "alloy_agent_infrastructure | bool" for n in (write["name"], require["name"]))
    script = ROOT / "scripts/access-point-snmp-auth.py"
    made = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, env={"SNMP_COMMUNITY": 'synthetic: "x"'})
    assert made.returncode == 0 and yaml.safe_load(made.stdout) == {"auths": {"access_point_v2c": {"version": 2, "community": 'synthetic: "x"'}}}
    for env in ({}, {"SNMP_COMMUNITY": ""}, {"SNMP_COMMUNITY": "two\nlines"}):
        refused = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, env=env)
        assert refused.returncode != 0 and refused.stdout == "" and "SNMP_COMMUNITY" in refused.stderr, env
    assert "scripts/secrets.py run /switch /garage /access-point -- make observability-agents" in MAKEFILE
    # The alerts: only what is kept, the access point's job only; replayed on series as the scrape serves them.
    rules = {r["alert"]: r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in g["rules"]}
    silent, errors = rules["AccessPointSilent"], rules["AccessPointTransmitErrors"]
    for rule in (silent, errors):
        assert set(re.findall(r"\b(?:if[A-Z][A-Za-z]+|sysUpTime|eapClientCount)\b", rule["expr"])) - {"ifDescr", "ifIndex"} <= names and 'job="access-point"' in rule["expr"]
        assert rule["labels"] == {"severity": "warning"}
    assert silent["for"] == "5m" and errors["for"] == "30m"
    t0 = 1_766_800_000
    assert firing(silent, [], t0) == {(("job", "access-point"),)}, "no answer: silent"
    up = ({"__name__": "sysUpTime", "job": "access-point", "instance": "access-point"}, [(t, 1e6 + t - t0) for t in range(t0 - 3600, t0 + 1, 60)])
    assert not firing(silent, [up], t0)

    def radio(name, frames_per_s, share, start=t0 - 7200, errors_from=None):
        labels = {"job": "access-point", "instance": "access-point", "ifIndex": {"wifi0": "11", "wifi1": "13"}[name], "ifDescr": name}
        times = range(start, t0 + 1, 60)
        sent = [(t, frames_per_s * (t - start)) for t in times]
        lost = [(t, share * frames_per_s * max(0, t - (errors_from or start))) for t in times]
        return [({"__name__": "ifOutUcastPkts", **labels}, sent), ({"__name__": "ifOutErrors", **labels}, lost)]
    wifi1 = (("ifDescr", "wifi1"), ("ifIndex", "13"), ("instance", "access-point"), ("job", "access-point"))
    assert firing(errors, radio("wifi0", 400, 0.011) + radio("wifi1", 300, 0.06), t0) == {wifi1}, "6 % for an hour fires"
    assert not firing(errors, radio("wifi0", 400, 0.011), t0), "the measured 1.1 % does not"
    assert not firing(errors, radio("wifi1", 3, 0.5), t0), "half of 3 frames a second: too few to judge"
    assert not firing(errors, radio("wifi1", 300, 0.06, errors_from=t0 - 20 * 60), t0), "20 minutes of errors: not yet"
    assert not firing(errors, [({"__name__": "ifOutUcastPkts", "job": "access-point", "ifDescr": "eth0"}, [(t, 1e5 * (t - t0 + 7200)) for t in range(t0 - 7200, t0 + 1, 60)]),
                               ({"__name__": "ifOutErrors", "job": "access-point", "ifDescr": "eth0"}, [(t, 1e4 * (t - t0 + 7200)) for t in range(t0 - 7200, t0 + 1, 60)])], t0), "the uplink is not a radio"
    # The dashboard: Network folder, the access point's job only, only what is kept, and where a rate cannot be trusted.
    board = json.loads((OBS / "dashboards/Network/access-point.json").read_text())
    asked = [t["expr"] for panel in board["panels"] for t in panel.get("targets", [])]
    named = {n for q in asked for n in re.findall(r"\b(?:if[A-Z][A-Za-z]+|sysUpTime|eapClientCount|up)\b", q)} - {"ifIndex", "ifDescr"}
    assert board["uid"] == "access-point" and len(named) >= 9 and named <= names | {"up"}, sorted(named)
    assert all('job="access-point"' in q for q in asked) and all(p["datasource"]["uid"] == "prometheus" for p in board["panels"] if p["type"] not in ("row", "text"))
    read_me = next(p["options"]["content"] for p in board["panels"] if p["type"] == "text")
    assert "570 Mbit/s" in read_me and "14 s" in read_me and "not confirmed" in read_me and "SNMP agent" in read_me
    assert all("570 Mbit/s" in p["description"] for p in board["panels"] if any("Octets" in t["expr"] for t in p.get("targets", [])))
    # NetBox: monitored, the SNMP read declared.
    inventory = yaml.safe_load((ROOT / "services/netbox/inventory.yaml").read_text())
    device = next(d for d in inventory["devices"] if d["name"] == "access-point")
    assert "SNMP" in device["description"] and len(device["description"]) <= 200
    assert {"name": "SNMP", "protocol": "udp", "ports": [161]}.items() <= next(s for s in inventory["device_services"]["access-point"] if s["name"] == "SNMP").items()
    print("PASS: the access point over SNMP v2c (#1044): the interface table by name and the clients' count only, its own "
          "sign-in file from the store, both alerts replayed, its dashboard, NetBox")


def penpot_memory_rules():
    """#758 (after #754): the backend's heap and its container are two failures, each with its rule, replayed on series
    as the scrape and cadvisor serve them. A heap whose floor after collections stays above 85 % of its maximum fires; a
    busy heap that collects back down does not, however high its peaks. The container near its limit fires on its own
    (no node pressure needed), another namespace's container does not; throttling over a quarter of the periods fires,
    a little does not; one restart fires."""
    by = {r["alert"]: r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in g["rules"]}
    t0, mib = 1_766_400_000, 1 << 20
    jvm = {"job": "penpot", "instance": "penpot"}

    def series(labels, name, value, until=t0 + 3 * 3600, step=60):
        return ({"__name__": name, **labels}, [(t, float(value(t) if callable(value) else value)) for t in range(t0, until + 1, step)])

    def heap(floor, peak):
        # a sawtooth: the heap fills to `peak` in ten minutes, a collection brings it back to `floor`
        return [series({**jvm, "area": "heap"}, "jvm_memory_bytes_used", lambda t: floor + (peak - floor) * ((t - t0) % 600) / 600),
                series({**jvm, "area": "heap"}, "jvm_memory_bytes_max", 1792 * mib),
                series({**jvm, "area": "nonheap"}, "jvm_memory_bytes_used", 300 * mib)]
    high = by["PenpotHeapAfterGCHigh"]
    assert high["for"] == "15m" and high["labels"]["severity"] == "warning"
    key = {(("area", "heap"), ("instance", "penpot"), ("job", "penpot"))}
    assert firing(high, heap(1650 * mib, 1790 * mib), t0 + 3600) == key, "92 % after every collection: the heap is full"
    assert not firing(high, heap(700 * mib, 1780 * mib), t0 + 3600), "peaks at 99 %, back to 39 %: a heap at work"
    assert not firing(high, heap(1500 * mib, 1700 * mib), t0 + 3600), "84 % after collections: under the line"
    assert not firing(high, heap(1650 * mib, 1790 * mib), t0 + 10 * 60), "not before its 15 minutes"

    pod = {"namespace": "penpot", "pod": "penpot-backend-6d9f-x2kqz", "container": "penpot-backend"}
    near = by["PenpotBackendNearMemoryLimit"]
    limit = series({**pod, "resource": "memory"}, "kube_pod_container_resource_limits", 3 << 30)

    def wss(labels, gib):
        return series(labels, "container_memory_working_set_bytes", gib * (1 << 30))
    assert firing(near, [wss(pod, 2.8), limit], t0 + 3600) == {tuple(sorted(pod.items()))}, "93 % of the limit"
    assert not firing(near, [wss(pod, 2.5), limit], t0 + 3600), "83 %"
    other = {"namespace": "openproject", "pod": "openproject-web-1", "container": "openproject"}
    assert not firing(near, [wss(other, 2.9), series({**other, "resource": "memory"}, "kube_pod_container_resource_limits", 3 << 30)], t0 + 3600)
    assert "node_pressure" not in near["expr"], "the backend's limit alone, unlike ContainerMemoryNearLimit"

    throttled = by["PenpotBackendCPUThrottled"]
    assert firing(throttled, [series(pod, "container_cpu_cfs_throttled_periods_total", lambda t: 3.0 * (t - t0))], t0 + 3600)
    assert not firing(throttled, [series(pod, "container_cpu_cfs_throttled_periods_total", lambda t: 1.0 * (t - t0))], t0 + 3600)
    # The restart is the generic rules' (review 1 of #758: no Penpot duplicate): PodContainerRestarted names the reason.
    assert "PenpotBackendRestarted" not in by and {"PodContainerRestarted", "ContainerOomKilled"} <= set(by)
    restart = by["PodContainerRestarted"]["expr"]
    assert "kube_pod_container_status_last_terminated_reason" in restart and "{{ $labels.reason }}" in by["PodContainerRestarted"]["annotations"]["summary"]
    assert "namespace" not in restart.split("kube_pod_container_status_restarts_total", 1)[1].split("]", 1)[0], "every namespace, penpot's too"
    for name in ("PenpotHeapAfterGCHigh", "PenpotBackendNearMemoryLimit"):
        assert "Memory: heap or container" in by[name]["annotations"]["summary"], name
    guide = (ROOT / "docs/guides/penpot.md").read_text()
    assert "### Memory: heap or container" in guide and "make penpot-persistence-check" in guide

    # Loki's rules (review 1 of #758): each one's stream selector and line filters, on lines of the shapes #754's
    # diagnosis read in Loki. The backend's 500: app.http.errors with hint="unexpected error", the exception on a later
    # line, no method named; the MCP server: "Changes could not be saved", update-file and :status 500 on one line.
    log = {r["alert"]: r for g in yaml.safe_load((OBS / "log-alerts.yml").read_text())["groups"] for r in g["rules"]}

    def matches(expr, container, line):
        selector = re.search(r'container(=~?)"([^"]*)"', expr)
        if not (container == selector.group(2) if selector.group(1) == "=" else re.fullmatch(selector.group(2), container)):
            return False
        for op, text in re.findall(r'(\|=|\|~|!=|!~)\s*"((?:[^"\\]|\\.)*)"', expr):
            pattern = text.encode().decode("unicode_escape")
            found = (pattern in line) if op in ("|=", "!=") else bool(re.search(pattern, line))
            if found != (op in ("|=", "|~")):
                return False
        return True
    rules = ("PenpotBackendOutOfMemory", "PenpotBackendUnexpectedError", "PenpotSaveFailed")
    assert {r["alert"] for g in yaml.safe_load((OBS / "log-alerts.yml").read_text())["groups"] if g["name"] == "penpot" for r in g["rules"]} == set(rules)
    assert all('{namespace="penpot", container=' in log[r]["expr"] and log[r]["expr"].endswith("[10m])) > 0") for r in rules)
    assert log["PenpotBackendOutOfMemory"]["labels"]["severity"] == "critical"
    # Where to read the lines: Loki through Grafana's Explore (redacted), never the pods' raw logs while #742 is open
    # (the Valkey credential appears in them).
    for r in rules:
        summary = log[r]["annotations"]["summary"]
        assert "kubectl" not in summary and " logs " not in summary, (r, summary)
    for r in ("PenpotBackendUnexpectedError", "PenpotSaveFailed"):
        selector = re.search(r"\{[^}]*\}", log[r]["expr"]).group(0)
        assert "Grafana, Explore, Loki, " + selector in log[r]["annotations"]["summary"], r
    backend, mcp = "penpot-backend", "penpot-mcp"
    lines = [  # (container, line): which of the three rules it counts for
        (backend, "[2026-12-22 11:37:49.312] E app.http.errors hint=\"unexpected error\", request-id=7f3c", (False, True, False)),
        (backend, "java.lang.OutOfMemoryError: Java heap space", (True, False, False)),
        (backend, "\tat app.common.fressian$encode.invokeStatic(fressian.clj:353)", (False, False, False)),
        (mcp, "2026-12-22T11:37:49.402Z ERROR Changes could not be saved {:method update-file, :status 500, :commit 1b2c}", (False, False, True)),
        (backend, "[2026-12-22 11:52:10.004] I app.rpc.commands.files-update - event=\"update-file\", revn=12, changes=4", (False, False, False)),
        (backend, "[2026-12-22 11:52:11.004] W app.http.errors hint=\"not found\"", (False, False, False)),
        (backend, "[2026-12-22 12:01:45.000] I app.main - welcome to penpot", (False, False, False)),
        ("penpot-frontend", "Changes could not be saved", (False, False, False)),
        (mcp, "java.lang.OutOfMemoryError in a quoted report", (False, False, False)),
    ]
    for container, line, wanted in lines:
        assert tuple(matches(log[r]["expr"], container, line) for r in rules) == wanted, (container, line)
    guide_logs = guide.split("### Memory: heap or container", 1)[1].split("\n### ", 1)[0]
    assert "#754" in guide_logs and "line shapes" in guide_logs, "the guide says what the log rules were checked against"
    print("PASS: Penpot's memory (#758): a heap full after its collections fires, a busy one does not; the container near its "
          "limit and throttling have their rule, the restart is PodContainerRestarted's; the out-of-memory, unexpected-error and "
          "failed-save log rules match their lines and containers only")


def penpot_removal_rule():
    """PenpotAssetsRemovalsHigh (#685, review round 3), evaluated on the figures the copy pushes once per run: a bucket
    shrinking 5 % per run (each run passes the copy's 20 % guard) fires within the day; Penpot's own few removals a day
    and a single small removal do not; nothing pushed, nothing fires (the copy's freshness alert covers a copy that
    does not run)."""
    rules = {r["alert"]: r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in g["rules"]}
    rule = rules["PenpotAssetsRemovalsHigh"]
    assert rule["labels"] == {"severity": "warning"} and rule["for"] == "0m"
    job = {"job": "penpot-assets-copy"}
    start, at = hm("00:20"), hm("23:20")

    def runs(copy_at, removed_at):
        hours = range(start, at + 1, 3600)
        return [({"__name__": "homelab_penpot_assets_copy_removed_objects", **job}, [(t, float(removed_at(t))) for t in hours]),
                ({"__name__": "homelab_penpot_assets_copy_copy_objects", **job}, [(t, float(copy_at(t))) for t in hours])]

    def size(t):
        return round(400 * 0.95 ** ((t - start) // 3600))
    shrinking = runs(size, lambda t: 0 if t == start else size(t - 3600) - size(t))
    assert firing(rule, shrinking, at) == {(("job", "penpot-assets-copy"),)}, "5 % per run: each passes the guard, the day does not"
    assert not firing(rule, runs(lambda t: 400, lambda t: 1 if (t - start) % 7200 == 0 else 0), at), "Penpot's garbage collection"
    assert not firing(rule, runs(lambda t: 30, lambda t: 5 if t == at else 0), at), "under 20 objects"
    assert not firing(rule, [], at)
    script = (ROOT / "services/penpot/assets-backup.yaml").read_text()
    for metric in ("homelab_penpot_assets_copy_removed_objects", "homelab_penpot_assets_copy_copy_objects"):
        assert metric in script and metric in rule["expr"], metric
    assert 'job="penpot-assets-copy"' in script
    # PenpotAssetsCopyFiguresMissing (review round 4): no figure for 3 hours plus its hour, once Penpot runs; silent while
    # a run sends one, and before Penpot is deployed.
    missing = rules["PenpotAssetsCopyFiguresMissing"]
    assert missing["labels"] == {"severity": "warning"} and missing["for"] == "1h"
    backend = ({"__name__": "kube_deployment_spec_replicas", "namespace": "penpot", "deployment": "penpot-backend"},
               [(t, 1.0) for t in range(start - 6 * 3600, at + 1, 60)])
    sent = ({"__name__": "homelab_penpot_assets_copy_source_objects", **job}, [(t, 400.0) for t in range(start, at + 1, 3600)])
    assert firing(missing, [backend], at), "nothing arrives while Penpot runs"
    assert not firing(missing, [backend, sent], at), "an hourly figure"
    assert not firing(missing, [], at), "Penpot not deployed"
    last = ({"__name__": "homelab_penpot_assets_copy_source_objects", **job}, [(at - 3 * 3600 - 30 * 60, 400.0)])
    assert not firing(missing, [backend, last], at), "the last figure 3.5 hours ago: within the 3 hours plus the hour"
    assert "homelab_penpot_assets_copy_source_objects" in script


def disk_rules():
    """Disk warnings (TASK-125), replayed: the workstation's root from 53 % to 76 % of 118 GB, in three days and in six (the
    record says "the days before 2026-12-07"); the flat k3s roots (56 and 52 %); pve-compute emptied from 71 to 35 %;
    a Proxmox host at 45 % taking an 8 GB ISO and a 15 GB backup that is freed; a tmpfs /tmp filling in 20 minutes.
    Fill figures: the lead's read of VictoriaMetrics, 30 days, 2026-12-07."""
    rules = {r["alert"]: r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in g["rules"]}
    filling, full, tmpfs = rules["DiskFillingUp"], rules["DiskAlmostFull"], rules["TmpfsFilling"]
    assert (filling["labels"]["severity"], filling["for"]) == ("warning", "1h")
    assert (full["labels"]["severity"], full["for"], full["expr"]) == ("warning", "15m", "(1 - node_filesystem_avail_bytes / node_filesystem_size_bytes) > 0.85")
    assert (tmpfs["labels"]["severity"], tmpfs["for"]) == ("warning", "10m")
    day, start, step = 86400, 10 * 86400, 240  # under the 5-minute staleness

    def disk(instance, mountpoint, size, used_at, end, fstype="ext4"):
        labels = {"instance": instance, "mountpoint": mountpoint, "fstype": fstype}
        return [series_of(start, end, {"__name__": "node_filesystem_size_bytes", **labels}, size, step=step),
                series_of(start, end, {"__name__": "node_filesystem_avail_bytes", **labels}, lambda t: size * (1 - used_at(t)), step=step)]

    def first_firing(rule, series, since, until, every=3600):
        for at in range(since, until + 1, every):
            if firing(rule, series, at):
                return at
        return None

    # The workstation: bursts every 3 hours (sessions, clones, gates), from 53 % to 76 % in `days`, the warning before 76 %.
    for days, branch in ((3, "predicted"), (6, "over 75 %")):
        span = days * day

        def used(t, span=span):
            done = min(1.0, ((t - start) // 10800 * 10800) / span)
            return 0.53 + 0.23 * done
        ws = disk("mgmt-control-01", "/", 118e9, used, start + span)
        at = first_firing(filling, ws, start + day, start + span)
        assert at is not None, f"DiskFillingUp silent on a {days}-day fill to 76 %"
        assert used(at) < 0.76, (days, used(at))
        if branch == "predicted":
            assert used(at) < 0.75, f"the 3-day fill should warn on its rate, before the static branch: {used(at):.3f}"
        assert not firing(full, ws, start + span), "76 % is not DiskAlmostFull's"
        print(f"PASS: the workstation's {days}-day fill to 76 % warns at {used(at):.1%} ({branch}), {(start + span - at) / 3600:.0f} h before it got there")
    # The other hosts as read: none fires, at any hour of a week.
    week = start + 7 * day
    quiet = (disk("k3s-server-01", "/", 40e9, lambda t: 0.56, week) + disk("k3s-server-02", "/", 40e9, lambda t: 0.52, week)
             + disk("pve-compute", "/", 100e9, lambda t: max(0.35, 0.71 - 0.05 * ((t - start) // 21600) * 21600 / day), week)
             + disk("pve-core", "/", 100e9, lambda t: 0.45 + (0.08 if t >= start + 2 * day else 0.0)
                    + (0.15 if start + 4 * day <= t < start + 4 * day + 7200 else 0.0), week))
    for rule in (filling, full):
        assert first_firing(rule, quiet, start + day, week, every=3 * 3600) is None, rule["alert"]
    # tmpfs /tmp: 30 % to full in 20 minutes; its own alert fires, the day-scale rule does not.
    noon = start + day

    def tmp_used(t):
        return 0.30 if t < noon else min(1.0, 0.30 + 0.70 * (t - noon) / 1200)
    tmp = [series_of(start, noon + 3600, {"__name__": n, "instance": "mgmt-control-01", "mountpoint": "/tmp", "fstype": "tmpfs"},
                     (lambda t: 7.6e9) if n.endswith("size_bytes") else (lambda t: 7.6e9 * (1 - tmp_used(t))), step=60)
           for n in ("node_filesystem_size_bytes", "node_filesystem_avail_bytes")]
    assert firing(tmpfs, tmp, noon + 1800) == {(("fstype", "tmpfs"), ("instance", "mgmt-control-01"), ("mountpoint", "/tmp"))}
    assert not firing(tmpfs, tmp, noon - 60) and not firing(filling, tmp, noon + 3600)
    steady = [(labels, [(t, v if labels["__name__"].endswith("size_bytes") else 7.6e9 * 0.4) for t, v in samples]) for labels, samples in tmp]
    assert not firing(tmpfs, steady, noon + 3600)
    # The runbook: on the workstation the cleanup command, dry run first; elsewhere the text as it was.
    workstation = '{{ if eq $labels.instance "agent-compute-01" }}'
    for rule in (filling, full, tmpfs):
        summary = rule["annotations"]["summary"]
        assert summary.count(workstation) == 1 and summary.endswith("{{ end }}"), rule["alert"]
        inner = summary[summary.index(workstation):]
        assert inner.index("make lead-cleanup ") < inner.index("make lead-cleanup-apply LEAD_CLEANUP_APPROVED=yes"), rule["alert"]
    assert full["annotations"]["summary"].split(workstation)[0] == "{{ $labels.instance }} {{ $labels.mountpoint }} is over 85% full"
    make = (ROOT / "Makefile").read_text()
    assert "\nlead-cleanup:" in make and '$(LEAD_CLEANUP_APPROVED)" = yes' in make
    # one disk, one message: the higher level holds the lower; the guide explains each
    inhibit = yaml.safe_load(render_vm("alertmanager.yml.j2"))["inhibit_rules"]
    for source, target in (("DiskAlmostFull", "DiskFillingUp"), ("TmpfsFilling", "DiskAlmostFull")):
        assert {"source_matchers": [f'alertname="{source}"'], "target_matchers": [f'alertname="{target}"'], "equal": ["instance", "mountpoint"]} in inhibit
    guide = (ROOT / "docs/guides/alerts.md").read_text()
    for name in ("DiskFillingUp", "DiskAlmostFull", "TmpfsFilling"):
        assert f"| `{name}` |" in guide, f"the guide's table does not explain {name}"


def remote_control_rule():
    """RemoteControlServerFailed (#697): one push of 1 by the failure unit fires within minutes and stays for days, per
    project and host; the next successful start's push of 0 ends it; a project that only ever pushed 0 never fires.
    The series and labels are the ones scripts/claude_rc.py writes."""
    rules = {r["alert"]: r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in g["rules"]}
    rule = rules["RemoteControlServerFailed"]
    assert rule["labels"]["severity"] == "warning" and rule["for"] == "1m", rule
    source = (ROOT / "scripts/claude_rc.py").read_text()
    assert 'homelab_remote_control_failed{{project="{project}",instance="{instance()}"}}' in source, "the series the rule reads"
    name, at = "homelab_remote_control_failed", hm("10:00")

    def pushes(project, *samples, host="agent-compute-01"):
        """One series: the pushes of one project on one host, (time, value) each."""
        return ({"__name__": name, "project": project, "instance": host}, list(samples))
    failed = [pushes("homelab", (at - 3600, 0.0), (at, 1.0)), pushes("other", (at, 0.0))]
    assert firing(rule, failed, at + 120) == {(("instance", "agent-compute-01"), ("project", "homelab"))}, firing(rule, failed, at + 120)
    assert not firing(rule, failed, at + 30), "pending for a minute first"
    assert firing(rule, failed, at + 3 * 86400), "a server left failed stays visible for days"
    restarted = [pushes("homelab", (at - 3600, 0.0), (at, 1.0), (at + 600, 0.0)), failed[1]]
    assert not firing(rule, restarted, at + 900), "a successful start ends it"
    assert not firing(rule, failed, at + 8 * 86400), "older than the window"
    # #1065: a conversation that does not answer, a check that stopped, a conversation that did not come back
    for needle in ("homelab_remote_control_ready{{{labels},check=", "homelab_remote_control_conversation_lost{{{labels}}}"):
        assert needle in source, needle
    labels = {"project": "homelab", "instance": "agent-compute-01"}

    def ready(check, values):
        return ({"__name__": "homelab_remote_control_ready", "check": check, **labels}, [(at + 60 * i, float(v)) for i, v in enumerate(values)])
    rule = rules["RemoteControlNotReady"]
    checks = [ready("process", [1] * 40), ready("connected", [1] * 10 + [0] * 30)]
    assert not firing(rule, checks, at + 15 * 60), "a restart or a short cut is not an alert"
    assert {dict(f)["check"] for f in firing(rule, checks, at + 35 * 60)} == {"connected"}
    silent = rules["RemoteControlCheckSilent"]
    assert not firing(silent, checks, at + 38 * 60) and firing(silent, checks, at + 70 * 60), "the check itself stopped"
    stopped = ({"__name__": "homelab_remote_control_enabled", **labels}, [(at, 1.0), (at + 41 * 60, 0.0)])
    assert not firing(silent, [*checks, stopped], at + 70 * 60), "disabled on purpose"
    lost = ({"__name__": "homelab_remote_control_conversation_lost", **labels}, [(at, 0.0), (at + 60, 1.0)])
    assert firing(rules["RemoteControlConversationLost"], [lost], at + 120)


def ci_metrics():
    """The CI dashboard and its alert (TASK-112): every series they ask for is on the allow-list, the series
    scripts/ci-collector.py writes (its METRICS) and the merge gate report's push; every label they match, group or
    show is one those series carry; one warning when the collector has not run. Offline."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("ci_collector", ROOT / "scripts/ci-collector.py")
    collector = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(collector)
    gate = set(re.findall(r"\b(homelab_merge_gate_[a-z_]+)\{", (ROOT / "scripts/merge-gate-report.py").read_text()))
    assert gate == {"homelab_merge_gate_duration_seconds", "homelab_merge_gate_steps", "homelab_merge_gate_last_run_timestamp_seconds"}, gate
    allowed = {name: set(labels) for name, (labels, _) in collector.METRICS.items()}
    allowed.update({name: {"job", "instance", "result"} for name in gate})
    assert all(name.startswith("homelab_ci_") for name in collector.METRICS)
    assert all(labels <= set(collector.LABELS) for name, labels in allowed.items() if name in collector.METRICS)
    board = json.loads((OBS / "dashboards/Engineering/ci.json").read_text())
    assert board["uid"] == "ci" and len(board["panels"]) >= 20
    assert all(p["datasource"]["uid"] == "prometheus" for p in board["panels"] if p["type"] != "row")
    rules = [r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in g["rules"]]
    ci_rules = [r for r in rules if "homelab_ci_" in r["expr"]]
    assert [r["alert"] for r in ci_rules] == ["CiCollectorNotRunning", "CiRepositoryUnreadable", "CiMainValidateFailed", *REGRESSIONS], \
        [r["alert"] for r in ci_rules]
    assert all(r["labels"]["severity"] == "warning" and r["annotations"]["summary"] for r in ci_rules)
    assert "absent_over_time(homelab_ci_collector_last_run_timestamp_seconds[7d])" in ci_rules[0]["expr"] and "> 1800" in ci_rules[0]["expr"]
    # A repository the collector could not read at any push of the last hour (deleted, renamed, private without a
    # token, Forgejo failing), one alert per repository; one read in the hour, or no push at all, is not this rule's.
    unreadable, noon = ci_rules[1], hm("12:00")
    pushes = [series_of(hm("10:00"), noon, {"__name__": "homelab_ci_collector_repository_ok", "repository": "Homelab/homelab-iac"}, 1.0, step=300),
              series_of(hm("10:00"), noon, {"__name__": "homelab_ci_collector_repository_ok", "repository": "doku-automation/gone"}, 0.0, step=300),
              series_of(hm("10:00"), noon, {"__name__": "homelab_ci_collector_repository_ok", "repository": "doku-platform/flaky"},
                        lambda t: 1.0 if t == hm("11:10") else 0.0, step=300)]
    assert firing(unreadable, pushes, noon) == {(("repository", "doku-automation/gone"),)}, firing(unreadable, pushes, noon)
    assert not firing(unreadable, pushes, noon + 3 * 3600), "no push for hours: CiCollectorNotRunning's, not this one's"
    validate_on_main(ci_rules[2])
    queries = [(t["expr"], t.get("legendFormat", "")) for p in board["panels"] for t in p.get("targets", [])]
    queries += [(v["query"]["query"], "") for v in board["templating"]["list"]] + [(r["expr"], "") for r in ci_rules]
    asked = set()
    for expr, legend in queries:
        names = set(re.findall(r"\bhomelab_[a-z_]+", expr))
        assert names, expr
        assert names <= set(allowed), f"not on the allow-list: {sorted(names - set(allowed))} in {expr}"
        asked |= names
        carried = set().union(*(allowed[n] for n in names))
        used = set(re.findall(r"(\w+)\s*(?:=~|!=|!~|=)\s*\"", expr)) | set(re.findall(r"\{\{(\w+)\}\}", legend))
        for group in re.findall(r"\bby \(([^)]*)\)", expr):
            used |= {x.strip() for x in group.split(",")}
        if "label_values(" in expr:
            used.add(expr.rsplit(",", 1)[1].strip(" )"))
        assert used <= carried, f"{expr}: labels {sorted(used - carried)} are not on its series"
    # Every series the collector writes is on the board, except its per-repository status, which the variable reads.
    assert set(collector.METRICS) <= asked, sorted(set(collector.METRICS) - asked)
    assert "homelab_ci_" not in (OBS / "cluster.alloy").read_text() + (OBS / "infrastructure.alloy").read_text(), "pushed, not scraped"


def validate_on_main(rule):
    """#798 CiMainValidateFailed: firing while the newest finished validate.yml run of homelab-iac failed, cancelled
    runs not counted either way; quiet on a green main, after the next success, for another workflow or repository, and
    once the failure is older than the 30-day window. The series has no branch: the rule rests on validate.yml running
    for main only, held here."""
    assert rule["labels"]["severity"] == "warning" and rule["for"] == "5m", rule
    workflow = yaml.safe_load((ROOT / ".forgejo/workflows/validate.yml").read_text())
    trigger = workflow.get("on", workflow.get(True))  # YAML 1.1 reads the key `on` as true
    assert trigger == {"push": {"branches": ["main"]}, "workflow_dispatch": None}, trigger
    assert all("forgejo.ref == 'refs/heads/main'" in job["if"] for job in workflow["jobs"].values()), "a dispatch runs on main only"
    repo, name, day = "Homelab/homelab-iac", "validate.yml", 86400
    start = 40 * day

    def runs(*finished, repository=repo, workflow=name):
        """(seconds after start, conclusion) -> one series per conclusion, a 1 at each run's end."""
        series = {}
        for offset, conclusion in finished:
            labels = {"__name__": "homelab_ci_run_conclusion", "repository": repository, "workflow": workflow, "conclusion": conclusion}
            series.setdefault(conclusion, (labels, []))[1].append((start + offset, 1.0))
        return list(series.values())

    main = {(("repository", repo), ("workflow", name))}
    red = runs((0, "success"), (3600, "failure"), (5400, "cancelled"))
    assert not firing(rule, red, start + 3600 + 120), "pending for 5 minutes"
    assert firing(rule, red, start + 3600 + 600) == main, "the newest finished run failed"
    assert firing(rule, red, start + 2 * 3600) == main, "a cancelled run after it changes nothing"
    states = alert_states(rule, red, start + 3480, start + 3600 + 600, step=60)  # an evaluation at the failure
    assert list(states.values()) == [("firing", start + 3600)], states
    value = PromQL(rule["expr"]).evaluate(red, start + 3600 + 600)
    assert [v for _, v in value] == [600.0], ("the value is the seconds since the failure", value)
    green = runs((0, "failure"), (3600, "success"), (5400, "cancelled"))
    assert not firing(rule, green, start + 2 * 3600), "a green main: the newest finished run succeeded"
    assert not firing(rule, runs((0, "success"), (3600, "failure"), (7200, "success")), start + 3 * 3600), "the next success resolves it"
    assert firing(rule, runs((0, "failure")), start + 3600) == main, "no success in the window at all"
    assert not firing(rule, runs((0, "cancelled"), (60, "skipped")), start + 3600), "cancelled and skipped runs are not failures"
    assert not firing(rule, runs((0, "failure")), start + 31 * day), "older than the window: quiet"
    for other in (runs((0, "failure"), workflow="harness-docs-validate.yml"), runs((0, "failure"), repository="doku-automation/doku-netbox-sdk")):
        assert not firing(rule, other, start + 3600), other
    assert firing(rule, red + runs((7200, "success"), repository="doku-automation/doku-netbox-sdk"), start + 2 * 3600) == main, \
        "another repository's success does not hide main's failure"

def topology_model():
    """The topology model (#430; its projection has its own test and step, tests/topology-model.py).
    TopologyModelStale: quiet while the sync pushes every 15 minutes, firing once the last push is over an hour old,
    and quiet again after the next push. The rule asks only for the snapshot series the script writes."""
    rules = {r["alert"]: r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in g["rules"]}
    rule = rules["TopologyModelStale"]
    assert rule["labels"]["severity"] == "warning" and "> 3600" in rule["expr"] and "[7d]" in rule["expr"]
    written = set(re.findall(r'"(homelab_topology_[a-z_]+)"', (ROOT / "scripts/topology-model.py").read_text()))
    assert set(re.findall(r"\bhomelab_topology_[a-z_]+", rule["expr"])) == {"homelab_topology_snapshot_timestamp_seconds"} <= written, written
    labels = {"__name__": "homelab_topology_snapshot_timestamp_seconds", "producer": "netbox-autosync"}
    pushes = [series_of(hm("08:00"), hm("10:00"), labels, lambda t: float(t), step=900)]
    assert not firing(rule, pushes, hm("10:30")), "half an hour after the last push: not stale yet"
    assert firing(rule, pushes, hm("11:10")) == {()}, "over an hour since the last push"
    resumed = [series_of(hm("08:00"), hm("10:00"), labels, lambda t: float(t), step=900, gaps=()),
               series_of(hm("11:15"), hm("11:30"), labels, lambda t: float(t), step=900)]
    assert not firing(rule, resumed, hm("11:30")), "the next push clears it"


def disposable_leases():
    """#816 DisposableLeaseExpired and DisposableGuestWithoutLease, over the slot series of the topology push (every 15
    minutes): an expired lease whose guest exists fires after 30 minutes, not while the lease runs, not once the guest
    is gone, not for a slot kept on purpose; a guest without a lease fires, a lease without a guest does not; both go
    quiet an hour after the last push. Each asks only for series scripts/topology-model.py writes."""
    rules = {r["alert"]: r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in g["rules"]}
    expired, orphan = rules["DisposableLeaseExpired"], rules["DisposableGuestWithoutLease"]
    written = set(re.findall(r'"(homelab_disposable_[a-z_]+)"', (ROOT / "scripts/topology-model.py").read_text()))
    for rule in (expired, orphan):
        assert rule["labels"]["severity"] == "warning" and rule["for"] == "30m", rule
        assert set(re.findall(r"\bhomelab_disposable_[a-z_]+", rule["expr"])) <= written, written
        assert "[1h]" in rule["expr"] and "unless on (name) last_over_time(homelab_disposable_kept[1h]) == 1" in rule["expr"], rule["expr"]
    assert "disposable-kept.yaml" in expired["annotations"]["summary"] and "make disposable-vm-down" in expired["annotations"]["summary"]
    start, end = hm("08:00"), hm("12:00")
    lease_end = hm("10:00")

    def push(name, expires, present, kept, until=end):
        series = []
        for metric, value in (("homelab_disposable_lease_expires_timestamp_seconds", expires),
                              ("homelab_disposable_guest_present", present), ("homelab_disposable_kept", kept)):
            if value is not None:
                series.append(series_of(start, until, {"__name__": metric, "name": name}, value, step=900))
        return series

    state = (push("lab-disp-01", lease_end - 30 * 86400, 1, 1)        # expired long ago, kept on purpose
             + push("lab-disp-02", lease_end, 1, 0)                   # expires at 10:00, guest still there
             + push("lab-disp-03", lease_end + 86400, 1, 0)           # lease runs until tomorrow
             + push("lab-disp-04", lease_end, 0, 0))                  # expired, guest already gone
    slot = lambda name: {(("name", name),)}  # noqa: E731
    assert not firing(expired, state, hm("10:20")), "pending for 30 minutes after the expiry"
    assert firing(expired, state, hm("10:45")) == slot("lab-disp-02"), firing(expired, state, hm("10:45"))
    value = PromQL(expired["expr"]).evaluate(state, hm("10:45"))
    assert [v for _, v in value] == [float(lease_end)], ("the value is the expiry, for humanizeTimestamp", value)
    assert not firing(orphan, state, hm("10:45")), "every guest here has a lease or is kept"
    # The lead removes it: guest gone and lease released (both pushed at the next run).
    gone = lambda before: lambda t: before if t <= hm("11:00") else 0  # noqa: E731 - one series, its value changes
    removed = [s for s in state if s[0]["name"] != "lab-disp-02"] + push("lab-disp-02", gone(lease_end), gone(1), 0)
    assert not firing(expired, removed, hm("11:50")) and not firing(orphan, removed, hm("11:50")), "removed: quiet at the next push"
    # A guest with a slot's VMID and no lease: an orphan; kept on purpose, or no guest, it is not.
    stray = push("lab-disp-03", 0, 1, 0) + push("lab-disp-04", 0, 0, 0) + push("lab-disp-01", 0, 1, 1)
    assert firing(orphan, stray, hm("10:00")) == slot("lab-disp-03"), firing(orphan, stray, hm("10:00"))
    assert not firing(expired, stray, hm("10:00")), "no lease: not an expiry"
    # No push for over an hour: both quiet (TopologyModelStale's case).
    stale = push("lab-disp-02", lease_end, 1, 0, until=hm("10:30")) + push("lab-disp-03", 0, 1, 0, until=hm("10:30"))
    assert not firing(expired, stale, hm("11:45")) and not firing(orphan, stale, hm("11:45")), "an hour without a push"
    assert firing(expired, stale, hm("11:15")) == slot("lab-disp-02"), "within the hour the last push still counts"


# The regression warnings (TASK-112): alert -> (series, the matcher every window carries, ratio, seconds).
REGRESSIONS = {
    "CiGateStepSlower": ("homelab_ci_gate_step_seconds", 'conclusion="success"', 1.5, 60),
    "CiWorkflowSlower": ("homelab_ci_run_duration_seconds", 'conclusion="success"', 1.5, 120),
    "CiQueueSlower": ("homelab_ci_run_queue_seconds", "", 2, 120),
}


def ci_regressions():
    """The regression warnings: the median of the last day against the median of the 14 days before, both a relative and
    an absolute threshold, enough runs in both windows, successful runs only, held 6 hours; warnings, never a gate.
    Evaluated with the offline PromQL above over runs stamped as the collector stamps them (one sample per run at its
    end, at irregular times); the medians are also computed in Python on the same samples."""
    import statistics
    rules = {r["alert"]: r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in g["rules"]}
    day, now = 86400, 30 * 86400 + hm("12:00")
    for name, (metric, matcher, ratio, seconds) in REGRESSIONS.items():
        rule = rules[name]
        assert rule["for"] == "6h" and rule["keep_firing_for"] == "60h" and rule["labels"] == {"severity": "warning"}, name
        selector = f"{metric}{{{matcher}}}" if matcher else metric
        recent, base = f"quantile_over_time(0.5, {selector}[1d])", f"quantile_over_time(0.5, {selector}[14d] offset 1d)"
        assert rule["expr"] == (f"{recent} > {ratio:g} * {base} and {recent} - {base} > {seconds} "
                                f"and count_over_time({selector}[1d]) >= 5 and count_over_time({selector}[14d] offset 1d) >= 10"), rule["expr"]
        assert balanced(rule["expr"]) and PromQL(rule["expr"]).tree, name
        summary = rule["annotations"]["summary"]
        assert "$value | humanizeDuration" in summary and summary.endswith("(CI dashboard, Regressions)"), name
        # Short: one message carries every alert of the rule (70 gate steps at once on a loaded day), so a line each.
        shown = re.sub(r"\{\{ with printf .*?\{\{ end \}\}", "10m 30s", summary)
        assert len(re.sub(r"\{\{[^}]*\}\}", "x" * 24, shown)) <= 160, shown  # a label or a duration: 24 characters

        def labels_of(step):
            labels = {"__name__": metric, "repository": "Homelab/homelab-iac", "workflow": "validate.yml"}
            labels["job" if metric == "homelab_ci_gate_step_seconds" else "workflow"] = step  # a case: a step or a workflow
            if matcher:
                labels["conclusion"] = "success"
            return labels

        def runs(step, values, first, last, conclusion="success"):
            """len(values) runs spread evenly (not on the minute) between first and last before now."""
            labels = labels_of(step) | ({"conclusion": conclusion} if matcher else {})
            gap = (first - last) / max(1, len(values) - 1)
            return (labels, [(round(now - first + i * gap) + 17, float(v)) for i, v in enumerate(values)])

        normal = [300 + (i * 37) % 41 - 20 for i in range(28)]  # 280..320 s, two a day for 14 days
        history = lambda step, values=normal: runs(step, values, 15 * day - 3600, day + 3600)
        slow = [700, 720, 690, 710, 705, 730, 715, 700]  # 8 runs from 23 to 7 hours ago, 2.3x and +400 s
        series = [history("held"), runs("held", slow, 23 * 3600, 7 * 3600)]
        # one slow run among normal ones: neither median moves (the gate beside heavy tests with the swap full)
        series += [history("one slow"), runs("one slow", [300, 290, 2000, 310, 305, 295, 300], 22 * 3600, 3600)]
        # slow but only 4 runs in the day; slow with only 9 runs in the baseline
        series += [history("few recent"), runs("few recent", slow[:4], 20 * 3600, 8 * 3600)]
        series += [history("few baseline", normal[:9]), runs("few baseline", slow, 23 * 3600, 7 * 3600)]
        # new or renamed: no baseline at all
        series += [runs("new", slow, 23 * 3600, 7 * 3600)]
        # failed and cancelled runs (quick failures before, timeouts now) move neither window: conclusion is a label, so
        # they are series of their own, and only the successful one is asked for
        series += [history("failures"), runs("failures", [400] * 6, 22 * 3600, 7 * 3600)]
        if matcher:
            series += [runs("failures", [5] * 40, 15 * day - 7200, day + 7200, "failure"),
                       runs("failures", [3000] * 6, 22 * 3600, 7 * 3600, "failure"),
                       runs("failures", [3000] * 6, 22 * 3600, 7 * 3600, "cancelled")]
        # one threshold only: a short step five times slower by less than the seconds; a long one slower by the seconds
        # but less than the ratio
        series += [history("short", [10] * 20), runs("short", [10 + seconds - 5] * 8, 23 * 3600, 7 * 3600)]
        long_base = [4 * seconds / (ratio - 1)] * 20
        series += [history("long", long_base), runs("long", [long_base[0] * (1 + (ratio - 1) * 0.9)] * 8, 23 * 3600, 7 * 3600)]
        # held, but only for 4 hours: slow runs from 4 hours ago, after a normal morning
        series += [history("brief"), runs("brief", [300] * 5, 20 * 3600, 6 * 3600), runs("brief", slow, 4 * 3600, 600)]
        merged = {}  # one series per label set, as VictoriaMetrics stores them
        for labels, samples in series:
            merged.setdefault(PromQL.key(labels, None) + (("__name__", metric),), (labels, []))[1].extend(samples)
        series = [(labels, sorted(samples)) for labels, samples in merged.values()]
        fired = firing(rule, series, now)
        expected = {PromQL.key(labels_of("held"), None)}
        assert fired == expected, f"{name}: {fired}"
        # the arithmetic in Python on the same samples: the held step's medians and counts at now
        held = [v for l, values in series if l == labels_of("held") for t, v in values]
        recent_values = [v for l, values in series if l == labels_of("held") for t, v in values if now - day < t <= now]
        base_values = [v for l, values in series if l == labels_of("held") for t, v in values if now - 15 * day < t <= now - day]
        assert len(recent_values) == 8 and len(base_values) == 28 and len(held) == 36
        assert statistics.median(recent_values) > ratio * statistics.median(base_values)
        assert statistics.median(recent_values) - statistics.median(base_values) > seconds
        value = {PromQL.key(l, None): v for l, v in PromQL(rule["expr"]).evaluate(series, now)}
        assert value == {PromQL.key(labels_of("held"), None): statistics.median(recent_values),
                         PromQL.key(labels_of("brief"), None): statistics.median(slow + [300] * 5)}, value  # brief: pending, not held 6 h
        # the annotation's baseline query, its labels filled as Go's %q fills them, gives the Python median
        template, names = re.search(r"printf `([^`]*)` ((?:\$labels\.\w+ ?)+)\|", summary).groups()
        filled = template.replace("%q", "%s") % tuple(json.dumps(labels_of("held")[n.split(".")[1]]) for n in names.split())
        assert [v for _, v in PromQL(filled).evaluate(series, now)] == [statistics.median(base_values)], filled
        # every label the alert carries is one its series already has: no new label, nothing unbounded
        assert {k for k, _ in next(iter(fired))} == set(labels_of("held")) - {"__name__"}
        # A quiet weekend inside a firing period: eight runs a day between 08:00 and 20:00, normal for 16 days, slow on
        # Thursday and Friday, none on Saturday and Sunday, slow on Monday, normal from Tuesday. The day's count is under
        # 5 from Saturday 13:09 to Monday 14:51 (about 50 hours): the warning stays firing, with Thursday's start.
        base = 30 * day  # day 0 of the runs; day 16 is the Thursday
        def day_runs(first_day, days, value):
            return [(base + d * day + 8 * 3600 + round(i * 12 * 3600 / 7) + 17, float(value))
                    for d in range(first_day, first_day + days) for i in range(8)]
        quiet = [(labels_of("weekend"), sorted(day_runs(0, 16, 300) + day_runs(16, 2, 700) + day_runs(20, 1, 700) + day_runs(21, 4, 300)))]
        thursday, saturday, sunday, monday, tuesday = (base + d * day for d in (16, 18, 19, 20, 21))
        key = PromQL.key(labels_of("weekend"), None)
        assert not PromQL(rule["expr"]).evaluate(quiet, sunday + 12 * 3600), "Sunday noon: under 5 runs in the day, not active"
        assert alert_states(rule, quiet, thursday, thursday + 18 * 3600).get(key, ("",))[0] == "pending"  # active from 14:51
        assert alert_states(rule, quiet, thursday, thursday + 23 * 3600).get(key, ("",))[0] == "firing"
        for at in (saturday + 18 * 3600, sunday + 12 * 3600, monday + 23 * 3600):
            state = alert_states(rule, quiet, thursday, at).get(key)
            assert state and state[0] == "firing" and thursday < state[1] < thursday + day, (name, at - base, state)
        # without keep_firing_for the weekend resolves it, and Monday's alert starts again (the work-package clock too)
        bare = {k: v for k, v in rule.items() if k != "keep_firing_for"}
        assert key not in alert_states(bare, quiet, thursday, sunday + 12 * 3600), name
        assert alert_states(bare, quiet, thursday, monday + 23 * 3600)[key][1] > monday, name
        # the regression ends on Tuesday (normal runs again): still firing 60 hours, then resolved
        assert alert_states(rule, quiet, thursday, tuesday + 2 * day)[key][0] == "firing"
        assert key not in alert_states(rule, quiet, thursday, tuesday + 3 * day + 12 * 3600), name
        if matcher:  # without the success matcher, quick failures turned timeouts would be a regression of their own
            loose = dict(rule, expr=rule["expr"].replace("{" + matcher + "}", ""))
            assert PromQL.key({**labels_of("failures"), "conclusion": "failure"}, None) in firing(loose, series, now), name
    # Delivery: the default receiver and grouping (one message per rule), repeated once a day instead of every 4 hours.
    route = yaml.safe_load(render_vm("alertmanager.yml.j2"))["route"]
    (ci_route,) = [r for r in route["routes"] if any("CiGateStepSlower" in m for m in r["matchers"])]
    assert ci_route == {"matchers": [f'alertname=~"{"|".join(REGRESSIONS)}"'], "receiver": route["receiver"], "repeat_interval": "24h"}, ci_route
    assert route["group_by"] == ["alertname", "severity"] and "group_by" not in ci_route
    # The dashboard shows each warning's two windows, in one row: what fired can be read in one view.
    board = json.loads((OBS / "dashboards/Engineering/ci.json").read_text())
    row = next(i for i, p in enumerate(board["panels"]) if p["type"] == "row" and p["title"].startswith("Regressions"))
    shown = " ".join(t["expr"] for p in board["panels"][row + 1:] for t in p.get("targets", []))
    for name, (metric, matcher, _, _) in REGRESSIONS.items():
        found = re.findall(rf"quantile_over_time\(0\.5, {metric}(\{{[^}}]*\}})?(\[\w+\](?: offset 1d)?)\)", shown)
        assert {w for m, w in found} == {"[1d]", "[14d] offset 1d"} and all(matcher in m for m, _ in found), (name, found)
        assert name in json.dumps(board["panels"][row + 1:]), f"{name} is named on its panel"
    # Grafana's table sort overrides sort_desc: the most regressed step first.
    (table,) = [p for p in board["panels"][row + 1:] if p["type"] == "table"]
    assert table["options"]["sortBy"] == [{"displayName": "Value", "desc": True}]
    print("PASS: the CI regression warnings (gate steps, workflows, queue): held 6 hours fires; one slow run, too few runs, "
          "a new step, failed runs, one threshold alone and a short regression do not; a quiet weekend keeps it firing")


def os_patching():
    """Operating-system patching (TASK-132): the rules and the dashboard ask only for the series scripts/os-patching.py
    writes, by labels it gives them; the warnings are repeated once a day on the default receiver. Their behaviour on
    today's state is tests/os-patching.py's."""
    spec = importlib.util.spec_from_file_location("os_patching", ROOT / "scripts/os-patching.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    report = {"collected_at": 1, "limit": "", "hosts": {"pg-02": {"os": "Debian 13", "groups": ["postgresql"], "probe": {
        "upgrades_pending": 1, "security_upgrades_pending": 1, "reboot_required": True, "reboot_required_since_timestamp": 1,
        "unattended_upgrades_enabled": True, "unattended_upgrades_last_success_timestamp": 1, "last_upgrade_timestamp": 1,
        "package_lists_timestamp": 1, "kernel": {"running": "6.12.1", "newest_installed": "6.12.2", "running_is_newest": False}}}},
              "not_collected": ["mgmt-control-01", "pg-01"], "not_collected_groups": {"mgmt-control-01": ["agent_compute"], "pg-01": ["postgresql"]}}
    allowed = {}
    for line in module.metrics(report, module.load()).splitlines():
        name, labels = re.match(r"(\w+)\{([^}]*)\}", line).groups()
        allowed.setdefault(name, set()).update(re.findall(r'(\w+)="', labels))
    rules = [r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] if g["name"] == "os-patching" for r in g["rules"]]
    assert sorted(r["alert"] for r in rules) == ["OsPatchHostNotCollected", "OsPatchRebootPendingLong", "OsPatchReportStale",
                                                 "OsPatchSecurityPendingWithoutAutomaticUpdates"]
    board = json.loads((OBS / "dashboards/Maintenance/os-patching.json").read_text())
    queries = [r["expr"] for r in rules] + [t["expr"] for p in board["panels"] for t in p.get("targets", [])]
    queries.append(board["templating"]["list"][0]["definition"])
    for expr in queries:
        for name, matchers in re.findall(r"\b(homelab_os_patch_[a-z_]+)(?:\{([^}]*)\})?", expr):
            assert name in allowed, f"not written by scripts/os-patching.py: {name}"
            assert set(re.findall(r"(\w+)\s*=~?", matchers)) <= allowed[name], (name, matchers)
        for label in re.findall(r"by \(([^)]*)\)", expr):
            assert {l.strip() for l in label.split(",")} <= set().union(*allowed.values()), expr
    assert all(r["labels"] == {"severity": "warning"} and r["for"] == "1h" for r in rules)
    # An instant selector sees 5 minutes: every rule reads the daily series through a window of a day or more.
    assert all(re.search(r"homelab_os_patch_\w+\{[^}]*\}(?!\[)", r["expr"]) is None for r in rules), "a bare selector"
    route = yaml.safe_load(render_vm("alertmanager.yml.j2"))["route"]
    (daily,) = [r for r in route["routes"] if r["matchers"] == ['alertname=~"OsPatch.+"']]
    assert daily == {"matchers": ['alertname=~"OsPatch.+"'], "receiver": route["receiver"], "repeat_interval": "24h"}, daily
    # "not collected" is a value mapping of the host table, never a zero in another cell.
    (table,) = [p for p in board["panels"] if p["type"] == "table"]
    mapped = json.dumps(table["fieldConfig"]["overrides"])
    assert '"0": {"text": "not collected"' in mapped and table["fieldConfig"]["defaults"]["noValue"] == ""
    print("PASS: the operating-system patching rules and dashboard ask only for the report's series; a daily repeat on the default receiver")


def parked_rules_check(rules, names):
    """The rules that name the parked hosts against a list of names: HostSilent leaves out exactly them and still
    fires for any other silent host; ServiceNotAnswering leaves out exactly the web probes named after them (#1101);
    ParkedHostReporting fires when one of them reports or its probe answers again, and for no other host."""
    regex = "|".join(names)
    web = 'instance="prometheus.exporter.blackbox.web"'
    services = rules["ServiceNotAnswering"]
    assert services["expr"] == f'probe_success{{{web},job!~"integrations/blackbox/({regex})"}} == 0', services["expr"]
    t0, noon = hm("00:00"), hm("12:00")
    down = [series_of(t0, noon, {"__name__": "probe_success", "instance": "prometheus.exporter.blackbox.web",
                                 "job": f"integrations/blackbox/{job}"}, value=0.0) for job in names + ["openproject"]]
    states = alert_states(services, down, t0, noon, step=300)
    assert {dict(k)["job"] for k in states} == {"integrations/blackbox/openproject"}, states
    silent = rules["HostSilent"]
    assert re.findall(r'instance!~"([^"]*)"', silent["expr"]) == [regex], silent["expr"]
    assert silent["expr"] == f'max by (instance) (lag(node_load1{{lifecycle!="disposable",instance!~"{regex}"}}[7d])) > 300', silent["expr"]
    assert silent["for"] == "5m" and silent["labels"] == {"severity": "critical"}
    # #1115: a Proxmox host that left the cluster is parked for the seven days the rule looks back; another host that
    # falls silent still fires.
    proxmox = rules["ProxmoxHostSilent"]
    assert proxmox["expr"] == (f'count_over_time(node_load1{{instance=~"pve-.+",instance!~"{regex}"}}[7d] offset 5m) '
                               'unless count_over_time(node_load1{instance=~"pve-.+"}[5m])'), proxmox["expr"]
    gone = [series_of(t0, hm("06:00"), {"__name__": "node_load1", "instance": host}) for host in names if host.startswith("pve-")]
    states = alert_states(proxmox, [series_of(t0, hm("06:00"), {"__name__": "node_load1", "instance": "pve-lab"}),
                                    series_of(t0, noon, {"__name__": "node_load1", "instance": "pve-core"})] + gone, t0, noon, step=60)
    assert set(states) == {(("instance", "pve-lab"),)}, states
    reporting = rules["ParkedHostReporting"]
    assert re.findall(r'instance=~"([^"]*)"', reporting["expr"]) == [regex], reporting["expr"]
    assert re.findall(r'job=~"integrations/blackbox/\(([^"]*)\)"', reporting["expr"]) == [regex], reporting["expr"]
    assert reporting["labels"] == {"severity": "warning"} and reporting["for"] == "15m"
    # Only the parked names: the regex is anchored, so no host whose name merely contains one is left out.
    matchers = [("instance", "!~", regex)]
    for host in names:
        assert not PromQL.matches({"instance": host}, matchers)
        assert PromQL.matches({"instance": host + "-2"}, matchers) and PromQL.matches({"instance": "x" + host}, matchers)
    assert PromQL.matches({"instance": "agent-compute-01"}, matchers) and PromQL.matches({"instance": "pg-01"}, matchers)
    t0, six, noon = hm("00:00"), hm("06:00"), hm("12:00")
    # HostSilent replayed: every host reports until 06:00, then an ordinary host and each parked one fall silent, a
    # third keeps reporting. Only the ordinary silent host fires (from 06:05 + 5m), not the parked ones, not the live one.
    ordinary = series_of(t0, six, {"__name__": "node_load1", "instance": "pg-01"})
    live = series_of(t0, noon, {"__name__": "node_load1", "instance": "agent-compute-01"})
    stopped = [series_of(t0, six, {"__name__": "node_load1", "instance": host}) for host in names]
    states = alert_states(silent, [ordinary, live] + stopped, t0, noon, step=60)
    assert set(states) == {(("instance", "pg-01"),)} and states[(("instance", "pg-01"),)][0] == "firing", states
    # ParkedHostReporting replayed: the parked hosts silent, another host reporting: nothing. Each one back: a warning.
    assert not alert_states(reporting, [live], t0, noon, step=300)
    for host in names:
        back = series_of(hm("11:00"), noon, {"__name__": "node_load1", "instance": host})
        states = alert_states(reporting, [live, back], t0, noon, step=300)
        assert states == {(("instance", host),): ("firing", hm("11:00"))}, states
        # A parked container has no agent: its service's probe answering again is the same warning; failing is not.
        job = f"integrations/blackbox/{host}"
        failing = series_of(t0, noon, {"__name__": "probe_success", "instance": "prometheus.exporter.blackbox.web", "job": job}, value=0.0)
        assert not alert_states(reporting, [live, failing], t0, noon, step=300)
        answers = series_of(hm("11:00"), noon, {"__name__": "probe_success", "instance": "prometheus.exporter.blackbox.web", "job": job})
        states = alert_states(reporting, [live, answers], t0, noon, step=300)
        assert states == {(("job", job),): ("firing", hm("11:00"))}, states
    other = series_of(t0, noon, {"__name__": "probe_success", "instance": "prometheus.exporter.blackbox.web", "job": "integrations/blackbox/openproject"})
    assert not alert_states(reporting, [live, other], t0, noon, step=300), "an ordinary service answering is no parked one"


def parked_hosts():
    """A host stopped on purpose and kept (services/parked-hosts.yaml, #764): the two rules that name the parked hosts
    are that list (checked on it, and on a synthetic list of two names written into the same rules)."""
    parked = yaml.safe_load((ROOT / "services/parked-hosts.yaml").read_text())["parked"]
    names = [p["host"] for p in parked]
    assert all(re.fullmatch(r"[a-z0-9-]+", n) for n in names) and len(names) == len(set(names)), names
    assert all(set(p) == {"host", "since", "reason"} and str(p["since"]) and p["reason"] for p in parked), parked
    rules = {r["alert"]: r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for r in g["rules"]}
    parked_rules_check(rules, names)
    # Two names: the same rules with the list written as the file's would be; and a list out of step is refused.
    two = ["mgmt-control-01", "pve-old-02"]
    widened = {k: dict(r, expr=r["expr"].replace(f'"{"|".join(names)}"', f'"{"|".join(two)}"').replace(f'({"|".join(names)})', f'({"|".join(two)})'))
               if k in ("HostSilent", "ParkedHostReporting", "ServiceNotAnswering", "ProxmoxHostSilent") else r for k, r in rules.items()}
    parked_rules_check(widened, two)
    try:
        parked_rules_check(rules, two)
    except AssertionError:
        pass
    else:
        raise AssertionError("rules that leave out one parked name must fail the check")
    assert "ParkedHostReporting" in (ROOT / "docs/guides/alerts.md").read_text()
    print(f"PASS: parked hosts ({', '.join(names)}): HostSilent and ProxmoxHostSilent leave out exactly them and still fire for an ordinary silent "
          "host; ParkedHostReporting fires when one reports again; checked on a list of two names too")


def geoip_rules():
    """The GeoIP databases' alerts (work package #406): they read only the series alloy-geoip writes, with its labels;
    a database older than 45 days (a missed month, a stopped timer, the placeholder) and a failed run fire, a fresh
    database and a successful run do not; the observability VM's agent reads the file through the textfile collector."""
    script = (ROOT / "ansible/roles/alloy_agent/files/alloy-geoip.sh").read_text()
    written = {name: set(re.findall(r'(\w+)=\\"', labels)) for name, labels in
               re.findall(r'echo "(alloy_geoip_\w+)\{([^}]*)\}', script)}
    assert set(written) == {"alloy_geoip_database_build_timestamp_seconds", "alloy_geoip_update_success",
                            "alloy_geoip_update_timestamp_seconds"}, written
    rules = {r["alert"]: r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] if g["name"] == "geoip"
             for r in g["rules"]}
    assert sorted(rules) == ["GeoIPDatabaseStale", "GeoIPUpdateFailed"]
    for rule in rules.values():
        for name in re.findall(r"\b(alloy_geoip_\w+)", rule["expr"]):
            assert name in written, f"not written by alloy-geoip: {name}"
        for label in re.findall(r"by \(([^)]*)\)", rule["expr"]):
            assert {part.strip() for part in label.split(",")} <= set().union(*written.values()), rule["expr"]
        assert rule["labels"] == {"severity": "warning"}
    day = 86400
    now = 100 * day

    def build(age_city, age_asn=10):
        return [series_of(now - 2 * day, now, {"__name__": "alloy_geoip_database_build_timestamp_seconds", "database": kind,
                                                "source": "dbip"}, float(now - age * day) if age is not None else 0.0, step=60)
                for kind, age in (("city", age_city), ("asn", age_asn))]
    stale = rules["GeoIPDatabaseStale"]
    assert not firing(stale, build(10), now) and not firing(stale, build(44), now), "a month's database is fresh"
    assert firing(stale, build(46), now) == {(("database", "city"),)}, "older than 45 days fires for that database"
    assert firing(stale, build(None, None), now) == {(("database", "city"),), (("database", "asn"),)}, "unreadable (0) fires"

    assert firing(stale, build(None, 10), now) == {(("database", "city"),)}, "a placeholder (build time 0) fires within the hour"

    def runs(success, ended=1):
        return [series_of(now - day, now, {"__name__": "alloy_geoip_update_success", "source": "dbip"}, success, step=60),
                series_of(now - day, now, {"__name__": "alloy_geoip_update_timestamp_seconds", "source": "dbip"},
                          float(now - ended * day), step=60)]
    failed = rules["GeoIPUpdateFailed"]
    assert firing(failed, runs(0.0), now), "the last run failed"
    assert not firing(failed, runs(1.0), now) and not firing(failed, runs(1.0, ended=20), now), "a run ended within 25 days"
    assert firing(failed, runs(1.0, ended=26), now), "no run ended for 25 days"
    assert firing(failed, [], now), "no series at all"
    rendered = render_agent("infra-observability-01")
    if rendered is not None:
        assert 'directory = "/var/lib/alloy-geoip-metrics"' in rendered, "the observability VM reads the GeoIP metrics"
        assert "alloy-geoip-metrics" not in (render_agent("storage-01") or ""), "nowhere else"
    print("PASS: the GeoIP database alerts (#406) read only alloy-geoip's series: stale beyond 45 days or a placeholder, per database; a failed run, none for 25 days, none at all")


def penpot_session_rules():
    """The Penpot design sessions' alerts (#762), replayed on what penpot-session-metrics writes: three readiness failures
    in 30 minutes, a refused sign-in, the start limit, a failed unit (not twice with the start limit), memory near the
    limit, missing credentials, a silent reader; and nothing for a session stopped because it is idle or never started,
    whose counters carry over and do not rise."""
    reader = (ROOT / "ansible/roles/penpot_session/files/penpot-session-metrics.py").read_text()
    written = set(re.findall(r'"(penpot_session_[a-z_]+)": \("(?:gauge|counter)"', reader))
    rules = {r["alert"]: r for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] if g["name"] == "penpot-sessions"
             for r in g["rules"]}
    assert sorted(rules) == ["PenpotSessionCredentialsMissing", "PenpotSessionMemoryNearLimit", "PenpotSessionMetricsAbsent",
                             "PenpotSessionMetricsFailing", "PenpotSessionMetricsStale", "PenpotSessionReadinessFailing",
                             "PenpotSessionRestartLoop", "PenpotSessionSignInRefused", "PenpotSessionUnitFailed"], sorted(rules)
    for rule in rules.values():
        assert rule["labels"] == {"severity": "warning"} and rule["annotations"]["summary"]
        for name in re.findall(r"\b(penpot_session_[a-z_]+)", rule["expr"]):
            assert name in written, f"{rule['alert']}: not written by penpot-session-metrics: {name}"
        for group in re.findall(r"(?:by|on) \(([^)]*)\)", rule["expr"]):
            assert {part.strip() for part in group.split(",")} <= {"instance", "session"}, rule["expr"]
    host = {"instance": "agent-compute-01", "job": "integrations/unix"}
    start, now = hm("10:00"), hm("14:00")

    def gauge(name, value, session="idle", **extra):
        return series_of(start, now, {"__name__": name, **host, "session": session, **extra}, value, step=60)

    # An idle session: stopped since 11:00, its counters from earlier runs (5 readiness failures, a refused sign-in,
    # 4 browser losses) carried over unchanged; credentials stored; the reader writes every minute. And a session that
    # never started: no counter at all.
    idle = [gauge("penpot_session_unit_active", lambda t: 1.0 if t < hm("11:00") else 0.0),
            gauge("penpot_session_unit_failed", 0.0), gauge("penpot_session_start_limit_hit", 0.0),
            gauge("penpot_session_memory_bytes", lambda t: 1.6e9 if t < hm("11:00") else 0.0), gauge("penpot_session_memory_max_bytes", 2952790016.0),
            gauge("penpot_session_credentials_present", 3.0), gauge("penpot_session_signin_refused_total", 1.0),
            gauge("penpot_session_readiness_failures_total", 5.0, step="connecting"),
            gauge("penpot_session_readiness_failures_total", 0.0, step="opening"),
            gauge("penpot_session_credentials_present", 3.0, session="new-one"), gauge("penpot_session_unit_active", 0.0, session="new-one"),
            gauge("penpot_session_unit_failed", 0.0, session="new-one"), gauge("penpot_session_memory_bytes", 0.0, session="new-one"),
            series_of(start, now, {"__name__": "penpot_session_metrics_timestamp_seconds", **host}, lambda t: float(t), step=60),
            series_of(start, now, {"__name__": "penpot_session_metrics_success", **host}, 1.0, step=60)]
    for name, rule in rules.items():
        for minute in range(hm("10:40"), now + 1, 600):
            assert not firing(rule, idle, minute), f"{name} fires for an idle or never started session at {minute}"
    key = (("instance", "agent-compute-01"), ("session", "idle"))  # aggregated by instance and session
    full = (("instance", "agent-compute-01"), ("job", "integrations/unix"), ("session", "idle"))  # a series as written

    def failures(count_at):
        return [gauge("penpot_session_readiness_failures_total", count_at, step="connecting")]
    rising = lambda t: 5.0 + max(0, (t - hm("13:00")) // 600)  # noqa: E731 - one more every 10 minutes from 13:00
    assert firing(rules["PenpotSessionReadinessFailing"], failures(rising), hm("13:31")) == {key}, "3 in 30 minutes"
    assert not firing(rules["PenpotSessionReadinessFailing"], failures(rising), hm("13:21")), "2 in 30 minutes"
    # A counter that falls (the snapshot removed) is a reset, not a burst of failures.
    assert not firing(rules["PenpotSessionReadinessFailing"], failures(lambda t: 5.0 if t < hm("13:00") else 0.0), hm("13:20"))
    refused = [gauge("penpot_session_signin_refused_total", lambda t: 1.0 if t < hm("13:00") else 2.0)]
    assert firing(rules["PenpotSessionSignInRefused"], refused, hm("13:30")) == {key}
    assert not firing(rules["PenpotSessionSignInRefused"], refused, hm("14:00")), "one hour later: quiet again"
    limit = [gauge("penpot_session_start_limit_hit", 1.0), gauge("penpot_session_unit_failed", 1.0)]
    assert firing(rules["PenpotSessionRestartLoop"], limit, now) == {full}
    assert not firing(rules["PenpotSessionUnitFailed"], limit, now), "the start limit has its own alert"
    failed = [gauge("penpot_session_start_limit_hit", 0.0), gauge("penpot_session_unit_failed", lambda t: 1.0 if t >= hm("13:50") else 0.0)]
    assert firing(rules["PenpotSessionUnitFailed"], failed, now) == {full} and not firing(rules["PenpotSessionUnitFailed"], failed, hm("13:52"))
    memory = [gauge("penpot_session_memory_max_bytes", 2952790016.0), gauge("penpot_session_memory_bytes", lambda t: 2.8e9 if t >= hm("13:45") else 1.6e9)]
    assert firing(rules["PenpotSessionMemoryNearLimit"], memory, now) == {full} and not firing(rules["PenpotSessionMemoryNearLimit"], memory, hm("13:50"))
    missing = [gauge("penpot_session_credentials_present", 2.0)]
    assert firing(rules["PenpotSessionCredentialsMissing"], missing, now) == {full}
    stale = [series_of(start, now, {"__name__": "penpot_session_metrics_timestamp_seconds", **host}, float(hm("13:40")), step=60)]
    assert firing(rules["PenpotSessionMetricsStale"], stale, now) == {(("instance", "agent-compute-01"), ("job", "integrations/unix"))}
    # The reader writes but reads nothing (systemd silent): the per-session series vanish, the timestamp stays fresh, so
    # the stale rule is quiet; the failure fires after 15 minutes, not before.
    reading = [series_of(start, now, {"__name__": "penpot_session_metrics_timestamp_seconds", **host}, lambda t: float(t), step=60),
               series_of(start, now, {"__name__": "penpot_session_metrics_success", **host}, lambda t: 0.0 if t >= hm("13:40") else 1.0, step=60)]
    assert not firing(rules["PenpotSessionMetricsStale"], reading, now)
    assert firing(rules["PenpotSessionMetricsFailing"], reading, now) == {(("instance", "agent-compute-01"), ("job", "integrations/unix"))}
    assert not firing(rules["PenpotSessionMetricsFailing"], reading, hm("13:50")), "10 minutes: not yet"
    # The file gone, or never read: no series at all from the host for 15 minutes fires; 10 minutes does not.
    gone = [series_of(start, hm("13:40"), {"__name__": "penpot_session_metrics_timestamp_seconds", **host}, lambda t: float(t), step=60)]
    assert firing(rules["PenpotSessionMetricsAbsent"], gone, now) == {(("instance", "agent-compute-01"),)}
    assert not firing(rules["PenpotSessionMetricsAbsent"], gone, hm("13:50"))
    assert not firing(rules["PenpotSessionMetricsAbsent"], idle, now), "an idle session's host still writes"
    print("PASS: the Penpot sessions' alerts (#762) read only penpot-session-metrics' series and fire for repeated readiness "
          "failures, a refused sign-in, the start limit, a failed unit, memory near the limit, missing credentials, a silent "
          "reader; never for an idle or never started session")


def platform_metrics():
    """The platform reports on itself (#426): the six components' own metrics are collected by the agent on the VM through
    allow-lists, one dashboard and a few alerts ask only for what is kept, and none of the alerts fires at the baseline."""
    infra = (OBS / "infrastructure.alloy").read_text()
    block = infra.split("// BEGIN observability self-metrics")[1].split("// END observability self-metrics")[0]
    compose = yaml.safe_load(render_vm("compose.yml.j2"))["services"]
    published = {(name, port) for name, s in compose.items() for port in s.get("ports", [])}
    assert published == {("victoria-metrics", "8428:8428"), ("grafana", "3000:3000"), ("gate", "3100:3100"), ("gate", "9093:9093"), ("gate", "8880:8880"),
                         ("loki", "127.0.0.1:13100:3100"), ("alertmanager", "127.0.0.1:19093:9093")}, published
    expected = {"victoria-metrics": 8428, "vmalert": 8880, "alertmanager": 9093, "loki": 3100, "grafana": 3000}
    scrapes = re.findall(r'prometheus.scrape "obs_(\w+)" \{\n\s*targets\s*=\s*(.+)\n\s*job_name\s*=\s*"([\w-]+)"\n\s*scrape_interval = "(\w+)"\n\s*forward_to\s*=\s*\[prometheus.relabel.obs_(\w+).receiver\]', block)
    assert [s[2] for s in scrapes] == ["victoria-metrics", "vmalert", "alertmanager", "loki", "grafana", "alloy"], scrapes
    for name, targets, job, interval, relabel in scrapes:
        assert interval == "60s" and relabel == name, (job, interval)
        if job != "alloy":
            assert targets == f'[{{"__address__" = "127.0.0.1:{expected[job]}", "instance" = "{job}"}}]', (job, targets)
    assert "prometheus.exporter.self" in block and "http_listen" not in block, "no port is opened for the agent's own metrics"
    relabels = dict(re.findall(r'prometheus.relabel "obs_(\w+)" \{(.*?)\n\}\n', block, re.S))
    assert set(relabels) == {s[0] for s in scrapes}
    # The exporter's targets carry job "integrations/self" and the host as instance, which win over job_name (seen at
    # the first deployment: no series under job="alloy"): the relabel names them before anything is kept.
    renames = re.findall(r'rule \{\n\s*target_label = "(\w+)"\n\s*replacement  = "(\w+)"\n\s*\}', relabels["alloy"])
    assert renames[:2] == [("job", "alloy"), ("instance", "alloy")], renames
    assert relabels["alloy"].index('target_label = "instance"') < relabels["alloy"].index('action        = "keep"')
    keep = {}
    for name, body in relabels.items():
        assert "forward_to = [prometheus.remote_write.default.receiver]" in body
        (regex,) = keep_regexes(body)
        keep[name] = regex
        assert "up" in regex.split("|")[0:2] or regex.startswith("up|"), f"{name}: up is kept: the component's state"
        assert (".*" not in regex) and (".+" not in regex or name == "alloy"), f"{name}: an allow-list names its families"
        if "_bucket" in regex:
            # a histogram keeps what a p50 and a p95 read: only some routes or handlers, and no thin buckets at both ends
            assert name in ("loki", "grafana") and "__tmp_keep" in body and 'action        = "labeldrop"' in body, name
            thin = re.search(r'source_labels = \["__name__", "le"\]\n\s*regex\s*=\s*"([^"]+)"\n\s*action\s*=\s*"drop"', body).group(1)
            assert not re.fullmatch(r".+_bucket;(0\\.05|0\\.1|0\\.25|0\\.5|1|2\\.5|5|10|\+Inf)", "x_bucket;0.5"), "sanity"
            for le in ("0.05", "0.1", "0.25", "0.5", "1", "2.5", "5", "10", "+Inf"):
                assert not re.fullmatch(thin.replace("\\\\", "\\"), f"x_bucket;{le}"), f"{name}: the bucket {le} is kept"
    union = "|".join(f"(?:{r})" for r in keep.values())
    # Read from the running components (review of 2026-12-12): Loki's ruler queue is not prometheus_remote_storage_*, and Grafana serves
    # its data sources through the plugin path; Alertmanager keeps only the integrations the configuration uses.
    assert "loki_ruler_wal_prometheus_remote_storage_(samples_total|samples_failed_total|samples_dropped_total|samples_pending)" in keep["loki"]
    assert not re.search(r"(?<!wal_)prometheus_remote_storage", keep["loki"]), "Loki has no prometheus_remote_storage_* of its own"
    assert "datasource_request" not in keep["grafana"] and "plugin_request_total" in keep["grafana"] and "plugin_request_duration_seconds_(bucket|sum|count)" in keep["grafana"]
    assert "milliseconds" not in keep["grafana"], "the seconds series only, not its _milliseconds twin"
    assert 'regex         = "grafana_plugin_request(_duration_seconds_(bucket|sum|count)|_total);queryData"' in relabels["grafana"], "queryData only"
    for bound in ("60", "120", "300", "600"):
        assert re.search(rf"\|{bound}\|", re.search(r'"__name__", "le"\]\n\s*regex\s*=\s*"([^"]+)"', relabels["grafana"]).group(1) + "|"), bound
    receivers = yaml.safe_load(render_vm("alertmanager.yml.j2"))["receivers"]
    integrations = {key[:-len("_configs")] for receiver in receivers for key in receiver if key.endswith("_configs")}
    (kept,) = re.findall(r'regex\s*=\s*"alertmanager_notifications\(_failed\)\?_total;([\w|()]+)"', relabels["alertmanager"])
    assert set(kept.strip("()").split("|")) == integrations and integrations, f"Alertmanager keeps {kept}, the configuration uses {integrations}"

    # The one thing Grafana needs for this is already its default: no [metrics] section, so the endpoint answers.
    grafana = configparser.RawConfigParser()
    grafana.read_string(render_vm("grafana.ini.j2"))
    assert not grafana.has_section("metrics") or grafana["metrics"].get("enabled", "true") != "false"
    assert "metrics" not in compose["grafana"].get("environment", {}) and "docker.sock" not in render_vm("compose.yml.j2"), "no cAdvisor"

    def names(query):
        """Metric names a query asks for: the bare ones and the alternatives of a {__name__=~"(a|b)_x"} matcher."""
        found = []
        for alternatives, rest in re.findall(r'__name__=~"\(([\w|]+)\)(\w+)"', query):
            found += [a + rest for a in alternatives.split("|")]
        stripped = re.sub(r'"[^"]*"', '""', query)
        return found + re.findall(r"\b(?:vm|vmalert|alertmanager|loki|grafana|alloy|prometheus_remote_storage|process|cortex)_[a-z0-9_]+", stripped)

    board = json.loads((OBS / "dashboards/Infrastructure/observability-platform.json").read_text())
    assert board["uid"] == "observability-platform" and board["title"] == "Observability" and board["refresh"] == "1m"
    queries = [t["expr"] for panel in board["panels"] for t in panel.get("targets", [])]
    assert all(panel["datasource"]["uid"] == "prometheus" for panel in board["panels"] if panel["type"] != "row"), "VictoriaMetrics only"
    assert len(queries) >= 30 and len([p for p in board["panels"] if p["type"] == "row"]) == 6
    groups = {g["name"]: g["rules"] for g in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"]}
    mine = groups["observability-platform"]
    assert [r["alert"] for r in mine] == ["ObservabilityComponentDown", "ObservabilityComponentNotScraped", "ObservabilityNotIngesting",
                                          "ObservabilityLogsNotIngesting", "ObservabilityRemoteWriteFailing", "ObservabilityLogsDropped",
                                          "ObservabilityLokiRulerFailing", "ObservabilityAlertDeliveryFailing", "ObservabilitySeriesJump",
                                          "ObservabilityLogVolumeJump"]
    for rule in mine:
        assert rule["labels"]["severity"] in ("warning", "critical") and rule["annotations"]["summary"] and rule["for"]
        assert balanced(rule["expr"]) and "increase(" not in rule["expr"], f"{rule['alert']}: increase_prometheus, as the other counters' rules"
        queries.append(rule["expr"])
    asked = {name for query in queries for name in names(query)}
    assert len(asked) >= 30, sorted(asked)
    for name in sorted(asked):
        assert re.fullmatch(union, name), f"{name} is dropped by the platform's allow-lists"
    # What each query is attributed to is the job that keeps it: a job label that names another component would find nothing.
    owner = {"vm_": "victoria-metrics", "vmalert_": "vmalert", "alertmanager_": "alertmanager", "grafana_": "grafana", "loki_distributor": "loki",
             "loki_discarded": "loki", "loki_ingester": "loki", "loki_request": "loki", "loki_write": "alloy", "loki_source": "alloy", "loki_process": "alloy",
             "alloy_": "alloy", "loki_ruler_wal": "loki", "prometheus_remote_storage": "alloy"}
    for query in queries:
        for name in names(query):
            for prefix, job in owner.items():
                if name.startswith(prefix):
                    for found in re.findall(rf'\b{name}(?:_bucket)?\{{[^}}]*job="([^"]+)"', query):
                        assert found == job, f"{name} is {job}'s, the query asks job={found}"

    # None would fire at the baseline read on 2026-12-12 (12,929 series, one sample a minute each; about 215 samples a second).
    baseline = {"samples_per_second": 12929 / 60, "components": 6}
    thresholds = {r["alert"]: r["expr"] for r in mine}
    assert baseline["samples_per_second"] > 100 * float(re.search(r"< (\d+)$", thresholds["ObservabilityNotIngesting"]).group(1))
    assert "< 6" in thresholds["ObservabilityComponentNotScraped"] and baseline["components"] == 6
    assert "== 0" in thresholds["ObservabilityComponentDown"] and "> 1.3 *" in thresholds["ObservabilitySeriesJump"] and "> 4 *" in thresholds["ObservabilityLogVolumeJump"]
    # Evaluated: all six answering is quiet; one down names itself; one missing from the scrape (or all of them) fires the other.
    noon = hm("12:00")
    six = ("victoria-metrics", "vmalert", "alertmanager", "loki", "grafana", "alloy")
    well = [series_of(0, noon, {"__name__": "up", "job": job}) for job in six]
    for name in ("ObservabilityComponentDown", "ObservabilityComponentNotScraped"):
        (rule,) = [r for r in mine if r["alert"] == name]
        assert not firing(rule, well, noon), f"{name} fires when all six answer"
    (down,) = [r for r in mine if r["alert"] == "ObservabilityComponentDown"]
    (missing,) = [r for r in mine if r["alert"] == "ObservabilityComponentNotScraped"]
    hurt = [s for s in well if s[0]["job"] != "loki"] + [series_of(0, noon, {"__name__": "up", "job": "loki"}, 0.0)]
    assert firing(down, hurt, noon) == {(("job", "loki"),)}
    assert firing(missing, [s for s in well if s[0]["job"] != "alloy"], noon) == {()} and firing(missing, [], noon) == {()}
    # Memory and disk exhaustion of this VM are the generic host rules, with no instance filter that could leave it out.
    for name in ("MemoryAvailableLow", "MemoryAvailableCritical", "DiskFillingUp", "DiskAlmostFull"):
        (rule,) = [r for r in groups["hosts"] if r["alert"] == name]
        assert "instance" not in re.sub(r"\{\{.*?\}\}", "", rule["expr"]), name
    print("PASS: the platform's own metrics: six components scraped on the ports Compose publishes, one minute, allow-lists per component "
          f"({len(asked)} metric names asked, none dropped), histograms thinned to a p50 and a p95, nothing opened on Grafana or Alloy, "
          f"no cAdvisor; one dashboard of {len(board['panels'])} panels from VictoriaMetrics only; {len(mine)} alerts below the baseline")


def firewall_metrics():
    """The firewall events' per-minute metrics (work package #416): Loki's ruler records six series and writes them to the
    VictoriaMetrics of the same VM. Names and labels are the contract the Security Operations page is built on."""
    loki = yaml.safe_load(render_vm("loki.yml.j2"))
    assert loki["ruler"]["remote_write"] == {"enabled": True, "add_org_id_header": False, "clients": {
        "victoria-metrics": {"url": "http://victoria-metrics:8428/api/v1/write"}}}
    assert loki["ruler"]["wal"]["dir"] == "/var/loki/ruler-wal", "the remote write needs the ruler's WAL"
    compose = yaml.safe_load(render_vm("compose.yml.j2"))["services"]
    assert "victoria-metrics" in compose and "loki" in compose and "networks" not in compose["loki"], "the same compose network"
    copy = {t["name"]: t for t in yaml.safe_load((VM_ROLE / "tasks/main.yml").read_text())}["Copy the firewall metrics' recording rules"]
    assert copy["ansible.builtin.copy"]["src"].endswith("services/observability/firewall-metrics.yml")
    assert copy["ansible.builtin.copy"]["dest"].endswith("/loki/rules/fake/firewall-metrics.yml") and copy["notify"] == "Restart Loki"

    stream = {"job", "firewall", "interface", "zone", "action", "direction", "ip_version", "protocol", "parse"}
    metadata = {"src_ip", "src_port", "dst_port", "dst_ip", "rule", "tcp_flags", "src_country_code", "src_country", "src_city",
                "src_lat", "src_lon", "src_asn", "src_as_org"}
    contract = {  # record: (labels of the result, how many series at most)
        "pfsense:firewall_events:count1m": ({"zone", "action", "direction", "protocol"}, None),
        "pfsense:firewall_blocked_inbound:country:count1m": ({"src_country_code", "src_country"}, None),
        "pfsense:firewall_blocked_inbound:port:count1h": ({"dst_port", "protocol"}, 10),
        "pfsense:firewall_blocked_inbound:network:count1h": ({"src_asn", "src_as_org"}, 10),
        "pfsense:firewall_blocked_inbound:sources:count1h": (set(), None),
        "pfsense:firewall_parse_failed:count1m": (set(), None),
    }
    file = OBS / "firewall-metrics.yml"
    groups = yaml.safe_load(file.read_text())["groups"]
    (group,) = groups
    assert group["interval"] == "1m" and isinstance(group["limit"], int) and 25 < group["limit"] <= 1000, group
    assert [r["record"] for r in group["rules"]] == list(contract) and all(set(r) == {"record", "expr"} for r in group["rules"])
    blocked = '{job="pfsense-filterlog", zone="wan", direction="in", action=~"block|reject", parse="ok"}'
    for rule in group["rules"]:
        labels, top = contract[rule["record"]]
        expr = rule["expr"]
        assert re.fullmatch(r"[a-z_]+(:[a-z0-9_]+)+", rule["record"])
        selectors = re.findall(r"\{([^{}]*)\}", expr)
        assert selectors and all(s.startswith('job="pfsense-filterlog", ') or s == 'job="pfsense-filterlog"' for s in selectors), expr
        assert all(set(re.findall(r"(\w+)\s*(?:=~|!=|!~|=)", s)) <= stream for s in selectors), f"{expr}: a field that is not a stream label"
        assert set(re.findall(r"\|\s*(\w+)\s*(?:=~|!=|!~|=)", expr)) <= metadata, expr
        assert re.findall(r"\[([^\]]*)\]", expr) == ["1h" if rule["record"].endswith("1h") else "1m"], expr
        outer = re.sub(r"^(?:topk\(10, )?", "", expr)
        by = re.match(r"(?:sum by \(([^)]*)\) |sum|count)\(", outer)
        assert by, expr
        assert set(filter(None, (by.group(1) or "").replace(" ", "").split(","))) == labels, f"{rule['record']}: labels"
        assert expr.startswith("topk(10, ") == (top == 10), f"{rule['record']}: the 10 largest of the hour"
        assert not (top and "count1m" in rule["record"]), "ranked over the hour, never per minute (#429)"
        assert "src_ip" not in labels, "no source address in a metric"
    sources = group["rules"][4]["expr"]
    assert sources.startswith("count(sum by (src_ip) (") and "by (src_ip)" not in sources.split("))", 1)[1], "the address is counted, never kept"
    assert all(blocked in r["expr"] for r in group["rules"][1:5]), "blocked inbound is one definition"

    # Whatever a dashboard panel or an alert asks of these names is recorded.
    recorded = set(contract)
    asked = set()
    for path in OBS.glob("dashboards/*/*.json"):
        for panel in json.loads(path.read_text()).get("panels", []):
            for target in panel.get("targets", []):
                if target.get("datasource", {}).get("type") == "prometheus":
                    asked |= set(re.findall(r"\bpfsense:[a-z0-9_:]+", target.get("expr", "")))
    for alert in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"]:
        for rule in alert["rules"]:
            asked |= set(re.findall(r"\bpfsense:[a-z0-9_:]+", rule.get("expr", "")))
    assert asked <= recorded, f"not recorded: {sorted(asked - recorded)}"


def dashboard_folders():
    """Grafana folders (work package #318): one subdirectory of services/observability/dashboards per folder, made a
    folder by the file provider; every uid unchanged (links use /d/<uid>); the role keeps exactly Git's files on the VM."""
    spec = importlib.util.spec_from_file_location("grafana_dashboards", ROOT / "scripts/grafana-dashboards.py")
    generator = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generator)
    folders = ["Overview", "Network", "Infrastructure", "Applications", "Engineering", "Maintenance", "Security", "Topology", "Rack Display"]
    assert list(generator.FOLDERS) == folders and set(generator.BOARDS) <= set(generator.FOLDER)
    root = OBS / "dashboards"
    assert not list(root.glob("*.json")) and not list(root.glob("*/*/*")), "dashboards only one level down"
    placed = {path.relative_to(root).as_posix() for path in root.glob("*/*.json")}
    assert placed == {f"{folder}/{name}" for folder, names in generator.FOLDERS.items() for name in names}, placed
    boards = {path.stem: json.loads(path.read_text()) for path in root.glob("*/*.json")}
    assert {name: board["uid"] for name, board in boards.items()} == {name: name for name in [
        "homelab-overview", "pfsense", "switch", "access-point", "proxmox-hosts", "virtual-machines", "kubernetes", "postgresql", "truenas",
        "service-health", "accessibility", "ci", "versions", "backups", "os-patching", "security-operations",
        "firewall-analytics", "observability-platform", "topology-overview", "topology-l2", "topology-l3",
        "topology-workloads", "topology-applications", "rack-infrastructure", "rack-kubernetes", "rack-network", "rack-storage",
        "rack-security", "rack-threat-map"]}, "a uid never changes"
    # Short titles, except the topology views' (their names are the operator's, work package #463) and the rack display's
    # (read on a 2560 px screen, #467). A title is unique within its folder: the topology overview and the rack's
    # Infrastructure Overview share a name in two folders.
    topology = {"Infrastructure Overview", "Physical Network — L2", "Logical Network — L3", "Workloads and Virtualization",
                "Application Dependencies"}
    assert {boards[n]["title"] for n in boards if n.startswith("topology-")} == topology
    placed_titles = [(path.parent.name, board["title"]) for path in root.glob("*/*.json") for board in [json.loads(path.read_text())]]
    assert len(set(placed_titles)) == len(placed_titles), placed_titles
    exempt = {board["title"] for name, board in boards.items() if name.startswith(("topology-", "rack-"))}
    assert max(len(board["title"]) for board in boards.values() if board["title"] not in exempt) <= 20
    # No refresh faster than what it reads is collected: everything is read every 60 s (the switch too, since #319).
    # Security Operations: its live map replays the logs one refresh behind, every 10 s (work package #417).
    assert all(board["refresh"] == ("10s" if name in ("security-operations", "rack-threat-map") else "1m") for name, board in boards.items())
    provider = yaml.safe_load(render_vm("dashboards.yml.j2"))["providers"]
    assert len(provider) == 1 and "folder" not in provider[0] and "folderUid" not in provider[0], "folders come from the files"
    assert provider[0]["options"] == {"path": "/var/lib/grafana/dashboards/homelab", "foldersFromFilesStructure": True}

    # The role's copy, listing and removal run locally on a copy of the tree: a dashboard left at the old flat path,
    # one in a folder that is gone and one moved to another folder are removed; Git's files and folders stay.
    tasks = {t["name"]: t for t in yaml.safe_load((VM_ROLE / "tasks/main.yml").read_text())}
    names = ["Copy the dashboards", "List the dashboards in Git", "List the dashboards on the VM", "Remove a dashboard or folder that left Git"]
    with tempfile.TemporaryDirectory() as directory:
        top = Path(directory)
        shutil.copytree(root, top / "services/observability/dashboards")
        vm = top / "vm"
        for stale in ("ci.json", "Homelab/ci.json", "Network/backups.json"):
            (vm / "dashboards" / stale).parent.mkdir(parents=True, exist_ok=True)
            (vm / "dashboards" / stale).write_text("{}")
        play = top / "ansible/playbooks/dashboards.yml"
        play.parent.mkdir(parents=True)
        steps = []
        for name in names:
            task = json.loads(json.dumps(tasks[name]))
            for module in task.values():
                if isinstance(module, dict):
                    module.pop("owner", None), module.pop("group", None)  # not root here
            steps.append(task)
        play.write_text(yaml.safe_dump([{"hosts": "localhost", "gather_facts": False, "vars": {"observability_directory": str(vm)}, "tasks": steps}]))
        ran = subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "-i", "localhost,", "-c", "local", str(play)],
                             capture_output=True, text=True, env={**os.environ, "ANSIBLE_NOCOLOR": "1"})
        assert ran.returncode == 0, ran.stdout + ran.stderr
        on_vm = {path.relative_to(vm / "dashboards").as_posix() for path in (vm / "dashboards").rglob("*")}
        assert on_vm == placed | set(folders), sorted(on_vm ^ (placed | set(folders)))
    print("PASS: the dashboards in nine Grafana folders from the file structure, every uid unchanged, short titles, "
          "no refresh faster than its scrape; the role keeps exactly Git's files and folders on the VM (#318)")


def snapshot_tasks_replay(rule, declared):
    """#793: TrueNASSnapshotTasksMissing on replayed series. A declared task deleted or disabled while an undeclared one
    is enabled fires with the missing task's dataset and schema; all declared ones enabled is quiet; a silent exporter
    or an unread protection (their own alerts) is quiet."""
    t0, until = 1_766_300_400, 1_766_300_400 + 3 * 3600

    def series(labels, name, value=1.0):
        return ({"__name__": name, "job": "truenas", **labels}, [(t, float(value)) for t in range(t0, until + 1, 60)])

    def tasks(enabled):
        return [series({"dataset": d, "naming_schema": s}, "truenas_snapshot_task_enabled", v) for (d, s), v in enabled.items()]
    up = [series({}, "truenas_exporter_up"), series({}, "truenas_protection_collect_success")]
    every = {(t["dataset"], t["naming_schema"]): 1.0 for t in declared}
    extra = {("fast-pool/other", "manual-%Y-%m-%d"): 1.0}
    first = (declared[0]["dataset"], declared[0]["naming_schema"])
    assert not firing(rule, tasks(every) + up, until), "every declared task enabled"
    assert not firing(rule, tasks({**every, **extra}) + up, until), "an undeclared task changes nothing"
    deleted = {k: v for k, v in every.items() if k != first}
    (labels,) = firing(rule, tasks({**deleted, **extra}) + up, until)
    assert dict(labels)["dataset"] == first[0] and dict(labels)["naming_schema"] == first[1], labels
    (labels,) = firing(rule, tasks({**every, first: 0.0, **extra}) + up, until)
    assert dict(labels)["dataset"] == first[0] and dict(labels)["naming_schema"] == first[1], "disabled: named too"
    assert not firing(rule, tasks(deleted), until), "a silent exporter is TrueNASSilent"
    unread = [series({}, "truenas_exporter_up"), series({}, "truenas_protection_collect_success", 0.0)]
    assert not firing(rule, unread, until), "an unread protection is TrueNASProtectionUnread"


def protection_rules(own):
    """#720: snapshot and replication alerts, tied to what services/truenas/storage.yaml declares."""
    storage = yaml.safe_load((ROOT / "services/truenas/storage.yaml").read_text())
    by = {rule["alert"]: rule for rule in own}
    missing = by["TrueNASReplicationMissing"]["expr"]
    assert sorted(re.findall(r'name="([a-z0-9-]+)"', missing)) == sorted(r["name"] for r in storage["replications"]), missing
    # #793: one term per declared task (dataset and naming schema), disabled or absent; never a count, which an
    # undeclared task made up for.
    tasks_missing = by["TrueNASSnapshotTasksMissing"]
    selectors = [f'truenas_snapshot_task_enabled{{job="truenas",dataset="{t["dataset"]}",naming_schema="{t["naming_schema"]}"}}'
                 for t in storage["snapshot_tasks"]]
    assert tasks_missing["expr"] == ("(" + " or ".join(f"{s} == 0 or absent({s})" for s in selectors) + ') and on() '
                                     'truenas_exporter_up{job="truenas"} == 1 and on() truenas_protection_collect_success{job="truenas"} == 1'), \
        "one term per task of services/truenas/storage.yaml"
    assert "count(" not in tasks_missing["expr"]
    snapshot_tasks_replay(tasks_missing, storage["snapshot_tasks"])
    assert all("truenas_exporter_up" in by[name]["expr"] for name in ("TrueNASReplicationMissing", "TrueNASSnapshotTasksMissing")), \
        "a silent exporter is TrueNASSilent, not a missing task"
    assert by["TrueNASProtectionUnread"]["expr"] == 'truenas_protection_collect_success{job="truenas"} == 0'
    assert by["TrueNASReplicationFailed"]["labels"]["severity"] == by["TrueNASReplicaStale"]["labels"]["severity"] == "critical"
    assert "> 7200" in by["TrueNASReplicaStale"]["expr"] and "truenas_replication_destination_last_snapshot_timestamp_seconds" in by["TrueNASReplicaStale"]["expr"]
    # A forced receive destroys the replica's newer snapshots (the reference's "Receive"): seen as a drop of the count,
    # critical; and held snapshots (the procedure's protection) never expire: a reminder after three days.
    dropped = by["TrueNASReplicaSnapshotsDropped"]
    assert "max_over_time(truenas_replication_destination_snapshots" in dropped["expr"] and dropped["expr"].endswith("> 3")
    assert dropped["labels"]["severity"] == "critical" and "garage-replica-hold" in dropped["annotations"]["summary"]
    held = by["TrueNASReplicaHeld"]
    assert "truenas_replication_destination_held_snapshots" in held["expr"] and held["for"] == "3d"
    assert "garage-replica-release" in held["annotations"]["summary"]
    # The standing protection (comment 1968 of #720): the guard's hold on the newest copy, critical when it lapses;
    # and the snapshots of Garage's refquota'd datasets watched, since no quota counts them any more.
    unguarded = by["TrueNASReplicaUnguarded"]
    assert unguarded["expr"] == ('truenas_replication_destination_guarded{job="truenas"} == 0 and on(name) truenas_replication_enabled{job="truenas"} '
                                 'offset 2h >= 0 and on(name) truenas_replication_enabled{job="truenas"} == 1') and unguarded["for"] == "30m"
    assert unguarded["labels"]["severity"] == "critical"
    space = by["TrueNASSnapshotSpaceLarge"]["expr"]
    assert "truenas_dataset_snapshots_used_bytes{job=\"truenas\"} > 2 * truenas_dataset_live_bytes" in space and "> 10737418240" in space, space
    assert "expected once after make garage-replica-release" in dropped["annotations"]["summary"]
    stale = by["TrueNASSnapshotStale"]["expr"]
    assert "1.25 * truenas_snapshot_task_period_seconds" in stale and "truenas_snapshot_task_enabled" in stale and "> 0" in stale
    # The replica's quota is watched by the generic quota rules: the dataset has a quota, the exporter publishes it.
    assert any(d["name"] == "backup-pool/backups/garage" and d.get("quota") for d in storage["datasets"])
    assert "truenas_dataset_quota_bytes" in by["TrueNASQuotaFilling"]["expr"]
    protection_behaviour(by)


def protection_behaviour(by):
    """#756: the defects of the live checks of #720, on series as the exporter serves them. A task or a replication
    that has not run yet waits one bound before it is stale (its series must exist that long ago), then alerts; a
    replication RUNNING longer than its period alerts though it never ends in ERROR; a replica that does not exist or
    has no snapshot (guarded 0) is unguarded once the replication has been reported for two hours."""
    t0 = 1_766_300_400
    task = {"job": "truenas", "dataset": "fast-pool/garage", "naming_schema": "garage-daily-%Y-%m-%d_%H-%M"}
    replication = {"job": "truenas", "name": "garage-to-backup-pool"}
    replica = {**replication, "target": "backup-pool/backups/garage/fast-pool-garage"}

    def series(labels, name, value, start=t0, until=None):
        until = until or t0 + 40 * 3600
        return ({"__name__": name, **labels}, [(t, float(value(t) if callable(value) else value)) for t in range(start, until + 1, 60)])

    def task_series(period, last, start=t0):
        return [series(task, "truenas_snapshot_task_enabled", 1, start), series(task, "truenas_snapshot_task_period_seconds", period, start),
                series(task, "truenas_snapshot_task_last_snapshot_timestamp_seconds", last, start)]
    stale = by["TrueNASSnapshotStale"]
    key = {tuple(sorted(task.items()))}
    # A new daily task: no snapshot; quiet for its bound (30 h 15) and the rule's 10 minutes, then stale.
    new_daily = task_series(86400, 0)
    assert not firing(stale, new_daily, t0 + 3600) and not firing(stale, new_daily, t0 + 30 * 3600), "a new task waits for its first run"
    assert firing(stale, new_daily, t0 + 1815 * 60 + 11 * 60) == key, "still none after its bound: stale"
    new_hourly = task_series(3600, 0)
    assert not firing(stale, new_hourly, t0 + 90 * 60) and firing(stale, new_hourly, t0 + 101 * 60) == key, "an hourly one after 1 h 30"
    # Once it has run, its age counts as before: fresh is quiet, older than the bound is stale.
    ran = task_series(86400, lambda t: t0 + 3600 if t >= t0 + 3600 else 0)
    assert not firing(stale, ran, t0 + 1815 * 60 + 11 * 60), "it ran within its bound"
    assert firing(stale, ran, t0 + 3600 + 1815 * 60 + 11 * 60) == key, "and then nothing for longer than the bound"
    disabled = [series(task, "truenas_snapshot_task_enabled", 0)] + new_daily[1:]
    assert not firing(stale, disabled, t0 + 35 * 3600), "a disabled task is not stale"

    # A replication that loops in RUNNING (a refused receive left a partial state): never ERROR, alerts past its period.
    running = by["TrueNASReplicationRunningLong"]
    assert running["labels"]["severity"] == "critical" and running["for"] == "5m" and "zfs receive -A" not in running["annotations"]["summary"]
    assert "Check for a resume token first" in running["annotations"]["summary"]
    loop = [series(replication, "truenas_replication_running_seconds", lambda t: t - t0),
            series(replication, "truenas_replication_period_seconds", 3600),
            series(replication, "truenas_replication_failed", 0)]
    assert not firing(running, loop, t0 + 2 * 3600 + 4 * 60) and firing(running, loop, t0 + 2 * 3600 + 6 * 60), "RUNNING past twice its hour"
    backlog = [series(replication, "truenas_replication_running_seconds", lambda t: min(t - t0, 6600)), loop[1]]
    assert not firing(running, backlog, t0 + 3 * 3600), "a first run after an outage, 1 h 50 min of backlog: no page"
    assert not firing(by["TrueNASReplicationFailed"], loop, t0 + 3 * 3600), "the case TrueNASReplicationFailed does not see"
    short = [series(replication, "truenas_replication_running_seconds", lambda t: (t - t0) % 600), loop[1]]
    assert not firing(running, short, t0 + 5 * 3600), "runs of minutes, every hour, are normal"
    unscheduled = [loop[0], series(replication, "truenas_replication_period_seconds", 0)]
    assert not firing(running, unscheduled, t0 + 5 * 3600), "no bound without a period"

    # The replica: nothing copied yet waits two hours, then is stale and unguarded; a copy older than 2 h is stale.
    replica_stale, unguarded = by["TrueNASReplicaStale"], by["TrueNASReplicaUnguarded"]
    new = [series(replication, "truenas_replication_enabled", 1),
           series(replica, "truenas_replication_destination_last_snapshot_timestamp_seconds", 0),
           series(replica, "truenas_replication_destination_guarded", 0)]
    target = {tuple(sorted(replica.items()))}
    assert not firing(replica_stale, new, t0 + 3600) and not firing(unguarded, new, t0 + 3600), "a new replication waits for its first run"
    assert firing(replica_stale, new, t0 + 2 * 3600 + 16 * 60) == target, "nothing copied two hours on"
    assert not firing(unguarded, new, t0 + 2 * 3600 + 20 * 60) and firing(unguarded, new, t0 + 2 * 3600 + 31 * 60) == target, \
        "a replica that does not exist or has no snapshot is unguarded (the guard exits 0 then)"
    copied = [new[0], series(replica, "truenas_replication_destination_last_snapshot_timestamp_seconds", lambda t: t - (t - t0) % 3600),
              series(replica, "truenas_replication_destination_guarded", 1)]
    assert not firing(replica_stale, copied, t0 + 10 * 3600) and not firing(unguarded, copied, t0 + 10 * 3600)
    behind = [new[0], series(replica, "truenas_replication_destination_last_snapshot_timestamp_seconds", t0 + 600)]
    assert firing(replica_stale, behind, t0 + 600 + 7200 + 16 * 60) == target, "a copy over two hours old"
    lapsed = [new[0], series(replica, "truenas_replication_destination_guarded", lambda t: 1 if t < t0 + 5 * 3600 else 0)]
    assert not firing(unguarded, lapsed, t0 + 5 * 3600 + 20 * 60) and firing(unguarded, lapsed, t0 + 5 * 3600 + 31 * 60) == target, \
        "an established replica's lapse: 30 minutes, as before"
    disabled = [series(replication, "truenas_replication_enabled", 0), behind[1]]
    assert not firing(replica_stale, disabled, t0 + 10 * 3600), "a disabled replication is not stale"
    switched_off = [series(replication, "truenas_replication_enabled", 0), new[2]]
    assert not firing(unguarded, switched_off, t0 + 10 * 3600), "a disabled replication's missing replica does not page"
    turned_off = [series(replication, "truenas_replication_enabled", lambda t: 1 if t < t0 + 5 * 3600 else 0), lapsed[1]]
    assert not firing(unguarded, turned_off, t0 + 5 * 3600 + 31 * 60), "nor once it is switched off"

    # #761: the database dump. Written every night: quiet; a night missed: stale after 26 h; a job that never wrote one
    # waits 26 h from its first report; the job missing from TrueNAS is its own alert; the file's name is the one watched.
    dump = {"job": "truenas", "name": "forgejo", "target": "backup-pool/backups/forgejo/database-dump"}
    dump_stale, dump_missing = by["TrueNASDatabaseDumpStale"], by["TrueNASDatabaseDumpMissing"]
    key = {tuple(sorted(dump.items()))}
    nightly = [series(dump, "truenas_database_dump_enabled", 1),
               series(dump, "truenas_database_dump_last_write_timestamp_seconds", lambda t: t - (t - t0) % 86400)]
    assert not firing(dump_stale, nightly, t0 + 39 * 3600), "a dump every night"
    stopped = [nightly[0], series(dump, "truenas_database_dump_last_write_timestamp_seconds", t0)]
    assert not firing(dump_stale, stopped, t0 + 26 * 3600 + 5 * 60) and firing(dump_stale, stopped, t0 + 26 * 3600 + 11 * 60) == key
    never = [nightly[0], series(dump, "truenas_database_dump_last_write_timestamp_seconds", 0)]
    assert not firing(dump_stale, never, t0 + 25 * 3600), "a new job waits for its first night"
    assert firing(dump_stale, never, t0 + 26 * 3600 + 11 * 60) == key, "none written 26 hours on"
    up = [series({"job": "truenas"}, "truenas_exporter_up", 1), series({"job": "truenas"}, "truenas_database_dump_collect_success", 1)]
    assert firing(dump_missing, up, t0 + 31 * 60) and not firing(dump_missing, up + nightly, t0 + 31 * 60)
    other = [series({**dump, "name": "other"}, "truenas_database_dump_enabled", 1)]
    assert firing(dump_missing, up + other, t0 + 31 * 60), "another dump does not stand for the declared one"
    unread = [up[0], series({"job": "truenas"}, "truenas_database_dump_collect_success", 0)]
    assert not firing(dump_missing, unread, t0 + 31 * 60), "unread is TrueNASDatabaseDumpUnread, not missing"
    assert firing(by["TrueNASDatabaseDumpUnread"], unread, t0 + 31 * 60)
    storage = yaml.safe_load((ROOT / "services/truenas/storage.yaml").read_text())
    assert [d["name"] for d in storage["dumps"]] == re.findall(r'truenas_database_dump_enabled\{job="truenas",name="([^"]+)"\}', dump_missing["expr"]), \
        "TrueNASDatabaseDumpMissing watches the file's dumps"


def main():
    # The guard is the module's: headless-vm carries prevent_destroy, headless-vm-disposable does not (WP #353).
    assert_protected_vm(ROOT / "terraform/stacks/observability", "observability", "the VM holds the measurement history")
    dashboard_folders()
    geoip_rules()
    parked_hosts()
    os_patching()
    resolver_probe()
    outage_rules()
    memory_rules()
    memory_dashboards()
    workstation_rules()
    remote_control_rule()
    disk_rules()
    penpot_removal_rule()
    penpot_copy_capacity_rules()
    penpot_memory_rules()
    penpot_session_rules()
    pgbackrest_rules()
    fixture_rules()
    ci_metrics()
    ci_regressions()
    topology_model()
    disposable_leases()
    collector_counts()
    access_point()
    try:
        charts_and_collectors()
    except ChartsUnavailable as reason:
        print(f"SKIPPED: the chart renderings and the checks after the first one ({reason}); run tests/observability.py where helm and the chart downloads are")
        print("PASS: the resolver probe and its alert (TASK-091), the observability VM's releases, rules and Alertmanager, "
              "the CI dashboard's allow-list and the regression warnings (TASK-112)")


def observability_gate(services):
    """Loki, Alertmanager and vmalert ask nobody who they are (#503): the network and Grafana reach them through a filter
    that lets the calls in use pass, by method and exact path, and nothing that stops, deletes, silences or reconfigures."""
    static, routes = yaml.safe_load(render_vm("gate.yml.j2")), yaml.safe_load(render_vm("gate-routes.yml.j2"))["http"]
    gate = services["gate"]
    assert gate["read_only"] is True and gate["cap_drop"] == ["ALL"] and gate["user"] == "65532:65532" and set(gate["depends_on"]) == {"loki", "alertmanager", "vmalert"}
    assert gate["volumes"] == ["./gate.yml:/etc/traefik/traefik.yml:ro", "./gate-routes.yml:/etc/traefik/routes.yml:ro"]
    assert "api" not in static and set(static["providers"]) == {"file"} and {n: e["address"] for n, e in static["entryPoints"].items()} == {
        "loki": ":3100", "alertmanager": ":9093", "vmalert": ":8880"}
    for name, entry in static["entryPoints"].items():
        encoded = entry["http"]["encodedCharacters"]
        assert len(encoded) == 7 and not any(encoded.values()), f"{name}: an encoded character must not hide a path"
    assert {n: s["loadBalancer"]["servers"] for n, s in routes["services"].items()} == {
        "loki": [{"url": "http://loki:3100"}], "alertmanager": [{"url": "http://alertmanager:9093"}], "vmalert": [{"url": "http://vmalert:8880"}]}
    rules = []
    for name, router in routes["routers"].items():
        if name == "loki-tail":  # the one connection that may change protocol, and only to a websocket
            assert router["rule"] == "Method(`GET`) && Path(`/loki/api/v1/tail`) && HeaderRegexp(`Upgrade`, `^(?i)websocket$`)" and "middlewares" not in router
            rules.append(("loki", {"GET"}, re.compile("/loki/api/v1/tail")))
            continue
        assert router["middlewares"] == ["no-upgrade"], f"{name}: Loki accepts h2c, whose requests nobody would filter"
        methods, paths = re.findall(r"Method\(`(\w+)`\)", router["rule"]), re.findall(r"(PathRegexp|Path)\(`([^`]+)`\)", router["rule"])
        assert methods and len(paths) == 1, name
        shape = " || ".join(f"Method(`{m}`)" for m in methods)
        shape = f"({shape})" if len(methods) > 1 else shape
        kind, path = paths[0]
        assert router["rule"].split() == f"{shape} && {kind}(`{path}`)".split(), f"{name}: methods and one path, nothing else"
        assert kind == "Path" or (path.startswith("^/") and path.endswith("$") and ".*" not in path and ".+" not in path), f"{name}: a whole path"
        assert len(router["entryPoints"]) == 1 and router["service"] == router["entryPoints"][0], name
        rules.append((router["service"], set(methods), re.compile(path if kind == "PathRegexp" else re.escape(path))))

    assert routes["middlewares"] == {"no-upgrade": {"headers": {"customRequestHeaders": {"Upgrade": "", "HTTP2-Settings": ""}}}}

    def passes(entry, method, path):
        return any(e == entry and method in m and r.fullmatch(path) for e, m, r in rules)
    api = "/loki/api/v1/"
    for path in ("query", "query_range", "labels", "label/job/values", "series", "index/stats", "index/volume", "detected_labels", "tail"):
        assert passes("loki", "GET", api + path), path
    assert passes("loki", "POST", api + "push") and not passes("loki", "GET", api + "push")
    for path in ("/ready", "/metrics", api + "rules"):
        assert passes("loki", "GET", path) and not passes("loki", "POST", path), path
    for method in ("GET", "POST", "PUT", "DELETE"):
        for path in ("/ingester/shutdown", "/ingester/prepare_shutdown", "/flush", "/log_level", "/config", "/services", "/ring", "/compactor/ring",
                     "/debug/pprof/cmdline", api + "delete", api + "cache/generation_numbers", api + "rules/ns", api + "label/a/b/values", "/"):
            assert not passes("loki", method, path), (method, path)
        for path in ("/-/reload", "/-/quit", "/debug/pprof/cmdline", "/api/v2/silence/x", "/"):
            assert not passes("alertmanager", method, path), (method, path)
        for path in ("/-/reload", "/flags", "/config", "/debug/pprof/cmdline", "/"):
            assert not passes("vmalert", method, path), (method, path)
        if method != "GET":
            assert not any(passes("alertmanager", method, p) for p in ("/api/v2/alerts", "/api/v2/silences")), "no silence, no invented alert"
    assert all(passes("alertmanager", "GET", p) for p in ("/api/v2/alerts", "/-/ready", "/metrics"))
    assert all(passes("vmalert", "GET", p) for p in ("/health", "/metrics", "/api/v1/rules", "/api/v1/alerts"))
    loki = yaml.safe_load(render_vm("loki.yml.j2"))
    assert loki["limits_config"]["deletion_mode"] == "disabled" and loki["compactor"]["retention_enabled"] is True, "retention goes on"
    role_tasks = {task["name"]: task for task in yaml.safe_load((VM_ROLE / "tasks/main.yml").read_text())}
    check = role_tasks["Check that the gate refuses the administrative calls"]
    assert check["ansible.builtin.uri"]["status_code"] == 404 and not any("shutdown" in p or "flush" in p for p in check["loop"]), "harmless calls only"


def charts_and_collectors():
    # On the VM (ADR-020): the releases are pinned, the five services are one Compose project, nothing scrapes.
    vm_defaults = yaml.safe_load((VM_ROLE / "defaults/main.yml").read_text())
    assert set(vm_defaults["observability_images"]) == {"victoria-metrics", "vmalert", "alertmanager", "loki", "grafana", "gate"}
    assert all(re.fullmatch(r"docker\.io/[a-z/-]+:v?\d+\.\d+\.\d+", image) for image in vm_defaults["observability_images"].values()), "pinned releases"
    project = yaml.safe_load(render_vm("compose.yml.j2"))
    services = project["services"]
    assert set(services) == set(vm_defaults["observability_images"]) and all(s["restart"] == "unless-stopped" for s in services.values())
    text = render_vm("compose.yml.j2")
    assert "promscrape" not in text and "docker.sock" not in text, "Alloy collects; VictoriaMetrics scrapes nothing"
    for flag in ("-retentionPeriod=90d", "-search.maxStalenessInterval=5m", "-httpListenAddr=:8428"):
        assert flag in services["victoria-metrics"]["command"], flag
    # The administrative calls need a key made on the host (#503): only its file is named, on the project and in Git.
    key_file = "/etc/victoria-metrics/admin.key"
    assert services["victoria-metrics"]["volumes"] == ["./victoria-metrics-admin.key:" + key_file + ":ro",
                                                       "/var/lib/observability/victoria-metrics:/storage"]
    guarded = {c.split("=")[0].lstrip("-"): c.split("=", 1)[1] for c in services["victoria-metrics"]["command"] if "AuthKey" in c}
    assert set(guarded) == {"deleteAuthKey", "snapshotAuthKey", "forceMergeAuthKey", "forceFlushAuthKey", "logNewSeriesAuthKey",
                            "metricNamesStatsResetAuthKey", "configAuthKey", "reloadAuthKey", "flagsAuthKey", "pprofAuthKey"}, guarded
    assert set(guarded.values()) == {"file://" + key_file}, "a key's value never on a command line"
    assert "metricsAuthKey" not in guarded, "Alloy scrapes /metrics without a key"
    role_tasks = {task["name"]: task for task in yaml.safe_load((VM_ROLE / "tasks/main.yml").read_text())}
    assert role_tasks["Make the key of the metrics database's administrative calls"]["ansible.builtin.shell"]["creates"].endswith("victoria-metrics-admin.key")
    assert role_tasks["Keep that key readable by root alone"]["ansible.builtin.file"]["mode"] == "0400"
    order = list(role_tasks)
    make_key, whole = "Make the key of the metrics database's administrative calls", "Refuse a key that is not whole"
    up, refused = "Bring the project to the state of its files", "Check that the metrics database refuses an administrative call without its key"
    assert order.index(make_key) < order.index(whole) < order.index(up) < order.index(refused), "a whole key before the start, its effect after"
    assert role_tasks[make_key]["notify"] == "Restart VictoriaMetrics" and role_tasks[refused]["ansible.builtin.uri"]["status_code"] == 401
    # The task's own script, twice: it makes a whole key; cut short, it leaves no file, because an empty key protects nothing.
    with tempfile.TemporaryDirectory() as directory:
        script = role_tasks[make_key]["ansible.builtin.shell"]["cmd"].replace("{{ observability_directory }}", directory)
        broken = subprocess.run(["/bin/bash", "-c", script.replace("/dev/urandom", "/dev/null")], capture_output=True)
        assert broken.returncode != 0 and not list(Path(directory).iterdir()), "nothing left by a failed run"
        subprocess.run(["/bin/bash", "-c", script], check=True, capture_output=True)
        (made,) = Path(directory).iterdir()
        assert made.name == "victoria-metrics-admin.key" and re.fullmatch("[0-9a-f]{64}", made.read_text()) and made.stat().st_mode & 0o777 == 0o400
    # vmalert: the rules, evaluated once a minute, their state written back; firing alerts go to Alertmanager,
    # which posts to Discord with a webhook read from a file only its user can read, never from Git.
    for flag in ("datasource", "remoteWrite", "remoteRead"):
        assert f"-{flag}.url=http://victoria-metrics:8428" in services["vmalert"]["command"], flag
    assert "-notifier.url=http://alertmanager:9093" in services["vmalert"]["command"] and "-evaluationInterval=1m" in services["vmalert"]["command"]
    alerting = yaml.safe_load(render_vm("alertmanager.yml.j2"))
    (receiver,) = alerting["receivers"]
    assert alerting["route"]["receiver"] == receiver["name"] == "discord"
    assert receiver["discord_configs"] == [{"webhook_url_file": "/etc/alertmanager/discord-url", "send_resolved": True}]
    assert "discord.com" not in text + render_vm("alertmanager.yml.j2") and "webhook_url:" not in render_vm("alertmanager.yml.j2"), "the webhook address is not in Git"
    vm_tasks = {t["name"]: t for t in yaml.safe_load((VM_ROLE / "tasks/main.yml").read_text())}
    webhook = vm_tasks["Write the alerts' Discord webhook"]
    assert webhook["no_log"] is True and webhook["ansible.builtin.copy"]["mode"] == "0400" and "DISCORD_ALERT_WEBHOOK" in MAKEFILE
    assert vm_tasks["Write Grafana's passwords"]["no_log"] is True and vm_tasks["Write Grafana's passwords"]["ansible.builtin.copy"]["mode"] == "0600"
    rules = [rule for group in yaml.safe_load((OBS / "alerts.yml").read_text())["groups"] for rule in group["rules"]]
    assert len(rules) >= 35 and all(r["labels"]["severity"] in ("warning", "critical") and r["annotations"]["summary"] and r["for"] for r in rules)
    assert not any("timestamp(" in r["expr"] for r in rules), "a silent host is found with lag(): timestamp() never exceeds the staleness interval"
    # A disposable VM (TASK-058, label lifecycle="disposable") goes away on purpose: the per-host absence alerts skip it.
    by_name = {r["alert"]: r for r in rules}
    assert re.search(r'node_load1\{lifecycle!="disposable",instance!~"[^"]*"\}\[7d\]', by_name["HostSilent"]["expr"])
    for rule in rules:
        if re.search(r"\b(lag|absent|absent_over_time|count_over_time)\(node_", rule["expr"]) and "pve-" not in rule["expr"]:
            assert 'lifecycle!="disposable"' in rule["expr"], f"{rule['alert']} fires when a disposable VM is destroyed"
    assert "services/observability/alerts.yml" in vm_tasks["Copy the alert rules"]["ansible.builtin.copy"]["src"]
    # A rules file vmalert cannot load would stop every alert: the pinned vmalert's dry run checks the new file before
    # it replaces the deployed one, so the restart (a handler, notified only by a replaced file) and the compose start
    # after it never see a file that failed. No secret is in the file (it is in Git), so nothing needs no_log.
    copy_rules = vm_tasks["Copy the alert rules"]["ansible.builtin.copy"]
    mount = "/etc/vmalert/alerts.yml"
    assert copy_rules["validate"] == (f"docker run --rm --network none -v %s:{mount}:ro {{{{ observability_images['vmalert'] }}}} "
                                      f"-rule={mount} -dryRun"), copy_rules.get("validate")
    assert vm_tasks["Copy the alert rules"]["notify"] == "Restart vmalert"
    order = list(vm_tasks)
    starts = [n for n, t in vm_tasks.items() if "docker compose up" in json.dumps(t) or "restart vmalert" in json.dumps(t)]
    assert starts and all(order.index("Copy the alert rules") < order.index(n) for n in starts), starts
    assert "Install Docker, Compose and the firewall" in order[:order.index("Copy the alert rules")]
    assert "vmalert" in vm_defaults["observability_images"]
    observability_gate(services)
    firewall = render_vm("firewall.nft.j2")
    assert "flush ruleset" not in firewall and "policy drop;" in firewall
    assert 'iifname "eth0" ct state new ip saddr != { 192.168.0.72, 192.168.0.73, 192.168.0.40/29, 192.168.0.30 } drop' in firewall, \
        "the published ports are for the edge pair, the k3s servers and the workstation"
    assert 'iifname "eth0" ct state new ct original ip daddr != 192.168.0.55 drop' in firewall, "nothing addressed to loopback or to a container (#503)"
    # No host posts to Alertmanager (TASK-066, ADR-024 item 5): backup failures come from metrics and the journal.
    assert "9093" not in firewall
    # kube-state-metrics: only the allow-list.
    docs, text = render("kube-state-metrics", "kube-state-metrics", "OBS_PROMETHEUS_REPO", "OBS_KSM_CHART", "kube-state-metrics.yaml")
    values = yaml.safe_load((OBS / "kube-state-metrics.yaml").read_text())
    ksm_allowed = set(values["metricAllowlist"])
    assert "--metric-allowlist=" + ",".join(values["metricAllowlist"]) in text
    assert next(d for d in docs if d["kind"] == "Service")["metadata"]["name"] == "kube-state-metrics"

    # Loki: one process on the VM's disk, the schema of the history it took over; seven days.
    loki = yaml.safe_load(render_vm("loki.yml.j2"))
    assert loki["limits_config"]["retention_period"] == "168h" and loki["compactor"]["retention_enabled"] is True
    # The Security dashboards' top-N by source address: more distinct sources in a range than Loki's default of 500.
    assert loki["limits_config"]["max_query_series"] == 100000
    assert loki["schema_config"]["configs"] == [{"from": "2026-01-01", "index": {"period": "24h", "prefix": "index_"},
                                                 "object_store": "filesystem", "schema": "v13", "store": "tsdb"}]
    assert loki["common"]["storage"]["filesystem"]["chunks_directory"] == "/var/loki/chunks" and loki["analytics"]["reporting_enabled"] is False
    # Its ruler: the log alerts, from rules/fake (the tenant without auth), to Alertmanager on the compose network.
    assert loki["auth_enabled"] is False and loki["ruler"]["alertmanager_url"] == "http://alertmanager:9093"
    assert loki["ruler"]["storage"] == {"type": "local", "local": {"directory": "/var/loki/rules"}}
    copy_rules = vm_tasks["Copy the log alerts"]["ansible.builtin.copy"]
    assert copy_rules["src"].endswith("services/observability/log-alerts.yml") and copy_rules["dest"].endswith("/loki/rules/fake/log-alerts.yml")
    firewall_metrics()
    platform_metrics()

    # Alloy in the cluster: one Deployment, no host access, least-privilege rules.
    docs, text = render("alloy", "alloy", "OBS_GRAFANA_LABS_REPO", "OBS_ALLOY_CHART", "alloy.yaml")
    assert [d["kind"] for d in docs].count("Deployment") == 1 and "hostPath" not in text
    role_rules = [rule for d in docs if d["kind"] == "ClusterRole" for rule in d["rules"]]
    granted = {r for rule in role_rules for r in rule.get("resources", [])}
    # nodes/pods (read-only pod list of a kubelet) is added by the chart itself.
    assert {"nodes/metrics", "pods/log"} <= granted <= {"nodes", "pods", "namespaces", "pods/log", "nodes/metrics", "nodes/pods"}, granted
    assert "nodes/proxy" not in granted and "secrets" not in granted
    assert {u for rule in role_rules for u in rule.get("nonResourceURLs", [])} <= {"/metrics"}
    assert all(set(rule["verbs"]) <= {"get", "list", "watch"} for rule in role_rules), "read-only"
    cluster = (OBS / "cluster.alloy").read_text()
    # What needs no Kubernetes runs on the observability VM (outage proof of 2026-12-02): the switch, pfSense, the
    # edge pair and every probe of an address outside the cluster.
    infra = (OBS / "infrastructure.alloy").read_text()
    # the keep rules' count and Cilium's keep-list: collector_counts(), which needs no helm (#1042)
    # The wiki (TASK-088): its own endpoint, scraped inside the cluster; the alerts ask only for what is kept and for
    # what the freshness check pushes (windmill/f/wiki/freshness.py).
    wiki_keep = re.search(r'prometheus.relabel "wiki".*?regex\s*=\s*"([^"]+)"', cluster, re.S).group(1)
    assert '"wiki.wiki.svc:80"' in cluster and 'metrics_path    = "/metrics"' in cluster and "_bucket" not in wiki_keep
    wiki_rules = [r for r in rules if r["alert"].startswith("Wiki")]
    assert {r["alert"] for r in wiki_rules} == {"WikiPagesNotPulled", "WikiSchedulerStopped", "WikiMetricsMissing"}
    # up is kept, so a scrape answered with 401/403 (up == 0) or no scrape at all does not leave the page-count rule silent.
    assert re.fullmatch(wiki_keep, "up") and "absent(up{job=\"wiki\"})" in next(r["expr"] for r in wiki_rules if r["alert"] == "WikiMetricsMissing")
    for rule in wiki_rules:
        for metric in re.findall(r"\bwiki_[a-z_]+", rule["expr"]):
            assert re.fullmatch(wiki_keep, metric), f"{rule['alert']}: {metric} is dropped by the wiki's keep-list"
    assert "homelab_wiki_export_pages" in (ROOT / "windmill/f/wiki/freshness.py").read_text()
    # Vulnerability-Lookup (#543): feed freshness from its own endpoint inside the cluster; every series an alert reads is
    # kept, and losing the scrape is an alert of its own.
    vl_keep = re.search(r'prometheus.relabel "vulnerability_lookup".*?regex\s*=\s*"([^"]+)"', cluster, re.S).group(1)
    assert '"vulnerability-lookup.vulnerability-lookup.svc:10001"' in cluster and re.fullmatch(vl_keep, "up")
    vl_rules = [r for r in rules if r["alert"].startswith("VulnerabilityLookup")]
    assert {"VulnerabilityLookupSourceStale", "VulnerabilityLookupMetricsMissing"} <= {r["alert"] for r in vl_rules}
    for rule in vl_rules:
        for metric in re.findall(r"\bvulnerability_lookup_[a-z_]+", rule["expr"]):
            assert re.fullmatch(vl_keep, metric), f"{rule['alert']}: {metric} is dropped by Vulnerability-Lookup's keep-list"
    # Penpot (#683): the backend's /metrics inside the cluster, a bounded keep-list without timing summaries; losing
    # the scrape is an alert of its own, which waits for the Deployment.
    pp_keep = re.search(r'prometheus.relabel "penpot".*?regex\s*=\s*"([^"]+)"', cluster, re.S).group(1)
    assert '"penpot-backend.penpot.svc:6060"' in cluster and re.fullmatch(pp_keep, "up")
    # #758: the JVM's memory and collectors, and update-file's timing as its count and sum only: no bucket of any
    # histogram, and every other RPC method's timing dropped by the rules after the keep-list.
    for metric in ("penpot_rpc_main_timing_bucket", "penpot_rpc_update_file_validation_timing_bucket",
                   "penpot_rpc_update_file_validation_timing_count", "penpot_rpc_management_timing_count", "jvm_threads_current"):
        assert not re.fullmatch(pp_keep, metric), metric
    block = re.search(r'prometheus.relabel "penpot" \{(.*?)\n\}', cluster, re.S).group(1)
    job = {"job": "penpot", "instance": "penpot"}
    for name, extra, kept in (("penpot_rpc_main_timing_count", {"name": "update-file"}, True),
                              ("penpot_rpc_main_timing_sum", {"name": "update-file"}, True),
                              ("penpot_rpc_main_timing_count", {"name": "get-file"}, False),
                              ("penpot_rpc_main_timing_bucket", {"name": "update-file", "le": "100.0"}, False),
                              ("jvm_memory_bytes_used", {"area": "heap"}, True), ("jvm_memory_bytes_max", {"area": "heap"}, True),
                              ("jvm_memory_pool_collection_used_bytes", {"pool": "G1 Old Gen"}, True),
                              ("jvm_gc_collection_seconds_sum", {"gc": "G1 Young Generation"}, True),
                              ("penpot_rpc_update_file_changes_total", {}, True), ("penpot_websocket_active_connections", {}, True)):
        result = relabel(block, {"__name__": name, **job, **extra})
        assert (result is not None) == kept and (result is None or "__tmp_keep" not in result), (name, extra, result)
    pp_rules = {r["alert"]: r for r in rules if r["alert"].startswith("Penpot") and not r["alert"].startswith("PenpotSession")}  # sessions: penpot_session_rules
    assert set(pp_rules) == {"PenpotMetricsMissing", "PenpotAssetsCopyStale", "PenpotAssetsVerifyStale", "PenpotAssetsVerifyFailed",
                             "PenpotAssetsCopySuspended", "PenpotAssetsCopyUnobserved", "PenpotAssetsRemovalsHigh",
                             "PenpotAssetsCopyFiguresMissing", "PenpotAssetsRemovedLarge", "PenpotHeapAfterGCHigh",
                             "PenpotBackendNearMemoryLimit", "PenpotBackendCPUThrottled"}, sorted(pp_rules)
    assert 'deployment="penpot-backend"' in pp_rules["PenpotMetricsMissing"]["expr"]
    # The assets copy (#685, services/penpot/assets-backup.yaml): hourly, stale after three schedules; the daily check
    # after a day and two hours; a failed check while its Job is kept; neither fires before Penpot is deployed.
    assert "> 10800" in pp_rules["PenpotAssetsCopyStale"]["expr"] and "> 93600" in pp_rules["PenpotAssetsVerifyStale"]["expr"]
    for name, cronjob in (("PenpotAssetsCopyStale", "penpot-assets-copy"), ("PenpotAssetsVerifyStale", "penpot-assets-verify")):
        expr = pp_rules[name]["expr"]
        assert expr.count(f'cronjob="{cronjob}"') == 4 and "kube_cronjob_created" in expr and "kube_cronjob_spec_suspend" in expr, name
    assert 'job_name=~"penpot-assets-verify-.+"' in pp_rules["PenpotAssetsVerifyFailed"]["expr"]
    assert 'deployment="penpot-backend"' in pp_rules["PenpotAssetsCopyUnobserved"]["expr"]
    schedules = {d["metadata"]["name"]: d["spec"]["schedule"] for d in yaml.safe_load_all((ROOT / "services/penpot/assets-backup.yaml").read_text())
                 if d["kind"] == "CronJob"}
    assert schedules == {"penpot-assets-copy": "20 * * * *", "penpot-assets-verify": "40 4 * * *"}, "the thresholds assume these schedules"
    for moved in ('prometheus.exporter.snmp "switch"', 'prometheus.scrape "pfsense"', 'prometheus.scrape "edge"', 'prometheus.exporter.blackbox "net"'):
        assert moved in infra and moved not in cluster, moved
    in_cluster = set(re.findall(r'name\s*=\s*"([^"]+)"\s*\n\s*address\s*=\s*"([^"]+)"', cluster))
    # The cluster probes its own Services, and the three media apps whose containers admit only its nodes, and
    # Prowlarr's helper FlareSolverr (#601, no name or route; ServiceNotAnswering covers it like the others).
    assert {name for name, address in in_cluster if ".svc" not in address} == {"radarr", "sonarr", "prowlarr", "flaresolverr"}, in_cluster
    assert ("flaresolverr", "http://192.168.0.86:8191/health") in in_cluster
    assert not any(".svc" in address for _, address in re.findall(r'name\s*=\s*"([^"]+)"\s*\n\s*address\s*=\s*"([^"]+)"', infra))
    assert 'prometheus.remote_write "' not in infra and 'loki.write "' not in infra, "the agent's own writers carry it"
    # Control plane (audit of 2026-12-01): etcd on the node port, API server, CoreDNS and Traefik, each with a keep-list and no histogram of the API server.
    assert all(f'job_name        = "{job}"' in cluster or f'job_name          = "{job}"' in cluster for job in ("etcd", "apiserver", "coredns", "traefik"))
    assert 'replacement   = "$1:2381"' in cluster and "apiserver_request_duration_seconds_bucket" not in cluster
    # The pod network (Cilium, ADR-019): agents, flow metrics and operator on the node address, state and drops only (no histogram).
    assert 'job_name        = "cilium"' in cluster and 'regex         = "9962|9963|9965"' in cluster
    assert {"CiliumAgentDown", "CiliumNodeUnreachable", "CiliumMapAlmostFull", "CiliumPolicyDrops"} <= {r["alert"] for r in rules}
    # The edge proxy pair (ADR-020), outside k3s: both containers scraped by name, the shared address and each container probed, three alerts.
    edge_keep = infra.split('prometheus.relabel "edge"')[1].split("}\n}")[0]
    assert 'job_name        = "edge"' in infra and "_bucket" not in edge_keep and "traefik_tls_certs_not_after" in edge_keep
    for address, instance in (("192.168.0.72:8082", "infra-edge-01"), ("192.168.0.73:8082", "infra-edge-02")):
        assert f'{{"__address__" = "{address}", "instance" = "{instance}"}}' in infra
    for name, address in (("edge-shared-address", "192.168.0.21:443"), ("edge-01", "192.168.0.72:443"), ("edge-02", "192.168.0.73:443")):
        assert re.search(rf'name\s*=\s*"{name}"\s*address\s*=\s*"{re.escape(address)}"\s*module\s*=\s*"tcp"', infra), name
    edge_alerts = {r["alert"]: r for r in rules if r["alert"].startswith("Edge")}
    assert set(edge_alerts) == {"EdgeDown", "EdgeNotRedundant", "EdgeCertificateExpiring"} and edge_alerts["EdgeDown"]["labels"]["severity"] == "critical"
    truenas(cluster, rules)
    pfsense(infra)
    ci_runners(infra)
    garage(infra, rules)
    assert set(re.findall(r'scrape_interval\s*=\s*"(\w+)"', cluster)) == {"60s"}
    assert set(re.findall(r'scrape_interval\s*=\s*"(\w+)"', infra)) == {"60s", "15s"}, "the switch is read more often: its byte counters are 32-bit"
    # The switch: asked over SNMPv3 for the columns it has; the sign-in is a mounted Secret, never in Git.
    snmp = yaml.safe_load((OBS / "snmp.yml").read_text())
    module = snmp["modules"]["qsw_if"]
    assert set(snmp) == {"modules"} and "auths" not in (OBS / "snmp.yml").read_text().replace("# ", ""), "no sign-in in Git"
    assert all(oid.startswith("1.3.6.1.2.1.2.2.1.") for oid in module["walk"]) and module["get"] == ["1.3.6.1.2.1.1.3.0"]
    assert "1.3.6.1.2.1.2.2.1.2" not in module["walk"], "the port descriptions are not asked: the switch does not answer 25 at once"
    assert {m["oid"] for m in module["metrics"]} - {"1.3.6.1.2.1.1.3"} == set(module["walk"])
    switch_metrics = {m["name"] for m in module["metrics"]}
    switch_keep = keep_regexes(infra)[0]
    assert all(re.fullmatch(switch_keep, name) for name in switch_metrics), "everything the module reads is kept"
    assert 'config_files = ["/etc/alloy/snmp.yml", "/etc/alloy-snmp/auth.yml"]' in infra and 'auth    = "switch_v3"' in infra
    assert "switch-snmp" not in text and "switch-snmp" not in MAKEFILE, "the cluster no longer holds the switch's sign-in"
    generator = yaml.safe_load((OBS / "kustomization.yaml").read_text())["configMapGenerator"]
    assert "snmp.yml" not in generator[0]["files"] and (OBS / "dashboards/Network/switch.json").is_file()
    agent_tasks = {t["name"]: t for t in yaml.safe_load((ROLE / "tasks/main.yml").read_text())}
    sign_in = agent_tasks["Write the switch's sign-in"]
    assert sign_in["no_log"] is True and sign_in["ansible.builtin.copy"]["mode"] == "0640" and "switch-snmp-auth.py" in sign_in["ansible.builtin.copy"]["content"]
    assert all(agent_tasks[n]["when"] == "alloy_agent_infrastructure | bool" for n in ("Require the switch's sign-in for the infrastructure probes", "Copy what is asked of the switch", "Write the switch's sign-in"))
    assert not any(g["name"] == "grafana-dashboards" for g in generator), "the dashboards go to the VM, not into a ConfigMap"
    auth_env = {"SWITCH_SNMP_USERNAME": "synthetic", "SWITCH_SNMP_AUTH_PASSWORD": "synthetic-auth: \"x\"", "SWITCH_SNMP_PRIVACY_PASSWORD": "synthetic-priv"}
    made = subprocess.run([sys.executable, str(ROOT / "scripts/switch-snmp-auth.py")], capture_output=True, text=True, env=auth_env)
    auth = yaml.safe_load(made.stdout)["auths"]["switch_v3"]
    assert (auth["version"], auth["security_level"], auth["auth_protocol"], auth["priv_protocol"]) == (3, "authPriv", "SHA", "DES")
    assert auth["password"] == auth_env["SWITCH_SNMP_AUTH_PASSWORD"] and auth["priv_password"] == "synthetic-priv"
    assert subprocess.run([sys.executable, str(ROOT / "scripts/switch-snmp-auth.py")], capture_output=True, env={}).returncode != 0
    assert "http://victoria-metrics.monitoring.svc:8428/api/v1/write" in cluster and "kube-state-metrics.monitoring.svc:8080" in cluster and "loki.source.kubernetes" in cluster

    # Grafana: state in the shared PostgreSQL over TLS, passwords from a root-only file, dashboards and data sources from Git.
    grafana = configparser.RawConfigParser()
    grafana.read_string(render_vm("grafana.ini.j2"))
    database = grafana["database"]
    assert (database["type"], database["host"], database["name"], database["ssl_mode"]) == ("postgres", "192.168.0.60:5432", "grafana", "require")
    assert "password" not in database and "client_secret" not in grafana["auth.generic_oauth"] and grafana["users"]["allow_sign_up"] == "false"
    assert grafana["server"]["root_url"] == "https://grafana.doku-lab.net/" and grafana["auth.generic_oauth"]["role_attribute_strict"] == "true"
    sources = yaml.safe_load(render_vm("datasources.yml.j2"))["datasources"]
    assert {d["uid"]: d["url"] for d in sources} == {"prometheus": "http://victoria-metrics:8428", "loki": "http://gate:3100"}
    assert services["grafana"]["env_file"] == "grafana.env" and "./dashboards:/var/lib/grafana/dashboards/homelab:ro" in services["grafana"]["volumes"]
    apps = yaml.safe_load((ROOT / "ansible/vars/postgresql-apps.yml").read_text())["postgresql_apps"]
    assert {"name": "grafana"} in apps

    # In the cluster: no route and no chart of the stack, only two Services without selector that name the VM.
    access = {(d["kind"], d["metadata"]["name"]): d for d in yaml.safe_load_all((OBS / "access.yaml").read_text())}
    assert {kind for kind, _ in access} == {"Namespace", "Service", "EndpointSlice"}, "no route, no secret"
    for name, port in (("victoria-metrics", 8428), ("loki", 3100)):
        assert "selector" not in access[("Service", name)]["spec"] and access[("Service", name)]["spec"]["ports"][0]["port"] == port
        slices = access[("EndpointSlice", name)]
        assert slices["endpoints"] == [{"addresses": ["192.168.0.55"]}] and slices["ports"][0]["port"] == port
        assert slices["metadata"]["labels"] == {"kubernetes.io/service-name": name}
    application = yaml.safe_load((ROOT / "services/argocd/apps/monitoring.yaml").read_text())
    assert sorted(s["chart"] for s in application["spec"]["sources"] if "chart" in s) == ["alloy", "kube-state-metrics"], "collectors only"
    for gone in ("victoriametrics.yaml", "vmalert.yaml", "loki.yaml", "grafana.yaml"):
        assert not (OBS / gone).exists(), gone
    # Agents write through the edge pair: one exact path each, for the managed hosts only (tests/edge.py checks the routes).
    edge = {s["name"]: s for s in yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())["edge_sites"]}
    managed = edge["metrics"]["sources"]
    assert "192.168.0.0/24" not in managed and "192.168.0.40/29" in managed and edge["logs"]["sources"] == managed
    assert edge["grafana"] == {"name": "grafana", "backend": "http://192.168.0.55:3000", "lan_only": True}

    # Agent on the VMs: pinned package and key, short collector list, PostgreSQL part only on the members.
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert re.fullmatch(r"\d+\.\d+\.\d+-\d+", defaults["alloy_agent_version"]) and re.fullmatch(r"[0-9a-f]{64}", defaults["alloy_agent_apt_signing_sha256"])
    assert len(defaults["alloy_agent_collectors"]) <= 10 and "processes" not in defaults["alloy_agent_collectors"]
    plain, member = render_agent("storage-01"), render_agent("pg-01")
    assert "prometheus.exporter.postgres" not in plain and "patroni" not in plain
    assert 'replacement  = "storage-01"' in plain and "https://metrics.doku-lab.net/api/v1/write" in plain and "insecure_skip_verify = false" in plain
    assert "https://logs.doku-lab.net/loki/api/v1/push" in plain and "exporter.snmp" not in plain
    assert [m for m in re.findall(r'prometheus.exporter.blackbox "(\w+)"', plain)] == ["resolver"], "only the host's resolver probe"
    # Extra labels (a disposable VM of TASK-058): added after cluster on both write paths; without them the
    # configuration is the one every host had before the variable existed.
    assert defaults["alloy_agent_external_labels"] == {}
    for text in (plain, member):
        assert text.count('  external_labels = {cluster = "doku-lab"}\n') == 2 and "lifecycle" not in text
    disposable = render_agent("storage-01", alloy_agent_external_labels={"lifecycle": "disposable"})
    assert disposable.count('  external_labels = {cluster = "doku-lab", lifecycle = "disposable"}\n') == 2
    assert disposable.replace(', lifecycle = "disposable"', "") == plain, "the label is the only difference"
    # The observability VM: the infrastructure jobs appended, written to its own databases, not through the edge it watches.
    watcher = render_agent("infra-observability-01")
    assert infra.strip() in watcher and 'replacement  = "infra-observability-01"' in watcher
    assert 'url = "http://127.0.0.1:8428/api/v1/write"' in watcher and 'url = "http://127.0.0.1:3100/loki/api/v1/push"' in watcher
    # No write url through the edge (the access probe's GET of https://metrics.doku-lab.net/api/v1/write, TASK-104, is
    # a probe address, not where the VM writes).
    assert not re.search(r'url\s*=\s*"https?://[a-z.-]*doku-lab\.net/(api/v1/write|loki/api/v1/push)"', watcher)
    assert 'address = "https://metrics.doku-lab.net/api/v1/write"' in watcher or "access-metrics" not in watcher
    assert "host=/var/run/postgresql&user=alloy" in member and '"__address__" = "192.168.0.61:8008"' in member
    dsn = re.search(r'data_source_names = \["([^"]+)"\]', member).group(1)
    assert dsn.startswith("postgresql:///postgres?") and "password" not in dsn and "@" not in dsn, "local socket, no password"
    postgres_keep = keep_regexes(member.split('prometheus.relabel "postgres"')[1].split("\n}\n")[0])
    assert len(postgres_keep) == 1 and postgres_keep[0] == "|".join(defaults["alloy_agent_postgresql_metrics"])

    # Every metric a dashboard panel or an alert asks for is one we collect.
    kubelet_keep = keep_regexes(cluster)
    dashboard = json.loads((OBS / "dashboards/Overview/homelab-overview.json").read_text())
    queries = [t["expr"] for panel in dashboard["panels"] for t in panel.get("targets", []) if t["datasource"]["type"] == "prometheus"]
    queries += [rule["expr"] for rule in rules]
    used = {name for query in queries for name in re.findall(r"\b(?:node|pg|patroni|kube|kubelet|container)_[a-z0-9_]+", query)}
    assert len(used) >= 15, sorted(used)
    for name in sorted(used):
        if name.startswith(("node_", "patroni_")):
            continue  # host collectors and Patroni are not filtered by name
        if name.startswith("pg_"):
            assert re.fullmatch(postgres_keep[0], name), f"{name} is dropped by the PostgreSQL allow-list"
        elif name.startswith("kube_"):
            assert name in ksm_allowed, f"{name} is not in the kube-state-metrics allow-list"
        else:
            assert any(re.fullmatch(regex, name) for regex in kubelet_keep), f"{name} is dropped by the kubelet allow-lists"
    assert all(panel["datasource"]["uid"] in ("prometheus", "loki") for panel in dashboard["panels"] if panel["type"] != "row")
    # Plane's mirror alerts left with Plane (TASK-126): no rule names its namespace any more.
    assert not [r["alert"] for r in rules if r["alert"].startswith("Plane") or 'namespace="plane"' in r["expr"]]
    # No rule names the two retired jobs either: their last series are deleted in VictoriaMetrics (the record's step 5).
    assert not [r["alert"] for r in rules if "plane-" in r["expr"]]
    # The Proxmox hosts: the agent adds the hardware sensors there and nowhere else; the dashboard and the four
    # rules only ask for what those collectors give, and the ingest route lets the four hosts in.
    assert defaults["alloy_agent_hardware"] is False and defaults["alloy_agent_hardware_collectors"] == ["hwmon"]
    hosts = yaml.safe_load((ROOT / "ansible/inventories/proxmox-hosts.yml").read_text())["all"]["children"]["proxmox_hosts"]
    assert hosts["vars"]["alloy_agent_hardware"] is True and {h["ansible_host"] for h in hosts["hosts"].values()} == {
        "192.168.0.10", "192.168.0.11", "192.168.0.14", "192.168.0.16"}, "pve-infra (.12) left the cluster (#1115)"
    assert {"192.168.0.10/31", "192.168.0.14/32", "192.168.0.16/32"} <= set(managed) and "192.168.0.12/32" not in managed
    assert '"hwmon"' not in plain, "a VM has no hardware sensors to read"
    hardware = json.loads((OBS / "dashboards/Infrastructure/proxmox-hosts.json").read_text())
    asked = [t["expr"] for panel in hardware["panels"] for t in panel.get("targets", [])] + [r["expr"] for r in rules if r["alert"].startswith("Proxmox")]
    families = {name.split("_")[1] for query in asked for name in re.findall(r"\bnode_[a-z0-9_]+", query)}
    assert families <= {"hwmon", "cpu", "memory", "load1", "pressure", "network"}, sorted(families)
    assert len([r for r in rules if r["alert"].startswith("Proxmox")]) == 4 and (OBS / "dashboards/Infrastructure/proxmox-hosts.json").is_file()
    # The NVMe rule covers every disk of every host by chip name: no device, model, size or host filter that a disk
    # swap (pve-core and pve-compute, 2026-12-06) would leave behind.
    nvme = by_name["ProxmoxNvmeHot"]["expr"]
    assert 'chip_name="nvme"' in nvme and not re.search(r"instance=|device=|sensor=|nvme\d|GB|TB", nvme), nvme
    assert "observability-hosts" in (ROOT / "Makefile").read_text() and "OBSERVABILITY_HOSTS_APPROVED" in (ROOT / "Makefile").read_text()
    # The per-platform dashboards are written by scripts/grafana-dashboards.py: the committed files are what it
    # writes, each is handed to Grafana, and none asks for a PostgreSQL, Kubernetes or container metric we drop.
    generated = ["pfsense", "postgresql", "kubernetes", "virtual-machines", "service-health", "backups", "versions", "accessibility"]
    check = subprocess.run([sys.executable, str(ROOT / "scripts/grafana-dashboards.py"), "--check"], capture_output=True, text=True)
    assert check.returncode == 0, check.stderr
    probes = re.search(r'prometheus.relabel "probes".*?regex\s*=\s*"([^"]+)"', infra, re.S).group(1)
    assert probes == re.search(r'prometheus.relabel "probes".*?regex\s*=\s*"([^"]+)"', cluster, re.S).group(1), "same allow-list in both"
    for name in generated:
        (path,) = (OBS / "dashboards").glob(f"*/{name}.json")
        board = json.loads(path.read_text())
        assert board["uid"] == name and len(board["panels"]) >= 10
        for query in [t["expr"] for panel in board["panels"] for t in panel.get("targets", [])]:
            for metric in re.findall(r"\b(?:pg|kube|kubelet|container|probe)_[a-z0-9_]+", query):
                if metric.startswith("pg_"):
                    assert re.fullmatch(postgres_keep[0], metric), f"{name}: {metric} is dropped by the PostgreSQL allow-list"
                elif metric.startswith("kube_"):
                    assert metric in ksm_allowed, f"{name}: {metric} is not in the kube-state-metrics allow-list"
                elif metric.startswith("probe_"):
                    assert re.fullmatch(probes, metric), f"{name}: {metric} is dropped by the probes' allow-list"
                else:
                    assert any(re.fullmatch(regex, metric) for regex in kubelet_keep), f"{name}: {metric} is dropped by the kubelet allow-lists"
    # A probe asks a service where it answers itself: a route's 403 must never count as the service being up.
    for collector in (cluster, infra):
        assert "403" not in re.search(r'prometheus.exporter.blackbox "web" \{\n\s*config = "([^\n]+)"\n', collector).group(1)

    # The switch dashboard and the network alerts only ask for what the SNMP module reads.
    switch = json.loads((OBS / "dashboards/Network/switch.json").read_text())
    asked = [t["expr"] for panel in switch["panels"] for t in panel.get("targets", [])] + [r["expr"] for r in rules if "switch" in r["expr"]]
    named = {name for query in asked for name in re.findall(r"\b(?:if[A-Z][A-Za-z]+|sysUpTime)\b", query)} - {"ifIndex"}
    assert len(named) >= 8 and named <= switch_metrics, sorted(named - switch_metrics)
    assert all('job="switch"' in query for query in asked) and len([r for r in rules if "switch" in r["expr"]]) == 4
    assert all(panel["datasource"]["uid"] == "prometheus" for panel in switch["panels"] if panel["type"] != "row")

    for target, variable in (("observability-deploy", "OBSERVABILITY_DEPLOY_APPROVED"), ("observability-agents", "OBSERVABILITY_AGENTS_APPROVED")):
        result = subprocess.run(["make", "--no-print-directory", target], cwd=ROOT, capture_output=True, text=True,
                                env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"})
        assert result.returncode != 0 and variable in result.stderr, target
    print("PASS: pinned charts, VictoriaMetrics scrapes nothing, allow-lists cover every dashboard and alert query, "
          "least-privilege collector, Grafana state in PostgreSQL, restricted routes, agent templates")


if __name__ == "__main__":
    main()
