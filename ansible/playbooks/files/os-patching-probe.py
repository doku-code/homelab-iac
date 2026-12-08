"""Read-only patch state of one Debian or Ubuntu host (TASK-132), printed as one JSON object on stdout.

Run by ansible/playbooks/report-os-patching.yml as `python3 -I -c <this file>`, as root. It changes nothing: apt is only
simulated (`apt-get -s`, no lock, no `apt-get update`: the package lists are read as they are, and their age is
reported), every other value is a file's existence or modification time. Counts and timestamps only: no package name
leaves the host. Standard library only (Python 3.9 and later).
"""
import json
import os
import platform
import re
import subprocess
import time

APT_ENV = dict(os.environ, LC_ALL="C", DEBIAN_FRONTEND="noninteractive")


def mtime(path):
    try:
        return int(os.stat(path).st_mtime)
    except OSError:
        return None


def ctime(path):
    """When the file was written on this host: dpkg sets a file's mtime to the package's build time, while the inode's
    change time is the unpacking's."""
    try:
        return int(os.stat(path).st_ctime)
    except OSError:
        return None


def run(argv):
    try:
        result = subprocess.run(argv, capture_output=True, text=True, env=APT_ENV, timeout=300, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None, ""
    return result.returncode, result.stdout


def upgrades():
    """Pending upgrades and how many come from a security origin, from a simulated dist-upgrade (held packages, such as
    the pinned Alloy, are left out by apt itself). None when apt cannot simulate (broken lists, no apt)."""
    # Empty Dir::Cache::pkgcache and srcpkgcache: apt builds its cache in memory and writes no file, even as root.
    code, out = run(["apt-get", "-s", "-o", "Debug::NoLocking=1", "-o", "APT::Get::Show-User-Simulation-Note=false",
                     "-o", "Dir::Cache::pkgcache=", "-o", "Dir::Cache::srcpkgcache=", "dist-upgrade"])
    if code != 0:
        return None, None
    pending = security = 0
    for line in out.splitlines():
        if not line.startswith("Inst "):
            continue
        pending += 1
        origins = line[line.find("(") + 1:] if "(" in line else ""
        # Debian: "Debian-Security:13/stable-security"; Ubuntu: "Ubuntu:26.04/<codename>-security".
        if re.search(r"[-/]security\b|Debian-Security:", origins):
            security += 1
    return pending, security


def unattended():
    code, out = run(["dpkg-query", "-W", "-f=${Status}", "unattended-upgrades"])
    installed = code == 0 and out.strip().endswith(" installed")
    code, out = run(["apt-config", "shell", "VALUE", "APT::Periodic::Unattended-Upgrade"])
    match = re.search(r"VALUE='([^']*)'", out or "")
    enabled = installed and bool(match) and match.group(1) not in ("", "0")
    return installed, enabled


def last_upgrade():
    """The time of the last `upgrade` line of dpkg's log (the current file, then the rotated one)."""
    for path in ("/var/log/dpkg.log", "/var/log/dpkg.log.1"):
        last = None
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    if " upgrade " in line:
                        last = line[:19]
        except OSError:
            continue
        if last:
            try:  # dpkg writes local time
                return int(time.mktime(time.strptime(last, "%Y-%m-%d %H:%M:%S")))
            except ValueError:
                return None
    return None


def package_lists():
    stamp = mtime("/var/lib/apt/periodic/update-success-stamp")
    lists = [mtime(os.path.join("/var/lib/apt/lists", name)) for name in _listdir("/var/lib/apt/lists")
             if name.endswith(("InRelease", "_Release"))]
    lists = [value for value in lists if value]
    return max([value for value in (stamp, max(lists) if lists else None) if value], default=None)


def _listdir(path):
    try:
        return os.listdir(path)
    except OSError:
        return []


def _version_key(release):
    """Numbers before text at each position, compared as such: never compares an int with a str."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part) for part in re.split(r"[.+~-]", release)]


def kernel(container):
    running = platform.release()
    if container:
        return {"running": running, "newest_installed": None, "running_is_newest": None, "newest_installed_since": None}
    images = [name[len("vmlinuz-"):] for name in _listdir("/boot") if name.startswith("vmlinuz-")]
    if not images:
        return {"running": running, "newest_installed": None, "running_is_newest": None, "newest_installed_since": None}
    newest = max(images, key=_version_key)
    return {"running": running, "newest_installed": newest, "running_is_newest": running == newest,
            "newest_installed_since": ctime("/boot/vmlinuz-" + newest)}


def main():
    code, out = run(["systemd-detect-virt", "--container"])
    container = code == 0 and out.strip() not in ("", "none")
    pending, security = upgrades()
    installed, enabled = unattended()
    kern = kernel(container)
    flag = os.path.exists("/run/reboot-required")
    since = [value for value in (mtime("/run/reboot-required") if flag else None,
                                 kern["newest_installed_since"] if kern["running_is_newest"] is False else None) if value]
    try:
        with open("/run/reboot-required.pkgs", encoding="utf-8") as handle:
            reboot_packages = len({line.strip() for line in handle if line.strip()})
    except OSError:
        reboot_packages = 0
    print(json.dumps({
        "container": container,
        "upgrades_pending": pending,
        "security_upgrades_pending": security,
        "package_lists_timestamp": package_lists(),
        "unattended_upgrades_installed": installed,
        "unattended_upgrades_enabled": enabled,
        "unattended_upgrades_last_success_timestamp": mtime("/var/lib/apt/periodic/upgrade-stamp"),
        "last_upgrade_timestamp": last_upgrade(),
        "reboot_required_flag": flag,
        "reboot_required_packages": reboot_packages,
        "reboot_required": flag or kern["running_is_newest"] is False,
        "reboot_required_since_timestamp": min(since) if since else None,
        "kernel": kern,
    }, sort_keys=True))


main()
