#!/usr/bin/env python3
"""Proxmox VE automated installation (#1107), offline: the package's own tests, the site's settings and pins, the
package's seam (no site value inside it), the recipe the PBS installer shares, the wrapper, the Make targets and the
CI step. Synthetic data only; nothing is contacted, no container is started.
"""
import contextlib
import hashlib
import importlib.util
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "tools/doku_proxmox_bootstrap"
sys.path.insert(0, str(PACKAGE / "src"))
sys.path.append(str(ROOT / "tests/fixtures"))
import scratch  # noqa: E402

scratch.install()

from doku_proxmox_bootstrap import Refused, cli, collector, hardware, iso, validation as validation_module  # noqa: E402

SETTINGS = ROOT / "services/proxmox-install/settings.yaml"
REFERENCE = ROOT / "docs/reference/external/proxmox-ve-9-3-automated-installation.md"
# What the package must never name: this site's addresses, domain, hosts, paths or secret store layout.
PBS_RECIPE_SHA256 = "9d854033375508763939674e162687c09e837800d35382e5860d8f957e5b43a0"
# A Forgejo organization or account name is a site value too: the reusable package must not depend on where its
# repository lives (operator, #1176 section 14; #1189).
SITE_VALUES = re.compile(r"192\.168\.|doku-lab\.net|\bpve-(core|compute|lab|management|rack|infra|k3s-0[1-3])\b"
                         r"|\bHomelab/|\bdoku-(automation|platform|code)\b"
                         r"|/srv/|\.local/|scripts/|services/|secrets\.py|ansible/")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def recipe(target):
    return re.search(rf"^{target}:.*?(?=^\S)", (ROOT / "Makefile").read_text() + "\nend:\n", re.M | re.S).group(0)


def package_tests():
    suite = unittest.defaultTestLoader.discover(str(PACKAGE / "tests"), top_level_dir=str(PACKAGE / "tests"))
    stream = io.StringIO()
    result = unittest.TextTestRunner(stream=stream, verbosity=1).run(suite)
    assert result.wasSuccessful() and result.testsRun >= 20, stream.getvalue()
    assert not result.skipped, f"skipped: {result.skipped}: the real openssl case runs here"
    return result.testsRun


def settings():
    """The site's settings pass the package's check, pin what the reference recorded, and declare one-disk profiles."""
    values = cli.load_settings(SETTINGS)
    reference = REFERENCE.read_text()
    assert f"{values['iso']['sha256']}  proxmox-ve_{values['iso']['release']}.iso" in reference, \
        "the ISO pin is the line of SHA256SUMS the reference records"
    assert f"proxmox-auto-install-assistant` {values['assistant']['package_version']}" in reference
    pbs = yaml.safe_load((ROOT / "services/pbs/pbs.yaml").read_text())["assistant"]
    for key in ("image", "keyring_url", "keyring_sha256", "suite", "package_version"):
        assert values["assistant"][key] == pbs[key], f"assistant.{key}: one pin for both installers"
    assert values["assistant"]["repository"] == "http://download.proxmox.com/debian/pve"
    # The single stick's loaders (#1236): Debian 13's signed packages, by their unchanging snapshot address.
    for name, package in (("shim", "shim-signed"), ("grub", "grub-efi-amd64-signed")):
        pin = values["stick"][name]
        assert f"/{package}/{package}_{pin['version']}_amd64.deb" in pin["url"], f"stick.{name}: the URL names its version"
        assert "deb13" in pin["version"], f"stick.{name}: Debian 13's package"
    # One disk each at the site: the two-disk ZFS mirror lives in the validation run's settings only (validation.
    # validation_profiles), until a machine's plan confirms a layout (#1236 comment 5322).
    assert all(p["disks"] == 1 and p["reboot_mode"] == "power-off" for p in values["deployment_profiles"].values()), \
        "a site profile on more than one disk is a decision not taken (#1236 comment 5322)"
    assert validation_module.MIRROR_PROFILE not in values["deployment_profiles"]
    assert validation_module.NVME_PROFILE not in values["deployment_profiles"]
    assert validation_module.validation_profiles(values)[validation_module.MIRROR_PROFILE]["disks"] == 2
    # Hardware profiles apart from deployment profiles (#1189; the operator, #1099 comment 5007): each host to be
    # installed has the one its NetBox device type selects; the three P340 share one, with AMT, and one deployment
    # profile, a future cluster member; pve-rack (the former pve-infra, renamed through the lifecycle's repurpose, #1104)
    # has its own, without out-of-band management, and is standalone.
    inventory = yaml.safe_load((ROOT / "services/netbox/inventory.yaml").read_text())
    type_of = {d["name"]: d["type"] for d in inventory["devices"]}
    chosen = {name: hardware.profile_of(values["hardware_profiles"], type_of[name])
              for name in ("pve-rack", "pve-k3s-01", "pve-k3s-02", "pve-k3s-03")}
    assert len({chosen[f"pve-k3s-0{i}"] for i in (1, 2, 3)}) == 1, chosen
    rack, p340 = values["hardware_profiles"][chosen["pve-rack"]], values["hardware_profiles"][chosen["pve-k3s-01"]]
    assert rack is not p340, chosen
    assert rack["management"] == "none", "AMT unavailable until discovery shows it"
    assert p340["management"] == "amt", "the first AMT-assisted candidates (#1176 section 18)"
    deployment = values["deployment_profiles"]
    assert [deployment[n]["cluster"] for n in rack["deployment_profiles"]] == ["standalone"], "pve-rack: standalone, permanently"
    assert [deployment[n]["cluster"] for n in p340["deployment_profiles"]] == ["member"], "one shared profile, a future member"
    assert deployment["validation"]["cluster"] == "standalone"
    # The VM run proves what pve-rack installs: the validation profile is rack-utility but for its words (#1189).
    same = lambda p: {k: v for k, v in p.items() if k not in ("description", "role")}  # noqa: E731
    assert same(deployment["validation"]) == same(deployment[rack["deployment_profiles"][0]]), \
        "the validation profile differs from pve-rack's: the VM run would not prove what pve-rack installs"
    # The P340 too, membership aside (the operator, #1099 comment 5545): one disk, ext4, no mirror.
    storage = lambda p: {k: v for k, v in same(p).items() if k != "cluster"}  # noqa: E731
    member = deployment[p340["deployment_profiles"][0]]
    assert member["filesystem"] == "ext4" and member["disks"] == 1 and "zfs" not in member, "the P340: one ext4 disk"
    assert storage(member) == storage(deployment["validation"]), "the VM run would not prove what the P340 installs"
    types = {t["slug"] for t in inventory["device_types"]}
    assert {t for p in values["hardware_profiles"].values() for t in p["device_types"]} <= types, "device types of the inventory"
    text = SETTINGS.read_text()
    assert not re.search(r"192\.168\.|[0-9a-f]{2}(:[0-9a-f]{2}){5}|SERIAL", text, re.I), "no host value in the settings"
    return values


def seam():
    """The package imports no site code and names no site value; its fixtures are synthetic."""
    files = [p for p in PACKAGE.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    assert files, PACKAGE
    for path in files:
        text = path.read_text()
        found = SITE_VALUES.search(text)
        assert not found, f"{path.relative_to(ROOT)}: names a site value ({found.group(0)!r})"
        if path.suffix == ".py":
            imports = re.findall(r"^\s*(?:from|import)\s+([\w.]+)", text, re.M)
            site = [i for i in imports if i.split(".")[0] in ("scripts", "tests", "doku_netbox", "doku_secrets")]
            assert not site, f"{path.relative_to(ROOT)}: imports {site}: contracts, not imports"
    fixture = json.loads((PACKAGE / "tests/fixtures/deployment-input.json").read_text())
    assert all(i["mac"].startswith("02:") for i in fixture["network"]["interfaces"]), "locally administered MACs"
    assert fixture["network"]["address"].startswith("192.0.2."), "the documentation range"
    assert all(v.startswith(("SYN", "eui.0000")) for d in fixture["disks"] for v in d["udev"].values())


def pbs_shares_the_recipe():
    """scripts/pbs-iso.py builds its container script with the package's (one recipe, not a fork)."""
    pbs = load("pbs_iso", "scripts/pbs-iso.py")
    values = yaml.safe_load((ROOT / "services/pbs/pbs.yaml").read_text())
    name = "proxmox-backup-server_4.2-1.iso"
    assert pbs.container_script(values, name) == iso.assistant_script(values["assistant"], f"/work/{name}", pbs.OUTPUT)
    # The PBS recipe as main's scripts/pbs-iso.py made it before it was shared (6e416d52e8), on fixed synthetic pins: a
    # change to the shared recipe that alters what the PBS installer runs fails here.
    synthetic = {"assistant": {"image": "docker.io/library/debian:13-slim@sha256:" + "1" * 64,
                               "keyring_url": "https://keys.example.test/k.gpg", "keyring_sha256": "2" * 64,
                               "repository": "http://repo.example.test/debian/pbs", "suite": "trixie",
                               "component": "pbs-no-subscription", "package_version": "9.9.9"}}
    recipe_text = pbs.container_script(synthetic, "proxmox-backup-server_9.9-1.iso")
    assert hashlib.sha256(recipe_text.encode()).hexdigest() == PBS_RECIPE_SHA256, "the PBS installer's recipe changed"
    source = (ROOT / "scripts/pbs-iso.py").read_text()
    assert "apt-get install" not in source and "assistant_script(" in source, "no second copy of the recipe"
    assert "inspect-iso" not in pbs.container_script(values, name), "the PBS recipe is unchanged: no read-back step"


def wrapper():
    """The wrapper's paths: the device's private directory, the shared ISO cache; a bad name and a missing ISO refused."""
    wrap = load("proxmox_install", "scripts/proxmox-install.py")
    work = Path(tempfile.mkdtemp(prefix="pi."))
    wrap.WORK = work
    (work / "syn-pve-01").mkdir()
    # The package's synthetic input, under one of the site's deployment profiles (standalone, as the input intends).
    site_input = json.loads((PACKAGE / "tests/fixtures/deployment-input.json").read_text())
    site_input["profile"] = "rack-utility"
    assert site_input["target"]["intended_cluster"] is None
    site_text = json.dumps(site_input, indent=1)
    (work / "syn-pve-01/deployment-input.json").write_text(site_text)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert wrap.main(["check-input", "syn-pve-01"]) == 0
    assert "a valid doku.deployment-input/1 for syn-pve-01" in out.getvalue()
    for argv in (["check-input", "../x"], ["check-input", "Pve_1"]):
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                wrap.main(argv)
                raise AssertionError(f"accepted {argv}")
            except SystemExit as stop:
                assert stop.code == 2
    try:
        wrap.main(["iso", "syn-pve-01"])
        raise AssertionError("accepted a missing ISO")
    except SystemExit as stop:
        assert "is missing: run again with --download" in str(stop.code)
    assert wrap.WORK == work and not (work / "iso").exists(), "nothing downloaded without --download"
    # Another device's input copied into this device's directory: refused before anything runs.
    (work / "syn-pve-09").mkdir()
    (work / "syn-pve-09/deployment-input.json").write_text(site_text)
    for command in ("check-input", "plan", "iso", "envelope"):
        try:
            wrap.main([command, "syn-pve-09"])
            raise AssertionError(f"{command} accepted another device's input")
        except SystemExit as stop:
            assert "is the input of 'syn-pve-01', not of 'syn-pve-09'" in str(stop.code), stop.code
    # The envelope stage's options reach the package as given (#1235 review 1, finding 5).
    passed, real = [], wrap.bootstrap.main
    wrap.bootstrap.main = lambda argv: passed.append(argv) or 0
    try:
        wrap.main(["envelope", "syn-pve-01", "--authorized-digest", "a" * 64, "--decision", "#1 comment 2",
                   "--candidate", "SYN-DISK-0002=", "--card", "02:00:00:00:00:02", "--authorized-envelope-digest",
                   "b" * 64])
        wrap.main(["envelope", "syn-pve-01", "--authorized-digest", "a" * 64, "--decision", "#1 comment 2"])
    finally:
        wrap.bootstrap.main = real
    head = ["envelope", "--settings", str(wrap.SETTINGS), "--input", str(work / "syn-pve-01/deployment-input.json"),
            "--workdir", str(work / "syn-pve-01"), "--authorized-digest", "a" * 64, "--decision", "#1 comment 2",
            "--valid-hours", "24"]
    assert passed == [head + ["--candidate", "SYN-DISK-0002=", "--card", "02:00:00:00:00:02",
                              "--authorized-envelope-digest", "b" * 64], head], passed
    observe(wrap, work)
    assert subprocess.run(["git", "check-ignore", "-q", ".local/proxmox-install/x/answer.toml"], cwd=ROOT).returncode == 0


def observe(wrap, work):
    """observe (#1105 review round 1, findings 8 and 9): the collector's bytes piped to `python3 -I -B -` over root SSH
    with this script's own ssh options (a fake here); the result checked and kept 0600 with the digest of the bytes
    sent, whatever the host claims; kept even with a disk it could not read (planning refuses it); never over another
    machine's observation; the identity shown as an end to compare with the label; bounded in time and size; free text
    printed without control characters; a failed run, an unchecked result and a bad host refused, nothing kept."""
    import stat
    sys.path.insert(0, str(PACKAGE / "tests"))
    import test_collector
    machine = Path(tempfile.mkdtemp(prefix="pi.m."))
    test_collector.synthetic_machine(machine)
    seen = collector.Collector(str(machine), test_collector.FakeTools()).collect(session="syn-session-0001")
    seen["collector"]["sha256"] = "0" * 64  # the host's claim: replaced by the digest of what was sent
    seen["identity"]["system"]["product"] = "SYN Box \x1b[31mred\x07"
    sent = []

    def answering(document, code=0):
        def ssh(argv, input, timeout):
            sent.append((argv, input, timeout))
            return subprocess.CompletedProcess(argv, code, json.dumps(document).encode(), b"")
        return ssh

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        wrap.observe(work / "syn-pve-02", "192.0.2.20", "syn-pve-02", run=answering(seen))
    argv, script, timeout = sent[0]
    assert argv == ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ForwardAgent=no",
                    "-o", "ClearAllForwardings=yes", "-o", "ConnectTimeout=8", "root@192.0.2.20",
                    "python3", "-I", "-B", "-"], argv
    assert script == Path(collector.__file__).read_bytes() and timeout == collector.DEADLINE + 120
    kept = work / "syn-pve-02/observation.json"
    assert stat.S_IMODE(kept.stat().st_mode) == 0o600
    assert json.loads(kept.read_text())["collector"]["sha256"] == hashlib.sha256(script).hexdigest()
    printed = out.getvalue()
    assert "system serial …0001, UUID …0000000000ab: not proven to be syn-pve-02: compare with the label" in printed, printed
    assert "SYN-SYS-0001" not in printed and "\x1b" not in printed and "\x07" not in printed and "SYN Box ?[31mred?" in printed
    with contextlib.redirect_stdout(out):
        assert wrap.main(["check-observation", "syn-pve-02"]) == 0
    assert "nvme0n1: nvme" in out.getvalue()
    # The same machine again: replaced. Another machine (or one without an identity) at the same name: refused.
    with contextlib.redirect_stdout(io.StringIO()):
        wrap.observe(work / "syn-pve-02", "192.0.2.20", "syn-pve-02", run=answering(seen))
    other = json.loads(json.dumps(seen))
    other["identity"]["system"]["serial"] = "SYN-SYS-0002"
    nameless = json.loads(json.dumps(seen))
    nameless["identity"]["system"]["serial"] = nameless["identity"]["system"]["uuid"] = None
    for document in (other, nameless):
        before = kept.read_bytes()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                wrap.observe(work / "syn-pve-02", "192.0.2.99", "syn-pve-02", run=answering(document))
            raise AssertionError("overwrote another machine's observation")
        except SystemExit as stop:
            assert f"{kept} is the observation of a machine with another (or no) system serial" in str(stop.code), stop
        assert kept.read_bytes() == before
    # A disk that could not be read: kept and reported, refused only for planning (check-observation exits 1).
    failed = json.loads(json.dumps(seen))
    failed["storage"][0]["signatures"], failed["storage"][0]["signatures_status"] = None, "failed"
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        wrap.observe(work / "syn-pve-04", "192.0.2.40", "syn-pve-04", run=answering(failed))
    assert (work / "syn-pve-04/observation.json").exists() and "usable for planning: NO" in out.getvalue()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        assert wrap.main(["check-observation", "syn-pve-04"]) == 1
    # Round 2, N3: the identity ends and remote stderr are cleaned before they are printed.
    hostile = json.loads(json.dumps(seen))
    hostile["identity"]["system"]["serial"] = "SYN-SYS-05\x1b[2J"
    hostile["identity"]["system"]["uuid"] = None
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        wrap.observe(work / "syn-pve-05", "192.0.2.50", "syn-pve-05", run=answering(hostile))
    assert "system serial …?[2J, UUID NOT READ: not proven" in out.getvalue() and "\x1b" not in out.getvalue(), out.getvalue()
    try:
        wrap.observe(work / "syn-pve-06", "192.0.2.60", "syn-pve-06",
                     run=lambda a, input, timeout: subprocess.CompletedProcess(a, 1, b"", b"bad\x1b[2J\nforged line"))
        raise AssertionError("accepted")
    except SystemExit as stop:
        assert "bad?[2J?forged line" in str(stop.code) and "\x1b" not in str(stop.code), stop.code
    broken = dict(seen, schema="doku.hardware-observation/0")

    def late(argv, input, timeout):
        raise subprocess.TimeoutExpired(argv, timeout)

    for run, words in ((answering({}, 255), "exit 255"), (answering(broken), "observation refused"),
                       (answering([1, 2]), "not an observation"), (late, "did not finish"),
                       (lambda a, input, timeout: subprocess.CompletedProcess(a, 0, b"x" * (wrap.MAX_OUTPUT + 1), b""),
                        "more than")):
        try:
            wrap.observe(work / "syn-pve-03", "192.0.2.30", "syn-pve-03", run=run)
            raise AssertionError("accepted")
        except (SystemExit, Refused) as stop:
            assert words in str(stop), stop
    assert not (work / "syn-pve-03").exists(), "nothing kept from a refused observation"
    for argv in (["observe", "syn-pve-03"], ["observe", "syn-pve-03", "--host", "x;rm"], ["observe", "syn-pve-03", "--host", "-oProxy=x"]):
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                wrap.main(argv)
                raise AssertionError(f"accepted {argv}")
            except SystemExit as stop:
                assert stop.code == 2, argv
    # The real bound: the kernel stops a child writing past MAX_OUTPUT; a slow one is killed at the timeout.
    saved = wrap.MAX_OUTPUT
    wrap.MAX_OUTPUT = 4096
    try:
        big = wrap.bounded_run(["sh", "-c", "head -c 100000 /dev/zero"], b"", 30)
        assert big.returncode != 0 and len(big.stdout) <= 4096, (big.returncode, len(big.stdout))
    finally:
        wrap.MAX_OUTPUT = saved
    try:
        wrap.bounded_run(["sleep", "5"], b"", 0.3)
        raise AssertionError("not killed")
    except subprocess.TimeoutExpired:
        pass


def make_and_ci():
    check = recipe("proxmox-install-check")
    assert "tests/proxmox-install.py" in check
    for stage in ("plan", "iso"):
        body = recipe(f"proxmox-install-{stage}")
        assert f"scripts/proxmox-install.py {stage}" in body and "PROXMOX_DEVICE" in body, body
        assert "secrets.py" not in body, "the caller injects the password (scripts/secrets.py run <path> -- make …)"
    assert "--download" in recipe("proxmox-install-iso") or "PROXMOX_ISO_DOWNLOAD" in recipe("proxmox-install-iso")
    assert '--authorized-digest "$(PROXMOX_PLAN_DIGEST)"' in recipe("proxmox-install-iso")
    assert 'test -n "$(PROXMOX_PLAN_DIGEST)"' in recipe("proxmox-install-iso"), "no ISO without the authorized digest"
    # The envelope (#1235 review 1, finding 5): behind the plan's gate, its own digest through an approval variable.
    body = recipe("proxmox-install-envelope")
    for words in ('envelope "$(PROXMOX_DEVICE)"', '--authorized-digest "$(PROXMOX_PLAN_DIGEST)"',
                  'test -n "$(PROXMOX_PLAN_DIGEST)"', 'test -n "$(PROXMOX_DECISION)"',
                  '--authorized-envelope-digest "$(PROXMOX_ENVELOPE_DIGEST)"'):
        assert words in body, words
    assert "secrets.py" not in body, "the caller injects the password"
    body = recipe("proxmox-install-observe")
    assert 'observe "$(PROXMOX_DEVICE)" --host "$(PROXMOX_HOST)"' in body, body
    assert 'check-observation "$(PROXMOX_DEVICE)"' in recipe("proxmox-install-check-observation")
    workflow = (ROOT / ".forgejo/workflows/validate.yml").read_text()
    assert "make proxmox-install-check" in workflow
    guide = (ROOT / "docs/guides/proxmox-ve-automated-installation.md").read_text()
    for words in ("What the installer checks", "what this tooling adds", "disposal", "#1107 step 3", "## Discovery",
                  "--no-act", "stock live system"):
        assert words in guide, words


# The operator procedures (#1191) are public: no private hardware identifier in them. A MAC only in the locally
# administered or the documentation range (RFC 7042, 00:00:5E:00:53:xx), a UUID only of the zero prefix the synthetic
# fixtures use, a serial-shaped value (a word after "serial" with a digit in it) only with the synthetic prefix.
MAC = re.compile(r"(?<![0-9A-Fa-f:-])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:-])")
UUID = re.compile(r"\b[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\b")
SERIAL_VALUE = re.compile(r"serial(?:\s+number)?s?\s*[:=]?\s*`?((?=[A-Za-z0-9-]*\d)[A-Za-z0-9][A-Za-z0-9-]{5,})", re.I)


def identifiers(text):
    """The private hardware identifiers a public page holds (empty: none)."""
    found = [m for m in MAC.findall(text) if not m.lower().replace("-", ":").startswith(("02:", "00:00:5e:00:53:"))]
    found += [u for u in UUID.findall(text) if not u.startswith("00000000-0000-")]
    found += [v for v in SERIAL_VALUE.findall(text) if not v.upper().startswith("SYN")]
    return found


def operator_guides():
    guides = sorted((ROOT / "docs/guides").glob("operator-*.md"))
    assert {g.name for g in guides} >= {"operator-procedure-p340-amt.md", "operator-procedure-pve-rack.md",
                                        "operator-media-preparation-mac.md"}, guides
    for guide in guides:
        found = identifiers(guide.read_text())
        assert not found, f"{guide.relative_to(ROOT)}: a private hardware identifier ({found[0]!r}): keep it in NetBox"
    # The check sees each shape, and lets the documentation values and the words through.
    for bad in ("the card 3c:52:82:1a:2b:3c", "AC-DE-48-00-11-22", "UUID 4c4c4544-0042-3510-8051-b4c04f4d3332",
                "serial number PC1A2B3C", "Serial: `S4EVNX0R123456`", "serials 2X1234567"):
        assert identifiers(bad), bad
    for fine in ("02:00:00:00:00:01", "00:00:5E:00:53:01", "00000000-0000-4000-8000-000000000001",
                 "serial number SYN-SYS-0001", "the serial number the lead shows you", "Serial-over-LAN",
                 "serial numbers and MAC addresses", "ports 623 and 16992"):
        assert not identifiers(fine), fine


def main():
    count = package_tests()
    settings()
    seam()
    pbs_shares_the_recipe()
    wrapper()
    make_and_ci()
    operator_guides()
    try:
        cli.check_settings({"iso": {}})
        raise AssertionError("accepted empty settings")
    except Refused:
        pass
    print(f"PASS: Proxmox VE installer generator and discovery (#1107 steps 1-2, #1105): the package's {count} tests, "
          "the site's pins and profiles, the seam (no site value in the package), one assistant recipe with PBS, the "
          "wrapper's paths, observation and refusals, the Make targets and the CI step, no hardware identifier in "
          "the operator procedures")


if __name__ == "__main__":
    main()
