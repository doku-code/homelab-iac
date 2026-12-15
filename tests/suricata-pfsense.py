#!/usr/bin/env python3
"""The terminal path for Suricata and syslog-ng on pfSense (work package #588; scripts/suricata-pfsense.py).

Offline: the plan against a copy of the live package sections (tests/fixtures/pfsense-package-config.json, read on
2026-12-14: both packages installed, defaults, no interface, no secret), idempotence (a plan after a simulated apply,
with pfSense's XML round trip and syslog-ng's resync modelled, writes nothing), every refusal of the acceptance
criteria, the driver's commands against a simulated pfSense (approval, the backup, start steps in order, rollback), and
the static contracts: every mapped field has its source line, every YAML key is mapped or listed as unmapped, the PHP
program writes only the package paths, and the reference's field table is the mapping's.
"""
import base64
import contextlib
import copy
import importlib.util
import io
import json
import os
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/pfsense-package-config.json"
REFERENCE = ROOT / "docs/reference/external/pfsense-suricata-syslog-ng-package-config-fields.md"
spec = importlib.util.spec_from_file_location("suricata_pfsense", ROOT / "scripts/suricata-pfsense.py")
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)
FIELDS = M.load(M.FIELDS)
YAML = M.load(M.DESIRED)
PATHS = set(M.PATHS)


def desired(mapped=True):
    """The YAML; mapped=True without its unmapped keys (what a plan can enter once the key is resolved)."""
    document = copy.deepcopy(YAML)
    if mapped:
        for key in FIELDS["unmapped"]:
            section, name = key.split(".")
            document[section]["settings"].pop(name, None)
    return document


def live(**changes):
    read = {"ok": True, "sections": json.loads(FIXTURE.read_text()), "hash": "h0", "pfsense": "2.9.0-RELEASE",
            "packages": {"pfSense-pkg-suricata": "7.0.10", "pfSense-pkg-syslog-ng": "1.16.5", "suricata": "8.0.7", "syslog-ng": "4.10.1"},
            "config_packages": {"suricata": "7.0.10", "syslog-ng": "1.16.5"}, "interfaces": {"lan": "igc0"}, "instances": [],
            "et_open_rule_files": 0, "syslogng_running": False, "missing_anchors": [], "backups": [], "cron_jobs": []}
    read.update(changes)
    return read


def run(document=None, read=None, seed=1):
    return M.plan(document or desired(), FIELDS, read or live(), random.Random(seed))


def blank(value):
    """pfSense's XML round trip: an empty list or element comes back as ''."""
    if isinstance(value, dict):
        return {k: blank(v) for k, v in value.items()} or ""
    if isinstance(value, list):
        return [blank(v) for v in value] or ""
    return value


def resync_syslogng(sections):
    """What syslogng_resync() does to the stored objects: _DEFAULT rebuilt from the settings, sorted, _DEFAULT last."""
    general = sections["syslogng"]["config"][0]
    source = "{ internal(); syslog(transport(%s) port(%s) ip(127.0.0.1)); };" % (general["default_protocol"], general["default_port"])
    objects = [o for o in sections["syslogngadvanced"]["config"] if o["objectname"] != "_DEFAULT"]
    objects += [{"objecttype": "source", "objectname": "_DEFAULT", "objectparameters": base64.b64encode(source.encode()).decode()},
                {"objecttype": "destination", "objectname": "_DEFAULT",
                 "objectparameters": base64.b64encode(f'{{ file("{general["default_logdir"]}/{general["default_logfile"]}"); }};'.encode()).decode()},
                {"objecttype": "log", "objectname": "_DEFAULT", "objectparameters": base64.b64encode(b"{ source(_DEFAULT); destination(_DEFAULT); };").decode()}]
    objects.sort(key=lambda o: (o["objecttype"], o["objectname"] == "_DEFAULT", o["objectname"]))
    sections["syslogngadvanced"]["config"] = objects
    return sections


def applied(read, outcome):
    sections = resync_syslogng(blank(M.apply_writes(read["sections"], outcome["writes"])))
    return dict(read, sections=sections, hash="h1")


def refused(document=None, read=None, text=""):
    reasons = run(document, read)["refusals"]
    assert any(text in reason for reason in reasons), f"expected a refusal with {text!r}, got {reasons}"
    return reasons


# --- the plan against the live sections

def check_unmapped_refused():
    reasons = refused(desired(mapped=False), text="home_net_list.wanips: no known field in pfSense-pkg-suricata 7.0.10")
    assert len(reasons) == 1, reasons
    assert list(FIELDS["unmapped"]) == ["home_net_list.wanips"], "the unmapped list the review request names"


def check_plan():
    read = live()
    outcome = run(read=read)
    assert outcome["refusals"] == [], outcome["refusals"]
    assert set(outcome["writes"]) == PATHS, sorted(outcome["writes"])
    w = outcome["writes"]
    config0 = w["installedpackages/suricata/config/0"]
    assert config0["autoruleupdatetime"] == "04:17" and config0["autoruleupdate"] == "never_up", "apply never schedules the rule download: `start rules` does"
    assert config0["eve_log_limit_size"] == "10000" and config0["eve_log_retention"] == "24" and config0["alert_log_retention"] == "168"
    assert config0["auto_manage_sids"] == "off" and config0["enable_etopen_rules"] == "on" and config0["live_swap_updates"] == "on"
    # The package's own markers are kept, never written by the YAML.
    assert config0["suricata_config_ver"] == "7.0.10" and config0["sid_list_migration"] == "1"
    before = read["sections"]["suricata"]["config"][0]
    assert {k for k in config0 if config0[k] != before.get(k)} == {
        "autoruleupdate", "autoruleupdatetime", "alert_log_retention", "stats_log_retention", "eve_log_limit_size", "eve_log_retention", "auto_manage_sids"}, \
        sorted(k for k in config0 if config0[k] != before.get(k))
    (home,) = w["installedpackages/suricata/passlist"]["item"]
    assert home["name"] == "home_net_site" and home["localnets"] == "yes" and home["wangateips"] == "no" and home["wandnsips"] == "no"
    assert home["vips"] == home["vpnips"] == "yes" and "wanips" not in home and 1 <= int(home["uuid"]) <= 65535
    (lan,) = w["installedpackages/suricata/rule"]
    assert lan["interface"] == "lan" and lan["descr"] == "LAN" and lan["enable"] == "off", "apply never enables: `start suricata` does"
    assert lan["blockoffenders"] == "off" and lan["ips_mode"] == "ips_mode_legacy" and lan["blockoffenderskill"] == "off"
    assert lan["eve_log_ethernet"] == "no" and lan["eve_log_alerts_payload"] == "off" and lan["stats_upd_interval"] == "60"
    assert lan["intf_promisc_mode"] == "off", "the YAML over the creation default (on)"
    assert lan["flow_memcap"] == "134217728" and lan["host_os_policy"]["item"][0]["policy"] == "bsd", "creation defaults"
    assert lan["eve_log_alert_drops"] == "on" and lan["eve_log_http_extended"] == "off", "form defaults"
    assert lan["homelistname"] == "home_net_site" and lan["passlistname"] == "none" and lan["externallistname"] == "default"
    rules = YAML["interfaces"][0]["rules"]
    assert set(lan["rulesets"].split("||")) == set(rules["enabled"]) | set(rules["suricata_builtin"]["enabled"])
    assert lan["autoflowbitrules"] == "on" and lan["ips_policy_enable"] == "off"
    assert not {"drop_sid_file", "reject_sid_file", "enable_sid_file", "disable_sid_file", "modify_sid_file", "ips_policy"} & set(lan)
    general = w["installedpackages/syslogng/config/0"]
    assert general["interfaces"] == "lo0" and general["default_protocol"] == "tcp" and general["max_archives"] == "7"
    assert general["enable"] == "off", "apply never enables syslog-ng: its resync would start it"
    assert general["compress_type"] == "gz", "a key the YAML does not name stays"
    objects = w["installedpackages/syslogngadvanced/config"]
    defaults = [o for o in objects if o["objectname"] == "_DEFAULT"]
    assert defaults == read["sections"]["syslogngadvanced"]["config"], "the package's _DEFAULT objects untouched"
    mine = {(o["objecttype"], o["objectname"]): base64.b64decode(o["objectparameters"]).decode() for o in objects if o["objectname"] != "_DEFAULT"}
    for want in YAML["syslog_ng"]["objects"]:
        assert mine[(want["type"], want["name"])] == want["parameters"].strip()
    assert [step for step, _ in outcome["pending"]] == ["rules", "suricata", "syslog-ng"], outcome["pending"]


def check_every_key_entered():
    """Each mapped YAML value is in the result exactly as encode() stores it."""
    outcome = run()
    result = outcome["result"]
    config0, rule = result["installedpackages/suricata/config/0"], result["installedpackages/suricata/rule"][0]
    (home,) = [p for p in result["installedpackages/suricata/passlist"]["item"] if p["name"] == "home_net_site"]
    general = result["installedpackages/syslogng/config/0"]
    refs = {"passlist": {"home_net_site"}, "suppress": set(), "sid_lists": set()}
    targets = {"global": config0, "log_management": config0, "home_net_list": home}
    checked = 0
    for section, specs in FIELDS["fields"].items():
        values = YAML["interfaces"][0]["settings"] if section == "interface" else YAML[section]["settings"]
        for key, spec in specs.items():
            stored = M.encode(spec, values[key]["value"], refs, key, [])
            entry = rule if section == "interface" else targets[section]
            if (spec["target"], spec["key"]) in M.START_OWNED:
                continue
            assert entry.get(spec["key"]) == stored, (section, key, entry.get(spec["key"]), stored)
            checked += 1
    for key, spec in FIELDS["general"].items():
        if key != "enable":
            stored = M.encode(spec, YAML["syslog_ng"]["general"][key]["value"], refs, key, [])
            assert general.get(key) == stored, (key, general.get(key), stored)
            checked += 1
    assert checked > 100, checked


def check_idempotent():
    read = live()
    first = run(read=read)
    after = applied(read, first)
    second = run(read=after, seed=99)
    assert second["writes"] == {} and second["refusals"] == [], (list(second["writes"]), second["refusals"])
    assert [step for step, _ in second["pending"]] == ["rules", "suricata", "syslog-ng"]
    # After the start steps nothing is left.
    sections = copy.deepcopy(after["sections"])
    sections["suricata"]["rule"][0]["enable"] = "on"
    sections["syslogng"]["config"][0]["enable"] = "on"
    sections["suricata"]["config"][0]["autoruleupdate"] = "1d_up"
    started = dict(after, sections=sections, et_open_rule_files=46)
    third = run(read=started, seed=7)
    assert third["writes"] == {} and third["refusals"] == [] and third["pending"] == [], third
    assert third["lan_uuid"] == first["lan_uuid"], "the instance keeps the uuid it was created with"


def check_existing_entries_keep_their_uuid():
    read = live()
    after = applied(read, run(read=read))
    sections = copy.deepcopy(after["sections"])
    rule = sections["suricata"]["rule"][0]
    rule["uuid"], rule["eve_log_dns"], rule["custom_key"] = "4242", "on", "kept"
    sections["suricata"]["passlist"]["item"][0]["uuid"] = "777"
    outcome = run(read=dict(after, sections=sections), seed=5)
    assert list(outcome["writes"]) == ["installedpackages/suricata/rule"], list(outcome["writes"])
    (lan,) = outcome["writes"]["installedpackages/suricata/rule"]
    assert lan["uuid"] == "4242" and lan["eve_log_dns"] == "off" and lan["custom_key"] == "kept"
    assert outcome["result"]["installedpackages/suricata/passlist"]["item"][0]["uuid"] == "777"


# --- refusals

def check_refusals():
    def changed(path, value):
        document = desired()
        target = document
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        return document
    lan = ["interfaces", 0, "settings"]
    for key, value, text in (("blockoffenders", "on", "blockoffenders=on would block"), ("ips_mode", "ips_mode_inline", "ips_mode=ips_mode_inline"),
                             ("blockoffenderskill", "on", "blockoffenderskill=on"), ("block_drops_only", "on", "block_drops_only=on")):
        refused(changed(lan + [key, "value"], value), text=text)
    refused(changed(["interfaces", 0, "rules", "ips_policy_enable", "value"], "on"), text="ips_policy_enable=on")
    with_list = live()
    with_list["sections"]["suricata"]["sid_mgmt_lists"]["item"].append({"name": "drop.conf", "content": ""})
    for key in ("drop_sid_file", "reject_sid_file", "modify_sid_file"):
        refused(changed(["interfaces", 0, "sid_management", key, "value"], "drop.conf"), with_list,
                text=f"{key}=drop.conf can turn alerts into drops")
    on_box = live()
    on_box["sections"]["suricata"]["rule"] = [{"interface": "lan", "uuid": "5", "enable": "off", "modify_sid_file": "m.conf"}]
    corrected = run(read=on_box)
    assert corrected["refusals"] == [] and "modify_sid_file" not in corrected["writes"]["installedpackages/suricata/rule"][0], \
        "a modify list already on the LAN instance is removed: the YAML says none"
    refused(changed(lan + ["interface", "value"], "wan"), text="only LAN is approved")
    document = desired()
    document["interfaces"][1]["enabled"] = True
    refused(document, text="exactly one active instance")
    other = live()
    other["sections"]["suricata"]["rule"] = [{"interface": "wan", "uuid": "9", "enable": "on", "blockoffenders": "on"}]
    refused(read=other, text="an instance on 'wan' exists")
    refused(read=other, text="blockoffenders=on would block")
    for name, version in (("pfSense-pkg-suricata", "7.0.11"), ("pfSense-pkg-syslog-ng", "1.16.4")):
        read = live()
        read["packages"][name] = version
        refused(read=read, text=f"{name} is {version}")
    read = live()
    del read["packages"]["pfSense-pkg-syslog-ng"]
    refused(read=read, text="pfSense-pkg-syslog-ng is not installed")
    read = live(config_packages={"suricata": "7.0.8_13", "syslog-ng": "1.16.5"})
    refused(read=read, text="package record for suricata says 7.0.8_13")
    document = desired()
    document["global"]["settings"]["new_setting"] = {"value": "on", "label": "New"}
    refused(document, text="global.new_setting: no known field")
    document = desired()
    document["interfaces"][0]["sid_management"]["sid_state_order"] = {"value": "disable_enable", "label": "x"}
    refused(document, text="sid_management.sid_state_order: no known field")
    refused(read=live(missing_anchors=[{"src": "interfaces_edit:520", "anchor": "x"}]), text="not in the installed files")
    refused(changed(["log_management", "settings", "eve_log_limit_size", "value"], 3000), text="is not an option of the form")
    refused(changed(lan + ["max_pending_packets", "value"], 70000), text="outside what the page accepts")
    refused(changed(lan + ["homelistname", "value"], "nowhere"), text="no list named 'nowhere'")
    refused(changed(["global", "settings", "autoruleupdatetime", "value"], "4:17"), text="is not HH:MM")
    extra = live()
    extra["sections"]["syslogngadvanced"]["config"].append({"objecttype": "destination", "objectname": "d_other", "objectparameters": ""})
    refused(read=extra, text="syslog-ng object destination d_other is not in the YAML")


def check_syslog_pinned():
    """Review round 1, item 1: syslog-ng carries the EVE file to its one target and opens nothing else."""
    def general(key, value):
        document = desired()
        document["syslog_ng"]["general"][key]["value"] = value
        return document

    def objects(edit):
        document = desired()
        edit(document["syslog_ng"]["objects"])
        return document

    def parameters(name, text):
        def edit(items):
            (item,) = [o for o in items if o["name"] == name]
            item["parameters"] = text
        return edit
    assert run()["refusals"] == []
    for value in ("lan", "lan,wan", "lo0,wan", "wan"):
        refused(general("interfaces", value), text=f"syslog_ng.general.interfaces is {value!r}: syslog-ng may listen on the loopback only")
    for value in ("5515", "abc", "0", "70000", "5140 "):
        refused(general("default_port", value), text="syslog_ng.general.default_port is")
    refused(general("default_logdir", "/var/log"), text="syslog_ng.general.default_logdir is '/var/log'")
    refused(general("default_logdir", "relative"), text="syslog_ng.general.default_logdir is 'relative'")
    refused(general("default_logfile", "../x.log"), text="syslog_ng.general.default_logfile is")
    extra = {"type": "destination", "name": "d_more", "parameters": '{ file("/tmp/x"); };'}
    refused(objects(lambda items: items.append(extra)), text="syslog_ng.objects must be exactly")
    refused(objects(lambda items: items.pop()), text="syslog_ng.objects must be exactly")

    def rename(items):
        items[0]["name"] = "s_other"
    refused(objects(rename), text="syslog_ng.objects must be exactly")
    for text in ('{ syslog("192.168.0.56" transport("tcp") port(5515) time-reopen(10) log-fifo-size(10000)); };',
                 '{ syslog("192.168.0.55" transport("udp") port(5515) time-reopen(10) log-fifo-size(10000)); };',
                 '{ syslog("192.168.0.55" transport("tcp") port(5515) time-reopen(10) log-fifo-size(10000)); program("/bin/sh -c id"); };'):
        refused(objects(parameters("d_alloy_eve", text)), text="d_alloy_eve must be exactly")
    for driver in ('network("0.0.0.0" port(514))', 'syslog(ip("0.0.0.0"))', "tcp(port(514))", "udp(port(514))", "udp6(port(514))",
                   'program("/bin/sh")', 'pipe("/tmp/p")', 'unix-stream("/tmp/s")', 'NETWORK ("x")'):
        reasons = refused(objects(parameters("s_suricata_eve", "{ " + driver + "; };")), text="syslog_ng.objects source s_suricata_eve uses")
        assert any("no listener, command, pipe or other target" in r for r in reasons), reasons
        refused(objects(parameters("l_suricata_eve", "{ source(s_suricata_eve); destination(d_alloy_eve); " + driver + "; };")),
                text="syslog_ng.objects log l_suricata_eve uses")
    # The YAML's objects as they are pass: wildcard-file in the source, the one syslog() in the destination.
    assert M.syslog_target_refusals(YAML["syslog_ng"], run()["result"]["installedpackages/syslogng/config/0"]) == []
    assert any(o["parameters"].strip() == M.SYSLOG_DESTINATION[2] for o in YAML["syslog_ng"]["objects"]), \
        "the pinned destination is the YAML's (and tests/suricata-eve.py ties it to the Alloy listener)"


def check_rule_download_owned_by_start():
    """Review round 1, item 5: apply never arms the package's rule-download cron job; `start rules` does."""
    read = live()
    assert read["sections"]["suricata"]["config"][0]["autoruleupdate"] == "1d_up", "the package's default after install"
    first = run(read=read)
    assert first["writes"]["installedpackages/suricata/config/0"]["autoruleupdate"] == "never_up"
    assert first["rule_update_interval"] == "1d_up"
    (why,) = [why for step, why in first["pending"] if step == "rules"]
    assert "start rules` sets 1d_up" in why, why
    after = applied(read, first)
    downloaded = dict(after, et_open_rule_files=46)
    (why,) = [why for step, why in run(read=downloaded)["pending"] if step == "rules"]
    assert "never_up" in why, "rules on disk without the schedule: still a pending step"
    effects = " ".join(first["effects"])
    for text in ("cron section", "suricata.inc:948", "suricata.inc:951", "never_up", "filter_configure()", "syslog-ng.inc:410",
                 "rebuilt unchanged", "filter.inc:1083, 3872, 4883"):
        assert text in effects, text
    only_suricata = {k: v for k, v in first["writes"].items() if "syslogng" not in k}
    assert not any("filter_configure" in e for e in M.side_effects(only_suricata))
    only_syslog = {k: v for k, v in first["writes"].items() if "syslogng" in k}
    assert not any("cron" in e for e in M.side_effects(only_syslog))


def check_digest():
    """Review round 1, item 8: apply is approved for the plan that was read, by its digest."""
    read = live(hash="abc")
    one, two = M.plan(desired(), FIELDS, read), M.plan(desired(), FIELDS, read)
    assert one["digest"] == two["digest"] and re.fullmatch(r"[0-9a-f]{16}", one["digest"]), "the same state gives the same plan"
    other = M.plan(desired(), FIELDS, live(hash="abd"))
    assert other["digest"] != one["digest"], "another state draws another uuid: another digest"
    changed = desired()
    changed["log_management"]["settings"]["eve_log_retention"]["value"] = 168
    assert M.plan(changed, FIELDS, read)["digest"] != one["digest"]
    assert M.digest({}) is None


def check_redaction():
    """Review round 1, item 10: a rollback's diff and an error's tail never show a secret's value."""
    old = {"config": [{"etpro_code": "abc123secret", "snort_rules_file": "x", "eve_log_limit_size": "5000"}]}
    new = {"config": [{"etpro_code": "zzz999", "snort_rules_file": "y", "eve_log_limit_size": "10000"}]}
    lines = "\n".join(M.describe("suricata", old, new, redact=True))
    assert "abc123secret" not in lines and "zzz999" not in lines and "<redacted>" in lines, lines
    assert "'5000' -> '10000'" in lines
    plain = "\n".join(M.describe("suricata", old, new))
    assert "abc123secret" in plain, "the plan's own diff is not redacted (it shows only what the YAML writes)"
    text = M.redacted("Warning: oinkcode = abcdef in x; password: hunter2, api_key=>'k3y' secret=s")
    for value in ("abcdef", "hunter2", "k3y", "secret=s"):
        assert value not in text, text


def check_ssh():
    """Review round 1, item 10: `--` before the target; a failure's text is redacted."""
    calls = []

    class Done:
        returncode, stdout, stderr = 255, "", "Permission denied (password=hunter2)"
    original = M.subprocess.run
    M.subprocess.run = lambda argv, **kw: calls.append(argv) or Done()
    try:
        try:
            M.remote({"op": "read"})
            raise AssertionError("no result must fail")
        except M.Failure as error:
            assert "hunter2" not in str(error), error
    finally:
        M.subprocess.run = original
    (argv,) = calls
    assert argv[argv.index("--") + 1] == M.SSH_TARGET and argv[-2:] == ["/usr/local/bin/php", "-q"], argv
    assert "StrictHostKeyChecking=no" not in " ".join(argv)


# --- the driver against a simulated pfSense

class FakePfsense:
    """pfSense as the PHP program changes it: a copy before every write (kept here by name), the forced-off rollback."""

    def __init__(self):
        self.read = live()
        self.calls = []
        self.copies = {}

    def backup(self):
        name = f"config-20261214T0200{len(self.copies):08d}Z.xml"
        assert re.fullmatch(r"config-\d{8}T\d{12}Z\.xml", name)
        self.copies[name] = copy.deepcopy(self.read["sections"])
        return name

    def written(self, sections, **changes):
        name = self.backup()
        self.read = dict(self.read, sections=sections, hash=f"h{len(self.copies)}", backups=sorted(self.copies), **changes)
        return dict(self.read, backup=name)

    def __call__(self, payload, timeout=300):
        op = payload["op"]
        self.calls.append(op)
        assert set(payload["anchors"]) <= set(payload["files"]), "every anchor names a file on pfSense"
        if op in ("apply", "start_rules", "start_suricata", "start_syslog_ng"):
            assert payload["hash"] == self.read["hash"], "writes carry the hash of the state the plan was made from"
        if op != "read":
            assert payload["description"].startswith("suricata-pfsense.py (#588): ")
        sections = copy.deepcopy(self.read["sections"])
        if op == "apply":
            assert set(payload["writes"]) <= PATHS
            return self.written(applied(self.read, {"writes": payload["writes"]})["sections"])
        if op == "start_rules":
            assert payload["interval"] == "1d_up"
            sections["suricata"]["config"][0]["autoruleupdate"] = payload["interval"]
            return dict(self.written(sections, et_open_rule_files=46), log=["ET Open rules updated"])
        if op == "start_suricata":
            (rule,) = [r for r in sections["suricata"]["rule"] if r["uuid"] == payload["uuid"]]
            rule["enable"] = "on"
            return self.written(sections, instances=[{"uuid": rule["uuid"], "interface": "lan", "real": "igc0", "running": True}])
        if op == "start_syslog_ng":
            assert sections["syslogng"]["config"][0]["interfaces"] == "lo0"
            sections["syslogng"]["config"][0]["enable"] = "on"
            return self.written(sections, syslogng_running=True)
        if op == "rollback":
            restored = copy.deepcopy(self.copies[payload["backup"]])
            for rule in as_rules(restored):
                rule["enable"] = "off"
            if isinstance(restored.get("syslogng"), dict):
                restored["syslogng"]["config"][0]["enable"] = ""
            if isinstance(restored.get("suricata"), dict) and isinstance(restored["suricata"].get("config"), list):
                restored["suricata"]["config"][0]["autoruleupdate"] = "never_up"
            instances = [dict(i, running=False) for i in self.read["instances"]]
            return dict(self.written(restored, instances=instances, syslogng_running=False), restored_from=payload["backup"])
        return self.read


def as_rules(sections):
    suricata = sections.get("suricata")
    rules = suricata.get("rule") if isinstance(suricata, dict) else None
    return rules if isinstance(rules, list) else []


def drive(fake, *argv, approved=False, digest=None):
    out, err = io.StringIO(), io.StringIO()
    for name in (M.APPROVAL, M.PLAN_DIGEST):
        os.environ.pop(name, None)
    if approved:
        os.environ[M.APPROVAL] = "yes"
    if digest:
        os.environ[M.PLAN_DIGEST] = digest
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = M.main(list(argv))
    for name in (M.APPROVAL, M.PLAN_DIGEST):
        os.environ.pop(name, None)
    return code, out.getvalue(), err.getvalue()


def plan_digest(text):
    (found,) = re.findall(r"plan digest: ([0-9a-f]{16})", text)
    return found


def check_driver():
    original_load, original_remote = M.load, M.remote
    M.load = lambda path: desired() if Path(path) == M.DESIRED else original_load(path)
    fake = FakePfsense()
    M.remote = fake
    try:
        code, out, _ = drive(fake, "plan")
        assert code == 2 and "installedpackages/suricata/rule:" in out and "REFUSED" not in out, out
        assert "start rules:" in out and "mapping: " in out and "filter_configure()" in out and "cron section" in out, out
        digest = plan_digest(out)
        code, _, err = drive(fake, "apply", digest=digest)
        assert code == 1 and M.APPROVAL in err and fake.calls == ["read"], "unapproved: nothing more is even read"
        code, out, err = drive(fake, "start", "suricata", approved=True)
        assert code == 1 and "apply first" in err, err
        # Item 8: the approval names the plan that was read.
        for wrong in (None, "0" * 16):
            code, out, err = drive(fake, "apply", approved=True, digest=wrong)
            assert code == 1 and M.PLAN_DIGEST in err and "apply" not in fake.calls, (wrong, err)
        code, out, err = drive(fake, "apply", approved=True, digest=digest)
        assert code == 0 and "config-20261214T020000000000Z.xml" in out and "start suricata:" in out, (out, err)
        code, out, _ = drive(fake, "apply", approved=True)
        assert code == 0 and "nothing to write" in out, out
        code, out, err = drive(fake, "start", "suricata", approved=True)
        assert code == 1 and "start rules` first" in err, err
        for step in ("rules", "suricata", "syslog-ng"):
            code, out, err = drive(fake, "start", step, approved=True)
            assert code == 0 and "copy before the write: /root/suricata-pfsense/config-" in out, (step, out, err)
        assert len(fake.copies) == 4, "a copy before apply and before each start step"
        code, out, _ = drive(fake, "plan")
        assert code == 0 and "package configuration: as desired" in out and "start " not in out, out
        # Item 3: a rollback to the newest copy (taken before `start syslog-ng`: instance enabled, rules scheduled)
        # still leaves everything off.
        newest = sorted(fake.copies)[-1]
        assert as_rules(fake.copies[newest])[0]["enable"] == "on"
        code, out, err = drive(fake, "rollback", "--backup", newest, approved=True)
        assert code == 0 and f"restored from /root/suricata-pfsense/{newest}" in out and "left off" in out, (out, err)
        assert "Suricata cron jobs left: none" in out, out
        sections = fake.read["sections"]
        assert [r["enable"] for r in as_rules(sections)] == ["off"] and sections["syslogng"]["config"][0]["enable"] == ""
        assert sections["suricata"]["config"][0]["autoruleupdate"] == "never_up"
        code, out, _ = drive(fake, "plan")
        assert code == 2 and "start rules:" in out and "start suricata:" in out and "start syslog-ng:" in out, out
        # By default the oldest copy: the configuration before this program's first write.
        code, out, err = drive(fake, "rollback", approved=True)
        assert code == 0 and "restored from /root/suricata-pfsense/config-20261214T020000000000Z.xml" in out, (out, err)
        assert fake.read["sections"]["suricata"].get("rule") in (None, "", []), "the instance apply created is gone"
        code, out, err = drive(fake, "rollback", "--backup", "config-20991231T000000000000Z.xml", approved=True)
        assert code == 1 and "no copy config-20991231T000000000000Z.xml" in err, err
        M.load = original_load
        code, out, _ = drive(fake, "plan")
        assert code == 1 and "REFUSED" in out and "home_net_list.wanips" in out and "plan digest" not in out, out
        code, out, _ = drive(fake, "apply", approved=True, digest=digest)
        assert code == 1 and fake.calls.count("apply") == 1, "a refused plan is never applied"
    finally:
        M.load, M.remote = original_load, original_remote


# --- static contracts

def check_mapping():
    files = FIELDS["files"]
    found = M.anchors(FIELDS)
    assert set(found) <= set(files), set(found) - set(files)
    assert sum(len(v) for v in found.values()) > 350
    for section, specs in FIELDS["fields"].items():
        for key, spec in specs.items():
            assert re.fullmatch(r"\w+:\d+", spec["src"]) and spec["anchor"] and spec["encoding"], (section, key)
            assert spec["key"] in spec["anchor"], (section, key)
    for name, path in files.items():
        assert path.startswith("/usr/local/") or path in ("/etc/inc/filter.inc", "/etc/inc/config.lib.inc"), path
    # The lines the plan's side effects cite are anchored too, so a 7.0.10 that changed them refuses.
    for call in ("suricata_cron_log_size", "suricata_cron_rule_download", "suricata_cron_blocked_hosts", "syslogng_pf_reload",
                 "syslogng_filter_hook", "syslogng_filter_hook_type", "pf_package_hook_types", "config_reread"):
        assert call in FIELDS["calls"], call
    # Every key of the YAML is mapped or listed as unmapped.
    assert M.unmapped_keys(desired(mapped=False), FIELDS) == list(FIELDS["unmapped"])
    assert M.unmapped_keys(desired(), FIELDS) == []
    assert FIELDS["read_from"]["suricata"]["installed"] == str(YAML["package"]["version"])
    assert FIELDS["read_from"]["syslog_ng"]["installed"] == str(YAML["syslog_ng"]["package"]["version"])


PHP = (ROOT / "scripts/suricata-pfsense.php").read_text()


def php_function(name):
    start = PHP.index(f"\nfunction {name}(")
    following = [i for i in (PHP.find("\nfunction ", start + 1), PHP.find("\nif (!is_array($INPUT)", start + 1)) if i > 0]
    return PHP[start:min(following)]


def before(body, *markers):
    positions = [body.index(marker) for marker in markers]
    return positions == sorted(positions)


def check_program():
    writable = set(re.findall(r"'(installedpackages/[a-z/0-9]+)'", PHP.split("const WRITABLE")[1].split(");")[0]))
    assert writable == PATHS, writable
    sets = re.findall(r"config_set_path\(([^;]*)\);", PHP)
    assert sets == ["$path, $value",
                    "'installedpackages/suricata/config/0/autoruleupdate', $input['interval']",
                    '"installedpackages/suricata/rule/{$idx}/enable", \'on\'',
                    "'installedpackages/syslogng/config/0/enable', 'on'",
                    '"installedpackages/{$section}", $old[\'installedpackages\'][$section]',
                    '"installedpackages/suricata/rule/{$idx}/enable", \'off\'',
                    "'installedpackages/syslogng/config/0/enable', ''",
                    "'installedpackages/suricata/config/0/autoruleupdate', 'never_up'"], sets
    assert re.findall(r"config_del_path\(([^;]*)\);", PHP) == ['"installedpackages/{$section}"']
    assert "const SECTIONS = array('suricata', 'syslogng', 'syslogngadvanced');" in PHP
    for word in ("file_put_contents", "filter_configure", "/usr/local/etc/suricata", "interface_configure", "pfctl"):
        assert word not in PHP, f"the program must not {word}"
    assert PHP.count("@@INPUT@@") == 1
    assert FIELDS["calls"]["rules_update"]["command"] in PHP, "the rule download is the package's own updater"


def check_program_writes():
    """Review round 1, items 2, 4, 9: every write re-reads and compares, copies config.xml, checks IDS-only, then writes."""
    assert PHP.count("write_config(") == 1, "write_config only inside write()"
    write = php_function("sp_write")
    assert before(write, "require_ids_only();", "write_config($description);", "$WRITTEN = $backup;")
    violations = php_function("ids_violations")
    for key in ("'blockoffenders'", "'blockoffenderskill'", "'block_drops_only'", "'ips_policy_enable'", "'ips_mode_inline'",
                "'drop_sid_file'", "'reject_sid_file'", "'modify_sid_file'"):
        assert key in violations, key
    for op in ("op_apply", "op_start_rules", "op_start_suricata", "op_start_syslog_ng"):
        body = php_function(op)
        assert before(body, "packages_loaded();", "reread_unchanged($input);", "take_backup();", "config_set_path(", "sp_write($input['description'], $backup);"), op
        assert body.count("take_backup();") == 1 and len(re.findall(r"sp_write\(", body)) == 1, op
    reread = php_function("reread_unchanged")
    assert before(reread, "config_read_file(false, false);", "state_hash() !== $input['hash']")
    assert before(php_function("read_state"), "packages_loaded();", "state_hash()"), "the hash after the packages load, as in the writes"
    rollback = php_function("op_rollback")
    assert before(rollback, "config_read_file(false, false);", "suricata_stop($rule, $real);", "take_backup();",
                  "config_set_path(\"installedpackages/{$section}\"", "/enable\", 'off');", "/config/0/enable', '');",
                  "autoruleupdate', 'never_up');", "sp_write($input['description'], $backup);", "suricata_rules_up_install_cron(false);")
    assert "suricata_start(" not in rollback and "start_service" not in rollback, "a rollback never starts anything"
    # Item 1, mirrored: syslog-ng listens on lo0 only, checked before writing.
    apply = php_function("op_apply")
    assert before(apply, "syslogng_check($input['writes'])", "config_set_path(", "require_loopback_only();", "sp_write(")
    assert "!== 'lo0'" in php_function("syslogng_check") and "!== 'lo0'" in php_function("require_loopback_only")
    assert before(php_function("op_start_syslog_ng"), "require_loopback_only();", "take_backup();")
    # Item 10: the copy is exclusive and private; the start icon's sequence is skipped for a running instance; a
    # failure after a write says so.
    backup = php_function("take_backup")
    assert "fopen(BACKUP_DIR . \"/{$name}\", 'x')" in backup and "umask(0077)" in backup and "chmod(BACKUP_DIR . \"/{$name}\", 0600)" in backup
    assert "sprintf('%06d'" in backup and "const BACKUP_NAME = '/^config-\\d{8}T\\d{12}Z\\.xml$/';" in PHP
    assert "if (!$already) {\n\t\t\tsuricata_start($cfg, $real);" in php_function("op_start_suricata")
    assert "the configuration WAS written" in php_function("sp_fail") and "register_shutdown_function" in PHP
    for op in ("op_apply", "op_start_rules", "op_start_suricata", "op_start_syslog_ng", "op_rollback"):
        assert "sp_after_write(function" in php_function(op), op
    assert "RULE_UPDATE_INTERVALS" in php_function("op_start_rules")


def check_reference_and_make():
    text = REFERENCE.read_text()
    table = M.fields_table(FIELDS)
    assert table in text, "the reference's field table is generated: scripts/suricata-pfsense.py fields-table"
    for cite in ("syslog-ng.inc:298, 407, 410", "syslogng.xml:197", "filter.inc:1083, 3872, 4883", "suricata.inc:928, 945, 948, 951, 954",
                 "adds **no rule**"):
        assert cite in text, cite
    makefile = (ROOT / "Makefile").read_text()
    for target in ("suricata-pfsense-plan:", "suricata-pfsense-apply:", "suricata-pfsense-start:", "suricata-pfsense-rollback:"):
        assert target in makefile, target
    for target in ("apply", "start", "rollback"):
        body = makefile.split(f"suricata-pfsense-{target}:")[1].split("\n\n")[0]
        assert 'test "$(SURICATA_PFSENSE_APPROVED)" = yes' in body, target
    apply = makefile.split("suricata-pfsense-apply:")[1].split("\n\n")[0]
    assert 'test -n "$(SURICATA_PFSENSE_PLAN)"' in apply and 'SURICATA_PFSENSE_PLAN="$(SURICATA_PFSENSE_PLAN)"' in apply
    guide = (ROOT / "docs/guides/suricata-ids-activation.md").read_text()
    assert "make suricata-pfsense-plan" in guide and "make suricata-pfsense-rollback" in guide and "SURICATA_PFSENSE_PLAN" in guide


def main():
    checks = [check_unmapped_refused, check_plan, check_every_key_entered, check_idempotent, check_existing_entries_keep_their_uuid,
              check_refusals, check_syslog_pinned, check_rule_download_owned_by_start, check_digest, check_redaction, check_ssh,
              check_driver, check_mapping, check_program, check_program_writes, check_reference_and_make]
    for check in checks:
        check()
        print(f"ok {check.__name__}")
    print(f"suricata-pfsense: {len(checks)} checks passed")


if __name__ == "__main__":
    sys.exit(main())
