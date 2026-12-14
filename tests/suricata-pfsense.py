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
            "et_open_rule_files": 0, "syslogng_running": False, "missing_anchors": [], "backups": []}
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
    assert config0["autoruleupdatetime"] == "04:17" and config0["autoruleupdate"] == "1d_up"
    assert config0["eve_log_limit_size"] == "10000" and config0["eve_log_retention"] == "24" and config0["alert_log_retention"] == "168"
    assert config0["auto_manage_sids"] == "off" and config0["enable_etopen_rules"] == "on" and config0["live_swap_updates"] == "on"
    # The package's own markers are kept, never written by the YAML.
    assert config0["suricata_config_ver"] == "7.0.10" and config0["sid_list_migration"] == "1"
    before = read["sections"]["suricata"]["config"][0]
    assert {k for k in config0 if config0[k] != before.get(k)} == {
        "autoruleupdatetime", "alert_log_retention", "stats_log_retention", "eve_log_limit_size", "eve_log_retention", "auto_manage_sids"}, \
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
    for key in ("drop_sid_file", "reject_sid_file"):
        refused(changed(["interfaces", 0, "sid_management", key, "value"], "drop.conf"), with_list, text=f"{key}=drop.conf turns alerts into drops")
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


# --- the driver against a simulated pfSense

class FakePfsense:
    def __init__(self):
        self.read = live()
        self.calls = []

    def __call__(self, payload, timeout=300):
        op = payload["op"]
        self.calls.append(op)
        assert set(payload["anchors"]) <= set(payload["files"]), "every anchor names a file on pfSense"
        if op in ("apply", "start_suricata", "start_syslog_ng"):
            assert payload["hash"] == self.read["hash"], "writes carry the hash of the state the plan was made from"
            assert payload["description"].startswith("suricata-pfsense.py (#588): ")
        if op == "apply":
            assert set(payload["writes"]) <= PATHS
            self.read = dict(applied(self.read, {"writes": payload["writes"]}), backups=["config-20261214T020000Z.xml"])
            return dict(self.read, backup="config-20261214T020000Z.xml")
        if op == "start_rules":
            self.read = dict(self.read, et_open_rule_files=46)
            return dict(self.read, log=["ET Open rules updated"])
        if op == "start_suricata":
            sections = copy.deepcopy(self.read["sections"])
            (rule,) = [r for r in sections["suricata"]["rule"] if r["uuid"] == payload["uuid"]]
            rule["enable"] = "on"
            self.read = dict(self.read, sections=sections, hash="h2",
                             instances=[{"uuid": rule["uuid"], "interface": "lan", "real": "igc0", "running": True}])
            return self.read
        if op == "start_syslog_ng":
            sections = copy.deepcopy(self.read["sections"])
            sections["syslogng"]["config"][0]["enable"] = "on"
            self.read = dict(self.read, sections=sections, hash="h3", syslogng_running=True)
            return self.read
        if op == "rollback":
            assert payload["backup"] == "config-20261214T020000Z.xml"
            self.read = dict(live(), backups=self.read["backups"], hash="h4")
            return dict(self.read, restored_from=payload["backup"])
        return self.read


def drive(fake, *argv, approved=False):
    out, err = io.StringIO(), io.StringIO()
    os.environ.pop(M.APPROVAL, None)
    if approved:
        os.environ[M.APPROVAL] = "yes"
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = M.main(list(argv))
    os.environ.pop(M.APPROVAL, None)
    return code, out.getvalue(), err.getvalue()


def check_driver():
    original_load, original_remote = M.load, M.remote
    M.load = lambda path: desired() if Path(path) == M.DESIRED else original_load(path)
    fake = FakePfsense()
    M.remote = fake
    try:
        code, out, _ = drive(fake, "plan")
        assert code == 2 and "installedpackages/suricata/rule:" in out and "REFUSED" not in out, out
        assert "start rules:" in out and "mapping: " in out
        code, _, err = drive(fake, "apply")
        assert code == 1 and M.APPROVAL in err and fake.calls == ["read"], (err, fake.calls)
        code, out, err = drive(fake, "start", "suricata", approved=True)
        assert code == 1 and "apply first" in err, err
        code, out, err = drive(fake, "apply", approved=True)
        assert code == 0 and "config-20261214T020000Z.xml" in out and "start suricata:" in out, (out, err)
        code, out, _ = drive(fake, "apply", approved=True)
        assert code == 0 and "nothing to write" in out, out
        code, out, err = drive(fake, "start", "suricata", approved=True)
        assert code == 1 and "start rules` first" in err, err
        for step in ("rules", "suricata", "syslog-ng"):
            code, out, err = drive(fake, "start", step, approved=True)
            assert code == 0, (step, out, err)
        code, out, _ = drive(fake, "plan")
        assert code == 0 and "package configuration: as desired" in out and "start " not in out, out
        code, out, err = drive(fake, "rollback", approved=True)
        assert code == 0 and "restored from /root/suricata-pfsense/config-20261214T020000Z.xml" in out, (out, err)
        M.load = original_load
        code, out, _ = drive(fake, "plan")
        assert code == 1 and "REFUSED" in out and "home_net_list.wanips" in out, out
        code, out, _ = drive(fake, "apply", approved=True)
        assert code == 1 and fake.calls.count("apply") == 1, "a refused plan is never applied"
    finally:
        M.load, M.remote = original_load, original_remote


# --- static contracts

def check_mapping():
    files = FIELDS["files"]
    found = M.anchors(FIELDS)
    assert set(found) <= set(files), set(found) - set(files)
    assert sum(len(v) for v in found.values()) > 250
    for section, specs in FIELDS["fields"].items():
        for key, spec in specs.items():
            assert re.fullmatch(r"\w+:\d+", spec["src"]) and spec["anchor"] and spec["encoding"], (section, key)
            assert spec["key"] in spec["anchor"], (section, key)
    for path in files.values():
        assert path.startswith("/usr/local/"), path
    # Every key of the YAML is mapped or listed as unmapped.
    assert M.unmapped_keys(desired(mapped=False), FIELDS) == list(FIELDS["unmapped"])
    assert M.unmapped_keys(desired(), FIELDS) == []
    assert FIELDS["read_from"]["suricata"]["installed"] == str(YAML["package"]["version"])
    assert FIELDS["read_from"]["syslog_ng"]["installed"] == str(YAML["syslog_ng"]["package"]["version"])


def check_program():
    php = (ROOT / "scripts/suricata-pfsense.php").read_text()
    writable = set(re.findall(r"'(installedpackages/[a-z/0-9]+)'", php.split("const WRITABLE")[1].split(");")[0]))
    assert writable == PATHS, writable
    sets = re.findall(r"config_set_path\(([^;]*)\);", php)
    assert sets == ["$path, $value", '"installedpackages/suricata/rule/{$idx}/enable", \'on\'',
                    "'installedpackages/syslogng/config/0/enable', 'on'", '"installedpackages/{$section}", $old[\'installedpackages\'][$section]'], sets
    assert re.findall(r"config_del_path\(([^;]*)\);", php) == ['"installedpackages/{$section}"']
    assert "const SECTIONS = array('suricata', 'syslogng', 'syslogngadvanced');" in php
    for word in ("file_put_contents", "filter_configure", "/usr/local/etc/suricata", "interface_configure", "pfctl"):
        assert word not in php, f"the program must not {word}"
    assert php.count("@@INPUT@@") == 1 and "write_config($input['description']);" in php
    assert FIELDS["calls"]["rules_update"]["command"] in php, "the rule download is the package's own updater"


def check_reference_and_make():
    text = REFERENCE.read_text()
    table = M.fields_table(FIELDS)
    assert table in text, "the reference's field table is generated: scripts/suricata-pfsense.py fields-table"
    makefile = (ROOT / "Makefile").read_text()
    for target in ("suricata-pfsense-plan:", "suricata-pfsense-apply:", "suricata-pfsense-start:", "suricata-pfsense-rollback:"):
        assert target in makefile, target
    for target in ("apply", "start", "rollback"):
        body = makefile.split(f"suricata-pfsense-{target}:")[1].split("\n\n")[0]
        assert 'test "$(SURICATA_PFSENSE_APPROVED)" = yes' in body, target
    guide = (ROOT / "docs/guides/suricata-ids-activation.md").read_text()
    assert "make suricata-pfsense-plan" in guide and "make suricata-pfsense-rollback" in guide


def main():
    checks = [check_unmapped_refused, check_plan, check_every_key_entered, check_idempotent, check_existing_entries_keep_their_uuid,
              check_refusals, check_driver, check_mapping, check_program, check_reference_and_make]
    for check in checks:
        check()
        print(f"ok {check.__name__}")
    print(f"suricata-pfsense: {len(checks)} checks passed")


if __name__ == "__main__":
    sys.exit(main())
