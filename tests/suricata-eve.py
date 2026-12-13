#!/usr/bin/env python3
"""Suricata's EVE events from pfSense into Loki (work package #542; ADR-033; docs/architecture/security-operations-platform.md).

services/observability/suricata-eve.alloy receives the EVE JSON lines that pfSense's syslog-ng package sends over TCP
(RFC 5424, octet counting) to the observability VM's Alloy agent, parses them and writes them through loki.process
"redact". This test reads that file back (the Alloy parser of tests/pfsense-filterlog.py), runs the synthetic events of
tests/fixtures/suricata-eve.json through a model of its stages (JSON paths, RE2 expressions taken from the file, each
template recognised by its text) and checks the field contract: five bounded labels, everything else structured
metadata, the event's own timestamp, a line that is not EVE kept as event_type="invalid" with nothing else, GeoIP for
public addresses only with the firewall pipeline's classifier and databases, and no GeoIP answer carried from one side
to the other. It checks the wiring (the observability VM only, the listener's port equal to the VM firewall's rule and to
syslog-ng's destination) and the desired state of services/suricata/suricata.yaml: IDS only (every blocking setting
off), no payload, no packet log, no file store, bounded local logs, the EVE types the pipeline expects, every ET Open
category decided with a reason.

Offline: no network. With --alloy the same fixtures also go through the installed alloy binary (a throwaway run on
127.0.0.1 over TCP, the result read back through loki.echo); --city-db/--asn-db/--geo-pair add GeoIP checks with
databases the caller provides (for example MaxMind's test databases).
"""
import argparse
import datetime
import importlib.util
import ipaddress
import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
OBS = ROOT / "services/observability"
PIPELINE = OBS / "suricata-eve.alloy"
FIREWALL_PIPELINE = OBS / "firewall-log.alloy"
REDACTION = OBS / "redaction.alloy"
FIXTURES = ROOT / "tests/fixtures/suricata-eve.json"
DESIRED = ROOT / "services/suricata/suricata.yaml"
ROLE = ROOT / "ansible/roles/alloy_agent"
OBSERVABILITY_ROLE = ROOT / "ansible/roles/observability"
PLACEHOLDERS = ROLE / "files/geoip-placeholder"

# Alloy's max_message_length counts the whole RFC 5424 message (observed: a 65500-byte line is a 65579-byte message), the
# header included; the largest header pfSense can send is a few hundred bytes (host name up to 255, program name up to 48).
HEADER_MARGIN = 4096
EXPANDED_ALTERNATIVES = "|(?:0000:){7}000[01]$|(?:0000:){5}ffff:"
LABELS = {"job", "sensor", "interface", "event_type", "severity"}
FIXED = {"job": "suricata", "sensor": "pfsense"}
GEO = ("country_code", "country", "city", "lat", "lon", "asn", "as_org")
METADATA = ({"src_ip", "src_port", "dest_ip", "dest_port", "proto", "app_proto", "direction", "flow_id", "signature_id",
             "signature_rev", "gid", "signature", "category", "alert_action", "cve", "anomaly_type", "anomaly_event",
             "anomaly_layer", "uptime", "kernel_packets", "kernel_drops", "decoder_packets", "detect_alerts"}
            | {f"{side}_{field}" for side in ("src", "dest") for field in GEO})
GEOIP_FIELDS = {"country_code": "geoip_country_code", "country": "geoip_country_name", "city": "geoip_city_name",
                "lat": "geoip_location_latitude", "lon": "geoip_location_longitude",
                "asn": "geoip_autonomous_system_number", "as_org": "geoip_autonomous_system_organization"}
# ET Open's rule files for Suricata 8.0 (rules.emergingthreats.net/open/suricata-8.0.0/rules/, read 2026-12-12).
ET_OPEN = {
    "activex", "adware_pup", "attack_response", "chat", "coinminer", "current_events", "deleted", "dns", "dos",
    "dyn_dns", "exploit", "exploit_kit", "file_sharing", "ftp", "games", "hunting", "icmp", "imap", "inappropriate",
    "info", "ja3", "malware", "misc", "mobile_malware", "netbios", "p2p", "phishing", "pop3", "remote_access", "retired",
    "rpc", "scada", "scan", "shellcode", "smtp", "snmp", "sql", "ta_abused_services", "telnet", "tftp", "user_agents",
    "voip", "web_client", "web_server", "web_specific_apps", "worm"}
DOCUMENTATION = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FILTERLOG = load_module("pfsense_filterlog", ROOT / "tests/pfsense-filterlog.py")
parse_alloy, check_re2, go_string, walk = FILTERLOG.parse_alloy, FILTERLOG.check_re2, FILTERLOG.go_string, FILTERLOG.walk
LOG_REDACTION = FILTERLOG.LOG_REDACTION


def read_pipeline():
    root = parse_alloy(PIPELINE.read_text())
    assert {block.name for block in root.blocks} == {"loki.source.syslog", "loki.process"}, "nothing else in the file"
    sources = root.children("loki.source.syslog")
    processes = root.children("loki.process")
    assert len(sources) == 1 and len(processes) == 1 and processes[0].label == "suricata_eve"
    return sources[0], processes[0]


# --- the model of the stages

def go_value(value):
    """An extracted value as Alloy's stages turn it into a string: JSON numbers are float64 (integers print without a
    fraction while exact), strings stay."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        number = float(value)
        return str(int(number)) if number.is_integer() and abs(number) < 2 ** 53 else repr(number)
    return value


def json_model(expression):
    """A JMESPath expression of the file, recognised by its text: a key, a dotted path, or the CVE join."""
    if expression == "join(',', alert.metadata.cve || `[]`)":
        def cve(document):
            values = ((document.get("alert") or {}).get("metadata") or {}).get("cve") or []
            assert all(isinstance(v, str) for v in values), "join takes strings only"
            return ",".join(values)
        return cve
    assert re.fullmatch(r"[a-z_]+(?:\.[a-z_]+)*", expression), f"no model for the JSON expression {expression!r}"
    path = expression.split(".")

    def lookup(document):
        for key in path:
            if not isinstance(document, dict) or key not in document:
                return None
            document = document[key]
        return None if isinstance(document, (dict, list)) else go_value(document)
    return lookup


def check_re2_numbered(expression):
    """A template's regexReplaceAll refers to numbered groups ($1): RE2 otherwise, as check_re2 says."""
    numbers = iter(range(1, 100))
    check_re2(re.sub(r"(?<!\\)\((?!\?)", lambda _: f"(?P<g{next(numbers)}>", expression))
    return re.compile(expression, re.ASCII)


def is_geo(key):
    side, _, field = key.partition("_")
    return side in ("src", "dest") and field in GEO


CLASSIFIER = re.compile(r'\{\{ if not \.(src|dest)_ip \}\}no\{\{ else if regexMatch "((?:[^"\\]|\\.)*)" \(ToLower \.(?:src|dest)_ip\) \}\}no\{\{ else \}\}yes\{\{ end \}\}')


def template_model(template):
    """A Python function per template of the file, recognised by its text: a changed template fails here until its
    model is changed with it."""
    if template == "":
        return lambda x: ""
    found = re.fullmatch(r'\{\{ regexReplaceAll "((?:[^"\\]|\\.)*)" \.cve_raw "CVE-\$1-\$2" \}\}', template)
    if found:
        pattern = check_re2_numbered(go_string(found.group(1)))
        return lambda x: pattern.sub(r"CVE-\1-\2", x.get("cve_raw") or "")
    found = re.fullmatch(r'\{\{ if not \.eve_type \}\}invalid\{\{ else if regexMatch "((?:[^"\\]|\\.)*)" \.eve_type \}\}\{\{ \.eve_type \}\}\{\{ else \}\}other\{\{ end \}\}', template)
    if found:
        pattern = check_re2(go_string(found.group(1)))
        return lambda x: "invalid" if not x.get("eve_type") else (x["eve_type"] if pattern.search(x["eve_type"]) else "other")
    found = re.fullmatch(r'\{\{ if and \(eq \.event_type "alert"\) \(regexMatch "((?:[^"\\]|\\.)*)" \.alert_severity\) \}\}\{\{ \.alert_severity \}\}\{\{ else \}\}none\{\{ end \}\}', template)
    if found:
        pattern = check_re2(go_string(found.group(1)))
        return lambda x: x["alert_severity"] if x.get("event_type") == "alert" and pattern.search(x.get("alert_severity") or "") else "none"
    found = re.fullmatch(r'\{\{ if eq \.in_iface "([a-z0-9]+)" \}\}\1\{\{ else if eq \.in_iface "([a-z0-9]+)" \}\}\2\{\{ else if not \.in_iface \}\}none\{\{ else \}\}other\{\{ end \}\}', template)
    if found:
        known = set(found.groups())
        return lambda x: "none" if not x.get("in_iface") else (x["in_iface"] if x["in_iface"] in known else "other")
    found = CLASSIFIER.fullmatch(template)
    if found:
        side, pattern = found.group(1), check_re2(go_string(found.group(2)))
        return lambda x: "no" if not x.get(f"{side}_ip") or pattern.search(x[f"{side}_ip"].lower()) else "yes"
    raise AssertionError(f"no model for the template {template!r}: add one to template_model")


def selector_model(selector):
    found = re.fullmatch(r'\{(\w+)(!?=)"([^"]*)"\}', selector)
    assert found, f"no model for the selector {selector!r}"
    name, operator, value = found.groups()
    return (lambda labels: labels.get(name) == value) if operator == "=" else (lambda labels: labels.get(name) != value)


class Pipeline:
    """The stages of loki.process "suricata_eve", in order, as callables on an entry."""

    def __init__(self, block, geoip=None):
        self.geoip = geoip or {}
        self.stages = [self.compile(stage) for stage in block.blocks]

    def compile(self, stage):
        kind, a = stage.name, stage.attributes
        if kind == "stage.json":
            assert set(a) == {"expressions"}, "the line is the source; malformed lines are kept"
            models = {name: json_model(expression or name) for name, expression in a["expressions"].items()}

            def run(entry):
                try:
                    document = json.loads(entry["line"])
                except ValueError:
                    return
                if not isinstance(document, dict):
                    return
                for name, model in models.items():
                    value = model(document)
                    if value is not None:
                        entry["extracted"][name] = value
            return run
        if kind == "stage.regex":
            assert "source" not in a
            pattern = check_re2(a["expression"])

            def run(entry):
                found = pattern.search(entry["line"])
                if found:
                    entry["extracted"].update({k: v for k, v in found.groupdict().items() if v is not None})
            return run
        if kind == "stage.replace":
            pattern = check_re2_numbered(a["expression"])
            assert "source" not in a and "{{" not in a["replace"] and "$" not in a["replace"], "a literal replacement of the line"
            literal = a["replace"]

            def run(entry):
                entry["line"] = pattern.sub(lambda found: literal, entry["line"])
            return run
        if kind == "stage.template":
            function, source = template_model(a["template"]), a["source"]

            def run(entry):
                entry["extracted"][source] = function(entry["extracted"])
            return run
        if kind in ("stage.labels", "stage.structured_metadata"):
            values, target = a["values"], "labels" if kind == "stage.labels" else "metadata"

            def run(entry):
                for name, source in values.items():
                    value = entry["extracted"].get(source or name)
                    if value not in (None, ""):
                        entry[target][name] = str(value)
            return run
        if kind == "stage.label_drop":
            names = a["values"]

            def run(entry):
                for name in names:
                    entry["labels"].pop(name, None)
            return run
        if kind == "stage.timestamp":
            assert a["action_on_failure"] == "skip" and a["format"] == "2006-01-02T15:04:05.999999-0700", a
            source = a["source"]

            def run(entry):
                value = entry["extracted"].get(source)
                if not value:
                    return
                try:
                    entry["timestamp"] = datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%f%z")
                except ValueError:
                    pass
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
                entry["lookups"].append((db_type, address))
                entry["extracted"].update(self.geoip.get((db_type, address), {}))
            return run
        raise AssertionError(f"no model for {kind}: add one")

    def __call__(self, line, received):
        entry = {"line": line, "labels": dict(FIXED), "metadata": {}, "extracted": dict(FIXED), "lookups": [],
                 "timestamp": received}
        for step in self.stages:
            step(entry)
        return entry


def eve_line(fixture):
    return json.dumps(fixture["eve"], separators=(",", ":"), ensure_ascii=False) if "eve" in fixture else fixture["raw"]


# --- checks

def check_source(source):
    (listener,) = source.children("listener")
    a = listener.attributes
    assert a["protocol"] == "tcp" and a["syslog_format"] == "rfc5424", "TCP, RFC 5424 (syslog-ng's syslog() destination)"
    assert a["use_incoming_timestamp"] is True, "the header's time when an event has none of its own"
    assert a["labels"] == FIXED
    assert int(a["max_message_length"]) >= 65536 + HEADER_MARGIN, "Alloy counts the RFC 5424 header too: clearly above syslog-ng's limit"
    assert not a.get("label_structured_data") and not a.get("use_rfc5424_message"), "the line is the EVE object itself"
    assert source.attributes["forward_to"] == ["loki.process.suricata_eve.receiver"]
    host, port = a["address"].rsplit(":", 1)
    assert host == "0.0.0.0" and 1024 < int(port) < 65536, "an unprivileged port (Alloy is not root)"
    filterlog_port = int(parse_alloy(FIREWALL_PIPELINE.read_text()).children("loki.source.syslog")[0].children("listener")[0].attributes["address"].rsplit(":", 1)[1])
    assert int(port) != filterlog_port
    defaults = yaml.safe_load((OBSERVABILITY_ROLE / "defaults/main.yml").read_text())
    assert defaults["observability_suricata_eve_port"] == int(port), "the VM firewall admits the listener's port"
    assert defaults["observability_suricata_eve_source"] == defaults["observability_firewall_log_source"] == "192.168.0.1"
    nft = (OBSERVABILITY_ROLE / "templates/firewall.nft.j2").read_text()
    rule = ('iifname "{{ ansible_facts.default_ipv4.interface }}" ip saddr {{ observability_suricata_eve_source }} '
            'tcp dport {{ observability_suricata_eve_port }} accept')
    assert nft.count(rule) == 1, "one input rule: the port from pfSense's address, on the LAN interface"
    assert nft.count("observability_suricata_eve_") == 2, "no other rule names the listener"
    return int(port), int(a["max_message_length"])


def check_contract(process):
    labels, metadata = set(FIXED), set()
    for block in walk(process):
        if block.name == "stage.labels":
            labels |= set(block.attributes["values"])
        elif block.name == "stage.structured_metadata":
            metadata |= set(block.attributes["values"])
        assert block.name != "stage.static_labels" and block.name != "stage.drop", "nothing dropped, no other label"
    replaces = [block for block in process.blocks if block.name == "stage.replace"]
    assert len(replaces) == 1 and process.blocks[0] is replaces[0], "one replace stage, the first: before anything reads the line"
    assert replaces[0].attributes["expression"] == "(process_logs)", "the word redact drops a line for (redaction.alloy)"
    assert replaces[0].attributes["replace"] == r"process\u005flogs", replaces[0].attributes
    assert not [b for b in walk(process) if b.name == "stage.replace" and b is not replaces[0]]
    temporary = {"geo_src", "geo_dest"}
    dropped = {name for block in walk(process) if block.name == "stage.label_drop" for name in block.attributes["values"]}
    assert temporary <= dropped, "the lookup markers never reach Loki"
    assert labels - temporary == LABELS, f"stream labels {sorted(labels - temporary)} differ from the contract"
    assert metadata == METADATA, f"structured metadata differs from the contract: {sorted(metadata ^ METADATA)}"
    assert process.attributes["forward_to"] == ["loki.process.redact.receiver"], "only through the redaction"


def check_geoip(process):
    """The firewall pipeline's databases and classifier, both sides; the destination's lookup starts from cleared fields."""
    firewall = parse_alloy(FIREWALL_PIPELINE.read_text())
    firewall_geo = {(b.attributes["db_type"], b.attributes["db"]) for b in walk(firewall) if b.name == "stage.geoip"}
    stages = [b for b in walk(process) if b.name == "stage.geoip"]
    assert {(b.attributes["db_type"], b.attributes["db"]) for b in stages} == firewall_geo
    assert sorted((b.attributes["source"], b.attributes["db_type"]) for b in stages) == [
        ("dest_ip", "asn"), ("dest_ip", "city"), ("src_ip", "asn"), ("src_ip", "city")]
    (firewall_template,) = [b.attributes["template"] for b in walk(firewall) if b.name == "stage.template" and b.attributes["source"] == "geo_lookup"]
    firewall_regex = re.search(r'regexMatch "((?:[^"\\]|\\.)*)"', firewall_template).group(1)
    # Suricata writes IPv6 expanded (eight groups, ipv6-compress off): firewall-log.alloy's compressed spellings of loopback,
    # the unspecified address and IPv4-mapped addresses cannot match them, so the expanded ones are added (and only those).
    assert firewall_regex.endswith("::ffff:)"), "the firewall classifier's last alternative"
    expected_regex = firewall_regex[:-1] + EXPANDED_ALTERNATIVES + ")"
    for side in ("src", "dest"):
        (template,) = [b.attributes["template"] for b in walk(process) if b.name == "stage.template" and b.attributes["source"] == f"geo_{side}"]
        found = CLASSIFIER.fullmatch(template)
        assert found and found.group(1) == side and found.group(2) == expected_regex, f"geo_{side}: firewall-log.alloy's classifier"
    (dest_match,) = [b for b in walk(process) if b.name == "stage.match" and b.attributes["selector"] == '{geo_dest="yes"}']
    cleared = [b.attributes["source"] for b in dest_match.blocks if b.name == "stage.template" and b.attributes["template"] == ""]
    first_lookup = next(i for i, b in enumerate(dest_match.blocks) if b.name == "stage.geoip")
    assert set(cleared) == set(GEOIP_FIELDS.values()) and all(b.name == "stage.template" for b in dest_match.blocks[:first_lookup])
    for block in walk(process):
        if block.name == "stage.structured_metadata" and any(v.startswith("geoip_") for v in block.attributes["values"].values()):
            side = next(iter(block.attributes["values"])).split("_")[0]
            assert block.attributes["values"] == {f"{side}_{k}": v for k, v in GEOIP_FIELDS.items()}
    return len(stages)


def redact_drops():
    return [(re.compile(b.attributes["expression"]), b.attributes["drop_counter_reason"])
            for b in parse_alloy(REDACTION.read_text()).children("loki.process")[0].blocks if b.name == "stage.drop"]


def check_fixtures(pipeline):
    document = json.loads(FIXTURES.read_text())
    assert document["synthetic"] is True and "synthetic" in document["about"].lower()
    received = datetime.datetime(2026, 12, 12, 11, 0, 0, tzinfo=datetime.timezone.utc)
    seen = set()
    for fixture in document["events"]:
        line = eve_line(fixture)
        for address in re.findall(r'"(?:src_ip|dest_ip)":"([^"]+)"', line):
            parsed = ipaddress.ip_address(address)
            assert parsed.is_private or any(parsed in n for n in DOCUMENTATION), f"{fixture['name']}: {address}"
        assert all("(synthetic)" in s for s in re.findall(r'"signature":"([^"]+)"', line)), fixture["name"]
        # No real rule is implied: SIDs in the local range, CVE references in a year that has none.
        assert all(1000000 <= int(s) <= 1999999 for s in re.findall(r'"signature_id":(\d+)', line)), fixture["name"]
        assert not re.findall(r"CVE_(?!2099_)\d{4}_\d+", line), fixture["name"]
        # Suricata 7.0 and 8.0 write an IPv6 address expanded (util-print.c PrintInetIPv6, ipv6-compress off).
        for address in re.findall(r'"(?:src_ip|dest_ip)":"([^"]+:[^"]+)"', line):
            assert re.fullmatch(r"(?:[0-9a-f]{4}:){7}[0-9a-f]{4}", address), f"{fixture['name']}: {address} is not written expanded"
        entry = pipeline(line, received)
        for drop, reason in redact_drops():
            assert not drop.search(entry["line"]), f"{fixture['name']}: redact would drop this event ({reason})"
        want = {**FIXED, **fixture["labels"]}
        assert entry["labels"] == want, f"{fixture['name']}: labels {entry['labels']} != {want}"
        assert entry["metadata"] == fixture["metadata"], f"{fixture['name']}: metadata {entry['metadata']} != {fixture['metadata']}"
        expected_time = datetime.datetime.fromisoformat(fixture["timestamp"]) if "timestamp" in fixture else received
        assert entry["timestamp"] == expected_time, f"{fixture['name']}: timestamp {entry['timestamp']}"
        if fixture["labels"]["event_type"] == "invalid":
            assert not entry["lookups"], f"{fixture['name']}: a line that is not EVE is never looked up"
        for side in ("src", "dest"):
            address = entry["metadata"].get(f"{side}_ip")
            looked = [a for _, a in entry["lookups"] if a == address]
            if address:
                public = ipaddress.ip_address(address).is_global or any(ipaddress.ip_address(address) in n for n in DOCUMENTATION)
                assert bool(looked) == public, f"{fixture['name']}: {side} {address} looked up: {bool(looked)}"
        seen.add((fixture["labels"]["event_type"], fixture["labels"]["severity"], fixture["labels"]["interface"]))
    # The reason syslogd was rejected (ADR-033): it forwards at most 1024 bytes. Lines beyond that must pass whole.
    sizes = [len(eve_line(f).encode()) for f in document["events"]]
    assert any("process_logs" in eve_line(f) and f["labels"]["event_type"] == "alert" for f in document["events"]), \
        "an alert whose URL and user agent hold the word redact drops a line for"
    assert any(drop.search(eve_line(f)) for f in document["events"] for drop, _ in redact_drops()), \
        "the fixtures prove the hazard: unprotected, redact drops that alert"
    assert max(sizes) > 4096 and sum(size > 1024 for size in sizes) >= 2, "fixtures longer than syslogd's forwarding limit"
    types = {t for t, _, _ in seen}
    assert {"alert", "anomaly", "stats", "invalid", "other", "drop", "flow"} <= types
    assert {"1", "2", "3", "4", "none"} <= {s for t, s, _ in seen if t == "alert"}
    assert {"igc0", "re0", "none", "other"} <= {i for _, _, i in seen}
    return document["events"]


def check_geoip_model(process):
    """A public address with a database answer gets its side's seven fields; an answer for one side never appears as the
    other's (the model's databases hold documentation addresses: Alloy's real lookups are the --alloy run)."""
    city = {"geoip_country_code": "XX", "geoip_country_name": "Testland", "geoip_city_name": "Testville",
            "geoip_location_latitude": 1.5, "geoip_location_longitude": -2.25}
    answers = {("city", "198.51.100.7"): city,
               ("asn", "198.51.100.7"): {"geoip_autonomous_system_number": 64496, "geoip_autonomous_system_organization": "Example AS"},
               ("asn", "203.0.113.50"): {"geoip_autonomous_system_number": 64511, "geoip_autonomous_system_organization": "Other AS"}}
    pipeline = Pipeline(process, answers)

    def run(src, dest):
        line = json.dumps({"timestamp": "2026-12-12T10:00:00.000000+0000", "event_type": "alert", "in_iface": "igc0", "src_ip": src,
                           "dest_ip": dest, "proto": "TCP", "alert": {"action": "allowed", "gid": 1, "signature_id": 1, "rev": 1,
                                                                    "signature": "geo (synthetic)", "category": "x", "severity": 2}})
        entry = pipeline(line, None)
        assert set(entry["labels"]) == LABELS, "GeoIP never becomes a label"
        return {k: v for k, v in entry["metadata"].items() if is_geo(k)}

    full = {"country_code": "XX", "country": "Testland", "city": "Testville", "lat": "1.5", "lon": "-2.25", "asn": "64496", "as_org": "Example AS"}
    assert run("198.51.100.7", "192.168.0.5") == {f"src_{k}": v for k, v in full.items()}
    assert run("192.168.0.5", "198.51.100.7") == {f"dest_{k}": v for k, v in full.items()}
    assert run("198.51.100.7", "192.0.2.1") == {f"src_{k}": v for k, v in full.items()}, "no answer for dest: nothing for dest"
    assert run("198.51.100.7", "203.0.113.50") == {**{f"src_{k}": v for k, v in full.items()}, "dest_asn": "64511", "dest_as_org": "Other AS"}, \
        "dest has an ASN answer only: no city of the source's"
    assert run("192.168.0.5", "10.0.0.1") == {}


def check_role():
    template = (ROLE / "templates/config.alloy.j2").read_text()
    include = "{{ lookup('ansible.builtin.file', alloy_agent_infrastructure_dir ~ '/suricata-eve.alloy') }}"
    firewall = "{{ lookup('ansible.builtin.file', alloy_agent_infrastructure_dir ~ '/firewall-log.alloy') }}"
    assert template.count(include) == 1
    block = template.split("{% if alloy_agent_infrastructure | bool %}")[-1].split("{% endif %}")[0]
    assert include in block and block.index(firewall) < block.index(include), "on the observability VM only, after the firewall pipeline"


def render_check():
    rendered = LOG_REDACTION.render_agent("infra-observability-01")
    if rendered is None:
        return False
    assert PIPELINE.read_text().rstrip("\n") in rendered, "the pipeline is carried verbatim on the observability VM"
    other = LOG_REDACTION.render_agent("storage-01")
    if other is not None:
        assert 'loki.source.syslog "suricata"' not in other, "and nowhere else"
    return True


def on(settings, key):
    return settings[key]["value"] == "on"


def off(settings, key):
    """The exact value the package stores for off: the string "off" (a boolean, "On", "yes" or a missing key fails)."""
    return key in settings and settings[key]["value"] == "off"


def check_desired_state(port, alloy_limit, pipeline_types):
    desired = yaml.safe_load(DESIRED.read_text())
    assert desired["package"]["name"] == "pfSense-pkg-suricata" and desired["package"]["engine"].startswith("suricata 8.")
    sections = [desired["global"], desired["log_management"], desired["home_net_list"], desired["syslog_ng"], *desired["interfaces"]]
    assert all(section["apply"] == "native-gui" for section in sections), "no supported interface writes these: every one is a native step"
    for section in sections:
        for key, setting in section.get("settings", {}).items():
            assert set(setting) <= {"value", "label", "why"} and "label" in setting, f"{key}: value, the form's label, why"
            assert not isinstance(setting["value"], bool), f"{key}: on/off as the package stores them, quoted"

    g = desired["global"]["settings"]
    assert on(g, "enable_etopen_rules")
    for key in ("enable_etpro_rules", "enable_vrt_rules", "snortcommunityrules", "enable_extra_rules", "enable_feodo_botnet_c2_rules",
                "enable_abuse_ssl_blacklist_rules"):
        assert off(g, key), f"{key}: ET Open is the only rule source"
    assert g["autoruleupdate"]["value"] in ("12h_up", "1d_up") and re.fullmatch(r"\d\d:\d\d", g["autoruleupdatetime"]["value"])
    assert on(g, "live_swap_updates") and g["rm_blocked"]["value"] == "never_b"

    m = desired["log_management"]["settings"]
    assert on(m, "enable_log_mgmt") and on(m, "suricataloglimit") and 0 < int(m["suricataloglimitsize"]["value"]) <= 2048
    for key, setting in m.items():
        if key.endswith("_limit_size"):
            assert 0 < int(setting["value"]) <= 10000, f"{key}: bounded (the form's largest is 10 MB)"
        if key.endswith("_retention"):
            assert 0 < int(setting["value"]) <= 336, f"{key}: bounded"

    home = desired["home_net_list"]["settings"]
    assert on(home, "localnets") and not on(home, "wangateips") and not on(home, "wandnsips"), "the ISP's gateway and resolvers are external"

    lan, wan = desired["interfaces"]
    assert lan["stage"] == 1 and lan["settings"]["interface"]["value"] == "lan" and wan["enabled"] is False
    s = lan["settings"]
    assert desired["home_net_list"]["name"] == s["homelistname"]["value"]
    # IDS only: every setting that can block or drop.
    assert all(off(s, key) for key in ("blockoffenders", "blockoffenderskill", "block_drops_only")), "blocking, off by exact value"
    assert s["ips_mode"]["value"] == "ips_mode_legacy", "never inline (netmap in the packet path)"
    assert s["passlistname"]["value"] == "none"
    sid = lan["sid_management"]
    assert sid["drop_sid_file"]["value"] == sid["reject_sid_file"]["value"] == "none" and off(sid, "auto_manage_sids")
    assert off(lan["rules"], "ips_policy_enable")
    # No payload, packet log, file store or certificate capture; nothing to the truncating system log.
    for key in ("eve_log_alerts_packet", "eve_log_alerts_http", "eve_log_anomaly_packethdr", "enable_pcap_log", "enable_file_store",
                "enable_tls_store", "alertsystemlog", "eve_log_ethernet", "eve_log_files", "eve_log_drops"):
        assert off(s, key), f"{key} must be exactly off"
    assert off(s, "eve_log_alerts_payload") and off(s, "enable_stats_log") and off(s, "enable_http_log") and off(s, "enable_tls_log")
    # EVE: a file, the types the pipeline's contract names, nothing else at first.
    assert on(s, "enable_eve_log") and s["eve_output_type"]["value"] == "regular"
    enabled = {key for key in s if key.startswith("eve_log_") and on(s, key)}
    assert enabled == {"eve_log_alerts", "eve_log_alerts_metadata", "eve_log_anomaly", "eve_log_anomaly_type_decode",
                       "eve_log_anomaly_type_applayer", "eve_log_stats", "eve_log_stats_totals"}, sorted(enabled)
    for key in ("eve_log_dns", "eve_log_tls", "eve_log_flow", "eve_log_http"):
        assert off(s, key), f"{key}: named, off at first"
    assert {"alert", "anomaly", "stats"} <= pipeline_types
    assert int(s["stats_upd_interval"]["value"]) >= 60
    # Every ET Open category decided, with a reason.
    rules = lan["rules"]
    enabled_files, disabled_files = set(rules["enabled"]), set(rules["disabled"])
    assert not enabled_files & disabled_files
    assert {f"emerging-{name}.rules" for name in ET_OPEN} == enabled_files | disabled_files, \
        sorted(({f"emerging-{n}.rules" for n in ET_OPEN}) ^ (enabled_files | disabled_files))
    assert all(isinstance(why, str) and len(why) > 10 for why in [*rules["enabled"].values(), *rules["disabled"].values()])
    assert "emerging-info.rules" in disabled_files and {"emerging-malware.rules", "emerging-exploit.rules"} <= enabled_files

    # The forwarding: the syslog-ng objects name the Alloy listener.
    ng = desired["syslog_ng"]
    forwarding = ng["forwarding"]
    assert forwarding["port"] == port and forwarding["transport"] == "tcp"
    message_bytes = forwarding["max_message_bytes"]
    assert alloy_limit >= message_bytes + HEADER_MARGIN, "the listener accepts every line syslog-ng can send, header added"
    # The observability VM: the edge proxy's backend for its Loki (ansible/vars/edge.yml), where the agent listens too.
    edge = yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())
    (logs,) = [route for key, routes in edge.items() if isinstance(routes, list) for route in routes
               if isinstance(route, dict) and route.get("name") == "logs"]
    assert logs["backend"] == f"http://{forwarding['target']}:3100", "syslog-ng sends to the observability VM"
    objects = {(o["type"], o["name"]): o["parameters"] for o in ng["objects"]}
    source = objects[("source", "s_suricata_eve")]
    destination = objects[("destination", "d_alloy_eve")]
    log = objects[("log", "l_suricata_eve")]
    assert 'filename-pattern("eve.json")' in source and 'base-dir("/var/log/suricata")' in source and "flags(no-parse)" in source
    assert f"log-msg-size({message_bytes})" in source and 'program-override("suricata")' in source
    assert f'syslog("{forwarding["target"]}" transport("tcp") port({port})' in destination
    assert "source(s_suricata_eve)" in log and "destination(d_alloy_eve)" in log and "flow-control" in log
    assert ng["general"]["default_port"]["value"] != port
    return len(enabled_files), len(disabled_files)


# --- the run through the installed alloy binary

def frame(message, when):
    record = f"<137>1 {when} pfSense.example.invalid suricata - - - {message}".encode()
    return str(len(record)).encode() + b" " + record


def run_alloy(args, port):
    alloy = shutil.which("alloy")
    assert alloy, "--alloy needs the alloy binary on PATH"
    fixtures = json.loads(FIXTURES.read_text())["events"]
    events = [(fixture["name"], eve_line(fixture), fixture) for fixture in fixtures]
    for src, dest in (pair.split(",") for pair in args.geo_pair or []):
        # Addresses from the caller (a database's test data), never from the fixtures.
        line = json.dumps({"timestamp": "2026-12-12T10:00:00.000000+0000", "event_type": "alert", "in_iface": "igc0", "src_ip": src,
                           "dest_ip": dest, "proto": "TCP", "alert": {"action": "allowed", "gid": 1, "signature_id": 1, "rev": 1,
                                                                    "signature": "geo (synthetic)", "category": "x", "severity": 2}},
                          separators=(",", ":"))
        events.append((f"GeoIP {src} -> {dest}", line, None))
    # An alert as large as syslog-ng lets a line be (log-msg-size, services/suricata/suricata.yaml), minus a few bytes,
    # in the middle of the stream: Alloy counts the RFC 5424 header too, and a listener limit equal to syslog-ng's would
    # refuse this message and end the connection, losing every line after it (observed with Alloy 1.22.0).
    limit = yaml.safe_load(DESIRED.read_text())["syslog_ng"]["forwarding"]["max_message_bytes"]
    big = {"timestamp": "2026-12-12T10:30:00.000000+0000", "flow_id": 99, "in_iface": "igc0", "event_type": "alert",
           "src_ip": "192.168.0.26", "src_port": 51800, "dest_ip": "192.168.0.27", "dest_port": 80, "proto": "TCP",
           "alert": {"action": "allowed", "gid": 1, "signature_id": 1000011, "rev": 1,
                     "signature": "LOCAL SYNTHETIC Largest line (synthetic)", "category": "Misc activity", "severity": 2},
           "http": {"url": ""}}
    pad = limit - 36 - len(json.dumps(big, separators=(",", ":"), ensure_ascii=False))
    big["http"]["url"] = "/" + "a" * (pad - 1)
    big_line = json.dumps(big, separators=(",", ":"), ensure_ascii=False)
    assert limit - 64 < len(big_line.encode()) < limit, len(big_line)
    events.insert(len(events) // 2, (f"an alert of {len(big_line)} bytes, just under syslog-ng's {limit}", big_line, None))
    with tempfile.TemporaryDirectory(dir=args.scratch) as directory:
        work = Path(directory)
        text = PIPELINE.read_text().replace(f'"0.0.0.0:{port}"', f'"127.0.0.1:{args.port}"')
        for kind, given in (("city", args.city_db), ("asn", args.asn_db)):
            target = work / f"{kind}.mmdb"
            shutil.copyfile(given or PLACEHOLDERS / f"{kind}.mmdb", target)
            text = text.replace(f"/var/lib/alloy-geoip/{kind}.mmdb", str(target))
        config = work / "config"
        config.mkdir()
        (config / "suricata-eve.alloy").write_text(text)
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
            process = subprocess.Popen([alloy, "run", f"--server.http.listen-addr=127.0.0.1:{args.port + 1}",
                                        f"--storage.path={work / 'data'}", "--disable-reporting", str(config)],
                                       stdout=log, stderr=subprocess.STDOUT)
        sent = []
        try:
            deadline = time.time() + 30
            while True:
                assert process.poll() is None, log_path.read_text()[-3000:]
                try:
                    connection = socket.create_connection(("127.0.0.1", args.port), timeout=2)
                    break
                except OSError:
                    assert time.time() < deadline, "alloy did not start listening"
                    time.sleep(0.2)
            with connection:
                for index, (name, line, fixture) in enumerate(events):
                    when = f"2026-12-12T11:{index // 60:02d}:{index % 60:02d}.000000+00:00"
                    connection.sendall(frame(line, when))
                    sent.append((name, line, fixture, when))
            time.sleep(3)
        finally:
            process.terminate()
            process.wait(timeout=20)
        output = log_path.read_text().splitlines()
        lines = [line for line in output if "received log entry" in line]
        problems = [line for line in output if re.search(r"level=(warn|error)", line)]
        print(f"alloy run: {len(sent)} messages sent over TCP, {len(lines)} entries echoed, {len(problems)} warnings or errors")
        for line in problems:
            print("  ", line[:300])
        received = []
        for line in lines:
            labels = dict(re.findall(r'(\w+)=\\"((?:[^"\\]|\\\\.)*)\\"', re.search(r'labels="\{(.*?)\}"', line).group(1)))
            entry = re.search(r' entry=("(?:[^"\\]|\\.)*"|\S*) entry_timestamp=(\S+)', line)
            raw = re.search(r"structured_metadata=(\"(?:[^\"\\]|\\.)*\"|\{\})", line).group(1)
            metadata = json.loads(json.loads(raw)) if raw.startswith('"') else {}
            text = json.loads(entry.group(1)) if entry.group(1).startswith('"') else entry.group(1)
            received.append({"labels": labels, "line": text, "timestamp": entry.group(2), "metadata": metadata})
        assert len(received) == len(sent), f"{len(received)} entries for {len(sent)} messages"
        geo_seen = []
        for (name, line, fixture, when), got in zip(sent, received):  # one TCP connection: in order
            # redact masks the value of every JSON key named "signature" (redaction.alloy): the alert's rule name in
            # the line is "<redacted>", and survives only as the metadata extracted before redact.
            redacted = re.sub(r'"signature":"(?:\\.|[^"\\])*"', '"signature":"<redacted>"', line)
            redacted = redacted.replace("process_logs", "process" + chr(92) + "u005flogs")  # the pipeline's first stage
            assert got["line"] == redacted, f"{name}: the line is the EVE event as sent, redacted:\n{got['line']}\n{redacted}"
            want_labels = {**FIXED, **(fixture["labels"] if fixture else {"interface": "igc0", "event_type": "alert", "severity": "2"}),
                           "redaction": got["labels"].get("redaction")}
            assert {k: v for k, v in got["labels"].items() if v is not None} == {k: v for k, v in want_labels.items() if v is not None}, f"{name}: {got['labels']}"
            if fixture:
                stamp = fixture.get("timestamp")
                expected = datetime.datetime.fromisoformat(stamp) if stamp else datetime.datetime.fromisoformat(when)
                # loki.echo prints milliseconds
                assert got["timestamp"].startswith(expected.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:23]), f"{name}: {got['timestamp']}"
                metadata = {k: v for k, v in got["metadata"].items() if not is_geo(k)}
                assert metadata == fixture["metadata"], f"{name}: {got['metadata']}"
                if not args.city_db and not args.asn_db:
                    assert metadata == got["metadata"], f"{name}: GeoIP without a database answer"
                print(f"  ok  {name}: event_type={got['labels']['event_type']} severity={got['labels']['severity']} "
                      f"interface={got['labels']['interface']} metadata={len(got['metadata'])}")
            else:
                geo = {k: v for k, v in got["metadata"].items() if is_geo(k)}
                geo_seen.append((name, geo))
                print(f"  GeoIP {name.split(' ', 1)[1]}: {json.dumps(geo, ensure_ascii=False, sort_keys=True)}")
        print(f"PASS: alloy {subprocess.run([alloy, '--version'], capture_output=True, text=True).stdout.split()[2]}: "
              f"{len(sent)} EVE lines over TCP as the model says; databases: {'given' if args.city_db or args.asn_db else 'placeholders'}")
        return geo_seen


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--alloy", action="store_true", help="also run the fixtures through the installed alloy binary")
    parser.add_argument("--city-db", help="with --alloy: a city MMDB (for example MaxMind's GeoIP2-City-Test.mmdb)")
    parser.add_argument("--asn-db", help="with --alloy: an ASN MMDB (for example MaxMind's GeoLite2-ASN-Test.mmdb)")
    parser.add_argument("--geo-pair", action="append", help="with --alloy, repeatable: SRC,DEST addresses for an extra alert")
    parser.add_argument("--port", type=int, default=45515, help="with --alloy: the local TCP port (and the next one for HTTP)")
    parser.add_argument("--scratch", default=None, help="with --alloy: where the run's files go (default the system's)")
    args = parser.parse_args()

    source, process = read_pipeline()
    port, alloy_limit = check_source(source)
    check_contract(process)
    lookups = check_geoip(process)
    pipeline = Pipeline(process)
    fixtures = check_fixtures(pipeline)
    check_geoip_model(process)
    check_role()
    rendered = render_check()
    types_template = [b.attributes["template"] for b in walk(process) if b.name == "stage.template" and b.attributes["source"] == "event_type"][0]
    pipeline_types = set(re.search(r"\^\(\?:([a-z0-9_|]+)\)\$", types_template).group(1).split("|"))
    enabled, disabled = check_desired_state(port, alloy_limit, pipeline_types)
    print(f"PASS: {len(fixtures)} synthetic EVE events through the {len(process.blocks)} top-level stages of suricata-eve.alloy "
          f"(RE2, every template and JSON path modelled): labels {sorted(LABELS)} only, {len(METADATA)} metadata fields, the "
          f"event's own timestamp, non-EVE lines kept as event_type=\"invalid\"; {lookups} GeoIP lookups for public addresses "
          f"only, no answer carried across sides; TCP {port} from pfSense alone, through redact, on the observability VM only; "
          f"services/suricata/suricata.yaml: IDS only, no payload/pcap/file store, bounded logs, ET Open {enabled} enabled and "
          f"{disabled} disabled with reasons, syslog-ng to the listener" + ("" if rendered else "; agent render SKIPPED"))
    if args.alloy:
        run_alloy(args, port)


if __name__ == "__main__":
    main()
