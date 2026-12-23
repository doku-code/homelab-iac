#!/usr/bin/env python3
"""Enters services/suricata/suricata.yaml into pfSense's Suricata and syslog-ng packages from the terminal (#588, ADR-033).

  plan                       what would change in the package configuration, and what the packages' own functions
                             change beside it; writes nothing; prints the plan's digest (exit 2: changes or start steps
                             pending, 0: nothing to do, 1: refused or failed)
  apply                      the plan whose digest is given (SURICATA_PFSENSE_PLAN=<digest>, SURICATA_PFSENSE_APPROVED=yes):
                             copies /conf/config.xml on pfSense, writes the package sections, runs the packages' own
                             resync; leaves the instance, syslog-ng and the scheduled rule download off
  start rules|suricata|syslog-ng
                             the named step, by the start digest the plan printed for it (SURICATA_PFSENSE_PLAN=<digest>,
                             SURICATA_PFSENSE_APPROVED=yes; one step at a time, the plan read again after each): the YAML's rule-update interval and the
                             package's rule download (Updates > Update); enable and start the LAN instance; enable
                             syslog-ng, which its resync starts. Each copies /conf/config.xml before writing.
  rollback [--backup NAME]   shows (redacted) the three package sections a copy taken before a write would restore (the
                             oldest by default) and the rollback's digest; with SURICATA_PFSENSE_PLAN=<that digest> and
                             SURICATA_PFSENSE_APPROVED=yes it stops the instances, restores them and resyncs; it never
                             starts anything: every instance, syslog-ng and the scheduled rule download are left off.
                             It reads neither the YAML nor the mapping, so a broken YAML never blocks it.

How. One PHP program (scripts/suricata-pfsense.php) is sent on standard input to /usr/local/bin/php on pfSense over the
lead's existing SSH access (admin@192.168.0.1; SURICATA_PFSENSE_SSH overrides). It reads the sections
installedpackages/{suricata,syslogng,syslogngadvanced}, writes only the five package paths it is given with
config_set_path and write_config("<description>"), and calls the functions the packages' pages call on Save. Every value
is computed here by plan(), a pure function of the YAML, the field mapping (services/suricata/pfsense-fields.yaml: the
path, encoding and source line of each key, read from the package sources) and the sections read; the tests run it on
a copy of the live sections (tests/fixtures/pfsense-package-config.json).

Refusals, before anything is written: Block Offenders, Inline mode, Kill States, Block On DROP Only, an IPS policy, a
drop, reject or modify SID list on any instance; syslog-ng other than one loopback listener and its three objects, each
pinned to its exact text in SYSLOG_OBJECTS (interfaces, port, directory checked too); an instance on another interface than
LAN, or a YAML instance other than LAN;
installed package versions other than the YAML's; a YAML key with no known field in that package version (the mapping
lists it under `unmapped`); a source line of the mapping missing from the installed files (the mapping was read from
7.0.8_13, pfSense runs 7.0.10); a value the page would refuse (select options, numbers, list names); a syslog-ng object
the YAML does not name. Generated values the package owns stay as they are: an existing entry keeps its uuid, the
_DEFAULT syslog-ng objects are the package's, the version markers are never written.
"""
import argparse
import base64
import copy
import hashlib
import ipaddress
import json
import os
import random
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DESIRED = ROOT / "services/suricata/suricata.yaml"
FIELDS = ROOT / "services/suricata/pfsense-fields.yaml"
PROGRAM = Path(__file__).resolve().with_suffix(".php")
SSH_TARGET = os.environ.get("SURICATA_PFSENSE_SSH", "admin@192.168.0.1")
APPROVAL = "SURICATA_PFSENSE_APPROVED"
PLAN_DIGEST = "SURICATA_PFSENSE_PLAN"
MARKER = "SURICATA-PFSENSE-RESULT "
BACKUP_DIR = "/root/suricata-pfsense"
# syslog-ng carries the EVE file to one target and nothing else (ADR-033): the three objects, each pinned to its exact
# text (an allowlist: syslog-ng's drivers are too many to deny, and a source reads any file it is pointed at), and a
# listener on the loopback only. Changing an object means changing this table in a reviewed commit, not only the YAML.
ALLOY_PORT = 5515
SYSLOG_OBJECTS = {
    ("source", "s_suricata_eve"): '{ wildcard-file(base-dir("/var/log/suricata") filename-pattern("eve.json") recursive(yes) '
                                  'follow-freq(1) flags(no-parse) program-override("suricata") log-msg-size(65536)); };',
    ("destination", "d_alloy_eve"): '{ syslog("192.168.0.55" transport("tcp") port(5515) time-reopen(10) log-fifo-size(10000)); };',
    ("log", "l_suricata_eve"): '{ source(s_suricata_eve); destination(d_alloy_eve); flags(flow-control, final); };',
}
LOGDIR = re.compile(r"^/[^?*:;{}\\]+[^/]$")    # syslogng_validate_general (syslog-ng.inc:76)
LOGFILE = re.compile(r"^[^/?*:;{}\\]+$")       # syslog-ng.inc:82
SENSITIVE = re.compile(r"code|key|pass|secret", re.I)
SENSITIVE_TEXT = re.compile(r"(?i)((?:code|key|pass|secret)\w*\W{0,3}(?:=>|=|:)\s*['\"]?)[^\s'\",;]+")
PATHS = {
    "installedpackages/suricata/config/0": ("suricata", "config", 0),
    "installedpackages/suricata/passlist": ("suricata", "passlist"),
    "installedpackages/suricata/rule": ("suricata", "rule"),
    "installedpackages/syslogng/config/0": ("syslogng", "config", 0),
    "installedpackages/syslogngadvanced/config": ("syslogngadvanced", "config"),
}
# Written by `start`, never by `apply`: an enabled instance is started at boot, syslog-ng's resync starts the service,
# and an update interval other than never_up installs the package's rule-download cron job once an instance exists.
START_OWNED = {("rule", "enable"): "suricata", ("syslogng", "enable"): "syslog-ng", ("config", "autoruleupdate"): "rules"}
TEXT_SAFE = re.compile(r"^[^&<>\"']*$")  # htmlspecialchars() on the description leaves these unchanged


class Failure(Exception):
    pass


def load(path):
    return yaml.safe_load(Path(path).read_text())


def anchors(fields):
    """Every {src, anchor} of the mapping, by file name, for the read program to look up on pfSense."""
    found = {}

    def walk(node):
        if isinstance(node, dict):
            if isinstance(node.get("src"), str) and isinstance(node.get("anchor"), str):
                name = node["src"].split(":")[0]
                found.setdefault(name, []).append({"src": node["src"], "anchor": node["anchor"]})
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk({k: v for k, v in fields.items() if k != "files"})
    return found


def as_dict(value):
    """config_get_path returns [] for a missing or empty node; the XML round trip turns an empty node into ''."""
    return value if isinstance(value, dict) else {}


def as_list(value):
    if isinstance(value, list):
        return value
    return [value] if isinstance(value, dict) else []


def node(sections, path):
    keys = PATHS[path]
    value = sections.get(keys[0])
    for key in keys[1:]:
        if isinstance(key, int):
            value = as_list(value)
            value = value[key] if len(value) > key else None
        else:
            value = as_dict(value).get(key)
    return value


def set_node(sections, path, value):
    keys = PATHS[path]
    parent = sections.setdefault(keys[0], {})
    if not isinstance(parent, dict):
        parent = sections[keys[0]] = {}
    for key, following in zip(keys[1:], keys[2:]):
        child = parent.get(key)
        if isinstance(following, int):
            child = as_list(child)
            while len(child) <= following:
                child.append({})
        elif not isinstance(child, dict):
            child = {}
        parent[key] = child
        parent = child
    last = keys[-1]
    if isinstance(last, int):
        parent[last] = value
    else:
        parent[last] = value


def apply_writes(sections, writes):
    """The sections as pfSense holds them after config_set_path of each write (used by the tests)."""
    result = copy.deepcopy(sections)
    for path, value in writes.items():
        set_node(result, path, copy.deepcopy(value))
    return result


# --- values

def encode(spec, value, refs, where, problems):
    """The stored form of a YAML value, as the package's page stores it (None: the key is absent)."""
    text = str(value)
    kind = spec["encoding"]
    if kind in ("onoff", "yesno", "pkg_checkbox"):
        if text not in ("on", "off"):
            problems.append(f"{where}: {text!r} is not on/off")
            return None
        return {"onoff": {"on": "on", "off": "off"}, "yesno": {"on": "yes", "off": "no"},
                "pkg_checkbox": {"on": "on", "off": ""}}[kind][text]
    if kind == "select":
        if text not in [str(o) for o in spec["options"]]:
            problems.append(f"{where}: {text!r} is not an option of the form ({', '.join(map(str, spec['options']))}; {spec['src']})")
        return text
    if kind == "int":
        if not re.fullmatch(r"\d+", text) or int(text) < spec.get("min", 0) or ("max" in spec and int(text) > spec["max"]):
            problems.append(f"{where}: {text!r} is outside what the page accepts ({spec.get('validation_src', spec['src'])})")
        return text
    if kind == "time":
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", text):
            problems.append(f"{where}: {text!r} is not HH:MM")
        return text
    if kind in ("text", "interface"):
        if not TEXT_SAFE.match(text) or not text:
            problems.append(f"{where}: {text!r} would be changed by the page's escaping, or is empty")
        return text
    if kind in ("passlist_ref", "passlist_ref_or_none", "suppress_ref"):
        names = refs["suppress" if kind == "suppress_ref" else "passlist"] | {"default"} | ({"none"} if kind == "passlist_ref_or_none" else set())
        if text not in names:
            problems.append(f"{where}: no list named {text!r} ({spec.get('options_src', spec['src'])})")
        return text
    if kind == "none_unsets":
        if text.lower() == "none":
            return None
        if text not in refs["sid_lists"]:
            problems.append(f"{where}: no SID list named {text!r}")
        return text
    if kind == "interfaces":
        if not re.fullmatch(r"[a-z0-9_]+(,[a-z0-9_]+)*", text):
            problems.append(f"{where}: {text!r} is not a list of interface names")
        return text
    raise Failure(f"{where}: no encoder for {kind}")


def put(entry, key, stored):
    if stored is None:
        entry.pop(key, None)
    else:
        entry[key] = stored


def object_parameters(text):
    """pkg_edit.php stores a textarea as base64 of the trimmed text with Unix newlines."""
    return base64.b64encode(text.replace("\r\n", "\n").strip().encode()).decode()


def address_items(entry):
    """A pass list's custom addresses as stored: a list, one value, or an empty node."""
    item = as_dict(entry.get("address")).get("item")
    if isinstance(item, list):
        return [str(x) for x in item if x]
    return [str(item)] if item else []


def ruleset_files(rules):
    return list(rules["enabled"]) + list(rules.get("suricata_builtin", {}).get("enabled", {}))


# --- the plan

def unmapped_keys(desired, fields):
    """YAML keys with no known field: the mapping's `unmapped` entries and anything the mapping does not name."""
    missing = [key for key in fields.get("unmapped", {})
               if key.split(".")[1] in desired.get(key.split(".")[0], {}).get("settings", {})]
    for section in ("global", "log_management", "home_net_list"):
        for key in desired[section].get("settings", {}):
            if key not in fields["fields"].get(section, {}) and f"{section}.{key}" not in fields.get("unmapped", {}):
                missing.append(f"{section}.{key}")
    for instance in desired["interfaces"]:
        if instance.get("enabled") is False:
            continue
        for key in instance.get("settings", {}):
            if key not in fields["fields"]["interface"]:
                missing.append(f"interfaces[{instance['instance']}].settings.{key}")
        for key in instance.get("rules", {}):
            if key not in fields["rules"] and key not in ("enabled", "disabled", "suricata_builtin"):
                missing.append(f"interfaces[{instance['instance']}].rules.{key}")
        for key in instance.get("sid_management", {}):
            if key not in fields["sid_management"]:
                missing.append(f"interfaces[{instance['instance']}].sid_management.{key}")
    for key in desired["syslog_ng"]["general"]:
        if key not in fields["general"]:
            missing.append(f"syslog_ng.general.{key}")
    return missing


def new_uuid(rng, used):
    """The packages' rule: mt_rand(1, 65535), not used by another entry (suricata.inc suricata_generate_id)."""
    while True:
        candidate = str(rng.randint(1, 65535))
        if candidate not in used:
            return candidate


def plan(desired, fields, read, rng=None):
    """Returns {writes, refusals, pending, notes}: the five package paths to write (only those that change), why not
    to write at all, and the `start` steps still to do. Pure: the same inputs give the same plan (rng only draws the
    uuid of a new entry, and by default is seeded by the hash of the state read, so the digest a plan prints is the
    digest apply recomputes from the same state)."""
    rng = rng or random.Random(str(read.get("hash")))
    refusals, pending, notes = [], [], []
    sections = copy.deepcopy(read["sections"])
    current = copy.deepcopy(read["sections"])

    # Versions and the mapping's source lines on the installed system.
    for name, want in (("pfSense-pkg-suricata", str(desired["package"]["version"])),
                       ("pfSense-pkg-syslog-ng", str(desired["syslog_ng"]["package"]["version"]))):
        have = read.get("packages", {}).get(name)
        if have != want:
            refusals.append(f"{name} is {have or 'not installed'}, the YAML was written for {want}")
    for name, want in (("suricata", str(desired["package"]["version"])), ("syslog-ng", str(desired["syslog_ng"]["package"]["version"]))):
        have = read.get("config_packages", {}).get(name)
        if have != want:
            refusals.append(f"pfSense's package record for {name} says {have or 'nothing'}, the YAML was written for {want}")
    missing = read.get("missing_anchors", [])
    if missing:
        refusals.append(f"{len(missing)} source line(s) of the mapping are not in the installed files, so the installed version "
                        f"does not store these fields as mapped: " + "; ".join(f"{m['src']}: {m['anchor'][:80]}" for m in missing[:8])
                        + (" …" if len(missing) > 8 else ""))
    for key in unmapped_keys(desired, fields):
        why = fields.get("unmapped", {}).get(key, {}).get("why", "the mapping does not name it")
        refusals.append(f"{key}: no known field in {desired['package']['name']} {desired['package']['version']} ({why}); "
                        "the script does not guess: remove the key from the YAML or extend the mapping from the source")

    suricata = as_dict(sections.get("suricata"))
    sections["suricata"] = suricata
    config0 = copy.deepcopy(as_dict(node(sections, "installedpackages/suricata/config/0")))
    passlists = copy.deepcopy(as_list(as_dict(suricata.get("passlist")).get("item")))
    rules = copy.deepcopy(as_list(suricata.get("rule")))
    refs = {"passlist": {p.get("name") for p in passlists}, "suppress": {s.get("name") for s in as_list(as_dict(suricata.get("suppress")).get("item"))},
            "sid_lists": {s.get("name") for s in as_list(as_dict(suricata.get("sid_mgmt_lists")).get("item"))}}

    # Global Settings, Logs Mgmt (config/0).
    for section in ("global", "log_management"):
        for key, setting in desired[section]["settings"].items():
            spec = fields["fields"][section].get(key)
            if spec:
                put(config0, spec["key"], encode(spec, setting["value"], refs, f"{section}.{key}", refusals))
    # The scheduled rule download belongs to `start rules`: once an instance exists, the sync installs its cron job
    # for any interval but never_up (suricata.inc:951), so apply writes never_up unless that step already set the
    # YAML's interval on an existing instance.
    interval = config0.get("autoruleupdate", "never_up")
    had = as_dict(node(current, "installedpackages/suricata/config/0")).get("autoruleupdate")
    if not (had == interval and as_list(suricata.get("rule"))):
        config0["autoruleupdate"] = "never_up"
        if interval != "never_up":
            pending.append(("rules", f"the scheduled rule download is {had or 'unset'}"
                            + (" (apply sets never_up)" if had != "never_up" else "")
                            + f": `start rules` sets {interval} and downloads the rules"))

    # Pass Lists: the HOME_NET list.
    home = desired["home_net_list"]
    if not re.fullmatch(fields["passlist_new"]["name"]["pattern"], home["name"]):
        refusals.append(f"home_net_list.name: {home['name']!r} is not a valid list name")
    addresses = []
    for address in home.get("addresses") or []:
        try:
            ipaddress.ip_network(str(address), strict=False)
            addresses.append(str(address))
        except ValueError:
            refusals.append(f"home_net_list.addresses: {address!r} is not an address or subnet (aliases are not mapped)")
    entry = next((p for p in passlists if p.get("name") == home["name"]), None)
    if entry is None:
        entry = {"name": home["name"], "uuid": new_uuid(rng, {str(p.get("uuid")) for p in passlists})}
        entry.update({"localnets": "yes", "wangateips": "yes", "wandnsips": "yes", "vips": "yes", "vpnips": "yes"})
        entry.update({"address": {"item": []}, "descr": ""})
        passlists.append(entry)
    for key, setting in home["settings"].items():
        spec = fields["fields"]["home_net_list"].get(key)
        if spec:
            put(entry, spec["key"], encode(spec, setting["value"], refs, f"home_net_list.{key}", refusals))
    if sorted(address_items(entry)) != sorted(addresses):
        entry["address"] = {"item": addresses}
    refs["passlist"].add(home["name"])

    # Interfaces: the LAN instance.
    active = [i for i in desired["interfaces"] if i.get("enabled") is not False]
    if len(active) != 1 or active[0].get("instance") != "lan":
        refusals.append("the YAML must name exactly one active instance, lan: " + ", ".join(str(i.get("instance")) for i in active))
    lan = active[0] if active else {"settings": {}, "rules": {"enabled": {}}, "sid_management": {}}
    interface = str(lan["settings"].get("interface", {}).get("value", ""))
    if interface != "lan":
        refusals.append(f"interfaces[lan].settings.interface is {interface!r}: only LAN is approved (ADR-033)")
    for rule in rules:
        if rule.get("interface") != "lan":
            refusals.append(f"an instance on {rule.get('interface')!r} exists (uuid {rule.get('uuid')}): the desired state has only LAN; "
                            "remove it in the web interface or extend the YAML")
    instance = next((r for r in rules if r.get("interface") == "lan"), None)
    created = instance is None
    if created:
        new = fields["instance_new"]
        instance = {key: spec["value"] for key, spec in new["form_defaults"].items()}
        instance.update({key: spec["value"] for key, spec in new["creation_defaults"].items()})
        instance.update({key: copy.deepcopy({"item": spec["value"]}) for key, spec in new["policies"].items()})
        instance["uuid"] = new_uuid(rng, {str(r.get("uuid")) for r in rules})
        instance["enable"] = "off"
        rules.append(instance)
        notes.append(f"a new LAN instance (uuid {instance['uuid']}): the package's creation defaults and the form's defaults "
                     "(services/suricata/pfsense-fields.yaml instance_new), the YAML's values over them")
    for key, setting in lan["settings"].items():
        spec = fields["fields"]["interface"].get(key)
        if not spec:
            continue
        stored = encode(spec, setting["value"], refs, f"interfaces[lan].settings.{key}", refusals)
        if ("rule", spec["key"]) in START_OWNED and stored == "on":
            if instance.get(spec["key"]) != "on":
                pending.append(("suricata", f"the LAN instance is {instance.get(spec['key']) or 'unset'}: `start suricata` enables and starts it"))
            continue
        put(instance, spec["key"], stored)
    rulesets = lan.get("rules", {})
    wanted = ruleset_files(rulesets)
    if set(filter(None, str(instance.get("rulesets", "")).split("||"))) != set(wanted):
        instance["rulesets"] = "||".join(wanted)
    for key in ("autoflowbits", "ips_policy_enable"):
        if key in rulesets:
            spec = fields["rules"][key]
            stored = encode(spec, rulesets[key]["value"], refs, f"interfaces[lan].rules.{key}", refusals)
            put(instance, spec["key"], stored)
            if stored == "off":
                for other in spec.get("off_also_unsets", []):
                    instance.pop(other, None)
    for key, setting in lan.get("sid_management", {}).items():
        spec = fields["sid_management"].get(key)
        if not spec:
            continue
        stored = encode(spec, setting["value"], refs, f"interfaces[lan].sid_management.{key}", refusals)
        put(config0 if spec["target"] == "config" else instance, spec["key"], stored)

    # IDS only: on every instance as it would be stored.
    for rule in rules:
        name = f"instance {rule.get('interface')} (uuid {rule.get('uuid')})"
        for key, bad in (("blockoffenders", "on"), ("ips_mode", "ips_mode_inline"), ("blockoffenderskill", "on"),
                         ("block_drops_only", "on"), ("ips_policy_enable", "on")):
            if rule.get(key) == bad:
                refusals.append(f"{name}: {key}={bad} would block or drop; Suricata is a passive IDS only")
        for key in ("drop_sid_file", "reject_sid_file", "modify_sid_file"):
            if rule.get(key) not in (None, "", "none", "None"):
                refusals.append(f"{name}: {key}={rule[key]} can turn alerts into drops or rewrite rule actions; "
                                "Suricata is a passive IDS only")

    # syslog-ng General.
    general = copy.deepcopy(as_dict(node(sections, "installedpackages/syslogng/config/0")))
    for key, setting in desired["syslog_ng"]["general"].items():
        spec = fields["general"].get(key)
        if not spec:
            continue
        stored = encode(spec, setting["value"], refs, f"syslog_ng.general.{key}", refusals)
        if ("syslogng", key) in START_OWNED and stored == "on":
            if general.get(key) != "on":
                pending.append(("syslog-ng", f"syslog-ng is {general.get(key) or 'unset'}: `start syslog-ng` enables it (its resync starts the service)"))
            continue
        if spec["encoding"] == "pkg_checkbox" and (general.get(key) in ("", "off", None)) and stored == "":
            continue
        put(general, key, stored)

    # syslog-ng Advanced: the YAML's objects; the _DEFAULT ones are the package's.
    objects = copy.deepcopy(as_list(node(sections, "installedpackages/syslogngadvanced/config")))
    names = {(o["type"], o["name"]) for o in desired["syslog_ng"]["objects"]}
    for obj in objects:
        if obj.get("objectname") != "_DEFAULT" and (obj.get("objecttype"), obj.get("objectname")) not in names:
            refusals.append(f"syslog-ng object {obj.get('objecttype')} {obj.get('objectname')} is not in the YAML")
    for want in desired["syslog_ng"]["objects"]:
        if want["type"] not in fields["objects"]["types"]["options"] or want["name"] == "_DEFAULT":
            refusals.append(f"syslog-ng object {want['type']} {want['name']}: not a type the form offers, or a reserved name")
        parameters = object_parameters(want["parameters"])
        found = next((o for o in objects if o.get("objecttype") == want["type"] and o.get("objectname") == want["name"]), None)
        if found is None:
            objects.append({"objectname": want["name"], "objecttype": want["type"], "objectparameters": parameters, "description": ""})
        elif found.get("objectparameters") != parameters:
            found["objectparameters"] = parameters
    refusals.extend(syslog_target_refusals(desired["syslog_ng"], general))

    if read.get("et_open_rule_files", 0) == 0 and not any(step == "rules" for step, _ in pending):
        pending.append(("rules", "no ET Open rule file on pfSense yet: `start rules` downloads them (the package's Updates > Update)"))
    pending.sort(key=lambda item: ("rules", "suricata", "syslog-ng").index(item[0]))

    result = {"installedpackages/suricata/config/0": config0,
              "installedpackages/suricata/passlist": {**as_dict(suricata.get("passlist")), "item": passlists},
              "installedpackages/suricata/rule": rules,
              "installedpackages/syslogng/config/0": general,
              "installedpackages/syslogngadvanced/config": objects}
    writes = {path: value for path, value in result.items() if not same(node(current, path), value)}
    return {"writes": writes, "refusals": refusals, "pending": pending, "notes": notes, "result": result,
            "lan_uuid": instance.get("uuid"), "rule_update_interval": interval, "digest": digest(read.get("hash"), writes),
            "effects": side_effects(writes)}


def syslog_target_refusals(syslog, general):
    """syslog-ng pinned to its one job: a loopback listener and exactly the three objects, each with its exact text."""
    refusals = []
    interfaces = str(general.get("interfaces", ""))
    if interfaces != "lo0":
        refusals.append(f"syslog_ng.general.interfaces is {interfaces!r}: syslog-ng may listen on the loopback only (lo0)")
    port = str(general.get("default_port", ""))
    if not re.fullmatch(r"\d{1,5}", port) or not 1 <= int(port) <= 65535 or int(port) == ALLOY_PORT:
        refusals.append(f"syslog_ng.general.default_port is {port!r}: an integer port, not the forwarding port {ALLOY_PORT}")
    logdir, logfile = str(general.get("default_logdir", "")), str(general.get("default_logfile", ""))
    if not LOGDIR.fullmatch(logdir) or logdir == "/var/log":
        refusals.append(f"syslog_ng.general.default_logdir is {logdir!r}: not a directory the package accepts (/var/log is pfSense's)")
    if not LOGFILE.fullmatch(logfile):
        refusals.append(f"syslog_ng.general.default_logfile is {logfile!r}: not a file name the package accepts")
    # Compared as the package stores them (object_parameters: Unix newlines, trimmed).
    objects = {(o["type"], o["name"]): str(o["parameters"]).replace("\r\n", "\n").strip() for o in syslog["objects"]}
    if set(objects) != set(SYSLOG_OBJECTS) or len(syslog["objects"]) != len(SYSLOG_OBJECTS):
        refusals.append("syslog_ng.objects must be exactly " + ", ".join(f"{t} {n}" for t, n in sorted(SYSLOG_OBJECTS))
                        + "; the YAML has " + ", ".join(f"{t} {n}" for t, n in objects))
    for (kind, name), text in sorted(SYSLOG_OBJECTS.items()):
        if (kind, name) in objects and objects[(kind, name)] != text:
            refusals.append(f"syslog_ng.objects {kind} {name} must be exactly {text} (pinned in scripts/suricata-pfsense.py, "
                            f"ADR-033); the YAML has {objects[(kind, name)]!r}")
    return refusals


def start_digest(state, step, outcome):
    """What a `start` step is approved for (#789, review 1, minor 1): the step, what it writes (the rule download's
    interval, the LAN instance's uuid) and the state it was planned from. A start typed before reading the plan, from a
    stale shell, or after the state moved (another step, a change in the web interface) is refused, as apply is."""
    detail = {"rules": outcome.get("rule_update_interval"), "suricata": outcome.get("lan_uuid"), "syslog-ng": None}[step]
    return digest(state, {"start": step, "detail": detail})


def pending_lines(state, outcome):
    """The start steps still to do, each with the digest that approves it."""
    for step, why in outcome["pending"]:
        code = start_digest(state, step, outcome)
        print(f"start {step}: {why} (start digest: {code}; make suricata-pfsense-start STEP={step} {PLAN_DIGEST}={code} "
              f"{APPROVAL}=yes)")


def digest(state, change):
    """What a write is approved for: the change of the plan that was read and the state it was computed from (the hash
    of the three package sections), as JSON with sorted keys. The state counts because it decides what the packages'
    functions do with the same writes: an Enable saved in the web interface since the plan turns a resync into a start."""
    if not change:
        return None
    text = json.dumps({"state": state, "change": change}, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


SYSLOG_PATHS = {"installedpackages/syslogng/config/0", "installedpackages/syslogngadvanced/config"}


def side_effects(writes):
    """What the packages' own functions change beside the package sections when these writes are applied."""
    effects = []
    if set(writes) - SYSLOG_PATHS:
        effects.append("sync_suricata_package_config() (suricata.inc:916), once an instance exists (suricata.inc:928), writes the "
                       "cron section: the log-size check every 5 minutes (suricata.inc:948), the rule-download job only for an "
                       "interval other than never_up (suricata.inc:951; apply writes never_up, `start rules` sets the YAML's), the "
                       "blocked-hosts job only for rm_blocked other than never_b (suricata.inc:954); it writes "
                       "/usr/local/etc/rc.d/suricata.sh (suricata.inc:945) and generates an instance's files only when it is enabled")
    if set(writes) & SYSLOG_PATHS:
        effects.append("syslogng_resync() writes /usr/local/etc/syslog-ng.conf only while syslog-ng is enabled (removes it otherwise), "
                       "may save its defaults with write_config (syslog-ng.inc:407), and reloads pf with filter_configure() "
                       "(syslog-ng.inc:410): the ruleset is rebuilt unchanged, because the package's filter hook "
                       "syslogng_generate_rules (syslogng.xml:197-199) returns rules only for the type 'rule' (syslog-ng.inc:287-288), "
                       "which pfSense never asks for (filter.inc:1083, 3872, 4883 ask for filter, nat, pfearly)")
    return effects


def normal(value):
    """Compares as pfSense stores: an empty list, an empty string and a missing node are the same empty node."""
    if isinstance(value, dict):
        return {k: normal(v) for k, v in value.items() if normal(v) != ""} or ""
    if isinstance(value, list):
        return [normal(v) for v in value] or ""
    return "" if value is None else str(value)


def same(a, b):
    return normal(a) == normal(b)


# --- display

def flat(value, prefix=""):
    out = {}
    value = normal(value)
    if isinstance(value, dict):
        for key, item in value.items():
            out.update(flat(item, f"{prefix}/{key}" if prefix else key))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            label = item.get("name") or item.get("objectname") or item.get("interface") if isinstance(item, dict) else None
            out.update(flat(item, f"{prefix}[{index}{':' + label if label else ''}]"))
    elif prefix or value != "":
        out[prefix] = value
    return out


def describe(path, old, new, redact=False):
    """The changed leaves. redact: the values of keys that may hold a secret (code, key, pass, secret) are not shown,
    for a rollback, whose copy may hold anything the package stores (an ET Pro or Snort oinkcode)."""
    lines = []
    before, after = flat(old), flat(new)
    for key in sorted(set(before) | set(after)):
        if before.get(key) != after.get(key):
            if redact and SENSITIVE.search(re.sub(r"\[.*?\]", "", key.rsplit("/", 1)[-1])):
                show = lambda v: "-" if v is None else "<redacted>"  # noqa: E731
            elif key.endswith("objectparameters"):
                show = lambda v: repr(base64.b64decode(v).decode()) if v else "-"  # noqa: E731
            else:
                show = lambda v: "-" if v is None else repr(v)  # noqa: E731
            lines.append(f"  {key}: {show(before.get(key))} -> {show(after.get(key))}")
    return [f"{path}:"] + lines if lines else []


def redacted(text):
    return SENSITIVE_TEXT.sub(r"\1<redacted>", text)


def report(read, outcome):
    print(f"pfSense {read.get('pfsense', '?')}; installed: " + ", ".join(f"{k} {v}" for k, v in sorted(read.get("packages", {}).items())))
    print(f"LAN is {read.get('interfaces', {}).get('lan') or '?'}; instances: "
          + (", ".join(f"{i['interface']} ({i['real']}, uuid {i['uuid']}, {'running' if i['running'] else 'stopped'})" for i in read.get("instances", [])) or "none")
          + f"; ET Open rule files: {read.get('et_open_rule_files', 0)}; syslog-ng {'running' if read.get('syslogng_running') else 'stopped'}")
    count = sum(len(v) for v in anchors(load(FIELDS)).values())
    print(f"mapping: {count - len(read.get('missing_anchors', []))} of {count} source lines found in the installed files")
    print(f"copies of config.xml in {BACKUP_DIR}: {len(read.get('backups', []))} ({read.get('backups_bytes', 0)} bytes); "
          "kept until removed by hand (the rollback's default is the oldest)")
    for note in outcome["notes"]:
        print(f"note: {note}")
    if outcome["refusals"]:
        print("REFUSED (nothing will be written):")
        for reason in outcome["refusals"]:
            print(f"  - {reason}")
    for path, value in outcome["writes"].items():
        print("\n".join(describe(path, node(read["sections"], path), value)))
    if not outcome["writes"] and not outcome["refusals"]:
        print("package configuration: as desired")
    if outcome["writes"]:
        print("beside the package sections, the packages' own functions (apply calls them as their pages do on Save):")
        for effect in outcome["effects"]:
            print(f"  - {effect}")
    if outcome["writes"] and not outcome["refusals"]:
        print(f"plan digest: {outcome['digest']} (apply this plan: make suricata-pfsense-apply "
              f"{PLAN_DIGEST}={outcome['digest']} {APPROVAL}=yes)")
    if outcome["writes"] or outcome["refusals"]:
        for step, why in outcome["pending"]:
            print(f"start {step}: {why} (after apply)")
    else:
        pending_lines(read["hash"], outcome)


PAGES = {"global": "Global Settings", "log_management": "Logs Mgmt", "home_net_list": "Pass Lists", "interface": "Interfaces"}
STORED = {"config": "config/0", "passlist": "passlist/item[home_net_site]", "rule": "rule[lan]"}
ENCODINGS = {"onoff": "on/off", "yesno": "on→yes, off→no", "pkg_checkbox": "on→on, off→''", "int": "decimal", "time": "HH:MM",
             "text": "text (escaped by htmlspecialchars)", "interface": "interface name", "passlist_ref": "pass list name or default",
             "passlist_ref_or_none": "pass list name, default or none", "suppress_ref": "suppress list name or default",
             "none_unsets": "none→key absent, else list name", "rulesets": "file names joined by \\|\\|", "interfaces": "names joined by ,"}


def fields_table(fields):
    """The reference's table of every mapped key (docs/reference/external/pfsense-suricata-syslog-ng-package-config-fields.md)."""
    def encoding(spec):
        if spec["encoding"] == "select":
            return "one of " + ", ".join(f"`{o}`" for o in spec["options"])
        return ENCODINGS[spec["encoding"]]
    rows = ["| YAML key | Stored at (`installedpackages/…`) | Encoding | Source (file:line) |", "|---|---|---|---|"]
    for section, specs in fields["fields"].items():
        for key, spec in specs.items():
            where = f"suricata/{STORED[spec['target']]}/{spec['key']}"
            yaml_key = f"interfaces[lan].settings.{key}" if section == "interface" else f"{section}.{key}"
            rows.append(f"| `{yaml_key}` | `{where}` | {encoding(spec)} | {spec['src']} |")
    for group, label in (("rules", "rules"), ("sid_management", "sid_management")):
        for key, spec in fields[group].items():
            where = f"suricata/{STORED[spec['target']]}/{spec['key']}"
            rows.append(f"| `interfaces[lan].{label}.{key}` | `{where}` | {encoding(spec)} | {spec['src']} |")
    for key, spec in fields["general"].items():
        rows.append(f"| `syslog_ng.general.{key}` | `syslogng/config/0/{key}` | {encoding(spec)} | {spec['src']} |")
    objects = fields["objects"]
    rows.append(f"| `syslog_ng.objects[]` | `syslogngadvanced/config[]`: objectname, objecttype, objectparameters (base64 of the trimmed "
                f"text), description | type one of {', '.join(objects['types']['options'])} | {objects['fields']['objectparameters']['src']}, "
                f"{objects['textarea_encode']['src']} |")
    for key, spec in fields["unmapped"].items():
        rows.append(f"| `{key}` | **unmapped**: {spec['why']} | | {spec['form']['src']}, {spec['reader']['src']} |")
    return "\n".join(rows)


# --- pfSense

def remote(payload, timeout=300):
    program = PROGRAM.read_text().replace("@@INPUT@@", base64.b64encode(json.dumps(payload).encode()).decode(), 1)
    try:
        result = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "--", SSH_TARGET, "/usr/local/bin/php", "-q"],
                                input=program, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Failure(f"{SSH_TARGET}: no answer within {timeout} s; whether it wrote is unknown: run the plan, and list "
                      f"{BACKUP_DIR} on pfSense") from None
    lines = [line for line in result.stdout.splitlines() if line.startswith(MARKER)]
    if not lines:
        raise Failure(f"{SSH_TARGET}: no result (exit {result.returncode}): {redacted((result.stderr or result.stdout).strip()[-500:])}")
    try:
        answer = json.loads(lines[-1][len(MARKER):])
    except ValueError as error:
        raise Failure(f"{SSH_TARGET}: unreadable result ({error}); whether it wrote is unknown: run the plan, and list "
                      f"{BACKUP_DIR} on pfSense") from None
    if not isinstance(answer, dict):
        raise Failure(f"{SSH_TARGET}: unreadable result; whether it wrote is unknown: run the plan, and list {BACKUP_DIR} on pfSense")
    if not answer.get("ok"):
        error = redacted(str(answer.get("error", "failed")))
        if answer.get("written") and "WAS written" not in error:
            error = (f"the configuration WAS written (copy of the configuration before it: {BACKUP_DIR}/{answer['written']}), "
                     f"then: {error}; to undo, read and run the rollback (make suricata-pfsense-rollback)")
        raise Failure(f"pfSense: {error}")
    return answer


def request(op, fields, **extra):
    """fields None: no source lines looked up (the rollback, which must not depend on the mapping or the YAML)."""
    if fields is None:
        return {"op": op, "files": {}, "anchors": {}, **extra}
    return {"op": op, "files": fields["files"], "anchors": anchors(fields), **extra}


def approved():
    if os.environ.get(APPROVAL) != "yes":
        raise Failure(f"read the plan (make suricata-pfsense-plan), then approve with {APPROVAL}=yes")


def description(text):
    return f"suricata-pfsense.py (#588): {text}"


def rollback(backup):
    """Restores the three package sections from a copy, everything left off. Without approval it only shows what it would
    write (redacted) and the digest to approve; with SURICATA_PFSENSE_APPROVED=yes it needs that digest."""
    preview = remote(request("rollback_preview", None, backup=backup))
    name, backups = preview["backup"], preview.get("backups", [])
    print(f"copies in {BACKUP_DIR}: " + (", ".join(backups) or "none"))
    print(f"rollback to {BACKUP_DIR}/{name}" + (" (the oldest, taken before this program's first write)" if backup is None else "")
          + ": the three package sections as they were in it, every instance and syslog-ng off, the scheduled rule download "
          "never; running instances are stopped first; pf reloaded by syslog-ng's resync (no rule added)")
    if preview.get("violations"):
        raise Failure("the copy blocks or drops, refused: " + "; ".join(preview["violations"]))
    for section in ("suricata", "syslogng", "syslogngadvanced"):
        print("\n".join(describe(section, preview["sections"].get(section), preview["target"].get(section), redact=True))
              or f"{section}: unchanged")
    change = {"backup": name, "sections": preview["target"]}
    code = digest(preview["hash"], change)
    again = f"make suricata-pfsense-rollback{'' if backup is None else f' SURICATA_PFSENSE_BACKUP={name}'}"
    print(f"rollback digest: {code} (roll back as shown: {again} {PLAN_DIGEST}={code} {APPROVAL}=yes)")
    if os.environ.get(APPROVAL) != "yes":
        print("rollback: nothing written (shown only)")
        return 2
    given = os.environ.get(PLAN_DIGEST, "")
    if given != code:
        raise Failure(f"{PLAN_DIGEST}={given or '(unset)'} is not this rollback ({code}): the approval is for the rollback "
                      "that was shown; read it above and approve its digest")
    after = remote(request("rollback", None, backup=name, hash=preview["hash"],
                           description=description(f"rollback: package sections from {name}, rollback {code}")), timeout=300)
    print(f"rollback: written; copy of the configuration before the rollback: {BACKUP_DIR}/{after['backup']}")
    for section in ("suricata", "syslogng", "syslogngadvanced"):
        print("\n".join(describe(section, preview["sections"].get(section), after["sections"].get(section), redact=True))
              or f"{section}: unchanged")
    jobs = after.get("cron_jobs", [])
    print("Suricata cron jobs left: " + ("; ".join(jobs) if jobs else "none")
          + ". The rule-download job goes (never_up; with no instance left the package's own removal is called); the "
          "5-minute log-size check stays until the package is removed (rollback step 2 of the guide).")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan")
    sub.add_parser("apply")
    start = sub.add_parser("start")
    start.add_argument("step", choices=["rules", "suricata", "syslog-ng"])
    back = sub.add_parser("rollback")
    back.add_argument("--backup", help="the copy to restore from (config-YYYYmmddTHHMMSSffffffZ.xml); default: the oldest, "
                                           "taken before this program's first write")
    sub.add_parser("fields-table", help="print the reference's field table (offline)")
    args = parser.parse_args(argv)
    if args.command == "fields-table":
        print(fields_table(load(FIELDS)))
        return 0
    try:
        if args.command == "rollback":
            # First, and on its own: an emergency rollback needs neither the YAML nor the mapping to be readable.
            return rollback(args.backup)
        desired, fields = load(DESIRED), load(FIELDS)
        if args.command != "plan":
            approved()
        read = remote(request("read", fields))
        outcome = plan(desired, fields, read)
        if args.command == "plan":
            report(read, outcome)
            return 1 if outcome["refusals"] else (2 if outcome["writes"] or outcome["pending"] else 0)
        if args.command == "apply":
            report(read, outcome)
            if outcome["refusals"]:
                return 1
            if not outcome["writes"]:
                print("apply: nothing to write")
                return 0
            given = os.environ.get(PLAN_DIGEST, "")
            if given != outcome["digest"]:
                raise Failure(f"{PLAN_DIGEST}={given or '(unset)'} is not this plan ({outcome['digest']}): the approval is for "
                              "the plan that was read; read the plan above and approve its digest")
            after = remote(request("apply", fields, hash=read["hash"], writes=outcome["writes"],
                                   description=description(f"services/suricata/suricata.yaml entered, plan {outcome['digest']}")), timeout=600)
            print(f"apply: written; copy of the previous configuration on pfSense: {BACKUP_DIR}/{after['backup']}")
            for path in outcome["writes"]:
                print("\n".join(describe(path, node(read["sections"], path), node(after["sections"], path))) or f"{path}: unchanged")
            again = plan(desired, fields, after)
            if again["writes"] or again["refusals"]:
                raise Failure("the configuration read back still differs from the desired state: run the plan and read it")
            running = [i for i in after.get("instances", []) if i.get("running")]
            if set(outcome["writes"]) - SYSLOG_PATHS and running:
                print("Suricata on " + ", ".join(f"{i['interface']} ({i['real']})" for i in running) + " is running with the "
                      "settings it started with: restart the instance to apply the new ones (Services > Suricata > Interfaces, "
                      "the restart icon); the plan compares the configuration, not the running process")
            pending_lines(after["hash"], again)
            return 0
        if args.command == "start":
            if outcome["refusals"] or outcome["writes"]:
                report(read, outcome)
                raise Failure("apply first: the package configuration is not the desired one")
            if args.step not in [step for step, _ in outcome["pending"]]:
                raise Failure(f"start {args.step}: nothing to start, the plan has no such step pending")
            code = start_digest(read["hash"], args.step, outcome)
            given = os.environ.get(PLAN_DIGEST, "")
            if given != code:
                raise Failure(f"{PLAN_DIGEST}={given or '(unset)'} is not this start step ({code}): the approval is for the "
                              f"step the plan showed; read the plan (make suricata-pfsense-plan) and approve its start digest")
            if args.step == "rules":
                interval = outcome["rule_update_interval"]
                after = remote(request("start_rules", fields, hash=read["hash"], interval=interval,
                                       description=description(f"start: rule download every {interval}")), timeout=900)
                print("\n".join(after.get("log", [])))
                print(f"ET Open rule files: {after['et_open_rule_files']}; scheduled download: {interval}; "
                      f"copy before the write: {BACKUP_DIR}/{after['backup']}")
            elif args.step == "suricata":
                if read.get("et_open_rule_files", 0) == 0:
                    raise Failure("no ET Open rules on pfSense: run `start rules` first")
                after = remote(request("start_suricata", fields, hash=read["hash"], uuid=outcome["lan_uuid"],
                                       description=description("start: LAN instance enabled")), timeout=300)
                print("Suricata: " + ", ".join(f"{i['interface']} {'running' if i['running'] else 'stopped'}" for i in after["instances"])
                      + (" (it was already running: not started again)" if after.get("already_running") else "")
                      + f"; copy before the write: {BACKUP_DIR}/{after['backup']}")
            else:
                after = remote(request("start_syslog_ng", fields, hash=read["hash"], description=description("start: syslog-ng enabled")))
                print(f"syslog-ng: {'running' if after['syslogng_running'] else 'stopped'}; pf reloaded by its resync (no rule added); "
                      f"copy before the write: {BACKUP_DIR}/{after['backup']}")
            return 0
    except Failure as error:
        print(f"suricata-pfsense: {error}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
