#!/usr/bin/env python3
"""Network boot (#1107), offline: what the menu may start, what the server serves, and how a release is published.

- The menu: no entry starts alone, no automated installation, the default entry only reads the machine.
- iPXE's first script returns to the firmware when the server does not answer.
- The server: no DHCP anywhere in the role, HTTP serves only the named boot files, the firewall admits the LAN only, the
  catalogue's key only reads its bucket and appears in no served file.
- The publishing script, against a stub of curl and Garage: publishes once, SHA256SUMS last; refuses altered files,
  other checksums for a published release and bad names; the key is never printed.
- The mutating Make targets refuse without their approval.
Nothing here reaches a host or a network.
"""
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "tests/fixtures"))
import reaper  # noqa: E402

ROLE = ROOT / "ansible/roles/provisioning"
DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
VARS = {**DEFAULTS, "provisioning_address": "192.0.2.57", "provisioning_s3_access_key_id": "synthetic-id",
        "provisioning_s3_secret_access_key": "synthetic-secret"}


def render(name):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    return env.from_string((ROLE / "templates" / name).read_text()).render(**VARS)


def code(text):
    return "\n".join(line for line in text.splitlines() if not line.startswith("#") or line.startswith("#!"))


def test_menu():
    menu = code(render("boot.ipxe.j2"))
    assert menu.startswith("#!ipxe\n")
    (choose,) = re.findall(r"^choose .*$", menu, re.M)
    assert "--default discovery" in choose and "--timeout" not in choose, choose
    assert "proxmox-start-auto-installer" not in menu and "answer" not in menu.lower()
    labels, items = set(re.findall(r"^:(\w+)$", menu, re.M)), re.findall(r"^item (?!--gap)(\w+)", menu, re.M)
    assert items[0] == "discovery" and set(items) <= labels, (items, labels)
    (live,) = re.findall(r"^kernel \$\{live\}/vmlinuz (.*?) \|\|", menu, re.M)
    assert "fetch=${live}/filesystem.squashfs" in live and "hooks=http://192.0.2.57/discovery/hook" in live, "whole in memory, our hook"
    assert not re.search(r"\b(persistence|swap|findiso|toram|live-media)\b", live), "nothing that looks at a local disk"
    assert re.search(r"^:local\nexit 1$", menu, re.M)
    assert set(re.findall(r"goto (\w+)", menu)) <= labels
    for name in ("vmlinuz", "initrd.img", "pve.iso proxmox.iso"):
        assert f"${{catalog}}/{name}" in menu, name
    first = code(render("autoexec.ipxe.j2"))
    assert first.startswith("#!ipxe\ndhcp || goto failed\nchain") and first.rstrip().endswith("exit 1")
    assert "chain --replace --autofree http://192.0.2.57/boot.ipxe || goto failed" in first, "Leave returns to the firmware, not to the error"


def test_server():
    role = "\n".join(p.read_text() for p in sorted(ROLE.rglob("*")) if p.is_file() and p.suffix != ".pyc")
    assert not re.search(r"dnsmasq|isc-dhcp|kea|dport[^\n]*\b67\b", role), "no DHCP server here"
    firewall = code(render("firewall.nft.j2"))
    assert "policy drop" in firewall
    assert all("ip saddr 192.168.0.0/24" in line for line in firewall.splitlines() if "dport" in line)
    nginx = code(render("nginx.conf.j2"))
    (files, allowed) = re.findall(r"location ~ (\S+) \{", nginx)
    assert re.search(files, "/discovery/hook") and not re.search(files, "/discovery/other")
    assert nginx.count("limit_except GET { deny all; }") == 3 and nginx.count("limit_except POST { deny all; }") == 1
    assert "client_max_body_size 1m;" in nginx
    for path, served in (("/catalog/proxmox-ve/9.3-1/pve.iso", True), ("/catalog/proxmox-ve/9.3-1/vmlinuz", True),
                         ("/catalog/debian-live/13.8.0/filesystem.squashfs", True), ("/catalog/debian-live/13.8.0/release.json", False),
                         ("/catalog/proxmox-ve/9.3-1/answer.toml", False), ("/catalog/proxmox-ve/../x/pve.iso", False),
                         ("/catalog/proxmox-ve/9.3-1/release.json", False)):
        assert bool(re.search(allowed, path)) == served, path
    assert "location / { return 404; }" in nginx and "autoindex off" in nginx
    assert "proxy_pass http://127.0.0.1:8081;" in nginx and "proxy_max_temp_file_size 0;" in nginx
    unit = code(render("provisioning-catalog.service.j2"))
    assert "--addr 127.0.0.1:8081 --read-only" in unit and "DynamicUser=yes" in unit
    assert "synthetic-secret" in render("catalog.env.j2") and "synthetic-secret" not in unit + nginx + code(render("boot.ipxe.j2"))
    tasks = {t["name"]: t for t in yaml.safe_load((ROLE / "tasks/main.yml").read_text())}
    secret = tasks["Write the catalogue reader's settings"]
    assert secret["no_log"] is True and secret["ansible.builtin.template"]["mode"] == "0600"
    bucket = yaml.safe_load((ROOT / "services/garage/buckets.yaml").read_text())["buckets"][DEFAULTS["provisioning_s3_bucket"]]
    assert bucket["grants"]["boot-images-read"] == ["read"] and "BOOT_IMAGES_READ_" in DEFAULTS["provisioning_s3_secret_access_key"]
    assert re.fullmatch(r"[0-9a-f]{64}", DEFAULTS["provisioning_ipxe_sha256"])


# Stands for curl and Garage: signed requests only, the key on standard input, content refused when its SHA-256 differs.
# The real signature is exercised by the publication itself (Garage refuses a wrong one before anything is written).
CURL = """import hashlib, os, sys
from pathlib import Path
args, box = sys.argv[1:], Path(os.environ["STUB_BOX"])
def after(name):
    return args[args.index(name) + 1] if name in args else None
assert after("--config") == "-" and after("--aws-sigv4") == "aws:amz:garage:s3", args
assert sys.stdin.read() == 'user = "synthetic-id:synthetic-secret"\\n' and "synthetic" not in " ".join(args)
url = args[-1]
assert url.startswith("http://garage.invalid/boot-images/proxmox-ve/9.3-1/"), url
stored = box / "objects" / url.rsplit("/", 1)[1]
if after("--upload-file"):
    body = Path(after("--upload-file")).read_bytes()
    refused = (box / "refuse").exists() and (box / "refuse").read_text() == stored.name
    if refused or after("--header") != "x-amz-content-sha256: " + hashlib.sha256(body).hexdigest():
        assert "--fail" in args
        sys.exit(22)
    stored.write_bytes(body)
    with open(box / "order", "a") as order:
        order.write(stored.name + " ")
else:
    found = stored.exists()
    Path(after("--output")).write_bytes(stored.read_bytes() if found else b"")
    print(200 if found else 404, end="")
"""


def test_publish():
    files = {"vmlinuz": b"kernel", "initrd.img": b"ramdisk", "pve.iso": b"image" * 1000, "loaders/shimx64.efi": b"shim"}
    with tempfile.TemporaryDirectory() as tmp:
        box = Path(tmp)
        release, objects = box / "release", box / "objects"
        for directory in (release / "loaders", objects, box / "bin"):
            directory.mkdir(parents=True)
        (box / "curl.py").write_text(CURL)
        (box / "bin/curl").write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{box}/curl.py" "$@"\n')
        (box / "bin/curl").chmod(0o755)

        def prepare(name="9.3-1", **changed):
            for file, data in files.items():
                (release / file).write_bytes(changed.get(file, data))
            (release / "SHA256SUMS").write_text("".join(f"{hashlib.sha256((release / n).read_bytes()).hexdigest()}  {n}\n" for n in files))
            (release / "release.json").write_text(json.dumps({"source_iso": {"release": name}}))

        def publish():
            (box / "order").write_text("")
            done = subprocess.run([str(ROOT / "scripts/provisioning-publish.sh"), str(release)], capture_output=True, text=True, timeout=60,
                                  env={"PATH": f"{box}/bin:{os.environ['PATH']}", "STUB_BOX": str(box),
                                       "PROVISIONING_S3_ENDPOINT": "http://garage.invalid",
                                       "BOOT_IMAGES_ACCESS_KEY_ID": "synthetic-id", "BOOT_IMAGES_SECRET_ACCESS_KEY": "synthetic-secret"})
            assert "synthetic-secret" not in done.stdout + done.stderr
            return done, (box / "order").read_text().split()
        prepare()
        (release / "pve.iso").write_bytes(b"altered")
        assert publish()[0].returncode != 0 and not list(objects.iterdir()), "an altered local file is never sent"
        prepare(name="../x")
        assert publish()[0].returncode == 2 and not list(objects.iterdir())
        prepare()
        (box / "refuse").write_text("pve.iso")
        assert publish()[0].returncode != 0 and not (objects / "SHA256SUMS").exists(), "a stopped upload is not a published release"
        (box / "refuse").unlink()
        done, order = publish()
        assert done.returncode == 0 and order == ["vmlinuz", "initrd.img", "pve.iso", "SHA256SUMS"], done.stderr
        assert {p.name for p in objects.iterdir()} == set(order) and b"loaders" not in (objects / "SHA256SUMS").read_bytes()
        done, order = publish()
        assert done.returncode == 0 and "already published" in done.stdout and not order, done.stderr
        prepare(vmlinuz=b"another")
        done, order = publish()
        assert done.returncode == 3 and (objects / "vmlinuz").read_bytes() == b"kernel" and not order, done.stderr


def test_discovery():
    """The receiver keeps well-formed observations only, each once, never replaces one, and stops when full."""
    spec = importlib.util.spec_from_file_location("receiver", ROLE / "files/provisioning-receiver.py")
    receiver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(receiver)
    schema = json.loads((ROOT / "tools/doku_proxmox_bootstrap/src/doku_proxmox_bootstrap/schemas/hardware-observation-1.schema.json").read_text())
    assert receiver.SCHEMA == schema["properties"]["schema"]["const"]
    now = time.gmtime(0)
    with tempfile.TemporaryDirectory() as tmp:
        box = Path(tmp)
        good = json.dumps({"schema": receiver.SCHEMA, "disks": []}).encode()
        for bad in (b"", b"{", b"[]", b'{"schema": "other/1"}', b"[" * 100000):
            assert receiver.store(box, bad, now)[0] == 400, bad[:20]
        assert not list(box.iterdir())
        code_, digest = receiver.store(box, good, now)
        assert code_ == 201 and [p.name for p in box.iterdir()] == [f"19700101T000000Z-{digest}.json"]
        sys.path.insert(0, str(ROOT / "tools/doku_proxmox_bootstrap/src"))
        from doku_proxmox_bootstrap import observation
        assert observation.digest(json.loads(good)).startswith(digest), "the digest on the console is the one the controller prints"
        assert receiver.store(box, good + b" ", time.gmtime(99)) == (200, digest) and len(list(box.iterdir())) == 1
        receiver.KEEP = 1
        assert receiver.store(box, good.replace(b"[]", b"[1]"), now)[0] == 507 and len(list(box.iterdir())) == 1
    sent = (ROLE / "files/send.py").read_text()
    assert all(key in schema["required"] and f"seen.get('{key}')" in sent for key in ("storage", "network", "anomalies"))
    hook = code(render("discovery-hook.sh.j2"))
    assert not re.search(r"\b(mount|mkfs|dd|wipefs|sfdisk|sgdisk|parted|vgchange)\b", hook), "it touches no disk"
    assert "TTYPath=/dev/tty8" in hook and "show(8)" in sent, "the result has a screen no login clears"
    subprocess.run(["sh", "-n"], input=hook, text=True, check=True)
    for name in ("send.py", "provisioning-receiver.py"):
        compile((ROLE / "files" / name).read_text(), name, "exec")


def test_make_targets():
    for target, variable in (("provisioning-plan", "PROVISIONING_ALLOCATION_REVIEWED"), ("provisioning-apply", "PROVISIONING_APPLY_APPROVED"),
                             ("provisioning-configure", "PROVISIONING_CONFIGURE_APPROVED"),
                             ("provisioning-publish", "PROVISIONING_PUBLISH_APPROVED")):
        env = {k: v for k, v in os.environ.items() if not k.startswith("PROVISIONING_")}
        done = reaper.run(["make", "--no-print-directory", "-C", str(ROOT), target], capture_output=True, text=True, env=env, timeout=120)
        assert done.returncode != 0 and variable in done.stderr, (target, done.stderr[-300:])


if __name__ == "__main__":
    for test in (test_menu, test_server, test_discovery, test_publish, test_make_targets):
        test()
        print(f"ok {test.__name__}")
    print("provisioning: all checks passed")
