#!/usr/bin/env python3
"""pfSense's logs into Loki (work packages #399 and #415; docs/guides/firewall-log-pipeline.md).

services/observability/firewall-log.alloy receives pfSense's syslog on the observability VM's Alloy agent and routes
it by the RFC 5424 application name: filterlog's firewall events are parsed and their public source addresses looked
up in two local GeoIP databases; every other program's line becomes the second stream, job="pfsense-system", with a
bounded program and level. Both are written through loki.process "redact". This test reads that file back (an Alloy parser for the subset it uses), runs the synthetic
events of tests/fixtures/pfsense-filterlog.json through a model of its stages (regular expressions taken from the
file and compiled as RE2 reads them; each template recognised by its text, its regular expressions taken from it) and
checks the field contract of work package #398: bounded stream labels, structured metadata for everything per event,
a line that does not parse kept with parse="failed" and nothing else. It also checks the wiring (included on the
observability VM only, only through redact, the listener's port equal to the VM firewall's rule), the role's GeoIP
lifecycle (alloy-geoip: placeholders, verification, expiry, no credential on a redirect or in a unit) and the
public-address classifier. The route (the source's relabel rules and the two routers, modelled as Prometheus relabels)
takes the synthetic lines of tests/fixtures/pfsense-system.json: none of them ever reaches job="pfsense-filterlog".

Offline: no network, no alloy binary; the agent template is rendered with the repository's ansible-playbook when
.venv exists (otherwise that part says SKIPPED). With --alloy the same fixtures also go through the installed alloy
binary (a throwaway run on 127.0.0.1, the result read back through loki.echo): see --help.
"""
import argparse
import datetime
import gzip
import hashlib
import importlib.util
import io
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
OBS = ROOT / "services/observability"
PIPELINE = OBS / "firewall-log.alloy"
FIXTURES = ROOT / "tests/fixtures/pfsense-filterlog.json"
SYSTEM_FIXTURES = ROOT / "tests/fixtures/pfsense-system.json"
ROLE = ROOT / "ansible/roles/alloy_agent"
OBSERVABILITY_ROLE = ROOT / "ansible/roles/observability"
UPDATER = ROLE / "files/alloy-geoip.sh"
PLACEHOLDERS = ROLE / "files/geoip-placeholder"

CONTRACT_LABELS = {"job", "firewall", "interface", "zone", "action", "direction", "ip_version", "protocol", "parse"}
CONTRACT_METADATA = {"src_ip", "src_port", "dst_ip", "dst_port", "rule", "tcp_flags", "src_country_code",
                     "src_country", "src_city", "src_lat", "src_lon", "src_asn", "src_as_org"}
FIXED_LABELS = {"job": "pfsense-filterlog", "firewall": "pfsense"}
# The second stream (#415): its labels and metadata, the severities' names as the syslog source writes them (by the
# severity's number), and the programs the work package names, which the fixed list must hold.
LISTENER_LABELS = {"firewall": "pfsense"}
SYSTEM_FIXED = {"job": "pfsense-system", "firewall": "pfsense"}
SYSTEM_LABELS = {"job", "firewall", "program", "level"}
SYSTEM_METADATA = {"app_name"}
SEVERITIES = ["emergency", "alert", "critical", "error", "warning", "notice", "informational", "debug"]
PROGRAMS = {"sshd", "php-fpm", "php", "dpinger", "dhcpd", "unbound", "ntpd", "nginx", "kernel", "syslogd", "cron",
            "openvpn", "charon", "wireguard"}


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- a parser for the subset of the Alloy syntax the pipeline uses

TOKEN = re.compile(r'\s+|//[^\n]*|(?P<string>"(?:[^"\\]|\\.)*")|(?P<punct>[{}\[\]=,])|(?P<word>[A-Za-z_][A-Za-z0-9_.]*|-?\d+(?:\.\d+)?)')


# Alloy's string literal as tests/log-redaction.py reads it (only \\ and \" escapes, which is all these files use).
LOG_REDACTION = load_module("log_redaction", ROOT / "tests/log-redaction.py")
alloy_string = LOG_REDACTION.alloy_string


def tokens(text):
    position, found = 0, []
    while position < len(text):
        match = TOKEN.match(text, position)
        assert match, f"cannot read the Alloy file at {text[position:position + 40]!r}"
        position = match.end()
        if match.group("string"):
            found.append(("string", alloy_string(match.group("string")[1:-1])))
        elif match.group("punct"):
            found.append(("punct", match.group("punct")))
        elif match.group("word"):
            found.append(("word", match.group("word")))
    return found


class Block:
    def __init__(self, name, label):
        self.name, self.label, self.attributes, self.blocks = name, label, {}, []

    def children(self, name):
        return [block for block in self.blocks if block.name == name]


def parse_value(items, i):
    kind, value = items[i]
    if kind == "string":
        return value, i + 1
    if kind == "word":
        return {"true": True, "false": False}.get(value, value), i + 1
    if value == "[":
        result, i = [], i + 1
        while items[i] != ("punct", "]"):
            item, i = parse_value(items, i)
            result.append(item)
            if items[i] == ("punct", ","):
                i += 1
        return result, i + 1
    if value == "{":
        result, i = {}, i + 1
        while items[i] != ("punct", "}"):
            key = items[i][1]
            assert items[i + 1] == ("punct", "="), f"object key {key} without ="
            result[key], i = parse_value(items, i + 2)
            if items[i] == ("punct", ","):
                i += 1
        return result, i + 1
    raise AssertionError(f"unexpected {value!r}")


def parse_body(items, i, block):
    while i < len(items) and items[i] != ("punct", "}"):
        kind, name = items[i]
        assert kind == "word", f"expected a name, found {name!r}"
        if items[i + 1] == ("punct", "="):
            assert name not in block.attributes, f"{name} set twice"
            block.attributes[name], i = parse_value(items, i + 2)
            continue
        label = None
        i += 1
        if items[i][0] == "string":
            label = items[i][1]
            i += 1
        assert items[i] == ("punct", "{"), f"{name}: expected {{"
        child = Block(name, label)
        i = parse_body(items, i + 1, child)
        assert items[i] == ("punct", "}")
        block.blocks.append(child)
        i += 1
    return i


def parse_alloy(text):
    root = Block("<file>", None)
    items = tokens(text)
    end = parse_body(items, 0, root)
    assert end == len(items), "unbalanced braces"
    return root


# --- the model of the stages

def check_re2(expression):
    """What Alloy compiles: RE2. No lookaround, back-reference, possessive or atomic group; every capture named
    (stage.regex requires it). \\d and \\b are ASCII in RE2, hence re.ASCII."""
    for construct in ("(?=", "(?!", "(?<=", "(?<!", "(?>", "(?P=", "*+", "++", "?+"):
        assert construct not in expression, f"not RE2 ({construct}): {expression}"
    assert not re.search(r"(?<!\\)\\[1-9]", expression), f"back-reference: {expression}"
    assert not re.search(r"(?<!\\)\((?!\?)", expression), f"unnamed capture group: {expression}"
    assert not re.search(r"\(\?(?!:|P<|i\))", expression), f"group syntax RE2 lacks: {expression}"
    assert "\\s" not in expression and "\\w" not in expression, "\\s and \\w differ between Python and RE2: add a model"
    return re.compile(expression, re.ASCII)


def go_string(literal):
    return literal.replace('\\"', '"').replace("\\\\", "\\")


def template_model(template):
    """A Python function for each template of the pipeline, recognised by its text. A changed template fails here
    until its model is updated: the model never guesses what Go's text/template would do."""
    if template == "{{ with .protocol_text }}{{ ToLower . }}{{ end }}":
        return lambda x: x["protocol_text"].lower() if x.get("protocol_text") else ""
    if template == "{{ with .protocol }}{{ . }},{{ $.l4 }}{{ end }}":
        return lambda x: f"{x['protocol']},{x.get('l4', '<no value>')}" if x.get("protocol") else ""
    if template == ('{{ if and .interface (or (and (eq .ip_version "4") .ttl) (and (eq .ip_version "6") .hop_limit)) '
                    '.protocol .src_ip .dst_ip (or (and (ne .protocol "tcp") (ne .protocol "udp")) .src_port) }}ok'
                    '{{ else }}failed{{ end }}'):
        def parse(x):
            ok = (x.get("interface") and ((x.get("ip_version") == "4" and x.get("ttl")) or (x.get("ip_version") == "6" and x.get("hop_limit")))
                  and x.get("protocol") and x.get("src_ip") and x.get("dst_ip")
                  and (x["protocol"] not in ("tcp", "udp") or x.get("src_port")))
            return "ok" if ok else "failed"
        return parse
    known = re.fullmatch(r'\{\{ if (eq \.interface "[a-z0-9]+" \}\}[a-z0-9]+,(?:wan|internal)\{\{ else if )*'
                         r'eq \.interface "[a-z0-9]+" \}\}[a-z0-9]+,(?:wan|internal)\{\{ else \}\}other,internal\{\{ end \}\}', template)
    if known:
        table = {name: value for name, value in re.findall(r'eq \.interface "([a-z0-9]+)" \}\}([a-z0-9]+,(?:wan|internal))', template)}
        for name, value in table.items():
            assert value.split(",")[0] == name, f"{name} is labelled {value}"
        return lambda x: table.get(x["interface"], "other,internal")
    listed = re.fullmatch(r'\{\{ if regexMatch "((?:[^"\\]|\\.)*)" \.protocol \}\}\{\{ \.protocol \}\}\{\{ else \}\}other\{\{ end \}\}', template)
    if listed:
        pattern = check_re2(go_string(listed.group(1)))
        return lambda x: x["protocol"] if pattern.search(x["protocol"]) else "other"
    geo = re.fullmatch(r'\{\{ if regexMatch "((?:[^"\\]|\\.)*)" \(ToLower \.src_ip\) \}\}no\{\{ else \}\}yes\{\{ end \}\}', template)
    if geo:
        pattern = check_re2(go_string(geo.group(1)))
        return lambda x: "no" if pattern.search(x["src_ip"].lower()) else "yes"
    raise AssertionError(f"no model for the template {template!r}: add one to template_model")


def selector_model(selector):
    match = re.fullmatch(r'\{(\w+)="([^"]*)"\}', selector)
    assert match, f"no model for the selector {selector!r}"
    name, value = match.groups()
    return lambda labels: labels.get(name) == value


class Pipeline:
    """The stages of loki.process "pfsense_filterlog", in order, as callables on an entry."""

    def __init__(self, block, geoip=None):
        self.geoip = geoip or {}
        self.stages = [self.compile(stage) for stage in block.blocks]
        self.templates = self.regexes = 0

    def compile(self, stage):
        kind, a = stage.name, stage.attributes
        if kind == "stage.regex":
            pattern = check_re2(a["expression"])
            source = a.get("source")

            def run(entry):
                text = entry["line"] if source is None else entry["extracted"].get(source)
                if text is None:
                    return
                found = pattern.search(text)
                if found:
                    entry["extracted"].update({k: v for k, v in found.groupdict().items() if v is not None})
            return run
        if kind == "stage.template":
            function, source = template_model(a["template"]), a["source"]

            def run(entry):
                entry["extracted"][source] = function(entry["extracted"])
            return run
        if kind == "stage.labels":
            values = a["values"]

            def run(entry):
                for name, source in values.items():
                    value = entry["extracted"].get(source or name)
                    if value not in (None, ""):
                        entry["labels"][name] = str(value)
            return run
        if kind == "stage.structured_metadata":
            values = a["values"]

            def run(entry):
                for name, source in values.items():
                    value = entry["extracted"].get(source or name)
                    if value not in (None, ""):
                        entry["metadata"][name] = str(value)
            return run
        if kind == "stage.label_drop":
            names = a["values"]

            def run(entry):
                for name in names:
                    entry["labels"].pop(name, None)
            return run
        if kind == "stage.match":
            assert a.get("action", "keep") == "keep"
            selected = selector_model(a["selector"])
            inner = [self.compile(child) for child in stage.blocks]

            def run(entry):
                if selected(entry["labels"]):
                    for step in inner:
                        step(entry)
            return run
        if kind == "stage.geoip":
            db_type, source = a["db_type"], a["source"]

            def run(entry):
                address = entry["extracted"].get(source)
                entry.setdefault("lookups", []).append((db_type, address))
                entry["extracted"].update(self.geoip.get((db_type, address), {}))
            return run
        raise AssertionError(f"no model for {kind}: add one")

    def __call__(self, line, labels):
        entry = {"line": line, "labels": dict(labels), "metadata": {}, "extracted": dict(labels)}
        for step in self.stages:
            step(entry)
        return entry


def read_pipeline():
    root = parse_alloy(PIPELINE.read_text())
    sources = root.children("loki.source.syslog")
    processes = {block.label: block for block in root.children("loki.process")}
    relabels = {block.label: block for block in root.children("loki.relabel")}
    assert len(sources) == 1 and set(processes) == {"pfsense_filterlog", "pfsense_system"}, \
        "one syslog source and a process component per stream"
    assert set(relabels) == {"pfsense_route", "pfsense_filterlog_only", "pfsense_system_only"}, "the route and two routers"
    assert {block.name for block in root.blocks} == {"loki.source.syslog", "loki.process", "loki.relabel"}, "nothing else in the file"
    return root, sources[0], processes["pfsense_filterlog"]


def components():
    root = parse_alloy(PIPELINE.read_text())
    return {f"{block.name}.{block.label}": block for block in root.blocks}


# --- the model of the route: Prometheus relabelling as loki.relabel applies it

def relabel(rules, labels):
    """The labels after the rules (replace and keep, the actions the file uses), or None when a rule drops the entry.
    A regex is anchored at both ends; a missing label reads as ""; a replacement that comes out empty deletes the target
    label (Prometheus' relabel)."""
    labels = dict(labels)
    for rule in rules:
        a = rule.attributes
        assert set(a) <= {"source_labels", "separator", "regex", "target_label", "replacement", "action"}, a
        action = a.get("action", "replace")
        value = a.get("separator", ";").join(labels.get(name, "") for name in a["source_labels"])
        found = re.fullmatch(a.get("regex", "(.*)"), value, re.ASCII)
        if action == "keep":
            if not found:
                return None
            continue
        assert action == "replace", action
        if not found:
            continue
        result = re.sub(r"\$\{?(\d+)\}?", lambda m: found.group(int(m.group(1))) or "", a.get("replacement", "$1"))
        if result:
            labels[a["target_label"]] = result
        else:
            labels.pop(a["target_label"], None)
    return labels


class Route:
    """A datagram's way from the syslog source to the processes: the listener's labels and the source's internal ones,
    the route's rules, the internal labels gone, then each router and its process. Returns every entry written."""

    def __init__(self, geoip=None):
        found = components()
        self.source = found["loki.source.syslog.pfsense"]
        self.route = found["loki.relabel.pfsense_route"]
        self.routers = [found["loki.relabel.pfsense_filterlog_only"], found["loki.relabel.pfsense_system_only"]]
        self.processes = {f"loki.process.{label}.receiver": Pipeline(found[f"loki.process.{label}"], geoip)
                          for label in ("pfsense_filterlog", "pfsense_system")}

    def __call__(self, app_name, severity, message):
        labels = dict(self.source.children("listener")[0].attributes["labels"])
        labels["__syslog_message_severity"] = severity
        labels["__syslog_message_facility"] = "user"
        labels["__syslog_connection_ip_address"] = "192.0.2.1"
        if app_name is not None:
            labels["__syslog_message_app_name"] = app_name
        labels = relabel(self.route.blocks, labels)
        labels = {k: v for k, v in labels.items() if not k.startswith("__")}
        written = []
        for router in self.routers:
            kept = relabel(router.blocks, labels)
            if kept is not None:
                (target,) = router.attributes["forward_to"]
                written.append(self.processes[target](message, kept))
        return written


def walk(block):
    for child in block.blocks:
        yield child
        yield from walk(child)


# --- checks

def check_source(source):
    listeners = source.children("listener")
    assert len(listeners) == 1
    listener = listeners[0].attributes
    assert listener["protocol"] == "udp" and listener["syslog_format"] == "rfc5424"
    assert listener["use_incoming_timestamp"] is True, "the event's own timestamp is kept"
    assert listener["labels"] == LISTENER_LABELS, "the job is the route's"
    assert not listener.get("label_structured_data") and not listener.get("use_rfc5424_message"), \
        "the log line is pfSense's message itself; no structured data as labels"
    assert source.attributes["relabel_rules"] == "loki.relabel.pfsense_route.rules"
    assert source.attributes["forward_to"] == ["loki.relabel.pfsense_filterlog_only.receiver", "loki.relabel.pfsense_system_only.receiver"]
    host, port = listener["address"].rsplit(":", 1)
    assert host == "0.0.0.0" and 1024 < int(port) < 65536, "an unprivileged port (Alloy is not root)"
    defaults = yaml.safe_load((OBSERVABILITY_ROLE / "defaults/main.yml").read_text())
    assert defaults["observability_firewall_log_port"] == int(port), "the VM firewall admits the listener's port"
    assert defaults["observability_firewall_log_source"] == "192.168.0.1", "pfSense's LAN address (work package #399)"
    nft = (OBSERVABILITY_ROLE / "templates/firewall.nft.j2").read_text()
    rule = ('iifname "{{ ansible_facts.default_ipv4.interface }}" ip saddr {{ observability_firewall_log_source }} '
            'udp dport {{ observability_firewall_log_port }} limit rate {{ observability_firewall_log_rate }} accept')
    assert nft.count(rule) == 1, "one input rule: the port from pfSense's address, on the LAN interface"
    assert nft.count("observability_firewall_log_") == 3, "no other rule names the listener"
    assert re.fullmatch(r"\d+/second burst \d+ packets", defaults["observability_firewall_log_rate"]), "a rate limit with a burst"
    return int(port)


def check_contract(process):
    labels, metadata = set(FIXED_LABELS), set()
    for block in walk(process):
        if block.name == "stage.labels":
            labels |= set(block.attributes["values"])
        elif block.name == "stage.structured_metadata":
            metadata |= set(block.attributes["values"])
        elif block.name == "stage.static_labels":
            labels |= set(block.attributes["values"])
    temporary = {"geo_lookup"}
    dropped = {name for block in walk(process) if block.name == "stage.label_drop" for name in block.attributes["values"]}
    assert temporary <= dropped, "the lookup marker never reaches Loki"
    assert labels - temporary == CONTRACT_LABELS, f"stream labels {sorted(labels - temporary)} differ from the contract"
    assert metadata == CONTRACT_METADATA, f"structured metadata {sorted(metadata)} differs from the contract"
    assert process.attributes["forward_to"] == ["loki.process.redact.receiver"], "only through the redaction"


def check_geoip_paths(process):
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    directory = defaults["alloy_agent_geoip_directory"]
    stages = [block for block in walk(process) if block.name == "stage.geoip"]
    assert {(b.attributes["db_type"], b.attributes["db"]) for b in stages} == {
        ("city", f"{directory}/city.mmdb"), ("asn", f"{directory}/asn.mmdb")}
    assert all(b.attributes["source"] == "src_ip" for b in stages)
    assert defaults["alloy_agent_geoip_source"] in ("", *defaults["alloy_agent_geoip_sources"])
    sources = defaults["alloy_agent_geoip_sources"]
    assert set(sources) == {"maxmind", "dbip"}, "the two sources of work package #401"
    for name, source in sources.items():
        assert set(source["databases"]) == {"city", "asn"}, name
        for spec in source["databases"].values():
            assert spec["url"].startswith("https://") and spec["packaging"] in ("tar.gz", "gz", "mmdb")
    assert sources["maxmind"]["credential"] is True and sources["dbip"]["credential"] is False
    assert all("sha256_url" in spec for spec in sources["maxmind"]["databases"].values())
    return stages


def check_fixtures(pipeline):
    fixtures = json.loads(FIXTURES.read_text())["events"]
    documentation = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")]
    shapes = set()
    for fixture in fixtures:
        for address in re.findall(r"(?<![\w.:])(?:\d{1,3}(?:\.\d{1,3}){3}|[0-9a-f]{1,4}(?::[0-9a-f]{0,4}){2,7})(?![\w.:])", fixture["message"]):
            parsed = ipaddress.ip_address(address)
            assert any(parsed in network for network in documentation), f"{fixture['name']}: {address} is not a documentation address"
        entry = pipeline(fixture["message"], FIXED_LABELS)
        expected_labels = {**FIXED_LABELS, **fixture["labels"]}
        assert entry["labels"] == expected_labels, f"{fixture['name']}: labels {entry['labels']} != {expected_labels}"
        assert entry["metadata"] == fixture["metadata"], f"{fixture['name']}: metadata {entry['metadata']} != {fixture['metadata']}"
        if fixture["labels"]["parse"] == "ok":
            assert entry.get("lookups") == [("city", entry["metadata"]["src_ip"]), ("asn", entry["metadata"]["src_ip"])], \
                f"{fixture['name']}: a public source address is looked up, city then ASN"
            shapes.add((fixture["labels"]["ip_version"], fixture["labels"]["protocol"], fixture["labels"]["zone"],
                        fixture["labels"]["action"], fixture["labels"]["direction"]))
        else:
            assert not entry.get("lookups"), f"{fixture['name']}: a failed line is never looked up"
    versions_protocols = {(v, p) for v, p, *_ in shapes}
    for needed in (("4", "tcp"), ("4", "udp"), ("4", "icmp"), ("4", "igmp"), ("6", "tcp"), ("6", "udp")):
        assert needed in versions_protocols, f"no fixture for {needed}"
    assert {"pass", "block", "reject"} <= {s[3] for s in shapes} and {"in", "out"} <= {s[4] for s in shapes}
    assert {"wan", "internal"} <= {s[2] for s in shapes}
    failed = [f for f in fixtures if f["labels"]["parse"] == "failed"]
    assert len(failed) >= 5 and any(f["message"] == "" for f in failed)
    return fixtures


def check_geoip_model(pipeline):
    """A public source address with a database answer gets every GeoIP field as metadata (the model's database
    holds a documentation address: Alloy's real lookup is the --alloy run)."""
    answer = {("city", "198.51.100.23"): {"geoip_country_code": "XX", "geoip_country_name": "Testland", "geoip_city_name": "Testville",
                                         "geoip_location_latitude": 1.5, "geoip_location_longitude": -2.25},
              ("asn", "198.51.100.23"): {"geoip_autonomous_system_number": 64496, "geoip_autonomous_system_organization": "Example AS"}}
    pipeline.geoip = answer
    try:
        fixture = json.loads(FIXTURES.read_text())["events"][0]
        entry = pipeline(fixture["message"], FIXED_LABELS)
    finally:
        pipeline.geoip = {}
    assert entry["metadata"] == {**fixture["metadata"], "src_country_code": "XX", "src_country": "Testland", "src_city": "Testville",
                                 "src_lat": "1.5", "src_lon": "-2.25", "src_asn": "64496", "src_as_org": "Example AS"}
    assert set(entry["labels"]) == CONTRACT_LABELS, "GeoIP never becomes a label"


def check_classifier(pipeline):
    """Which source addresses are looked up. Private, loopback, link-local, shared, benchmark, multicast, reserved
    and IPv4-mapped addresses never are; documentation addresses are (no database holds them). The addresses
    below are range boundaries, not events."""
    process = [s for s in walk(read_pipeline()[2]) if s.name == "stage.template" and s.attributes["source"] == "geo_lookup"]
    assert len(process) == 1
    classify = template_model(process[0].attributes["template"])
    never = ["0.0.0.0", "10.0.0.1", "10.255.255.255", "100.64.0.1", "100.127.255.254", "127.0.0.1", "169.254.1.1",
             "172.16.0.1", "172.31.255.254", "192.168.254.1", "192.0.0.8", "198.18.0.1", "198.19.255.254", "224.0.0.1",
             "239.255.255.250", "240.0.0.1", "255.255.255.255", "::", "::1", "fc00::1", "fd12:3456::1", "fe80::1",
             "febf::1", "ff02::1", "FF05::2", "::ffff:192.0.2.1"]
    looked_up = ["192.0.2.1", "198.51.100.200", "203.0.113.9", "2001:db8::1", "2001:db8:ffff::fe80",
                 # range boundaries just outside the private and reserved ones
                 "9.255.255.255", "11.0.0.0", "100.63.255.255", "100.128.0.0", "172.15.255.255", "172.32.0.0",
                 "169.253.255.255", "192.167.255.255", "192.169.0.0", "198.17.255.255", "198.20.0.0", "223.255.255.255",
                 "2001:db8::fc00", "2a00:db8::1"]
    for address in never:
        assert classify({"src_ip": address}) == "no", f"{address} must not be looked up"
        parsed = ipaddress.ip_address(address)
        assert not parsed.is_global or parsed.is_multicast, f"{address}: the boundary list itself is wrong"
    for address in looked_up:
        assert classify({"src_ip": address}) == "yes", f"{address} must be looked up"


def documentation_only(name, message):
    documentation = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")]
    mac = r"(?i)\b[0-9a-f]{2}(?::[0-9a-f]{2}){5}\b"
    for found in re.findall(mac, message):
        assert found.lower().startswith("00:00:5e:00:53:"), f"{name}: {found} is not a documentation MAC address (RFC 7042)"
    for address in re.findall(r"(?<![\w.:])(?:\d{1,3}(?:\.\d{1,3}){3}|[0-9a-f]{1,4}(?::[0-9a-f]{0,4}){2,7})(?![\w.:])", re.sub(mac, "", message)):
        parsed = ipaddress.ip_address(address)
        assert any(parsed in network for network in documentation), f"{name}: {address} is not a documentation address"


def check_routing():
    """The route by application name (#415): exactly filterlog to the firewall events as before, everything else to
    job="pfsense-system" with a bounded program and level and nothing else; both through redact."""
    found = components()
    system = found["loki.process.pfsense_system"]
    for label in ("pfsense_filterlog", "pfsense_system"):
        assert found[f"loki.process.{label}"].attributes["forward_to"] == ["loki.process.redact.receiver"], f"{label}: only through the redaction"
    # The second stream's contract: the route sets job, program, level and the temporary app_name; the process makes
    # app_name metadata and drops the label; no stage reads the message into a label.
    targets = {rule.attributes.get("target_label") for rule in found["loki.relabel.pfsense_route"].blocks} - {None}
    assert targets == {"job", "program", "level", "app_name"}, targets
    assert [b.name for b in system.blocks] == ["stage.structured_metadata", "stage.label_drop"]
    assert set(system.blocks[0].attributes["values"]) == SYSTEM_METADATA and system.blocks[1].attributes["values"] == ["app_name"]
    for name in ("loki.relabel.pfsense_filterlog_only", "loki.relabel.pfsense_system_only"):
        rules = found[name].blocks
        assert len(rules) == 1 and rules[0].attributes["action"] == "keep" and rules[0].attributes["source_labels"] == ["job"], name
    listed = [r.attributes["regex"] for r in found["loki.relabel.pfsense_route"].blocks if r.attributes.get("target_label") == "program"
              and "(" in r.attributes["regex"]]
    (program_regex,) = listed
    programs = set(re.fullmatch(r"pfsense-system;\((.*)\)", program_regex).group(1).replace("\\.", ".").split("|"))
    assert PROGRAMS <= programs, f"the fixed list lacks {sorted(PROGRAMS - programs)}"
    assert all(re.fullmatch(r"[a-z][a-z0-9._-]{0,31}", p) for p in programs)

    route = Route()
    redaction = LOG_REDACTION.load()
    # Every firewall event fixture, sent as filterlog: exactly what the filterlog process alone gives (unchanged).
    alone = Pipeline(found["loki.process.pfsense_filterlog"])
    events = json.loads(FIXTURES.read_text())["events"]
    for fixture in events:
        (entry,) = route("filterlog", "informational", fixture["message"])
        reference = alone(fixture["message"], FIXED_LABELS)
        assert entry["labels"] == reference["labels"] == {**FIXED_LABELS, **fixture["labels"]}, fixture["name"]
        assert entry["metadata"] == reference["metadata"] == fixture["metadata"], fixture["name"]
    # Every other program's line: the second stream only, as its fixture says, the message unchanged.
    fixtures = json.loads(SYSTEM_FIXTURES.read_text())["events"]
    covered = set()
    for fixture in fixtures:
        documentation_only(fixture["name"], fixture["message"])
        written = route(fixture["app_name"], fixture["severity"], fixture["message"])
        assert len(written) == 1, f"{fixture['name']}: {len(written)} entries"
        (entry,) = written
        assert entry["labels"] == {**SYSTEM_FIXED, **fixture["labels"]}, f"{fixture['name']}: labels {entry['labels']}"
        assert entry["metadata"] == fixture["metadata"], f"{fixture['name']}: metadata {entry['metadata']}"
        assert entry["line"] == fixture["message"]
        assert LOG_REDACTION.apply(redaction, fixture["message"]) is not None, f"{fixture['name']}: dropped by the redaction"
        covered.add(entry["labels"]["program"])
    for needed in ("sshd", "php-fpm", "dpinger", "dhcpd", "unbound", "ntpd", "other"):
        assert needed in covered, f"no fixture for {needed}"
    names = {f["name"] for f in fixtures}
    assert {"sshd: sign-in accepted", "sshd: sign-in failed for an unknown user", "web interface: sign-in accepted",
            "web interface: configuration changed", "dpinger: gateway alarm"} <= names
    # Bounded whatever is sent: each listed program is itself, every other name is other, each severity its name; no
    # name other than exactly filterlog (case, prefix, suffix, empty, none) reaches the firewall events, whose parse
    # label then means only "a firewall event that did not parse".
    for program in programs:
        (entry,) = route(program, "notice", "x")
        assert entry["labels"] == {**SYSTEM_FIXED, "program": program, "level": "notice"}, program
    for index, severity in enumerate(SEVERITIES):
        (entry,) = route("syslogd", severity, "x")
        assert entry["labels"]["level"] == severity, severity
    for name in (None, "", "-", "Filterlog", "FILTERLOG", "filterlog ", " filterlog", "filterlog2", "xfilterlog",
                 "filter", "sshd;filterlog", "filterlog;", ".*", "sshd2", "SSHD", "a" * 48):
        for message in ("1,6,,1000000103,re0,match,block,in,4,0x0,,60,64232,0,none,6,tcp,52,198.51.100.23,203.0.113.10,61234,9002,0,S,3113242036,,65535,,", "x", ""):
            (entry,) = route(name, "error", message)
            assert entry["labels"]["job"] == "pfsense-system" and "parse" not in entry["labels"], (name, message)
            assert set(entry["labels"]) == SYSTEM_LABELS and entry["labels"]["program"] in programs | {"other"}, (name, entry["labels"])
            if name not in programs:
                assert entry["labels"]["program"] == "other", name
    (entry,) = route("filterlog", "error", "x")
    assert entry["labels"] == {**FIXED_LABELS, "parse": "failed"}, "filterlog's own unparsable line keeps its contract"
    return fixtures, programs


def check_role():
    tasks = (ROLE / "tasks/main.yml").read_text()
    template = (ROLE / "templates/config.alloy.j2").read_text()
    include = "{{ lookup('ansible.builtin.file', alloy_agent_infrastructure_dir ~ '/firewall-log.alloy') }}"
    assert template.count(include) == 1
    block = template.split("{% if alloy_agent_infrastructure | bool %}")[-1].split("{% endif %}")[0]
    assert include in block, "the firewall pipeline runs on the observability VM only"
    service = (ROLE / "templates/alloy-geoip.service.j2").read_text()
    assert "LoadCredential=maxmind:/etc/alloy-geoip/maxmind" in service and "{% if alloy_agent_geoip_source == 'maxmind' %}" in service
    assert "MAXMIND" not in service and "EnvironmentFile=/etc/alloy-geoip/source.env" in service
    assert "MAXMIND" not in (ROLE / "templates/alloy-geoip.env.j2").read_text(), "the settings file holds no credential"
    dropin = (ROLE / "templates/alloy-geoip-dropin.conf.j2").read_text()
    assert "ExecStartPre=-+/usr/bin/env GEOIP_DIR={{ alloy_agent_geoip_directory }} /usr/local/libexec/alloy-geoip ensure" in dropin
    credential = tasks.split("- name: Write the MaxMind credential")[1].split("\n- name:")[0]
    assert 'mode: "0600"' in credential and "no_log: true" in credential and "owner: root" in credential
    assert 'user = "' in credential and "MAXMIND_LICENSE_KEY" in credential, "a curl configuration file"
    placeholders = tasks.split("- name: Put the GeoIP placeholders in place where no database is")[1].split("\n- name:")[0]
    assert "force: false" in placeholders, "a downloaded database is never overwritten by the role"
    order = [tasks.index(name) for name in ("- name: Put the GeoIP placeholders in place", "- name: Write the Alloy configuration")]
    assert order == sorted(order), "the placeholders exist before the configuration that needs them"
    assert "alloy-geoip.py" not in tasks
    # DB-IP for the observability VM (#406), set by the agents' playbook; the role's default stays without a source.
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert defaults["alloy_agent_geoip_source"] == ""
    plays = yaml.safe_load((ROOT / "ansible/playbooks/configure-observability-agents.yml").read_text())
    (vm_play,) = [play for play in plays if "observability" in play["hosts"].split(":")]
    assert vm_play["vars"]["alloy_agent_geoip_source"] == "dbip"
    sources = defaults["alloy_agent_geoip_sources"]
    assert sources["maxmind"]["expires"] is True and sources["dbip"]["expires"] is False, "the expiry is GeoLite2's licence"
    assert re.fullmatch(r"\*-\*-01,[0-9,]+ \d\d:\d\d:00", sources["dbip"]["schedule"]), "several tries early in the month"
    assert len(sources["dbip"]["schedule"].split()[0].split("-")[2].split(",")) >= 3
    environment = (ROLE / "templates/alloy-geoip.env.j2").read_text()
    assert "GEOIP_EXPIRE={{ 'yes' if source.expires | default(false) else 'no' }}" in environment
    assert "{{ alloy_agent_geoip_metrics_directory }}" in service.split("ReadWritePaths=")[1].splitlines()[0]
    tools = tasks.split("- name: Install the GeoIP updater's tools")[1].split("\n- name:")[0]
    assert "ansible.builtin.apt:" in tools and "name: [curl, mmdb-bin]" in tools, "the updater does not assume the image has its tools"


def render_check(log_redaction):
    """The rendered agent configuration carries the pipeline verbatim on the observability VM (Ansible leaves the Go
    templates' braces alone) and not elsewhere."""
    rendered = log_redaction.render_agent("infra-observability-01")
    if rendered is None:
        print("SKIPPED: rendering the agent template (no .venv/bin/ansible-playbook)")
        return False
    assert PIPELINE.read_text().strip() in rendered, "the pipeline is included unchanged"
    other = log_redaction.render_agent("storage-01")
    assert "pfsense_filterlog" not in other
    return True


def check_placeholders():
    """The committed placeholders: an IPv6 MaxMind DB of one node whose two records mean "no data" (Alloy loads it and
    answers nothing: the --alloy run), typed as the database it stands in for, a few hundred bytes."""
    for kind, database_type in (("city", b"GeoLite2-City"), ("asn", b"GeoLite2-ASN")):
        data = (PLACEHOLDERS / f"{kind}.mmdb").read_bytes()
        assert len(data) < 1024 and data[:6] == b"\0\0\1\0\0\1" and data[6:22] == b"\0" * 16, kind
        metadata = data[22:]
        assert metadata.startswith(b"\xab\xcd\xefMaxMind.com") and database_type in metadata
        assert b"alloy-geoip placeholder: no data" in metadata and b"node_count\xc1\x01" in metadata
        # The spec's types (uint16, uint64): libmaxminddb (mmdblookup, the freshness metric) refuses others.
        for field in (b"binary_format_major_version\xa1\x02", b"binary_format_minor_version\xa0", b"ip_version\xa1\x06",
                      b"record_size\xa1\x18", b"build_epoch\x04\x02"):
            assert field in metadata, (kind, field)


def check_updater():
    """alloy-geoip.sh against stand-ins for curl, systemctl, install and mmdblookup (PATH): placeholders, a download
    validated (type, size, an IPv4 and an IPv6 lookup) and installed only when it differs, refusals that keep the
    installed database, expiry whatever the download did and only for a source that asks for it, the metrics file, and
    the credential passed as a curl configuration file only."""
    bash = shutil.which("bash")
    assert bash, "bash is needed to test alloy-geoip"
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        data, served, bin_dir, credentials = base / "data", base / "served", base / "bin", base / "credentials"
        metrics_dir = base / "metrics"
        for path in (data, served, bin_dir, credentials, metrics_dir):
            path.mkdir()
        (credentials / "maxmind").write_text('user = "123:licence"\n')
        (bin_dir / "curl").write_text("""#!/bin/bash
out= config= url=
while [ $# -gt 0 ]; do
  case $1 in --output) out=$2; shift ;; --config) config=$2; shift ;; --max-filesize|--max-time|--connect-timeout|--proto|--proto-redir) shift ;; -*) ;; *) url=$1 ;; esac
  shift
done
echo "$url config=$config" >>"$STUB/calls"
file="$STUB/served/$(printf %s "$url" | tr -c 'A-Za-z0-9.-' _)"
[ -f "$file" ] || exit 22
cp "$file" "$out"
""")
        # systemctl: is-active answers "active" unless ALLOY_DOWN_AFTER_RESTART is set and a restart happened in this run
        # (Alloy refused the new databases); try-restart fails with FAIL_RESTART. Only the other calls are recorded.
        (bin_dir / "systemctl").write_text("""#!/bin/bash
if [ "$1" = is-active ]; then
  [ -n "${ALLOY_DOWN_AFTER_RESTART:-}" ] && [ -e "$STUB/restarted" ] && exit 3
  exit 0
fi
echo "$*" >>"$STUB/systemctl"
touch "$STUB/restarted"
[ -z "${FAIL_RESTART:-}" ] || exit 1
""")
        # mktemp that fails with FAIL_MKTEMP: the run dies early (set -e), before any download.
        real_mktemp = shutil.which("mktemp")
        (bin_dir / "mktemp").write_text(f"""#!/bin/bash
[ -z "${{FAIL_MKTEMP:-}}" ] || exit 1
exec {real_mktemp} "$@"
""")
        # id and setpriv: with FAKE_ROOT, the script believes it runs as root and drops to nobody for each lookup.
        real_id = shutil.which("id")
        (bin_dir / "id").write_text(f"""#!/bin/bash
if [ -n "${{FAKE_ROOT:-}}" ] && [ "$1" = -u ]; then echo 0; exit 0; fi
exec {real_id} "$@"
""")
        (bin_dir / "setpriv").write_text("""#!/bin/bash
echo "$*" >>"$STUB/setpriv"
while [ $# -gt 0 ] && [ "$1" != -- ]; do shift; done
shift
exec "$@"
""")
        # install that fails part-way (a full disk) when FAIL_INSTALL is set: a partial file is left at the target.
        real_install = shutil.which("install")
        (bin_dir / "install").write_text(f"""#!/bin/bash
if [ -n "${{FAIL_INSTALL:-}}" ]; then printf partial >"${{@: -1}}"; exit 1; fi
exec {real_install} "$@"
""")
        # mmdblookup: a file holding "nolookup" answers nothing (exit 6, as libmaxminddb for an address it lacks);
        # --verbose prints the metadata's build time as mmdblookup does: "epoch=<n>" in the file, else 1796092966.
        (bin_dir / "mmdblookup").write_text("""#!/bin/bash
file= ip= verbose=
while [ $# -gt 0 ]; do case $1 in --file) file=$2; shift ;; --ip) ip=$2; shift ;; --verbose) verbose=1 ;; esac; shift; done
echo "$ip" >>"$STUB/lookups"
epoch=$(grep -a -o 'epoch=[0-9]*' "$file" | head -n 1 | cut -d= -f2)
[ -z "$verbose" ] || echo "    Build epoch:   ${epoch:-1796092966} (a date)"
if grep -q -a nolookup "$file"; then echo "  Could not find an entry for this IP address ($ip)"; exit 6; fi
echo '  "XX" <utf8_string>'
""")
        for stub in ("curl", "systemctl", "install", "mmdblookup", "mktemp", "id", "setpriv"):
            (bin_dir / stub).chmod(0o755)

        def serve(url, content):
            (served / re.sub(r"[^A-Za-z0-9.-]", "_", url)).write_bytes(content)

        def run(command, **settings):
            env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "STUB": directory, "GEOIP_DIR": str(data),
                   "GEOIP_PLACEHOLDERS": str(PLACEHOLDERS), "GEOIP_MAX_DOWNLOAD": "1000000", "GEOIP_MAX_DATABASE": "100000",
                   "GEOIP_MAX_AGE_DAYS": "30", "CREDENTIALS_DIRECTORY": str(credentials), "GEOIP_CITY_MIN_SIZE": "100",
                   "GEOIP_ASN_MIN_SIZE": "100", "GEOIP_METRICS_DIR": str(metrics_dir), "GEOIP_SETTLE_SECONDS": "0", **settings}
            for name in ("calls", "systemctl", "lookups", "restarted", "setpriv"):
                (base / name).unlink(missing_ok=True)
            result = subprocess.run([bash, str(UPDATER), command], env=env, capture_output=True, text=True)
            restarts = (base / "systemctl").read_text().splitlines() if (base / "systemctl").exists() else []
            calls = (base / "calls").read_text().splitlines() if (base / "calls").exists() else []
            return result, restarts, calls

        def content(kind):
            return (data / f"{kind}.mmdb").read_bytes()

        def metrics():
            path = metrics_dir / "alloy-geoip.prom"
            return path.read_text() if path.exists() else None

        placeholder = {kind: (PLACEHOLDERS / f"{kind}.mmdb").read_bytes() for kind in ("city", "asn")}
        result, restarts, _ = run("ensure")
        assert result.returncode == 0 and all(content(k) == placeholder[k] for k in placeholder), result.stderr
        assert run("ensure")[0].stdout == "", "ensure leaves an existing file alone"

        # No source: a real database is replaced by the placeholder, Alloy restarted once.
        (data / "city.mmdb").write_bytes(b"a real database" + placeholder["city"])
        result, restarts, calls = run("update", GEOIP_SOURCE="")
        assert result.returncode == 0 and restarts == ["try-restart alloy.service"] and not calls, result.stdout + result.stderr
        assert content("city") == placeholder["city"]
        assert metrics() is None, "no source: no metrics (nothing to alert on)"

        # A source like MaxMind's: tar.gz with a published SHA-256, and a monthly gz (this month not out yet).
        city, asn = b"synthetic city" + placeholder["city"], b"synthetic asn" + placeholder["asn"]
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:gz") as tar:
            info = tarfile.TarInfo("GeoLite2-City_20261211/GeoLite2-City.mmdb")
            info.size = len(city)
            tar.addfile(info, io.BytesIO(city))
        first = datetime.datetime.now(datetime.timezone.utc).replace(day=1)
        previous = (first - datetime.timedelta(days=1)).strftime("%Y-%m")
        serve("https://example.invalid/city.tar.gz", archive.getvalue())
        serve("https://example.invalid/city.tar.gz.sha256", (hashlib.sha256(archive.getvalue()).hexdigest() + "  x.tar.gz\n").encode())
        serve(f"https://example.invalid/asn-{previous}.mmdb.gz", gzip.compress(asn))
        source = {"GEOIP_SOURCE": "test", "GEOIP_CREDENTIAL": "yes", "GEOIP_EXPIRE": "yes",
                  "GEOIP_CITY_URL": "https://example.invalid/city.tar.gz", "GEOIP_CITY_SHA256_URL": "https://example.invalid/city.tar.gz.sha256",
                  "GEOIP_CITY_PACKAGING": "tar.gz", "GEOIP_ASN_URL": "https://example.invalid/asn-{month}.mmdb.gz",
                  "GEOIP_ASN_SHA256_URL": "", "GEOIP_ASN_PACKAGING": "gz"}
        result, restarts, calls = run("update", **source)
        assert result.returncode == 0 and restarts == ["try-restart alloy.service"], result.stdout + result.stderr
        assert content("city") == city and content("asn") == asn
        assert calls and all(call.endswith(f"config={credentials}/maxmind") for call in calls), "the credential is a curl configuration file"
        assert "licence" not in result.stdout + result.stderr
        lookups = (base / "lookups").read_text().split()
        assert {"1.1.1.1", "2606:4700:4700::1111"} <= set(lookups), "a real IPv4 and IPv6 lookup in each candidate"
        written = metrics()
        assert 'alloy_geoip_update_success{source="test"} 1' in written, written
        for kind in ("city", "asn"):
            assert f'alloy_geoip_database_build_timestamp_seconds{{database="{kind}",source="test"}} 1796092966' in written

        assert not list(data.glob("*.prev")), "the previous databases go once Alloy is active with the new ones"

        # The same content again: nothing installed, no restart. As root, every lookup of a downloaded file runs as nobody.
        result, restarts, _ = run("update", FAKE_ROOT="1", **source)
        assert result.returncode == 0 and restarts == [] and content("city") == city, result.stdout + result.stderr
        dropped = (base / "setpriv").read_text().splitlines()
        assert len(dropped) >= 4 and all(d.startswith("--reuid=nobody --regid=nogroup --clear-groups -- mmdblookup ") for d in dropped), dropped

        # Never back in time: an older build (last month's file after a timeout) stays out, and that is no failure.
        older = b"older city epoch=1793000000 " + placeholder["city"]
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:gz") as tar:
            info = tarfile.TarInfo("GeoLite2-City_20261101/GeoLite2-City.mmdb")
            info.size = len(older)
            tar.addfile(info, io.BytesIO(older))
        served_city = (served / re.sub(r"[^A-Za-z0-9.-]", "_", "https://example.invalid/city.tar.gz")).read_bytes()
        served_sha = (served / re.sub(r"[^A-Za-z0-9.-]", "_", "https://example.invalid/city.tar.gz.sha256")).read_bytes()
        serve("https://example.invalid/city.tar.gz", archive.getvalue())
        serve("https://example.invalid/city.tar.gz.sha256", (hashlib.sha256(archive.getvalue()).hexdigest() + "  x.tar.gz\n").encode())
        result, restarts, _ = run("update", **source)
        assert result.returncode == 0 and restarts == [] and content("city") == city, result.stdout + result.stderr
        assert "city: the downloaded database (built 1793000000) is older than the installed one (built 1796092966): kept out" in result.stdout
        serve("https://example.invalid/city.tar.gz", served_city)
        serve("https://example.invalid/city.tar.gz.sha256", served_sha)

        # Alloy not active with a new database: the previous one goes back, Alloy is restarted again, the run fails.
        refused = b"refused city epoch=1797000000 " + placeholder["city"]
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:gz") as tar:
            info = tarfile.TarInfo("GeoLite2-City_20261215/GeoLite2-City.mmdb")
            info.size = len(refused)
            tar.addfile(info, io.BytesIO(refused))
        serve("https://example.invalid/city.tar.gz", archive.getvalue())
        serve("https://example.invalid/city.tar.gz.sha256", (hashlib.sha256(archive.getvalue()).hexdigest() + "  x.tar.gz\n").encode())
        result, restarts, _ = run("update", ALLOY_DOWN_AFTER_RESTART="1", **source)
        assert result.returncode == 1 and restarts == ["try-restart alloy.service"] * 2, result.stdout + result.stderr
        assert content("city") == city and content("asn") == asn and not list(data.glob("*.prev")), "the previous files are back"
        assert "Alloy is not active with the new databases (city): the previous ones are put back" in result.stdout
        assert 'alloy_geoip_update_success{source="test"} 0' in metrics()
        # A failed restart fails the run; it does not abort it (the metrics are written, the file installed).
        result, restarts, _ = run("update", FAIL_RESTART="1", **source)
        assert result.returncode == 1 and restarts == ["try-restart alloy.service"] and content("city") == refused, result.stdout
        assert "the restart of Alloy failed" in result.stdout and 'alloy_geoip_update_success{source="test"} 0' in metrics()
        serve("https://example.invalid/city.tar.gz", served_city)
        serve("https://example.invalid/city.tar.gz.sha256", served_sha)
        (data / "city.mmdb").write_bytes(city)
        (data / "city.mmdb.prev").unlink(missing_ok=True)

        # A run that dies early (set -e, here mktemp) leaves "failed" behind, written by the EXIT trap.
        result, restarts, calls = run("update", FAIL_MKTEMP="1", **source)
        assert result.returncode != 0 and not calls and restarts == [], result.stdout + result.stderr
        written = metrics()
        assert 'alloy_geoip_update_success{source="test"} 0' in written and "alloy_geoip_update_timestamp_seconds" in written, written
        result, _, _ = run("update", **source)
        assert result.returncode == 0 and 'alloy_geoip_update_success{source="test"} 1' in metrics(), result.stdout

        # install fails part-way: nothing is published, the partial copy is removed, no restart, the run fails.
        newer = b"newer city" + placeholder["city"]
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:gz") as tar:
            info = tarfile.TarInfo("GeoLite2-City_20261212/GeoLite2-City.mmdb")
            info.size = len(newer)
            tar.addfile(info, io.BytesIO(newer))
        serve("https://example.invalid/city.tar.gz", archive.getvalue())
        serve("https://example.invalid/city.tar.gz.sha256", (hashlib.sha256(archive.getvalue()).hexdigest() + "  x.tar.gz\n").encode())
        result, restarts, _ = run("update", FAIL_INSTALL="1", **source)
        assert result.returncode == 1 and restarts == [] and content("city") == city, result.stdout + result.stderr
        assert "city: could not write the database" in result.stdout
        assert not list(data.glob(".*.new")), "the partial copy is removed"
        serve("https://example.invalid/city.tar.gz", served_city)
        serve("https://example.invalid/city.tar.gz.sha256", served_sha)

        # A corrupt archive whose content is complete (a wrong gzip CRC): the decompressor's status refuses it.
        corrupt = bytearray(gzip.compress(b"corrupt asn" + placeholder["asn"]))
        corrupt[-8] ^= 0xFF
        serve(f"https://example.invalid/asn-{previous}.mmdb.gz", bytes(corrupt))
        result, restarts, _ = run("update", **source)
        assert result.returncode == 1 and restarts == [] and content("asn") == asn
        assert "asn: unpacking failed" in result.stdout, result.stdout

        # Validation before activation: a candidate that answers no lookup, and one below the plausible size, stay out.
        unanswered = b"newer city nolookup" + placeholder["city"]
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:gz") as tar:
            info = tarfile.TarInfo("GeoLite2-City_20261213/GeoLite2-City.mmdb")
            info.size = len(unanswered)
            tar.addfile(info, io.BytesIO(unanswered))
        serve("https://example.invalid/city.tar.gz", archive.getvalue())
        serve("https://example.invalid/city.tar.gz.sha256", (hashlib.sha256(archive.getvalue()).hexdigest() + "  x.tar.gz\n").encode())
        result, restarts, _ = run("update", **source)
        assert result.returncode == 1 and restarts == [] and content("city") == city, result.stdout
        assert "city: no country iso_code for 1.1.1.1" in result.stdout
        assert 'alloy_geoip_update_success{source="test"} 0' in metrics()
        serve("https://example.invalid/city.tar.gz", served_city)
        serve("https://example.invalid/city.tar.gz.sha256", served_sha)
        result, restarts, _ = run("update", **{**source, "GEOIP_CITY_MIN_SIZE": "100000"})
        assert result.returncode == 1 and restarts == [] and content("city") == city
        assert "less than the plausible 100000" in result.stdout, result.stdout

        # Refused: a wrong checksum, a database of the wrong kind, an unpacked database over the cap. The old ones stay.
        serve("https://example.invalid/city.tar.gz.sha256", b"00  x\n")
        serve(f"https://example.invalid/asn-{previous}.mmdb.gz", gzip.compress(b"other" + placeholder["city"]))
        result, restarts, _ = run("update", **source)
        assert result.returncode == 1 and restarts == [] and content("city") == city and content("asn") == asn
        assert "SHA-256 differs" in result.stdout and "not a asn database" in result.stdout
        serve(f"https://example.invalid/asn-{previous}.mmdb.gz", gzip.compress(b"\0" * 200000 + placeholder["asn"]))
        result, _, _ = run("update", **source)
        assert "larger than 100000 bytes" in result.stdout and content("asn") == asn

        # A source whose licence asks for no expiry (DB-IP): failing for 31 days keeps the installed databases.
        dbip_like = {**source, "GEOIP_EXPIRE": "no", "GEOIP_CREDENTIAL": "no"}
        stamps = {kind: (data / f"{kind}.ok").stat().st_mtime for kind in ("city", "asn")}
        for kind in ("city", "asn"):
            os.utime(data / f"{kind}.ok", (time.time() - 31 * 86400,) * 2)
        result, restarts, _ = run("update", **{**dbip_like, "GEOIP_CITY_URL": "https://example.invalid/gone", "GEOIP_ASN_URL": "https://example.invalid/gone"})
        assert result.returncode == 1 and restarts == [] and content("city") == city and content("asn") == asn, result.stdout
        assert "no successful update" not in result.stdout
        for kind, stamp in stamps.items():
            os.utime(data / f"{kind}.ok", (stamp, stamp))

        # Failing for 31 days, here without the credential (no LoadCredential): the downloads fail and are logged, the
        # expiry still runs, the placeholders return, Alloy restarts.
        for path in served.iterdir():
            path.unlink()
        old = time.time() - 31 * 86400
        for kind in ("city", "asn"):
            os.utime(data / f"{kind}.ok", (old, old))
        result, restarts, calls = run("update", **{**source, "CREDENTIALS_DIRECTORY": str(base / "absent")})
        assert result.returncode == 1 and restarts == ["try-restart alloy.service"] and not calls, result.stdout + result.stderr
        assert "no MaxMind credential passed" in result.stdout
        assert content("city") == placeholder["city"] and content("asn") == placeholder["asn"]
        assert "no successful update for 30 days" in result.stdout
        written = metrics()
        for kind in ("city", "asn"):
            assert f'alloy_geoip_database_build_timestamp_seconds{{database="{kind}",source="test"}} 0' in written, "a placeholder is built at 0"

        # Every transfer is bounded, and all of a run's (at most 4) fit in the unit's start timeout.
        script = UPDATER.read_text()
        transfer = int(re.search(r"--max-time (\d+)", script).group(1))
        assert "--connect-timeout" in script and "${CREDENTIALS_DIRECTORY:?" not in script
        unit = (ROLE / "templates" / "alloy-geoip.service.j2").read_text()
        timeout = re.search(r"^TimeoutStartSec=(\d+)min$", unit, re.M)
        settle = int(re.search(r"GEOIP_SETTLE_SECONDS:-(\d+)", script).group(1))
        assert timeout and 4 * transfer + settle < int(timeout.group(1)) * 60 - 60, "4 transfers and the settle must fit in TimeoutStartSec"


# --- the run through the installed alloy binary

def syslog(message, when, app_name="filterlog", facility=16, severity="informational"):
    priority = facility * 8 + SEVERITIES.index(severity)
    return f"<{priority}>1 {when} pfSense.example.invalid {app_name or '-'} 4242 - - {message}".encode()


GEO_FIELDS = ("src_country_code", "src_country", "src_city", "src_lat", "src_lon", "src_asn", "src_as_org")


def run_alloy(args, port):
    alloy = shutil.which("alloy")
    assert alloy, "--alloy needs the alloy binary on PATH"
    fixtures = json.loads(FIXTURES.read_text())["events"]
    events = [dict(f, fixed=FIXED_LABELS) for f in fixtures]
    for fixture in json.loads(SYSTEM_FIXTURES.read_text())["events"]:
        events.append(dict(fixture, fixed=SYSTEM_FIXED, system=True))
    for index, severity in enumerate(SEVERITIES):
        events.append({"name": f"syslogd at severity {index}", "app_name": "syslogd", "facility": 5, "severity": severity,
                       "message": f"syslogd: a line at severity {severity}", "fixed": SYSTEM_FIXED, "system": True,
                       "labels": {"program": "syslogd", "level": severity}, "metadata": {"app_name": "syslogd"}})
    for address in args.geo_address or []:
        # The address comes from the caller (a database's test data or a public address), never from the fixtures.
        six = ":" in address
        if six:
            message = f"1,6,,1000000105,re0,match,block,in,6,0x00,0x00000,57,tcp,6,40,{address},2001:db8:2::10,40000,22,0,S,1,,1024,,"
        else:
            message = f"1,6,,1000000103,re0,match,block,in,4,0x0,,60,1,0,none,6,tcp,52,{address},203.0.113.10,40000,22,0,S,1,,1024,,"
        events.append({"name": f"public address {address} with a database answer", "geo": True, "message": message, "fixed": FIXED_LABELS,
                       "labels": {"parse": "ok", "interface": "re0", "zone": "wan", "action": "block", "direction": "in",
                                  "ip_version": "6" if six else "4", "protocol": "tcp"},
                       "metadata": {"src_ip": address, "src_port": "40000", "dst_ip": "2001:db8:2::10" if six else "203.0.113.10",
                                    "dst_port": "22", "rule": "1000000105" if six else "1000000103", "tcp_flags": "S"}})
    with tempfile.TemporaryDirectory(dir=args.scratch) as directory:
        work = Path(directory)
        databases = {}
        for kind, given in (("city", args.city_db), ("asn", args.asn_db)):
            target = work / f"{kind}.mmdb"
            if given:
                shutil.copyfile(given, target)
            else:
                shutil.copyfile(PLACEHOLDERS / f"{kind}.mmdb", target)
            databases[kind] = str(target)
        local_port = args.port
        text = PIPELINE.read_text().replace(f'"0.0.0.0:{port}"', f'"127.0.0.1:{local_port}"')
        for kind, path in databases.items():
            text = text.replace(f"/var/lib/alloy-geoip/{kind}.mmdb", path)
        config = work / "config"
        config.mkdir()
        (config / "firewall-log.alloy").write_text(text)
        (config / "redaction.alloy").write_text((OBS / "redaction.alloy").read_text().replace("loki.write.default.receiver", "loki.echo.out.receiver"))
        (config / "echo.alloy").write_text('loki.echo "out" { }\n')
        print("$ alloy fmt", PIPELINE.relative_to(ROOT))
        formatted = subprocess.run([alloy, "fmt", str(PIPELINE)], capture_output=True, text=True)
        assert formatted.returncode == 0 and formatted.stdout == PIPELINE.read_text(), "alloy fmt changes the file: " + formatted.stderr
        print("$ alloy validate <the pipeline, the redaction, loki.echo>")
        validated = subprocess.run([alloy, "validate", str(config)], capture_output=True, text=True)
        assert validated.returncode == 0, validated.stderr
        rendered = LOG_REDACTION.render_agent("infra-observability-01")
        if rendered is None:
            print("SKIPPED: alloy validate of the rendered agent configuration (no .venv/bin/ansible-playbook)")
        else:
            (work / "agent.alloy").write_text(rendered)
            print("$ alloy fmt && alloy validate <the observability VM's rendered agent configuration>")
            for command in ("fmt", "validate"):
                result = subprocess.run([alloy, command, str(work / "agent.alloy")], capture_output=True, text=True)
                assert result.returncode == 0, f"alloy {command} of the rendered configuration: {result.stderr}"
        log_path = work / "alloy.log"
        with open(log_path, "w") as log:
            process = subprocess.Popen([alloy, "run", f"--server.http.listen-addr=127.0.0.1:{local_port + 1}",
                                        f"--storage.path={work / 'data'}", "--disable-reporting", str(config)],
                                       stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.time() + 30
            while "now listening" not in log_path.read_text() and "listening" not in log_path.read_text().lower():
                assert process.poll() is None, log_path.read_text()[-3000:]
                assert time.time() < deadline, "alloy did not start listening"
                time.sleep(0.2)
            time.sleep(1)
            sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sent = []
            for index, event in enumerate(events):
                when = f"2026-12-11T10:{index // 60:02d}:{index % 60:02d}.{123456 + index:06d}+00:00"
                if event.get("system"):
                    datagram = syslog(event["message"], when, event["app_name"], event["facility"], event["severity"])
                else:
                    datagram = syslog(event["message"], when)
                sender.sendto(datagram, ("127.0.0.1", local_port))
                sent.append((event, when))
                time.sleep(0.02)
            time.sleep(2)
        finally:
            process.terminate()
            process.wait(timeout=20)
        lines = [line for line in log_path.read_text().splitlines() if "received log entry" in line]
        problems = [line for line in log_path.read_text().splitlines() if re.search(r"level=(warn|error)", line)]
        print(f"alloy run: {len(sent)} datagrams sent, {len(lines)} entries echoed, {len(problems)} warnings or errors")
        for line in problems:
            print("  ", line[:300])
        received = []
        for line in lines:
            labels = dict(re.findall(r'(\w+)=\\"((?:[^"\\]|\\\\.)*)\\"', re.search(r'labels="\{(.*?)\}"', line).group(1)))
            entry = re.search(r' entry=("(?:[^"\\]|\\.)*"|\S*) entry_timestamp=(\S+)', line)  # logfmt quotes a value with = or a space
            raw = re.search(r"structured_metadata=(\"(?:[^\"\\]|\\.)*\"|\{\})", line).group(1)
            metadata = json.loads(json.loads(raw)) if raw.startswith('"') else {}
            text = json.loads(entry.group(1)) if entry.group(1).startswith('"') else entry.group(1)
            received.append({"labels": labels, "line": text, "timestamp": entry.group(2), "metadata": metadata})
        expected = [(e, w) for e, w in sent if e.get("e2e") != "dropped"]
        assert len(received) == len(expected), f"{len(received)} entries for {len(expected)} expected events"
        # The two streams take different components: matched by the event's own timestamp, unique per datagram.
        by_time = {got["timestamp"][:19]: got for got in received}
        assert len(by_time) == len(received), "one entry per timestamp"
        for event, when in expected:
            got = by_time[when[:19]]
            want_labels = {**event["fixed"], **event["labels"], "redaction": got["labels"].get("redaction")}
            assert got["labels"] == want_labels, f"{event['name']}: {got['labels']}"
            assert got["line"] == event["message"], f"{event['name']}: the line is pfSense's message"
            assert got["timestamp"].startswith(when[:19]), f"{event['name']}: timestamp {got['timestamp']} is not the event's {when}"
            metadata = dict(got["metadata"])
            geo = {k: metadata.pop(k) for k in list(metadata) if k.startswith("src_") and k not in ("src_ip", "src_port")}
            assert metadata == event["metadata"], f"{event['name']}: {got['metadata']}"
            if event.get("geo") and args.city_db:
                assert {"src_country_code", "src_country", "src_lat", "src_lon"} <= set(geo), f"no GeoIP fields: {geo}"
                if args.asn_db:
                    assert {"src_asn", "src_as_org"} <= set(geo), f"no ASN fields: {geo}"
                missing = sorted(set(GEO_FIELDS) - set(geo)) if args.asn_db else []
                print(f"  GeoIP for {event['metadata']['src_ip']}: {json.dumps(geo, ensure_ascii=False, sort_keys=True)}"
                      + (f"; not provided: {', '.join(missing)}" if missing else "; all 7 fields"))
            else:
                assert not geo, f"{event['name']}: GeoIP fields without a database answer: {geo}"
            if event.get("system"):
                print(f"  ok  {event['name']}: job=pfsense-system program={got['labels']['program']} level={got['labels']['level']}")
            else:
                print(f"  ok  {event['name']}: parse={got['labels']['parse']} metadata={len(got['metadata'])} fields")
        systems = sum(1 for e, _ in expected if e.get("system"))
        dropped = [e["name"] for e, _ in sent if e.get("e2e") == "dropped"]
        print(f"PASS: alloy {subprocess.run([alloy, '--version'], capture_output=True, text=True).stdout.split()[2]}: "
              f"{len(expected)} lines as the model says ({systems} of other programs, every one under job=pfsense-system), "
              f"{len(dropped)} dropped by the syslog source ({', '.join(dropped)}), "
              f"databases: {'given' if args.city_db else 'placeholders'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--alloy", action="store_true", help="also run the fixtures through the installed alloy binary")
    parser.add_argument("--city-db", help="with --alloy: a city MMDB (for example MaxMind's GeoIP2-City-Test.mmdb); default the placeholder")
    parser.add_argument("--asn-db", help="with --alloy: an ASN MMDB (for example MaxMind's GeoLite2-ASN-Test.mmdb)")
    parser.add_argument("--geo-address", action="append",
                        help="with --alloy, repeatable: a public IPv4 or IPv6 address the given databases hold")
    parser.add_argument("--port", type=int, default=45514, help="with --alloy: the local UDP port (and the next one for HTTP)")
    parser.add_argument("--scratch", default=None, help="with --alloy: where the run's files go (default the system's)")
    args = parser.parse_args()

    root, source, process = read_pipeline()
    port = check_source(source)
    check_contract(process)
    geo_stages = check_geoip_paths(process)
    pipeline = Pipeline(process)
    fixtures = check_fixtures(pipeline)
    check_geoip_model(pipeline)
    check_classifier(pipeline)
    system_fixtures, programs = check_routing()
    check_role()
    check_placeholders()
    check_updater()
    rendered = render_check(LOG_REDACTION)
    print(f"PASS: {len(fixtures)} synthetic filterlog events through the {len(process.blocks)} top-level stages of "
          f"firewall-log.alloy (RE2, every template modelled): the contract's labels and metadata, failed lines kept with "
          f"parse=\"failed\" only; {len(geo_stages)} GeoIP lookups for public sources only; UDP {port} from pfSense alone; "
          f"through redact; {len(system_fixtures)} synthetic lines of other programs routed to job=\"pfsense-system\" only "
          f"(program from a list of {len(programs)}, else other; level from the severity), never to the firewall events; "
          f"committed placeholders; alloy-geoip.sh (stubbed curl, mmdblookup) validates with an IPv4 and IPv6 lookup, installs on change, keeps the last good, expires for GeoLite2 only, writes its metrics; DB-IP on the observability VM"
          + ("" if rendered else "; agent render SKIPPED"))
    if args.alloy:
        run_alloy(args, port)


if __name__ == "__main__":
    main()
