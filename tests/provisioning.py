#!/usr/bin/env python3
"""Network boot (#1107), offline: what the menu may start, what the server serves, and how a release is published.

- The menu: no entry starts alone, no automated installation, the default entry leaves the machine as it is.
- iPXE's first script returns to the firmware when the server does not answer.
- The server: no DHCP anywhere in the role, HTTP serves only the named boot files, the firewall admits the LAN only, the
  catalogue's key only reads its bucket and appears in no served file.
- The publishing script, against a stub of Garage on loopback: publishes once, SHA256SUMS last; refuses altered files,
  other checksums for a published release and bad names; the key is never printed.
- The mutating Make targets refuse without their approval.
Nothing here reaches a host or a network.
"""
import hashlib
import http.server
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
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
    assert "--default local" in choose and "--timeout" not in choose, choose
    assert "proxmox-start-auto-installer" not in menu and "answer" not in menu.lower()
    labels, items = set(re.findall(r"^:(\w+)$", menu, re.M)), re.findall(r"^item (?!--gap)(\w+)", menu, re.M)
    assert items[0] == "local" and set(items) <= labels, (items, labels)
    assert re.search(r"^:local\nexit 1$", menu, re.M)
    assert set(re.findall(r"goto (\w+)", menu)) <= labels
    for name in ("vmlinuz", "initrd.img", "pve.iso proxmox.iso"):
        assert f"${{catalog}}/{name}" in menu, name
    first = code(render("autoexec.ipxe.j2"))
    assert first.startswith("#!ipxe\ndhcp || goto failed\nchain") and first.rstrip().endswith("exit 1")
    assert "chain --replace --autofree http://192.0.2.57/boot.ipxe || goto failed" in first, "Leave returns to the firmware, not to the error"


def test_server():
    role = "\n".join(p.read_text() for p in sorted(ROLE.rglob("*")) if p.is_file())
    assert not re.search(r"dnsmasq|isc-dhcp|kea|dport[^\n]*\b67\b", role), "no DHCP server here"
    firewall = code(render("firewall.nft.j2"))
    assert "policy drop" in firewall
    assert all("ip saddr 192.168.0.0/24" in line for line in firewall.splitlines() if "dport" in line)
    nginx = code(render("nginx.conf.j2"))
    (allowed,) = re.findall(r"location ~ (\S+) \{", nginx)
    for path, served in (("/catalog/proxmox-ve/9.3-1/pve.iso", True), ("/catalog/proxmox-ve/9.3-1/vmlinuz", True),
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


class Bucket(http.server.BaseHTTPRequestHandler):
    """Garage as far as the publishing script sees it: signed requests, content refused when its SHA-256 differs."""
    def log_message(self, *args):
        pass

    def answer(self, code, body=b""):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        assert self.headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=synthetic-id/"), dict(self.headers)
        body = self.server.objects.get(self.path)
        self.answer(200 if body is not None else 404, body or b"")

    def do_PUT(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        good = self.headers["x-amz-content-sha256"] == hashlib.sha256(body).hexdigest() and self.path != self.server.refuse
        if good:
            self.server.objects[self.path] = body
            self.server.order.append(self.path.rsplit("/", 1)[1])
        self.answer(200 if good else 400)


def test_publish():
    files = {"vmlinuz": b"kernel", "initrd.img": b"ramdisk", "pve.iso": b"image" * 1000, "loaders/shimx64.efi": b"shim"}
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Bucket)
    server.objects, server.order, server.refuse = {}, [], None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    home = "/boot-images/proxmox-ve/9.3-1/"
    with tempfile.TemporaryDirectory() as tmp:
        box = Path(tmp)
        (box / "loaders").mkdir()

        def prepare(release="9.3-1", **changed):
            for name, data in files.items():
                (box / name).write_bytes(changed.get(name, data))
            (box / "SHA256SUMS").write_text("".join(f"{hashlib.sha256((box / n).read_bytes()).hexdigest()}  {n}\n" for n in files))
            (box / "release.json").write_text(json.dumps({"source_iso": {"release": release}}))

        def publish():
            done = subprocess.run([str(ROOT / "scripts/provisioning-publish.sh"), str(box)], capture_output=True, text=True, timeout=60,
                                  env={"PATH": os.environ["PATH"], "PROVISIONING_S3_ENDPOINT": f"http://127.0.0.1:{server.server_port}",
                                       "BOOT_IMAGES_ACCESS_KEY_ID": "synthetic-id", "BOOT_IMAGES_SECRET_ACCESS_KEY": "synthetic-secret"})
            assert "synthetic-secret" not in done.stdout + done.stderr
            return done
        prepare()
        (box / "pve.iso").write_bytes(b"altered")
        assert publish().returncode != 0 and not server.objects, "an altered local file is never sent"
        prepare(release="../x")
        assert publish().returncode == 2 and not server.objects
        prepare()
        server.refuse = home + "pve.iso"
        assert publish().returncode != 0 and home + "SHA256SUMS" not in server.objects, "a stopped upload is not a published release"
        server.refuse, server.order = None, []
        done = publish()
        assert done.returncode == 0 and server.order == ["vmlinuz", "initrd.img", "pve.iso", "SHA256SUMS"], done.stderr
        assert set(server.objects) == {home + n for n in server.order} and b"loaders" not in server.objects[home + "SHA256SUMS"]
        server.order = []
        done = publish()
        assert done.returncode == 0 and "already published" in done.stdout and not server.order, done.stderr
        prepare(vmlinuz=b"another")
        done = publish()
        assert done.returncode == 3 and server.objects[home + "vmlinuz"] == b"kernel" and not server.order, done.stderr
    server.shutdown()


def test_make_targets():
    for target, variable in (("provisioning-plan", "PROVISIONING_ALLOCATION_REVIEWED"), ("provisioning-apply", "PROVISIONING_APPLY_APPROVED"),
                             ("provisioning-configure", "PROVISIONING_CONFIGURE_APPROVED"),
                             ("provisioning-publish", "PROVISIONING_PUBLISH_APPROVED")):
        env = {k: v for k, v in os.environ.items() if not k.startswith("PROVISIONING_")}
        done = reaper.run(["make", "--no-print-directory", "-C", str(ROOT), target], capture_output=True, text=True, env=env, timeout=120)
        assert done.returncode != 0 and variable in done.stderr, (target, done.stderr[-300:])


if __name__ == "__main__":
    for test in (test_menu, test_server, test_publish, test_make_targets):
        test()
        print(f"ok {test.__name__}")
    print("provisioning: all checks passed")
