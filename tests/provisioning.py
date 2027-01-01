#!/usr/bin/env python3
"""Network boot (#1107), offline: what the menu may start, what the server serves, and how a release is published.

- The menu: no entry starts alone, no automated installation, the default entry leaves the machine as it is.
- iPXE's first script returns to the firmware when the server does not answer.
- The server: no DHCP anywhere in the role, HTTP serves only the named boot files, the firewall admits the LAN only, the
  catalogue is mounted read-only and the boot does not wait for it, the export admits this one VM.
- provisioning-publish, against a directory and stub mounts: publishes once, atomically; refuses altered files, other
  checksums for a published release and bad names.
- The mutating Make targets refuse without their approval.
Nothing here reaches a host or a network.
"""
import hashlib
import io
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "ansible/roles/provisioning"
DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
VARS = {**DEFAULTS, "provisioning_address": "192.0.2.57"}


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
    assert "http://192.0.2.57/boot.ipxe" in first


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
    tasks = (ROLE / "tasks/main.yml").read_text()
    (opts,) = re.findall(r"^    opts: (\S+)$", tasks, re.M)
    assert {"ro", "soft", "nofail", "x-systemd.automount", "nosuid", "noexec"} <= set(opts.split(",")), opts
    storage = yaml.safe_load((ROOT / "services/truenas/storage.yaml").read_text())
    (share,) = [s for s in storage["nfs"] if s["path"] == "/mnt/fast-pool/provisioning"]
    assert share["hosts"] == ["192.168.0.57"]
    assert DEFAULTS["provisioning_nfs_source"].split(":")[1] == share["path"]
    assert re.fullmatch(r"[0-9a-f]{64}", DEFAULTS["provisioning_ipxe_sha256"])


def publish(box, files, release="9.3-1", want=None, sums=None):
    sums = sums if sums is not None else "".join(f"{hashlib.sha256(v).hexdigest()}  {k}\n" for k, v in files.items())
    want = want or hashlib.sha256(sums.encode()).hexdigest()
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
        for name, data in {**files, "SHA256SUMS": sums.encode()}.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return subprocess.run([shutil.which("bash"), str(box / "publish"), release, want], input=stream.getvalue(),
                          capture_output=True, env={"PATH": f"{box / 'bin'}:/usr/bin:/bin"}, timeout=60)


def test_publish():
    files = {"vmlinuz": b"kernel", "initrd.img": b"ramdisk", "pve.iso": b"image" * 1000}
    with tempfile.TemporaryDirectory() as tmp:
        box = Path(tmp)
        share = box / "share"
        (box / "run").mkdir()
        (box / "bin").mkdir()
        share.mkdir()
        # The mount is a link to the "share"; umount removes it and gives the empty directory back.
        for name, body in (("mount", f'for last; do :; done; rmdir "$last"; ln -s "{share}" "$last"'),
                           ("umount", 'rm "$1"; mkdir "$1"'), ("mountpoint", 'test -L "$2"')):
            (box / "bin" / name).write_text(f"#!{shutil.which('bash')}\n{body}\n")
            (box / "bin" / name).chmod(0o755)
        (box / "publish").write_text(render("provisioning-publish.sh.j2").replace("/run/provisioning-publish", str(box / "run/p")))
        home = share / "proxmox-ve"

        def clean():
            return not list((box / "run").iterdir()) and not [p for p in home.glob(".*")]
        done = publish(box, {**files, "pve.iso": b"altered"}, sums="".join(
            f"{hashlib.sha256(v).hexdigest()}  {k}\n" for k, v in files.items()))
        assert done.returncode != 0 and not (home / "9.3-1").exists() and clean(), done.stderr
        done = publish(box, files, want="0" * 64)
        assert done.returncode == 3 and not (home / "9.3-1").exists() and clean(), done.stderr
        done = publish(box, files)
        assert done.returncode == 0 and b"published" in done.stdout and clean(), done.stderr
        assert (home / "9.3-1/pve.iso").read_bytes() == files["pve.iso"]
        assert oct((home / "9.3-1").stat().st_mode & 0o777) == "0o755"
        done = publish(box, files)
        assert done.returncode == 0 and b"already published" in done.stdout and clean(), done.stderr
        done = publish(box, {**files, "vmlinuz": b"another"})
        assert done.returncode == 3 and (home / "9.3-1/vmlinuz").read_bytes() == b"kernel" and clean(), done.stderr
        for release in ("../x", "9.3", ""):
            assert publish(box, files, release=release).returncode == 2, release


def test_make_targets():
    for target, variable in (("provisioning-plan", "PROVISIONING_ALLOCATION_REVIEWED"), ("provisioning-apply", "PROVISIONING_APPLY_APPROVED"),
                             ("provisioning-configure", "PROVISIONING_CONFIGURE_APPROVED"),
                             ("provisioning-publish", "PROVISIONING_PUBLISH_APPROVED")):
        env = {k: v for k, v in os.environ.items() if not k.startswith("PROVISIONING_")}
        done = subprocess.run(["make", "--no-print-directory", "-C", str(ROOT), target], capture_output=True, text=True, env=env, timeout=120)
        assert done.returncode != 0 and variable in done.stderr, (target, done.stderr[-300:])


if __name__ == "__main__":
    for test in (test_menu, test_server, test_publish, test_make_targets):
        test()
        print(f"ok {test.__name__}")
    print("provisioning: all checks passed")
