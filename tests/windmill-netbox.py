#!/usr/bin/env python3
"""TASK-109: Windmill's NetBox scripts (windmill/f/netbox) on doku-netbox, offline.

Each script installs the hash-pinned doku-netbox from its release file on DokuLab's forge (never pypi.org) and reads NetBox through its
client; next_free calls the library's `next_free`. Here the pip call is captured instead of run (the library comes
from the repository environment, installed from requirements-doku.txt), NetBox is a small HTTP server on loopback
that pages its answers and checks the token, and `wmill` is a stub. No NetBox, Windmill or credential is needed.

The merge gate's steps unit denies loopback: there the pins, the install (each script's installer entered directly) and
the registry-down case still run, without a listener; the cases against the fake NetBox print SKIPPED (CI runs them).
"""
import ast
import copy
import importlib.util
import json
import os
import subprocess
import sys
import threading
import types
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "windmill/f/netbox"
SCRIPTS = ("next_free", "list_roles", "inventory_summary")
TOKEN = "nbt_test.offline-token"  # noqa: S105 - a test value
PAGE = 2  # small pages, so that every list follows `next`

K3S = {"id": 7, "slug": "k3s-server", "name": "k3s server"}
DNS = {"id": 8, "slug": "dns", "name": "DNS"}
DATA = {
    "dcim/device-roles": [K3S, DNS, {"id": 9, "slug": "media", "name": "Media"}, {"id": 10, "slug": "bare", "name": "Bare"}],
    "extras/config-contexts": [
        {"id": 1, "name": "k3s", "roles": [K3S], "data": {"provisioning": {
            "vmid_range": [310, 315], "proxmox_hosts": ["pve-core"], "minimum": {"cores": 2, "memory_mb": 4096},
            "opentofu_root": "terraform/stacks/k3s", "ansible_group": "k3s_servers"}}},
        {"id": 2, "name": "site", "roles": [], "data": {"network": {"gateway": "192.0.2.1", "dns_servers": ["192.0.2.53"]}}},
        {"id": 3, "name": "dns", "roles": [DNS], "data": {"provisioning": {
            "vmid_range": [320, 321], "proxmox_hosts": ["pve-infra"], "minimum": {"cores": 1},
            "opentofu_root": "terraform/stacks/dns"}}},  # no ansible_group: a role no playbook configures
    ],
    "ipam/ip-ranges": [  # NetBox's order is not address order
        {"id": 2, "role": K3S, "start_address": "192.0.2.50/24", "end_address": "192.0.2.59/24"},
        {"id": 1, "role": K3S, "start_address": "192.0.2.40/24", "end_address": "192.0.2.41/24"},
        {"id": 3, "role": DNS, "start_address": "192.0.2.60/24", "end_address": "192.0.2.61/24"},
        {"id": 4, "role": None, "start_address": "192.0.2.90/24", "end_address": "192.0.2.99/24"},
    ],
    "available-ips": {1: [], 2: ["192.0.2.52/24", "192.0.2.53/24"], 3: ["192.0.2.61/24"], 4: []},
    "virtualization/virtual-machines": [
        {"id": 1, "name": "k3s-server-01", "cluster": {"name": "doku-lab"}, "custom_fields": {"proxmox_vmid": 310},
         "tags": [{"slug": "iac"}], "role": K3S, "status": {"value": "active"}, "device": {"name": "pve-core"}},
        {"id": 2, "name": "k3s-server-02", "cluster": {"name": "doku-lab"}, "custom_fields": {"proxmox_vmid": 311},
         "tags": [{"slug": "iac"}, {"slug": "needs-review"}], "role": K3S, "status": {"value": "planned"}, "device": None},
        {"id": 3, "name": "found", "cluster": {"name": "doku-lab"}, "custom_fields": {},
         "tags": [{"slug": "discovered"}], "role": None, "status": {"value": "active"}, "device": {"name": "pve-lab"}},
        {"id": 4, "name": "elsewhere", "cluster": {"name": "other"}, "custom_fields": {"proxmox_vmid": 312},
         "tags": [], "role": DNS, "status": {"value": "offline"}, "device": {"name": "pve-core"}},
    ],
    "dcim/devices": [{"id": 1, "name": "pve-core", "tags": []}, {"id": 2, "name": "switch", "tags": [{"slug": "needs-review"}]}],
}


class FakeNetBox:
    """GET only, the filters the scripts send, paged answers with absolute `next` links, the token checked."""

    def __init__(self, data):
        self.data, self.requests = data, []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status, payload):
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # noqa: N802
                server.requests.append((self.command, self.path, self.headers.get("Authorization")))
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    return self._send(403, {"detail": "Invalid token"})
                parts = urllib.parse.urlsplit(self.path)
                path = parts.path.removeprefix("/api/").strip("/")
                query = dict(urllib.parse.parse_qsl(parts.query))
                if path.startswith("ipam/ip-ranges/") and path.endswith("/available-ips"):
                    return self._send(200, [{"address": a} for a in server.data["available-ips"][int(path.split("/")[2])]])
                items = [i for i in server.data.get(path, []) if server.matches(path, i, query)]
                offset = int(query.pop("offset", 0))
                page = items[offset:offset + PAGE]
                more = offset + PAGE < len(items)
                link = f"http://{self.headers['Host']}{parts.path}?{urllib.parse.urlencode({**query, 'offset': offset + PAGE})}"
                self._send(200, {"count": len(items), "next": link if more else None, "previous": None, "results": page})

            def do_POST(self):  # noqa: N802
                server.requests.append((self.command, self.path, None))
                self._send(405, {})

            do_PATCH = do_PUT = do_DELETE = do_POST

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"

    @staticmethod
    def matches(path, item, query):
        for key, value in query.items():
            if key in ("limit", "offset"):
                continue
            if path == "ipam/ip-ranges" and key == "role":
                actual = (item.get("role") or {}).get("slug")
            elif path == "virtualization/virtual-machines" and key == "cluster":
                actual = item["cluster"]["name"]
            elif path == "dcim/device-roles" and key == "slug":
                actual = item["slug"]
            else:
                raise AssertionError(f"GET {path} ?{key}=: a filter this fake does not know")
            if str(actual) != value:
                return False
        return True

    def __enter__(self):
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.http.shutdown()
        self.http.server_close()


def wmill_stub():
    wmill = types.ModuleType("wmill")
    wmill.get_variable = lambda path: {"f/netbox/read_token": TOKEN}[path]
    return wmill


def load_script(name):
    spec = importlib.util.spec_from_file_location(f"windmill_netbox_{name}", FOLDER / f"{name}.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    assert script.NETBOX_URL == "https://netbox.doku-lab.net"
    return script


class NoNetBox:
    """Stands in for the fake NetBox where nothing may be read (the registry is down): no listener, no requests."""

    url = "http://127.0.0.1:9"
    requests = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


def run(name, data=DATA, registry_down=False, **kwargs):
    """main() of one script against a fake NetBox (none when the registry is down); returns its result, the pip
    commands and the requests."""
    pip = []

    def fake_run(argv, check):
        requirements = Path(argv[argv.index("-r") + 1]).read_text()
        pip.append((argv, requirements))
        if registry_down:  # what pip does when the index cannot be reached
            raise subprocess.CalledProcessError(1, argv)
        return types.SimpleNamespace(returncode=0)

    netbox = NoNetBox() if registry_down else FakeNetBox(copy.deepcopy(data))
    with mock.patch.dict(sys.modules, {"wmill": wmill_stub()}), netbox:
        script = load_script(name)
        script.NETBOX_URL = netbox.url  # the client accepts plain HTTP on loopback only
        path = list(sys.path)
        with mock.patch.object(script.subprocess, "run", fake_run):
            try:
                result = script.main(**kwargs)
            except RuntimeError as error:
                if not registry_down:
                    raise
                result = error
            finally:
                restored = sys.path == path
                sys.path[:] = path
        # The run's directory (the pip target's parent) is gone and the import path is as before, error or not.
        for argv, _ in pip:
            assert not Path(argv[argv.index("--target") + 1]).parent.exists(), "the run's directory is removed"
        assert restored, "the import path is restored"
        return result, pip, netbox.requests


def pinned_requirement():
    """The doku-netbox entry of requirements-doku.txt, after the index line when it is a registry pin (`==`); a release
    file (`doku-netbox @ <url>`) needs no index."""
    lines = (ROOT / "requirements-doku.txt").read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(("doku-netbox==", "doku-netbox @ ")))
    entry = [lines[start]]
    while entry[-1].endswith("\\"):
        entry.append(lines[start + len(entry)])
    if lines[start].startswith("doku-netbox=="):
        (index,) = [line for line in lines if line.startswith("--index-url ")]
        entry = [index, *entry]
    return "\n".join(entry) + "\n"


def pins():
    """Every script carries the same pinned install, equal to requirements-doku.txt, and no NetBox client of its own."""
    expected = pinned_requirement()
    installers = set()
    for name in SCRIPTS:
        text = (FOLDER / f"{name}.py").read_text()
        tree = ast.parse(text)
        (value,) = [node.value.value for node in tree.body if isinstance(node, ast.Assign)
                    and [t.id for t in node.targets if isinstance(t, ast.Name)] == ["DOKU_NETBOX"]]
        assert value == expected, f"{name}: DOKU_NETBOX differs from requirements-doku.txt"
        (installer,) = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "doku_netbox"]
        installers.add(ast.unparse(installer))
        assert "urllib" not in text and "Authorization" not in text, f"{name}: a NetBox client of its own"
        assert "from doku_netbox.client import NetBox" in text, name
    assert len(installers) == 1, "the three scripts install doku-netbox the same way"


def install_command(pip):
    ((argv, requirements),) = pip
    assert argv[1:4] == ["-m", "pip", "install"]
    for flag in ("--isolated", "--require-hashes", "--no-deps", "--target"):
        assert flag in argv, flag
    assert argv[argv.index("--only-binary") + 1] == ":all:"
    assert "--extra-index-url" not in argv and "--index-url" not in argv, "the index comes from the pinned lines only"
    assert requirements == pinned_requirement()


def installer():
    """Each script's installer on its own: the pinned install, the library first on the import path inside the block,
    the path and the run's directory as before afterwards. No NetBox is read."""
    for name in SCRIPTS:
        pip = []

        def fake_run(argv, check):
            pip.append((argv, Path(argv[argv.index("-r") + 1]).read_text()))
            return types.SimpleNamespace(returncode=0)

        with mock.patch.dict(sys.modules, {"wmill": wmill_stub()}):
            script = load_script(name)
        path = list(sys.path)
        with mock.patch.object(script.subprocess, "run", fake_run), script.doku_netbox():
            ((argv, _),) = pip
            target = argv[argv.index("--target") + 1]
            assert sys.path[0] == target and sys.path[1:] == path, f"{name}: the library first on the import path"
            assert Path(target).parent.is_dir()
        install_command(pip)
        assert sys.path == path, f"{name}: the import path is restored"
        assert not Path(target).parent.exists(), f"{name}: the run's directory is removed"


def next_free():
    result, pip, requests = run("next_free", role="k3s-server", cluster="doku-lab")
    install_command(pip)
    assert result == {
        "role": "k3s-server", "cluster": "doku-lab",
        # Ranges in address order; .40-.41 is full, so the proposal comes from the next range.
        "address": "192.0.2.52/24", "free_addresses": 2, "ranges": ["192.0.2.40-192.0.2.41", "192.0.2.50-192.0.2.59"],
        # 310 and 311 are used in doku-lab; 312 only in another cluster; a machine without the custom field counts as none.
        "vmid": 312, "free_vmids": 4,
        "gateway": "192.0.2.1", "dns_servers": ["192.0.2.53"],
        "proxmox_hosts": ["pve-core"], "minimum": {"cores": 2, "memory_mb": 4096}, "opentofu_root": "terraform/stacks/k3s",
        "note": result["note"],
    }, result
    assert result["note"].startswith("Read-only proposal") and "nothing is reserved" in result["note"]
    assert {method for method, _, _ in requests} == {"GET"}, "the inventory is only read"
    assert all(auth == f"Bearer {TOKEN}" for _, _, auth in requests)
    assert any("offset=" in path for _, path, _ in requests), "pagination followed"
    read = [urllib.parse.urlsplit(path).path for _, path, _ in requests]
    assert "/api/dcim/device-roles/" in read and read.index("/api/dcim/device-roles/") < read.index("/api/extras/config-contexts/"), \
        "the library reads the role's id first (one endpoint more than the former copy)"

    # The library's behaviour where the former copy differed (audit A1-04).
    data = copy.deepcopy(DATA)
    data["extras/config-contexts"].append({"id": 4, "name": "media", "roles": [{"id": 9}], "data": {"provisioning": {
        "vmid_range": [330, 331], "opentofu_root": "terraform/stacks/media"}}})  # role by id only; no hosts, no minimum
    data["ipam/ip-ranges"].append({"id": 5, "role": {"id": 9, "slug": "media"}, "start_address": "192.0.2.70/24",
                                   "end_address": "192.0.2.71/24"})
    data["available-ips"][5] = ["192.0.2.70/24"]
    result, _, _ = run("next_free", data, role="media", cluster="doku-lab")
    assert (result["vmid"], result["address"], result["opentofu_root"]) == (330, "192.0.2.70/24", "terraform/stacks/media")
    assert result["proxmox_hosts"] is None and result["minimum"] is None, "missing rule keys are null, not a KeyError"

    data["extras/config-contexts"].append({"id": 5, "name": "bare", "roles": [{"id": 10, "slug": "bare"}],
                                           "data": {"provisioning": {"opentofu_root": "x"}}})
    for role, message in (("bare", "no vmid_range"), ("nobody", "no provisioning rules")):
        try:
            run("next_free", data, role=role, cluster="doku-lab")
        except ValueError as error:  # doku_netbox.allocation.AllocationError
            assert message in str(error), error
        else:
            raise AssertionError(f"{role}: no error")


def list_roles():
    result, pip, requests = run("list_roles")
    install_command(pip)
    assert result == [
        {"role": "dns", "name": "DNS", "opentofu_root": "terraform/stacks/dns", "ansible_group": None, "vmid_range": [320, 321],
         "proxmox_hosts": ["pve-infra"], "minimum": {"cores": 1}, "address_range": "192.0.2.60/24 - 192.0.2.61/24"},
        {"role": "k3s-server", "name": "k3s server", "opentofu_root": "terraform/stacks/k3s", "ansible_group": "k3s_servers",
         "vmid_range": [310, 315], "proxmox_hosts": ["pve-core"], "minimum": {"cores": 2, "memory_mb": 4096},
         # the last range of the role in NetBox's order, as before
         "address_range": "192.0.2.40/24 - 192.0.2.41/24"},
    ], result
    assert {method for method, _, _ in requests} == {"GET"}


def inventory_summary():
    result, pip, requests = run("inventory_summary")
    install_command(pip)
    assert result == {
        "devices": 2, "virtual_machines": 4, "defined_in_git": 2, "discovered": 1, "needs_review": 2,
        "by_role": {"dns": 1, "k3s-server": 2, "none": 1},
        "by_status": {"active": 2, "offline": 1, "planned": 1},
        "by_host": {"none": 1, "pve-core": 2, "pve-lab": 1},
    }, result
    assert {method for method, _, _ in requests} == {"GET"}


def registry_down():
    """Without the forge's release download the scripts stop before NetBox with a message naming it, not a traceback."""
    for name in SCRIPTS:
        error, pip, requests = run(name, registry_down=True)
        assert isinstance(error, RuntimeError) and "release on DokuLab's forge (https://git.doku-lab.net/doku-automation/doku-netbox-sdk/releases)" in str(error), error
        assert error.__cause__ is None and error.__suppress_context__, "no chained traceback"
        assert len(pip) == 1 and requests == [], f"{name}: NetBox is not read without the library"
        assert "git.doku-lab.net" in (FOLDER / f"{name}.py").read_text().split('"""')[1], f"{name}: the docstring names the forge"
    assert "ADR-005" in (ROOT / "windmill/README.md").read_text() and "release download" in (ROOT / "windmill/README.md").read_text()


def main():
    pins()
    installer()
    registry_down()
    # From here on a fake NetBox on loopback.
    if os.environ.get("MERGE_GATE_NO_LOOPBACK") == "1":  # the merge gate's steps unit denies localhost (TASK-064)
        print("SKIPPED scripts against the fake NetBox: no loopback in the merge gate's steps unit (CI runs it)")
        print("PASS: Windmill NetBox scripts pin and install doku-netbox from requirements-doku.txt's lines, and stop "
              "with the registry named when it is down (no loopback here)")
        return
    next_free()
    list_roles()
    inventory_summary()
    print("PASS: Windmill NetBox scripts on the hash-pinned doku-netbox (install from requirements-doku.txt's lines, the "
          "library's client and next_free), read-only, outputs unchanged in shape")


if __name__ == "__main__":
    main()
