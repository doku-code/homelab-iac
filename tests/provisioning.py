#!/usr/bin/env python3
"""Network boot (#1107), offline: what the menu may start, what the server serves, and how a release is published.

- The menu: no entry starts alone, the default entry only reads the machine; the automated installation's entry only
  when the answer service names the booting card, never the default (#1237).
- iPXE's first script returns to the firmware when the server does not answer.
- The server: no DHCP anywhere in the role, HTTP serves only the named boot files, the firewall admits the LAN only, the
  catalogue's key only reads its bucket and appears in no served file.
- The publishing script, against a stub of curl and Garage: publishes once, SHA256SUMS last; refuses altered files,
  other checksums for a published release and bad names; the key is never printed.
- The answer service (#1237), its functions called directly (no port opened): the answer released once, to the plan's
  machine, while its authorization is open; every refusal the same text; the notice kept once, from the same machine;
  the menu's fragment; nothing of the answer or an identifier in full in its journal; a bundle that carries a plain
  password or outlives four hours refused.
- The mutating Make targets refuse without their approval.
Nothing here reaches a host or a network.
"""
import contextlib
import datetime
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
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
PIN = ":".join(["AB"] * 32)
VARS = {**DEFAULTS, "provisioning_address": "192.0.2.57", "provisioning_s3_access_key_id": "synthetic-id",
        "provisioning_s3_secret_access_key": "synthetic-secret", "provisioning_answer_fingerprint": PIN,
        "provisioning_sandbox_key": "ssh-ed25519 AAAAsynthetic lead"}


def render(name, **more):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    return env.from_string((ROLE / "templates" / name).read_text()).render(**{**VARS, **more})


def code(text):
    return "\n".join(line for line in text.splitlines() if not line.startswith("#") or line.startswith("#!"))


def test_menu():
    menu = code(render("boot.ipxe.j2"))
    assert menu.startswith("#!ipxe\n")
    (choose,) = re.findall(r"^choose .*$", menu, re.M)
    assert "--default discovery" in choose and "--timeout" not in choose, choose
    # The automated installation: only in its own section, its item only while the service named this card.
    sections = dict(re.findall(r"^:(\w+)\n(.*?)(?=^:|\Z)", menu, re.M | re.S))
    assert [s for s, body in sections.items() if "doku.install=1" in body] == ["authorized"]
    assert "set install doku.install=1 i915.modeset=0\n" in sections["authorized"], "the firmware's display reaches the installer"
    assert menu.count("i915.modeset=0\n") == 1, "discovery keeps its own display"
    assert menu.count("doku.install") == 1 and "answer" not in menu.lower() and "proxmox-start-auto-installer" not in menu
    assert sections["authorized"].rstrip().endswith("goto live") and "clear install" in sections["discovery"], "discovery never installs"
    assert "initramfs_options=size=" in re.search(r"^set params (.*)$", menu, re.M)[1], "the image fits in memory"
    assert "${catalog}" not in sections["authorized"] and "pve.iso" not in sections["authorized"], "Linux fetches it, not the firmware"
    assert "clear authorized\nchain --autofree http://192.0.2.57/authorized/${netX/mac:hexraw}.ipxe || clear authorized" in menu
    (entry,) = [line for line in menu.splitlines() if re.search(r"item authorized\b", line)]
    assert entry.startswith("isset ${authorized} && item authorized Install Proxmox VE as authorized"), entry
    labels, items = set(re.findall(r"^:(\w+)$", menu, re.M)), re.findall(r"^(?:isset \S+ && )?item (?!--gap)(\w+)", menu, re.M)
    assert items[0] == "discovery" and items[-1] == "authorized" and set(items) <= labels, (items, labels)
    (live,) = re.findall(r"^kernel \$\{live\}/vmlinuz (.*?) \|\|", menu, re.M)
    assert "fetch=${live}/filesystem.squashfs" in live and "hooks=http://192.0.2.57/discovery/hook" in live, "whole in memory, our hook"
    assert " ${install} " in f" {live} ", "the menu's choice reaches the live system"
    assert not re.search(r"\b(persistence|swap|findiso|toram|live-media)\b", live), "nothing that looks at a local disk"
    assert re.search(r"^:local\nexit 1$", menu, re.M)
    assert set(re.findall(r"goto (\w+)", menu)) <= labels
    for name in ("vmlinuz", "initrd.img", "pve.iso proxmox.iso"):
        assert f"${{catalog}}/{name}" in menu, name
    first = code(render("autoexec.ipxe.j2"))
    assert first.startswith("#!ipxe\ndhcp || goto failed\nchain") and first.rstrip().endswith("exit 1")
    assert "chain --replace --autofree http://192.0.2.57/boot.ipxe || goto failed" in first, "Leave returns to the firmware, not to the error"


def run_install(script):
    """The script with every command that fetches or starts something replaced: what it starts, and what stops it."""
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        for name in ("bin", "release", "apt"):
            (base / name).mkdir()
        stubs = {"wget": 'for last; do :; done; cp "$RELEASE/${last##*/}" .', "apt-get": "exit ${APT:-0}", "sed": "", "chvt": "", "sleep": "",
                 "cpio": "cat >/dev/null; echo archive", "kexec": 'echo "$*" >> "$LOG"',
                 "python3": 'echo "clear $*" >> "$LOG"; exit ${CLEAR:-0}'}
        for name, body in stubs.items():
            (base / "bin" / name).write_text(f"#!/bin/sh\n{body}\n")
            (base / "bin" / name).chmod(0o755)
        files = {name: f"{name} content".encode() for name in ("vmlinuz", "initrd.img", "pve.iso")}
        sums = {name: f"{hashlib.sha256(data).hexdigest()}  {name}\n" for name, data in files.items()}

        def attempt(change=(), listed=tuple(files), apt="0", clear="0"):
            for name, data in {**files, **dict(change)}.items():
                (base / "release" / name).write_bytes(data)
            (base / "release/SHA256SUMS").write_text("".join(sums[name] for name in listed))
            (base / "log").write_text("")
            shutil.rmtree(base / "shm", ignore_errors=True)
            local = script.replace("/dev/shm/installer", str(base / "shm")).replace("/run/doku-discovery", str(base / "apt"))
            done = subprocess.run(["sh", "-c", local], capture_output=True, text=True, timeout=20, env={
                "PATH": f"{base / 'bin'}:/usr/bin:/bin", "RELEASE": str(base / "release"), "LOG": str(base / "log"), "APT": apt,
                "CLEAR": clear})
            return done, (base / "log").read_text()

        done, started = attempt()
        steps = started.splitlines()
        assert steps[0].startswith("-s -l vmlinuz --initrd=initrd.img") and steps[-1] == "-e", (done, started)
        assert steps[1] == f"clear -I -B {base / 'apt'}/clear.py 192.0.2.57 {PIN}", "loaded, then cleared, then started"
        for case in ({"change": {"pve.iso": b"damaged"}}, {"listed": ("vmlinuz", "initrd.img")}, {"apt": "1"}):
            done, started = attempt(**case)
            assert done.returncode == 1 and started == "" and "NOT INSTALLED" in done.stdout, (case, done, started)
        # A refused or interrupted clearing never starts the installer; only a stop after a write says so.
        for clear, said in (("1", "Nothing was written to a disk"), ("2", "Nothing was written to a disk"),
                            ("3", "stopped part way")):
            done, started = attempt(clear=clear)
            assert done.returncode == 1 and started.splitlines()[-1].startswith("clear ") and said in done.stdout, (clear, done)


def test_install():
    """The live system's installation mode: only with the menu's parameter, whole and checked files, no disk named, no loop."""
    hook = render("discovery-hook.sh.j2")
    start = hook.index("if grep -qw doku.install=1 /proc/cmdline; then")
    block, rest = hook[start:hook.index("\nfi\n", start)], hook[:start]
    assert "kexec" not in rest and "unit=doku-discovery\n" in rest and "unit=doku-install" in block, "discovery stays the default"
    assert hook.rstrip().endswith('systemctl start --no-block "$unit.service"')
    script = block.split("<<'INSTALL'\n")[1].split("\nINSTALL\n")[0]
    subprocess.run(["sh", "-n"], input=script, text=True, check=True)
    assert f"/catalog/proxmox-ve-http/{'ab' * 8}/9.3-1\n" in script, "the release pinned to this VM's certificate"
    assert " i915.modeset=0 splash=silent proxmox-start-auto-installer" in script
    order = [script.index(step) for step in ("wget", "sha256sum -c", "cpio -o", "kexec -s -l", "kexec -e")]
    assert order == sorted(order), "fetched, checked, assembled, loaded, started"
    assert all("|| fail" in line for line in script.splitlines() if re.search(r"wget|sha256sum|cpio -o|kexec -s|mount", line)), "a failed step stops"
    assert "proxmox-start-auto-installer" in script and DEFAULTS["provisioning_installer_parameters"] in script
    run_install(script)
    assert not re.search(r"/dev/(?!null|shm/installer)|mkfs|wipefs|\bdd\b|sgdisk|reboot", script), "no disk, no restart"


def test_sandbox():
    card = "00:00:5e:00:53:af"
    assert DEFAULTS["provisioning_sandbox_card"] == "", "no test machine unless a private file names one"
    for name in ("boot.ipxe.j2", "discovery-hook.sh.j2"):
        assert not re.search(r"choose --timeout|openssh|authorized_keys|iseq", code(render(name))), name
    menu = code(render("boot.ipxe.j2", provisioning_sandbox_card=card))
    other, person = menu.split(":person\n")
    assert other.index("|| goto person") < other.index("choose --timeout") and menu.count("choose --timeout") == 1, "the card first"
    assert f"iseq ${{netX/mac}} {card} &&" in code(render("boot.ipxe.j2", provisioning_sandbox_card=card.upper())), "iPXE prints lower case"
    assert "Test machine" in menu and "Test machine" not in code(render("boot.ipxe.j2"))
    assert f"iseq ${{netX/mac}} {card} || goto person\n" in other, "only that card"
    assert "isset ${authorized} && set first authorized || set first discovery\nchoose --timeout 15000 --default ${first}" in other
    assert "choose --timeout" not in person and person.lstrip().startswith("choose --default discovery")
    hook = render("discovery-hook.sh.j2", provisioning_sandbox_card=card)
    subprocess.run(["sh", "-n"], input=hook, text=True, check=True)
    guarded = hook[hook.index(f"if grep -qix '{card}' /sys/class/net/*/address; then"):hook.index("\nfi\n")]
    assert "\nBefore=doku-install.service\n" in guarded, "one package installation at a time"
    for line in ("ssh-ed25519 AAAAsynthetic lead", "PasswordAuthentication no", "KbdInteractiveAuthentication no", "PermitRootLogin prohibit-password",
                 "AllowUsers root"):
        assert -1 < guarded.find(line) < guarded.index("install openssh-server"), line
    assert -1 < guarded.find("sed -i '/file:/d' /etc/apt/sources.list") < guarded.index("systemctl start --no-block doku-sandbox-ssh")
    assert "ssh" not in hook.replace(guarded, "").lower().replace("# the test machine only: root over ssh", "")


def test_server():
    role = "\n".join(p.read_text() for p in sorted(ROLE.rglob("*")) if p.is_file() and p.suffix != ".pyc")
    assert not re.search(r"dnsmasq|isc-dhcp|kea|dport[^\n]*\b67\b", role), "no DHCP server here"
    firewall = code(render("firewall.nft.j2"))
    assert "policy drop" in firewall
    assert all("ip saddr 192.168.0.0/24" in line for line in firewall.splitlines() if "dport" in line)
    assert "tcp dport { 22, 80, 443 } accept" in firewall
    nginx = code(render("nginx.conf.j2"))
    assert all(re.fullmatch(r'\s*location ~ "[^"]+" \{.*', line) for line in nginx.splitlines() if "location ~" in line), \
        "an unquoted brace ends nginx's regular expression"
    (files, fragment, allowed, notice) = re.findall(r'location ~ "([^"]+)" \{', nginx)
    assert re.search(files, "/discovery/hook") and not re.search(files, "/discovery/other")
    assert re.search(fragment, "/authorized/0000005e0053.ipxe") and not re.search(fragment, "/authorized/00:00.ipxe")
    assert re.search(notice, "/installed/" + "0" * 32) and not re.search(notice, "/installed/" + "0" * 31)
    assert re.search(files, "/discovery/clear.py") and not re.search(files, "/discovery/clear.pyc")
    assert nginx.count("limit_except GET { deny all; }") == 4 and nginx.count("limit_except POST { deny all; }") == 4
    plain, tls = nginx.split("listen 443 ssl", 1)
    assert "/answer" not in plain and "/installed/" not in plain and "/authorized/" not in tls, "the answer over HTTPS only"
    assert "location = /clear {" in tls and "/clear {" not in plain, "the disks to clear over HTTPS only, pinned like the answer"
    assert "access_log off;" in tls and "ssl_certificate_key /etc/provisioning-answer/key.pem;" in tls
    assert "client_max_body_size 1m;" in nginx
    for path, served in (("/catalog/proxmox-ve/9.3-1/pve.iso", True), ("/catalog/proxmox-ve/9.3-1/vmlinuz", True),
                         ("/catalog/debian-live/13.8.0/filesystem.squashfs", True), ("/catalog/debian-live/13.8.0/release.json", False),
                         ("/catalog/proxmox-ve/9.3-1/answer.toml", False), ("/catalog/proxmox-ve/../x/pve.iso", False),
                         ("/catalog/proxmox-ve/9.3-1/release.json", False),
                         (f"/catalog/proxmox-ve-http/{'ab' * 8}/9.3-1/pve.iso", True),
                         ("/catalog/proxmox-ve-http/xyz/9.3-1/pve.iso", False)):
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
    answer_unit = code(render("provisioning-answer.service.j2"))
    assert "DynamicUser=yes" in answer_unit and "serve 8083 " in answer_unit and "StateDirectory=provisioning-answer" in answer_unit
    wrapper = (ROLE / "files/provisioning-authorization").read_text()
    subprocess.run(["sh", "-n"], input=wrapper, text=True, check=True)
    assert "-p User=provisioning-answer -p StateDirectory=provisioning-answer" in wrapper
    key = tasks["Make the answer service's key and certificate"]["ansible.builtin.command"]
    assert "subjectAltName=IP:{{ provisioning_address }}" in key["cmd"] and key["creates"].endswith("/key.pem")
    assert tasks["Keep the key to root"]["ansible.builtin.file"]["mode"] == "0600"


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
assert url.startswith(os.environ["STUB_PREFIX"]), url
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
            (release / "release.json").write_text(json.dumps({"source_iso": {"release": name}, **fetch}))

        fetch = {}

        def publish(prefix="http://garage.invalid/boot-images/proxmox-ve/9.3-1/"):
            (box / "order").write_text("")
            done = subprocess.run([str(ROOT / "scripts/provisioning-publish.sh"), str(release)], capture_output=True, text=True, timeout=60,
                                  env={"PATH": f"{box}/bin:{os.environ['PATH']}", "STUB_BOX": str(box), "STUB_PREFIX": prefix,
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
        # The network installation's release: under its certificate pin, so another certificate is another path.
        for stored in objects.iterdir():
            stored.unlink()
        fetch = {"fetch": {"mode": "http", "url": "https://192.0.2.57/answer", "cert_fingerprint": PIN}}
        prepare()
        done, order = publish(f"http://garage.invalid/boot-images/proxmox-ve-http/{'ab' * 8}/9.3-1/")
        assert done.returncode == 0 and order == ["vmlinuz", "initrd.img", "pve.iso", "SHA256SUMS"], done.stderr
        fetch = {"fetch": {"mode": "http", "cert_fingerprint": "AB:CD"}}
        prepare()
        assert publish()[0].returncode == 2, "a network release without a whole pin is not published"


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
    for name in ("send.py", "provisioning-receiver.py", "provisioning-answer.py"):
        compile((ROLE / "files" / name).read_text(), name, "exec")


def service():
    spec = importlib.util.spec_from_file_location("provisioning_answer", ROLE / "files/provisioning-answer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CARD, OTHER_CARD, USB_CARD = "00:00:5e:00:53:01", "00:00:5e:00:53:02", "00:00:5e:00:53:03"
ANSWER_TEXT = """[global]
keyboard = "en-us"
root-password-hashed = "$6$throwaway$xyz"

[post-installation-webhook]
url = "https://192.0.2.57/installed/{id}"
cert-fingerprint = "{pin}"
"""


DISK_TO_CLEAR = {"property": "ID_SERIAL", "value": "SYN_SATA_1000_SYN-DISK-0002", "size_bytes": 1000204886016}


def bundle(now, record_id="1" * 32, minutes=60, text=None, clear=(), **match):
    text = (text or ANSWER_TEXT).format(id=record_id, pin=PIN)
    stamp = lambda moment: moment.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    return {"answer": text, "authorization": {
        "schema": "doku.network-authorization/1", "id": record_id, "device": "syn-pve-01",
        "match": {"macs": [CARD, OTHER_CARD], **match}, "iso": {"release": "9.3", "isorelease": "1"},
        "plan_digest": "d" * 64, "answer_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "created": stamp(now), "expires": stamp(now + datetime.timedelta(minutes=minutes)), "clear": list(clear)}}


def request(macs=(CARD, OTHER_CARD, USB_CARD), serial="SYN-SYS-0001", release="9.3", nested=True):
    """What the official installer posts (pve-installer's AnswerFetchData): its sysinfo, nested or flattened."""
    sysinfo = {"product": {"product": "pve"}, "iso": {"release": release, "isorelease": "1"},
               "dmi": {"system": {"serial": serial, "uuid": "00000000-0000-4000-8000-0000000000ab"}},
               "network_interfaces": [{"link": f"eth{i}", "mac": m.upper()} for i, m in enumerate(macs)]}
    return json.dumps({"schema": {"major": 1}, "sysinfo": sysinfo} if nested else sysinfo).encode()


def notice(macs=(CARD, OTHER_CARD), form="-"):
    """What proxmox-post-hook of the pinned 9.3-1 ISO posts: kebab-case keys (form "_" is the wrong one)."""
    key = lambda name: name.replace("_", form)  # noqa: E731
    return json.dumps({"fqdn": "syn-pve-01.example.test", key("machine_id"): "0" * 32,
                       "dmi": {"system": {"serial": "SYN-SYS-0001"}},
                       key("network_interfaces"): [{"mac": m, key("is_management"): m == CARD, key("udev_properties"): {}}
                                                   for m in macs],
                       key("ssh_public_host_keys"): {"ed25519": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAISYNTHETIC root@syn"}}).encode()


def test_answer_service():
    svc, now = service(), datetime.datetime(2027, 1, 1, 12, 0, tzinfo=datetime.timezone.utc)
    journal = io.StringIO()
    with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(journal):
        state = Path(tmp)
        refused = (403, "text/plain", svc.REFUSED)
        assert svc.answer(state, request(), now) == refused, "no authorization"
        assert svc.menu(state, CARD.replace(":", ""), now) == b"#!ipxe\n", "the menu as before"
        print(svc.admin_open(state, bundle(now), now), file=sys.stderr)
        assert svc.menu(state, CARD.replace(":", ""), now) == b"#!ipxe\nset authorized syn-pve-01\n"
        assert svc.menu(state, "0000005e0099", now) == b"#!ipxe\n", "another machine's card"
        assert svc.menu(state, CARD.replace(":", ""), now + datetime.timedelta(hours=2)) == b"#!ipxe\n", "expired"
        for other in (request(macs=(CARD, USB_CARD)), request(release="9.2"), b"[]", b"{"):
            assert svc.answer(state, other, now) == refused, other[:60]
        assert svc.answer(state, request(), now + datetime.timedelta(minutes=61)) == refused, "expired"
        with contextlib.suppress(SystemExit):
            svc.admin_open(state, bundle(now, "2" * 32), now)
            raise AssertionError("a second open authorization for the same machine")
        assert svc.installed(state, "1" * 32, notice(), now)[0] == 403, "no notice before the answer"
        code_, kind, text = svc.answer(state, request(nested=False), now)
        assert (code_, kind) == (200, "application/toml") and text == bundle(now)["answer"].encode()
        record = json.loads((state / "authorizations" / f"{'1' * 32}.json").read_text())
        assert record["state"] == "used" and not list((state / "answers").iterdir()), "used, the answer gone"
        assert svc.answer(state, request(), now) == refused, "a second request"
        assert svc.menu(state, CARD.replace(":", ""), now) == b"#!ipxe\n", "used: the entry goes"
        assert svc.installed(state, "1" * 32, notice(macs=(USB_CARD,)), now)[0] == 403, "another machine's notice"
        assert svc.installed(state, "1" * 32, notice(form="_"), now)[0] == 403, "the notice in the answer request's form"
        assert svc.answer(state, request().replace(b"network_interfaces", b"network-interfaces"), now) == refused
        assert svc.installed(state, "1" * 32, notice(), now) == (200, b"recorded\n")
        assert svc.installed(state, "1" * 32, notice(), now)[0] == 403, "the notice once"
        assert json.loads(svc.admin_notice(state, "1" * 32))["ssh-public-host-keys"]
        assert "closed" in svc.admin_list(state, now)
        # A notice the operator does not trust: revoked, it is no longer given (nor a used one's, which has none).
        svc.admin_revoke(state, "1" * 32, now)
        for record_id in ("1" * 32, "9" * 32):
            try:
                svc.admin_notice(state, record_id)
                raise AssertionError("a revoked or unknown authorization's notice")
            except SystemExit as refusal:
                assert "no notice is given" in str(refusal), refusal
        # A revoked authorization answers nothing; a serial the plan names must be posted.
        print(svc.admin_open(state, bundle(now, "3" * 32, system_serial="SYN-SYS-0001"), now), file=sys.stderr)
        assert svc.answer(state, request(serial=None), now) == svc.answer(state, request(serial="SYN-SYS-0002"), now) == refused
        svc.admin_revoke(state, "3" * 32, now)
        assert svc.answer(state, request(), now) == refused and not list((state / "answers").iterdir())
        # Bundles the service refuses to open.
        for bad, reason in ((bundle(now, "4" * 32, text=ANSWER_TEXT.replace("root-password-hashed", "root-password")), "plain password"),
                            (bundle(now, "4" * 32, minutes=241), "longer than"),
                            (bundle(now, "4" * 32, text=ANSWER_TEXT.replace("{id}", "5" * 32)), "notice"),
                            ({**bundle(now, "4" * 32), "answer": "other"}, "not the one")):
            try:
                svc.admin_open(state, bad, now)
                raise AssertionError(reason)
            except SystemExit as refusal:
                assert reason in str(refusal), (reason, refusal)
    logged = journal.getvalue()
    assert "refused: 0 open authorizations" in logged and "answered: authorization 11111111… for syn-pve-01" in logged
    for secret in ("$6$throwaway", "1" * 32, "SYN-SYS-0001", CARD, CARD.upper(), PIN):
        assert secret not in logged.replace("opened " + "1" * 32, "").replace("opened " + "3" * 32, ""), secret


def test_clear_and_status():
    """The disks to clear, for the live system of the one open authorization that names the machine, leaving it open;
    refused requests kept on the authorization they name; the status the finish command reads."""
    svc, now = service(), datetime.datetime(2027, 1, 1, 12, 0, tzinfo=datetime.timezone.utc)
    journal = io.StringIO()
    with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(journal):
        state = Path(tmp)
        refused = (403, "text/plain", svc.REFUSED)
        assert svc.clear(state, request(), now) == refused, "no authorization, no list"
        svc.admin_open(state, bundle(now, clear=[DISK_TO_CLEAR]), now)
        code_, kind, body = svc.clear(state, request(), now)
        assert (code_, kind) == (200, "application/json") and json.loads(body) == {"device": "syn-pve-01", "clear": [DISK_TO_CLEAR]}
        status = json.loads(svc.admin_status(state, "1" * 32, now))
        assert status["state"] == "open" and status["clear"] == 1 and status["clear_sent"] and "refused" not in status
        assert svc.clear(state, request(macs=(CARD, USB_CARD)), now) == refused, "another machine gets no list"
        assert svc.clear(state, request(), now + datetime.timedelta(minutes=61)) == refused, "expired"
        assert "refused" in json.loads(svc.admin_status(state, "1" * 32, now + datetime.timedelta(minutes=61))), \
            "a refusal that names the authorization is kept on it"
        # The installer's own request still decides the answer; after it, the list goes with the authorization.
        assert svc.answer(state, request(), now)[0] == 200
        assert svc.clear(state, request(), now) == refused, "used: no second clearing"
        status = json.loads(svc.admin_status(state, "1" * 32, now))
        assert status["state"] == "used" and [r["reason"] for r in status["refused"]][-1].startswith("0 open authorizations")
        assert svc.installed(state, "1" * 32, notice(), now)[0] == 200
        status = json.loads(svc.admin_status(state, "1" * 32, now))
        assert status["state"] == "closed" and status["notice"]["ssh-public-host-keys"], "the notice with the status"
        for record_id, reason in (("9" * 32, "no authorization"), ("x", "32 hex digits")):
            try:
                svc.admin_status(state, record_id, now)
                raise AssertionError(reason)
            except SystemExit as error:
                assert reason in str(error), error
        # Lists the service refuses to open: nothing that is not one disk by its pin and size, each once.
        for clear in ([{**DISK_TO_CLEAR, "property": "DEVNAME"}], [{**DISK_TO_CLEAR, "value": "/dev/sdb"}],
                      [{**DISK_TO_CLEAR, "size_bytes": True}], [{**DISK_TO_CLEAR, "extra": 1}], [DISK_TO_CLEAR, DISK_TO_CLEAR],
                      [DISK_TO_CLEAR] * 17):
            try:
                svc.admin_open(state, bundle(now, "4" * 32, clear=clear), now)
                raise AssertionError(clear)
            except SystemExit as error:
                assert "clear:" in str(error), error
        old = bundle(now, "4" * 32)
        del old["authorization"]["clear"]
        try:
            svc.admin_open(state, old, now)
            raise AssertionError("a bundle without its list")
        except SystemExit:
            pass
    for secret in (DISK_TO_CLEAR["value"], "SYN-SYS-0001", CARD):
        assert secret not in journal.getvalue(), secret


def clear_script():
    spec = importlib.util.spec_from_file_location("clear", ROLE / "files/clear.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_clear():
    """The live system's clearing, lsblk, udevadm and wipefs stubbed: only the listed disk, each checked before any
    write; every refusal writes nothing; an unlisted disk is never opened for writing."""
    clear = clear_script()
    target = {"name": "nvme0n1", "path": "/dev/nvme0n1", "type": "disk", "size": 512110190592, "rm": False, "tran": "nvme",
              "mountpoints": [None], "children": [{"name": "nvme0n1p1", "path": "/dev/nvme0n1p1", "type": "part", "mountpoints": [None]}]}
    windows = {"name": "sda", "path": "/dev/sda", "type": "disk", "size": DISK_TO_CLEAR["size_bytes"], "rm": False, "tran": "sata",
               "mountpoints": [None], "children": [
                   {"name": "sda1", "path": "/dev/sda1", "type": "part", "mountpoints": [None]},
                   {"name": "sda2", "path": "/dev/sda2", "type": "part", "mountpoints": [None]}]}
    udev = {"/dev/nvme0n1": {"ID_SERIAL": "SYN_NVMe_512_SYN-DISK-0001", "ID_BUS": "nvme"},
            "/dev/sda": {"ID_SERIAL": DISK_TO_CLEAR["value"], "ID_BUS": "ata"}}

    def machine(disks, props, left=""):
        writes = []

        def run(argv, **kwargs):
            if argv[0] == "lsblk":
                return subprocess.CompletedProcess(argv, 0, json.dumps({"blockdevices": disks}), "")
            if argv[0] == "udevadm":
                name = argv[-1].split("=", 1)[1]
                return subprocess.CompletedProcess(argv, 0, "".join(f"{k}={v}\n" for k, v in props.get(name, {}).items()), "")
            if argv[:2] == ["wipefs", "--all"]:
                writes.append(argv[-1])
                return subprocess.CompletedProcess(argv, 0, "", "")
            if argv[:2] == ["wipefs", "--no-act"]:
                return subprocess.CompletedProcess(argv, 0, left, "")
            raise AssertionError(argv)
        return run, writes

    def attempt(entries=(DISK_TO_CLEAR,), disks=(target, windows), props=udev, swaps=(), left="", answer=None):
        run, writes = machine(json.loads(json.dumps(list(disks))), props, left)
        data = answer if answer is not None else json.dumps({"device": "syn-pve-01", "clear": list(entries)}).encode()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code_ = clear.main(["192.0.2.57", PIN], fetch=lambda *a: data, run=run, swaps=lambda: set(swaps),
                               sysfs=Path("/nonexistent"))
        return code_, writes, out.getvalue()

    code_, writes, out = attempt()
    assert code_ == 0 and writes == ["/dev/sda1", "/dev/sda2", "/dev/sda"], (writes, out)
    assert "/dev/nvme0n1" not in " ".join(writes), "the installed disk is never written"
    assert attempt(entries=())[:2] == (0, []), "nothing listed: nothing written, the installer starts"
    second = {**windows, "name": "sdb", "path": "/dev/sdb"}
    mounted = {**windows, "children": [{**windows["children"][0], "mountpoints": ["/mnt"]}, windows["children"][1]]}
    held = {**windows, "children": [{**windows["children"][0], "children": [{"name": "vg-lv", "path": "/dev/mapper/vg-lv",
                                                                               "type": "lvm", "mountpoints": [None]}]}]}
    for name, case in (
            ("another serial", {"entries": ({**DISK_TO_CLEAR, "value": "SYN_SATA_1000_SYN-DISK-0009"},)}),
            ("another size", {"entries": ({**DISK_TO_CLEAR, "size_bytes": DISK_TO_CLEAR["size_bytes"] - 512},)}),
            ("two disks carry it", {"disks": (target, windows, second), "props": {**udev, "/dev/sdb": udev["/dev/sda"]}}),
            ("removable", {"disks": (target, {**windows, "rm": True})}),
            ("on USB", {"disks": (target, {**windows, "tran": "usb"})}),
            ("mounted", {"disks": (target, mounted)}),
            ("swap", {"swaps": ("/dev/sda2",)}),
            ("held by LVM", {"disks": (target, held)}),
            ("named twice", {"entries": (DISK_TO_CLEAR, {**DISK_TO_CLEAR, "property": "ID_SERIAL"})}),
            ("a list by device name", {"entries": ({**DISK_TO_CLEAR, "property": "DEVNAME", "value": "/dev/sda"},)}),
            ("not JSON", {"answer": b"{"}), ("not a list", {"answer": b'{"clear": {}}'})):
        code_, writes, out = attempt(**case)
        assert code_ == 1 and writes == [] and "NOTHING CLEARED" in out, (name, code_, writes, out)
    code_, writes, out = attempt(left="gpt")
    assert code_ == 3 and "still shows a signature" in out, "a signature left is a stop, never hidden"
    # The pin is checked before the request leaves; a refused request or a wrong certificate writes nothing.
    class Link:
        def __init__(self, der, status=200, body=b'{"clear": []}'):
            self.der, self.status_, self.body, self.sent = der, status, body, []

        def __call__(self, *args, **kwargs):
            link = self

            class Connection:
                sock = type("Sock", (), {"getpeercert": lambda self, binary_form: link.der})()

                def connect(self):
                    pass

                def request(self, *a, **k):
                    link.sent.append(a)

                def getresponse(self):
                    return type("Response", (), {"status": link.status_, "read": lambda self, n: link.body})()

                def close(self):
                    pass
            return Connection()
    certificate = b"synthetic certificate"
    pin = ":".join(f"{b:02X}" for b in hashlib.sha256(certificate).digest())
    good = Link(certificate)
    assert clear.fetch("192.0.2.57", pin, b"{}", connection=good) == b'{"clear": []}' and good.sent[0][:2] == ("POST", "/clear")
    for link in (Link(b"another certificate"), Link(certificate, status=403)):
        try:
            clear.fetch("192.0.2.57", pin, b"{}", connection=link)
            raise AssertionError("fetched")
        except clear.NotCleared:
            pass
    assert Link(b"another certificate").sent == [], "nothing is sent to a server with another certificate"
    wrong = Link(b"another certificate")
    with contextlib.suppress(clear.NotCleared):
        clear.fetch("192.0.2.57", pin, b"{}", connection=wrong)
    assert wrong.sent == []
    compile((ROLE / "files/clear.py").read_text(), "clear.py", "exec")


def test_workstation():
    """scripts/provisioning-network.py with ssh and the package's stage stubbed: the pin read on the VM, the bundle sent
    on standard input and removed whatever happens; the notice's host keys, for the input's host only."""
    spec = importlib.util.spec_from_file_location("provisioning_network", ROOT / "scripts/provisioning-network.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    with tempfile.TemporaryDirectory() as tmp:
        script.WORK = Path(tmp)
        (Path(tmp) / "syn-pve-01").mkdir()
        document = {"target": {"name": "syn-pve-01"}, "host": {"hostname": "syn-pve-01", "domain": "example.test"}}
        (Path(tmp) / "syn-pve-01/deployment-input.json").write_text(json.dumps(document))
        calls = []

        def run(argv, input=None, **kwargs):
            calls.append((argv, input))
            out = PIN + "\n" if argv[-1] == "/etc/provisioning-answer/fingerprint" else "opened 1111 for syn-pve-01\n"
            return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

        def stage(argv, code=0):
            assert argv[argv.index("--cert-fingerprint") + 1] == PIN and argv[argv.index("--server") + 1] == "192.0.2.57"
            (Path(tmp) / "syn-pve-01/network-authorization.json").write_text('{"bundle": true}')
            return code
        with contextlib.redirect_stdout(io.StringIO()):
            assert script.authorize("debian@192.0.2.57", "syn-pve-01", "d" * 64, None, 60, run, stage) == 0
        assert calls[-1] == (script.SSH + ["debian@192.0.2.57", "--", *script.ADMIN, "open"], '{"bundle": true}')
        assert "StrictHostKeyChecking=yes" in script.SSH and "BatchMode=yes" in script.SSH
        assert not (Path(tmp) / "syn-pve-01/network-authorization.json").exists(), "the bundle is removed once sent"
        assert script.authorize("debian@192.0.2.57", "syn-pve-01", "d" * 64, None, 60, run, lambda a: stage(a, 1)) == 1
        assert not (Path(tmp) / "syn-pve-01/network-authorization.json").exists(), "and when the stage refused"
        keys = {"ed25519": "ssh-ed25519 AAAAC3Nza root@syn", "rsa": "ssh-rsa AAAA; rm -rf x"}
        assert script.host_keys({"fqdn": "syn-pve-01.example.test", "ssh-public-host-keys": keys}, document) == ["ssh-ed25519 AAAAC3Nza"]
        assert script.host_keys(json.loads(notice()), document), "the service's synthetic notice, as the installer posts it"
        for notice_ in ({"fqdn": "other.example.test", "ssh-public-host-keys": keys}, {"fqdn": "syn-pve-01.example.test"},
                        {"fqdn": "syn-pve-01.example.test", "ssh_public_host_keys": keys}):
            try:
                script.host_keys(notice_, document)
                raise AssertionError(notice_)
            except SystemExit:
                pass
    playbook = yaml.safe_load((ROOT / "ansible/playbooks/set-proxmox-root-password.yml").read_text())[0]
    secret = [task for task in playbook["tasks"] if "proxmox_root_password" in str(task)]
    assert len(secret) == 2 and all(task.get("no_log") is True for task in secret), "the password is never logged"
    assert [next(k for k in task if "." in k) for task in playbook["tasks"][2:]] == [
        "ansible.builtin.script", "ansible.builtin.reboot", "ansible.builtin.script"] and "when" in playbook["tasks"][3]


def test_finish():
    """make provisioning-finish against a simulated provisioning VM and new host: the steps in order, each refusal
    before any write to the host or to the known_hosts file, the notice's keys only, no step twice on a second run,
    at most one restart; the password only as its crypt, on standard input."""
    spec = importlib.util.spec_from_file_location("provisioning_network", ROOT / "scripts/provisioning-network.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAISYNTHETIC"
    password = "synthetic-root-password-0123"
    document = {"target": {"name": "syn-pve-01", "identity": {"system_serial": "SYN-SYS-0001",
                                                                "system_uuid": "00000000-0000-4000-8000-0000000000AB"}},
                "host": {"hostname": "syn-pve-01", "domain": "example.test"}, "network": {"address": "192.0.2.61/24"},
                "secrets": {"root_password": {"store": "phase", "path": "/hosts/syn-pve-01", "key": "SYN_ROOT_PASSWORD"}},
                "disks": [{"role": "target", "udev": {"ID_SERIAL": "SYN_NVMe_512_SYN-DISK-0001"}},
                          {"role": "excluded", "udev": {"ID_SERIAL": "SYN_SATA_1000_SYN-DISK-0002"}}]}

    def posted(**change):
        sent = json.loads(notice())
        sent["dmi"]["system"]["uuid"] = "00000000-0000-4000-8000-0000000000ab"
        sent["disks"] = [{"size": 512, "is-bootdisk": True, "udev-properties": {"ID_SERIAL": "SYN_NVMe_512_SYN-DISK-0001"}},
                         {"size": 1000, "is-bootdisk": False, "udev-properties": {"ID_SERIAL": "SYN_SATA_1000_SYN-DISK-0002"}}]
        sent["ssh-public-host-keys"] = {"ed25519": f"{key} root@syn"}
        for path, value in change.items():
            *parents, last = path.split(".")
            node = sent
            for part in parents:
                node = node[part]
            node[last] = value
        return sent

    class World:
        """The provisioning VM's answer and the new host, as ssh would reach them."""

        def __init__(self, status=None, **host):
            self.status = status or {"state": "closed", "notice": posted()}
            self.host = {"up": True, "boot_id": "boot-1", "first": False, "kept": True, "serial": "SYN-SYS-0001",
                         "uuid": "00000000-0000-4000-8000-0000000000ab", "root": ["nvme0n1"], "efi": "nvme0n1",
                         "cluster": "none", **host}
            self.writes, self.calls = [], []

        def facts(self):
            h = self.host
            return "".join([f"serial={h['serial']}\n", f"uuid={h['uuid']}\n", f"boot_id={h['boot_id']}\n",
                            f"efi_disk={h['efi']}\n", *[f"root_disk={d}\n" for d in h["root"]],
                            "disk nvme0n1 ID_SERIAL=SYN_NVMe_512_SYN-DISK-0001\n",
                            "disk sda ID_SERIAL=SYN_SATA_1000_SYN-DISK-0002\n", f"cluster={h['cluster']}\n"])

        def __call__(self, argv, input=None, **kwargs):
            self.calls.append(argv)
            done = lambda code_, out="": subprocess.CompletedProcess(argv, code_, out, "")  # noqa: E731
            if argv[0] == "ssh-keygen":
                known = Path(argv[argv.index("-f") + 1]).read_text().splitlines()
                found = [line for line in known if line.split()[0] == argv[argv.index("-F") + 1]]
                return done(0 if found else 1, "".join(f"{line}\n" for line in found))
            assert argv[:len(script.SSH)] == script.SSH, argv
            target, command = argv[argv.index("--") - 1], argv[argv.index("--") + 1:]
            if target == "debian@192.0.2.57":
                assert command == [*script.ADMIN, "status", "1" * 32], command
                return done(0, json.dumps(self.status))
            assert target == "root@192.0.2.61" and "GlobalKnownHostsFile=/dev/null" in argv, argv
            pinned = Path(next(a for a in argv if a.startswith("UserKnownHostsFile=")).split("=", 1)[1])
            assert pinned.read_text() == f"192.0.2.61 {key}\n", "the notice's host keys only"
            if not self.host["up"]:
                return done(255)
            if command == ["true"]:
                return done(0)
            if command == ["sh", "-s", "--"]:
                assert "installed-host-facts" in input or "lsblk -ndo PKNAME" in input
                return done(0, self.facts())
            if command == ["sh", "-s", "--", "set"]:
                self.writes.append("boot order")
                changed, self.host["first"] = not self.host["first"], True
                return done(0, "changed\n" if changed else "already first\n")
            if command == ["sh", "-s", "--", "check"]:
                return done(0 if self.host["kept"] else 1)
            if command == ["chpasswd", "-e"]:
                assert input.startswith("root:$6$") and password not in input, "the crypt, never the password"
                self.writes.append("password")
                return done(0)
            if command == ["systemctl", "reboot"]:
                self.writes.append("restart")
                self.host["boot_id"] += "-restarted"
                return done(255)
            raise AssertionError(command)

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        script.WORK = base
        (base / "syn-pve-01").mkdir()
        (base / "syn-pve-01/deployment-input.json").write_text(json.dumps(document))
        known = base / "known_hosts"

        def attempt(world, known_text=None, environ=None, fresh=True):
            if fresh:
                (base / "syn-pve-01" / f"finish-{'1' * 32}.json").unlink(missing_ok=True)
            if known_text is not None:
                known.write_text(known_text)
            observed, clock = [], [0.0]
            sleep = lambda seconds: clock.__setitem__(0, clock[0] + seconds)  # noqa: E731
            try:
                line = script.finish("debian@192.0.2.57", "syn-pve-01", "1" * 32, known, minutes=5, run=world,
                                     clock=lambda: clock[0], sleep=sleep, observe=lambda *a: observed.append(a),
                                     environ={"SYN_ROOT_PASSWORD": password} if environ is None else environ)
            except script.Stop as stop:
                return f"failed: {stop}", observed
            return line, observed

        world = World()
        line, observed = attempt(world, known_text="198.51.100.9 ssh-ed25519 AAAAother\n")
        assert line.startswith("provisioning-finish: done: syn-pve-01 (syn-pve-01.example.test, 192.0.2.61)"), line
        assert "make netbox-machine NETBOX_DEVICE=syn-pve-01" in line and len(observed) == 1
        assert world.writes == ["password", "boot order", "restart"], world.writes
        assert known.read_text() == f"198.51.100.9 ssh-ed25519 AAAAother\n192.0.2.61 {key}\n", "added once, others kept"
        progress = base / "syn-pve-01" / f"finish-{'1' * 32}.json"
        assert progress.stat().st_mode & 0o777 == 0o600
        assert all(password not in " ".join(argv) for argv in world.calls), "the password in no argument"
        # A second run, or one after an interruption: no step twice, no second restart.
        again = World(first=True, boot_id="boot-1-restarted")
        line, observed = attempt(again, fresh=False)
        assert line.startswith("provisioning-finish: done") and again.writes == [] and observed == [], again.writes
        assert known.read_text().count(key) == 1
        for before, restarts in (("boot-1", ["restart"]), ("boot-0", [])):
            progress.write_text(json.dumps({"password": True, "restart": before}))
            interrupted = World(first=True, boot_id="boot-1")
            line, _ = attempt(interrupted, fresh=False)
            assert line.startswith("provisioning-finish: done") and interrupted.writes == restarts, (before, interrupted.writes)
        # Every refusal stops before anything is written to the host or to the known_hosts file.
        known.write_text("")
        for reason, world, extra in (
                ("is revoked", World({"state": "revoked"}), {}),
                ("is expired: the machine never asked for its answer", World({"state": "expired"}), {}),
                ("was refused", World({"state": "closed", "notice": posted(),
                                       "refused": [{"at": "2027-01-02T10:00:00Z", "reason": "0 open authorizations"}]}), {}),
                ("no finish notice came within 5 minutes", World({"state": "used"}), {}),
                ("names another host", World({"state": "closed", "notice": posted(fqdn="other.example.test")}), {}),
                ("system serial is not the plan's", World({"state": "closed", "notice": posted(**{"dmi.system.serial": "SYN-SYS-0002"})}), {}),
                ("system UUID is not the plan's", World({"state": "closed", "notice": posted(**{"dmi.system.uuid": "00000000-0000-4000-8000-0000000000ac"})}), {}),
                ("installed disk is not the plan's", World({"state": "closed", "notice": posted(disks=[
                    {"is-bootdisk": True, "udev-properties": {"ID_SERIAL": "SYN_SATA_1000_SYN-DISK-0002"}}])}), {}),
                ("did not answer SSH", World(up=False), {}),
                ("host's system serial", World(serial="SYN-SYS-0002"), {}),
                ("host's system UUID", World(uuid="00000000-0000-4000-8000-0000000000ac"), {}),
                ("does not run from the plan's disk", World(root=["sda"], efi="sda"), {}),
                ("does not run from the plan's disk", World(efi="sda"), {}),
                ("in a cluster", World(cluster="member"), {}),
                ("not in the environment", World(), {"environ": {}}),
                ("holds another host key", World(), {"known_text": "192.0.2.61 ssh-ed25519 AAAAold\n"})):
            line, observed = attempt(world, **extra)
            assert line.startswith("failed: ") and reason in line, (reason, line)
            assert world.writes == [] and observed == [], (reason, world.writes)
            assert key not in known.read_text(), reason
            known.write_text("")
        # The firmware that drops the order is reported after the restart, the keys not yet added.
        dropped = World(kept=False)
        line, _ = attempt(dropped)
        assert "installed-disk-first.sh check failed" in line and key not in known.read_text(), line
    facts = (ROOT / "ansible/playbooks/files/installed-host-facts.sh").read_text()
    subprocess.run(["sh", "-n"], input=facts, text=True, check=True)
    assert "lsblk -ndo PKNAME" in code(facts) and "lsblk -no PKNAME" not in code(facts), "the disk of a partition with children"
    assert not re.search(r"\b(wipefs|efibootmgr|chpasswd|reboot|mkfs)\b", code(facts)), "it reads only"


def test_disk_first():
    """The installed disk goes first, the others keep their order; a firmware that drops it is reported, never hidden."""
    script = ROOT / "ansible/playbooks/files/installed-disk-first.sh"
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        for name, body in {"findmnt": "echo /dev/synthetic2", "lsblk": "echo 1111-aa", "efibootmgr": """
case "$*" in
"") echo "BootOrder: $(cat "$DIR/order")"; cat "$DIR/entries" ;;
"-q -o "*) echo "$3" > "$DIR/order" ;;
"-q -n "*) echo "$3" > "$DIR/next" ;;
esac"""}.items():
            (base / name).write_text(f"#!/bin/sh\n{body}\n")
            (base / name).chmod(0o755)
        own = "Boot0001* proxmox\tHD(2,GPT,1111-aa,0x800)/File(\\EFI\\PROXMOX\\SHIMX64.EFI)\n"
        rest = "Boot0004* UEFI: PXE\nBoot0007* UEFI OS\tHD(2,GPT,1111-aa,0x800)/File(\\EFI\\BOOT\\BOOTX64.EFI)\n"
        old = "Boot0002* proxmox\tHD(2,GPT,2222-bb,0x800)/File(\\EFI\\PROXMOX\\SHIMX64.EFI)\n"

        def call(step, order, entries):
            (base / "order").write_text(order + "\n")
            (base / "entries").write_text(entries)
            done = subprocess.run(["sh", str(script), step], capture_output=True, text=True,
                                  env={"PATH": f"{base}:/usr/bin:/bin", "DIR": str(base)})
            return done.returncode, (base / "order").read_text().strip()

        assert call("set", "0004,0002,0001,0007", own + rest + old) == (0, "0001,0004,0002,0007")
        assert (base / "next").read_text() == "0001\n", "the restart comes back to this disk"
        assert call("check", "0001,0004", own + rest)[0] == 0 and call("check", "0004,0001", own + rest)[0] == 1
        assert call("set", "0004,0002", rest + old) == (1, "0004,0002"), "another disk's entry is never taken"


def test_make_targets():
    for target, variable in (("provisioning-plan", "PROVISIONING_ALLOCATION_REVIEWED"), ("provisioning-apply", "PROVISIONING_APPLY_APPROVED"),
                             ("provisioning-configure", "PROVISIONING_CONFIGURE_APPROVED"),
                             ("provisioning-publish", "PROVISIONING_PUBLISH_APPROVED"),
                             ("provisioning-authorize", "PROVISIONING_AUTHORIZE_APPROVED"),
                             ("proxmox-install-root-password", "PROXMOX_ROOT_PASSWORD_APPROVED")):
        env = {k: v for k, v in os.environ.items() if not k.startswith("PROVISIONING_")}
        done = reaper.run(["make", "--no-print-directory", "-C", str(ROOT), target], capture_output=True, text=True, env=env, timeout=120)
        assert done.returncode != 0 and variable in done.stderr, (target, done.stderr[-300:])
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PROVISIONING_", "PROXMOX_"))}
    for given, missing in (({}, "PROXMOX_DEVICE"), ({"PROXMOX_DEVICE": "syn-pve-01"}, "PROVISIONING_AUTHORIZATION"),
                           ({"PROXMOX_DEVICE": "syn-pve-01", "PROVISIONING_AUTHORIZATION": "1" * 32}, "PROVISIONING_KNOWN_HOSTS")):
        done = reaper.run(["make", "--no-print-directory", "-C", str(ROOT), "provisioning-finish"], capture_output=True,
                          text=True, env={**env, **given}, timeout=120)
        assert done.returncode != 0 and missing in done.stderr, (given, done.stderr[-300:])


if __name__ == "__main__":
    for test in (test_menu, test_install, test_sandbox, test_server, test_discovery, test_publish, test_answer_service,
                 test_clear_and_status, test_clear, test_workstation, test_finish, test_disk_first, test_make_targets):
        test()
        print(f"ok {test.__name__}")
    print("provisioning: all checks passed")
