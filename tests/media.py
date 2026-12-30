#!/usr/bin/env python3
"""Offline tests for the media services (TASK-036): one container per service, pinned native installs, firewall,
the NAS boundary (Jellyfin reads, three library directories written by their tool),
connections against fake APIs, routes, Make guards. No container, no network."""
import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import tempfile
import urllib.parse
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
import sys  # noqa: E402
sys.path.append(str(Path(__file__).resolve().parent))  # tests/vm_module.py
from vm_module import assert_container_module  # noqa: E402
ROLE = ROOT / "ansible/roles/media_service"
SECRETS = {name: f"synthetic-{name.lower()}-" + "x" * 32 for name in (
    "MEDIA_ADMIN_PASSWORD", "RADARR_API_KEY", "SONARR_API_KEY", "PROWLARR_API_KEY", "SEERR_API_KEY",
    "PG_APP_SEERR_PASSWORD", "PG_APP_RADARR_PASSWORD", "PG_APP_SONARR_PASSWORD", "PG_APP_PROWLARR_PASSWORD")}
SERVICES = {"jellyfin": "192.168.0.81", "seerr": "192.168.0.82", "radarr": "192.168.0.83", "sonarr": "192.168.0.84", "prowlarr": "192.168.0.85",
            "flaresolverr": "192.168.0.86"}
# Prowlarr's helper (#601): internal only, no route, no database.
ROUTED = {name: address for name, address in SERVICES.items() if name != "flaresolverr"}
VARS = yaml.safe_load((ROOT / "ansible/vars/media.yml").read_text())
DEFAULTS = (ROLE / "defaults/main.yml").read_text()


def render(template, service):
    """Renders one template of the role for one container, with the inventory the OpenTofu root gives."""
    with tempfile.TemporaryDirectory() as directory:
        out = Path(directory) / "out"
        inventory = Path(directory) / "inventory.json"
        inventory.write_text(json.dumps({"all": {"children": {"media": {"hosts": {
            name: {"ansible_host": address, "ansible_connection": "local", "media_service": name} for name, address in SERVICES.items()}}}}}))
        play = Path(directory) / "render.yml"
        play.write_text(yaml.safe_dump([{
            "hosts": service, "gather_facts": False,
            "vars_files": [str(ROLE / "defaults/main.yml"), str(ROOT / "ansible/vars/media.yml")],
            "tasks": [{"ansible.builtin.template": {"src": str(ROLE / "templates" / template), "dest": str(out)}}]}]))
        result = subprocess.run([str(ROOT / ".venv/bin/ansible-playbook"), "-i", str(inventory), str(play)],
                                capture_output=True, text=True, env={**os.environ, "ANSIBLE_NOCOLOR": "1", **SECRETS})
        assert result.returncode == 0, result.stdout + result.stderr
        return out.read_text()


def test_pinned_native_installs():
    assert set(VARS["media_versions"]) == set(SERVICES) | {"node"}
    assert set(VARS["media_checksums"]) == {"seerr", "node", "radarr", "sonarr", "prowlarr", "flaresolverr"}, "every download has its checksum"
    assert all(re.fullmatch(r"[0-9a-f]{64}", value) for value in VARS["media_checksums"].values())
    assert not any("latest" in str(value) for value in VARS["media_versions"].values())
    tasks = {name: (ROLE / f"tasks/{name}.yml").read_text() for name in ("arr", "jellyfin", "seerr", "flaresolverr")}
    # Seerr compares the tag built into the page with the one the server reports: both come from the pinned version.
    assert 'export COMMIT_TAG="{{ media_versions.seerr }}"' in tasks["seerr"], "the build bakes the version as its tag"
    assert 'dest: "/opt/seerr-{{ media_versions.seerr }}/committag.json"' in tasks["seerr"] and \
        "{'commitTag': media_versions.seerr}" in tasks["seerr"], \
        "the server reads its tag from committag.json, not its environment (else: a permanent 'Seerr has been updated' window)"
    assert tasks["arr"].count("checksum:") == 1 and tasks["seerr"].count("checksum:") == 2
    assert 'name: "jellyfin={{ media_versions.jellyfin }}"' in tasks["jellyfin"] and "selection: hold" in tasks["jellyfin"]
    assert "docker" not in "".join(tasks.values()).lower(), "no container runtime inside the containers"
    assert "qbittorrent" not in DEFAULTS.split("\n", 3)[3] and "qbittorrent" not in "".join(tasks.values()), "qBittorrent is the NAS's own"
    for name in ("radarr", "sonarr", "prowlarr"):
        unit = render("arr.service.j2", name)
        assert "User=media" in unit and "NoNewPrivileges=true" in unit and f"-data=/var/lib/{name}" in unit
    assert "runuser -u {{ media_user }}" in tasks["seerr"] and "become" not in tasks["seerr"], "the containers have no sudo"


def test_settings_and_secrets():
    for name in ("radarr", "sonarr", "prowlarr"):
        text = render("arr.env.j2", name)
        prefix = name.upper()
        settings = dict(line.split("=", 1) for line in text.splitlines() if "=" in line and not line.startswith("#"))
        assert settings[f"{prefix}__POSTGRES__HOST"] == "192.168.0.60" and settings[f"{prefix}__POSTGRES__MAINDB"] == name
        assert settings[f"{prefix}__POSTGRES__LOGDB"] == f"{name}_log" and settings[f"{prefix}__POSTGRES__USER"] == name
        assert settings[f"{prefix}__POSTGRES__PASSWORD"] == SECRETS[f"PG_APP_{prefix}_PASSWORD"]
        assert settings[f"{prefix}__AUTH__APIKEY"] == SECRETS[f"{prefix}_API_KEY"][:32], "exactly 32 characters"
        assert settings[f"{prefix}__AUTH__METHOD"] == "Forms" and settings[f"{prefix}__SERVER__URLBASE"] == f"/{name}"
        assert settings[f"{prefix}__UPDATE__AUTOMATICALLY"] == "False", "versions change in Git"
    seerr = dict(line.split("=", 1) for line in render("seerr.env.j2", "seerr").splitlines() if "=" in line and not line.startswith("#"))
    assert seerr["DB_TYPE"] == "postgres" and seerr["DB_HOST"] == "192.168.0.60" and seerr["DB_USE_SSL"] == "true"
    assert seerr["DB_PASS"] == SECRETS["PG_APP_SEERR_PASSWORD"] and seerr["CONFIG_DIRECTORY"] == "/var/lib/seerr"
    # No secret has a value in Git: the role reads them from the environment and writes them root-only.
    assert DEFAULTS.count("lookup('ansible.builtin.env'") == 9
    for tasks in ("arr", "seerr"):
        text = (ROLE / f"tasks/{tasks}.yml").read_text()
        block = text[text.index("- name: Write the settings"):text.index("- name: Write the unit")]
        assert 'mode: "0600"' in block and "no_log: true" in block


def test_firewall():
    lan, tools = "192.168.0.0/24", {"radarr": 7878, "sonarr": 8989, "prowlarr": 9696, "flaresolverr": 8191}
    for name, port in {"jellyfin": 8096, "seerr": 5055}.items():
        text = render("firewall.nft.j2", name)
        assert "policy drop" in text and f"ip saddr {lan} tcp dport {port} accept" in text, "their own sign-in, for the LAN"
    nodes_and_workstations = {"192.168.0.40/29", "192.168.0.48/31", "192.168.0.30/32"}
    for name, port in tools.items():
        text = render("firewall.nft.j2", name)
        (rule,) = [line for line in text.splitlines() if f"tcp dport {port} accept" in line]
        sources = set(re.search(r"\{ (.+) \}", rule).group(1).split(", "))
        if name == "flaresolverr":
            # #601 review 1: an unauthenticated browser that fetches any address: Prowlarr, the workstation, the nodes.
            assert sources == nodes_and_workstations | {f"{SERVICES['prowlarr']}/32"}, sources
        else:
            assert sources == nodes_and_workstations | {f"{a}/32" for a in ROUTED.values()}, sources
            assert f"{SERVICES['flaresolverr']}/32" not in sources, "no other container admits FlareSolverr's"
        assert lan not in rule, "the tools answer Traefik (after Authentik), each other and the workstation only"
        assert all(s.endswith("/32") for s in sources - {"192.168.0.40/29", "192.168.0.48/31"}), "one host each"
        assert f"ip saddr {lan} tcp dport 22 accept" in text and "8080" not in text


def configure_binds(script):
    """Every container the mounts script configures, with its binds: {container: {target: (source, read_only)}}."""
    joined = re.sub(r"\\\n\s*", " ", script)
    binds = {}
    for line in joined.splitlines():
        match = re.match(r'\s*configure "\$(\w+)" (.+)', line)
        if not match:
            continue
        container, arguments = match.groups()
        assert container not in binds, f"{container} configured twice"
        binds[container] = {}
        for source, target, options in re.findall(r'-mp\d+ "([^",]+),mp=([^",]+)((?:,[^"]*)?)"', arguments):
            binds[container][target] = (source, options == ",ro=1")
            assert options in ("", ",ro=1"), options
    return binds


def test_the_nas_boundary():
    """Jellyfin reads; downloads are read-only everywhere; only Movies (Radarr), Series and Animes (Sonarr) of the
    library are writable, each only in its tool; nothing else of the NAS reaches a container."""
    script = (ROOT / "scripts/pve-media-mounts.sh").read_text()
    lines = [line for line in script.splitlines() if not line.lstrip().startswith("#")]
    table = re.search(r"MOUNTS=\(\n(.*?)\n\)", script, re.S).group(1)
    mounts = {point: (share, mode) for share, point, mode in re.findall(r'"(\S+) (\$\w+) (ro|rw)"', table)}
    assert mounts == {
        "$library": ("/mnt/tank/plex_media", "ro"),
        "$library_rw": ("/mnt/tank/plex_media", "rw"),
        "$complete": ("/mnt/fastpool/downloads/complete", "ro"),
    }, mounts
    assert len(re.findall(r'"\S+ \$\w+ (?:ro|rw)"', table)) == 3, "one entry per mount point"
    # The parent downloads share is neither mounted nor in fstab: while it is exported, NFSv4 shows its empty
    # directory instead of the child dataset. Its old line is removed (exactly that share on that point), and an
    # empty `complete` is refused before any container changes.
    assert "/mnt/fastpool/downloads " not in table and "retired=/mnt/media-nas/downloads\n" in script
    assert 'umount "$retired"' in script and """'!($1 == s && $2 == p)' /etc/fstab""" in script
    empty = script.index('if [ -z "$(ls -A "$complete")" ]; then')
    assert "must not be exported to this node" in script[empty:empty + 400] and empty < script.index("configure() {")
    # The fstab line carries the table's mode; another line for the same point is refused, not rewritten; the
    # mounted mode must be the table's (a read-only share that came up writable still fails, and the reverse).
    fstab = next(line for line in lines if " nfs " in line and "line=" in line)
    assert ' nfs $mode,nofail,' in fstab
    assert '"$present" != "$line"' in script and "/etc/fstab has another line for $point" in script
    assert '[ "$actual" = "$mode" ] || { echo "$point is mounted $actual, the table says $mode"' in script
    assert '[ "$source" = "$nas:$share" ]' in script, "the right export on each point"
    assert "is it exported to this node on the NAS?" in script, "an absent export (complete) stops the run"
    assert "chattr +i" in script, "nothing is written under an absent share"
    # Read-write directories must exist and be writable already; nothing is created on the NAS.
    assert re.search(r'\[ -d "\$library_rw/\$dir" \] \|\| \{ echo .*refused', script)
    assert re.search(r'\[ -w "\$library_rw/\$dir" \] \|\| \{ echo .*read-only', script)
    for line in lines:
        if re.search(r"\b(mkdir|touch|chown|chmod|rm|mv|cp)\b", line):
            assert not re.search(r"\$(library|library_rw|downloads|complete)\b", line) or "mkdir -p \"$point\"" in line, line
    assert script.index('[ -w "$library_rw/$dir" ]') < script.index("configure() {"), "checked before any container changes"
    assert re.search(r"RW_RADARR=\(Movies\) RW_SONARR=\(Series Animes\)", script)

    binds = configure_binds(script)
    assert binds == {
        "jellyfin": {"/media/plex": ("$library", True), "/data/media": ("$area", True)},
        "radarr": {"/downloads/complete": ("$complete", True), "/data/media": ("$area", False),
                   "/media/library/Movies": ("$library_rw/Movies", False)},
        "sonarr": {"/downloads/complete": ("$complete", True), "/data/media": ("$area", False),
                   "/media/library/Series": ("$library_rw/Series", False), "/media/library/Animes": ("$library_rw/Animes", False)},
    }, binds
    # Seerr and Prowlarr get no NAS path: they are not even arguments of the script.
    assert "seerr" not in script.lower().split("set -euo pipefail")[1] and "prowlarr" not in script.lower()
    jellyfin = next(line for line in lines if line.startswith('configure "$jellyfin"'))
    assert "-dev0" in jellyfin
    assert "$area/recycle" in script, "the recycling bin is in the test area, outside the library"
    assert not re.search(r"\b(pct destroy|qm destroy|rm -rf|pveum)\b", script)
    # Jellyfin refuses to start on an empty library instead of dropping it from its database.
    jellyfin_tasks = (ROLE / "tasks/jellyfin.yml").read_text()
    assert "ExecStartPre=" in jellyfin_tasks and "is empty: the NAS share is not mounted" in jellyfin_tasks
    assert [library["path"] for library in VARS["media_nas_libraries"]] == ["Movies", "Series", "Animes"]
    # The import paths media-connect.py configures are the targets bound read-write here.
    makefile = (ROOT / "Makefile").read_text()
    library = re.search(r"^MEDIA_LIBRARY := (\S+)$", makefile, re.M).group(1)
    assert {f"{library}/{d}" for d in ("Movies", "Series", "Animes")} == {
        target for container in ("radarr", "sonarr") for target, (_, ro) in binds[container].items() if not ro and target != "/data/media"}
    recycle = re.search(r"^MEDIA_RECYCLE_BIN := (\S+)$", makefile, re.M).group(1)
    assert recycle.startswith("/data/media/") and not recycle.startswith(library), "the bin is outside the library"
    # make media-status shows every node mount of the table and the binds of Radarr and Sonarr.
    status = (ROOT / "scripts/media-status.sh").read_text()
    points = dict(re.findall(r"^(\w+)=(/mnt/media-nas/[\w-]+)", script.replace(" ", "\n"), re.M))
    node_line = next(line for line in status.splitlines() if line.startswith('remote "$node"'))
    assert re.findall(r"/mnt/media-nas/[\w-]+", node_line) == [points[p.lstrip("$")] for p in mounts], node_line
    assert "/downloads/complete" in status and "/media/library/*" in status and "ls /downloads " not in status
    assert "media_downloads" not in DEFAULTS, "no stale default: the bind is /downloads/complete"
    edge = (ROOT / "terraform/stacks/edge/terraform.tfvars.example").read_text()
    proxies = re.search(r"^MEDIA_EDGE_PROXIES := (\S+)$", makefile, re.M).group(1).split(",")
    assert proxies == re.findall(r'ipv4 = "([\d.]+)/24"', edge), "Jellyfin's known proxies are the edge containers"


class FakeMedia:
    """The applications' APIs as media-connect.py uses them, with the state the lead read on 2026-12-09."""

    def __init__(self, module, test_files=False):
        self.m = module
        self.writes = []
        self.requests = []
        mm = lambda unmonitor: {"id": 1, "recycleBin": "", "recycleBinCleanupDays": 7, "deleteEmptyFolders": False,
                                unmonitor: False, "setPermissionsLinux": False, "copyUsingHardlinks": True}
        self.arr = {
            "radarr": {"rootfolder": [{"id": 1, "path": "/data/media/test-movies", "unmappedFolders": []}],
                       "movie": [{"id": 7, "title": "Big Buck Bunny", "path": "/data/media/test-movies/Big Buck Bunny (2008)",
                                  "hasFile": test_files, "sizeOnDisk": 0}],
                       "config/mediamanagement": mm("autoUnmonitorPreviouslyDownloadedMovies")},
            "sonarr": {"rootfolder": [{"id": 1, "path": "/data/media/test-series", "unmappedFolders": []}],
                       "series": [{"id": 3, "title": "Pioneer One", "path": "/data/media/test-series/Pioneer One",
                                   "statistics": {"episodeFileCount": 0, "sizeOnDisk": 0}}],
                       "config/mediamanagement": mm("autoUnmonitorPreviouslyDownloadedEpisodes")},
        }
        self.encoding = {"HardwareAccelerationType": "none"}
        self.network = {"KnownProxies": []}
        self.seerr = {"radarr": [{"id": 0, "name": "Radarr", "activeDirectory": "/data/media/test-movies"}],
                      "sonarr": [{"id": 0, "name": "Sonarr", "activeDirectory": "/data/media/test-series"}]}
        # Prowlarr's tags, indexer proxies and indexers (#800): an operator's tag, a foreign proxy carrying it, two
        # indexers. The proxy schema as Prowlarr's FlareSolverrSettings declares it (host, request timeout 60).
        self.prowlarr = {
            "tag": [{"id": 1, "label": "private"}],
            "indexerProxy": [{"id": 4, "name": "Tunnel", "implementation": "Socks5", "configContract": "Socks5Settings",
                              "fields": [{"name": "host", "value": "192.0.2.9"}, {"name": "port", "value": 1080}], "tags": [1]}],
            "indexer": [{"id": 11, "name": "Public tracker", "tags": []}, {"id": 12, "name": "Private tracker", "tags": [1]}],
        }
        self.proxy_schema = [
            {"name": "", "implementation": "Http", "configContract": "HttpSettings", "fields": [{"name": "host", "value": ""}], "tags": []},
            {"name": "", "implementation": "FlareSolverr", "implementationName": "FlareSolverr", "configContract": "FlareSolverrSettings",
             "fields": [{"name": "host", "value": "http://localhost:8191/"}, {"name": "requestTimeout", "value": 60}], "tags": []}]

    def __call__(self, method, url, body=None, headers=None, opener=None, expect=None, form=False):
        path = urllib.parse.urlsplit(url).path
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        self.requests.append((method, path, query))
        if method != "GET" and not path.endswith(("/auth/login", "/AuthenticateByName", "/Logout", "/library/sync")):
            self.writes.append((method, path, query, body))
        if ":8080" in url:
            assert path == "/api/v2/auth/login", "nothing but the sign-in reaches qBittorrent"
            return "Ok."
        match = re.search(r"/(radarr|sonarr|prowlarr)/api/v\d/(.+)$", path)
        if match:
            name, rest = match.groups()
            if rest == "config/host":
                return {"id": 1, "username": "admin"}
            if rest == "downloadclient":
                return [{"implementation": "QBittorrent"}]
            if rest == "applications":
                return [{"implementation": "Radarr"}, {"implementation": "Sonarr"}]
            if name == "prowlarr":
                return self.prowlarr_api(method, rest, body)
            state = self.arr[name]
            if rest in state and method == "GET":
                return json.loads(json.dumps(state[rest]))
            if rest == "rootfolder" and method == "POST":
                state["rootfolder"].append({"id": len(state["rootfolder"]) + 10, "path": body["path"], "unmappedFolders": []})
                return {}
            if rest.startswith("config/mediamanagement/") and method == "PUT":
                state["config/mediamanagement"] = body
                return body
            kind, _, ident = rest.partition("/")
            if method == "DELETE" and kind in state:
                state[kind] = [entry for entry in state[kind] if str(entry["id"]) != ident]
                return None
            raise AssertionError(f"unexpected {method} {path}")
        if ":8096" in url:
            if path == "/System/Info/Public":
                return {"StartupWizardCompleted": True}
            if path == "/Users/AuthenticateByName":
                return {"AccessToken": "token"}
            if path == "/Library/VirtualFolders":
                return [{"Name": "Test movies", "Locations": ["/data/media/test-movies"]},
                        {"Name": "Test series", "Locations": ["/data/media/test-series"]},
                        *({"Name": n, "Locations": [f"/media/plex/{n}"]} for n in ("Movies", "Series", "Animes"))]
            if path == "/System/Configuration/encoding":
                if method == "POST":
                    self.encoding = body
                return dict(self.encoding)
            if path == "/System/Configuration/network":
                if method == "POST":
                    self.network = body
                return dict(self.network)
            if path == "/Sessions/Logout":
                return None
            raise AssertionError(f"unexpected {method} {path}")
        if ":5055" in url:
            rest = path.split("/api/v1/", 1)[1]
            if rest == "settings/public":
                return {"initialized": True}
            if rest == "settings/jellyfin/library/sync":
                return []
            if rest == "settings/jellyfin":
                return {"externalHostname": "https://jellyfin.doku-lab.net"}
            name, _, ident = rest.removeprefix("settings/").partition("/")
            if method == "GET" and name in self.seerr:
                return json.loads(json.dumps(self.seerr[name]))
            if method == "PUT" and name in self.seerr:
                assert "id" not in body, "Seerr refuses a body with the server's id (read-only, seen live 2026-12-09)"
                self.seerr[name] = [dict(body, id=server["id"]) if str(server["id"]) == ident else server for server in self.seerr[name]]
                return body
            raise AssertionError(f"unexpected {method} {path}")
        raise AssertionError(f"unexpected {method} {url}")


    def prowlarr_api(self, method, rest, body):
        state = self.prowlarr
        kind, _, ident = rest.partition("/")
        if method == "GET" and rest in state:
            return json.loads(json.dumps(state[rest]))
        if method == "GET" and rest == "indexerProxy/schema":
            return json.loads(json.dumps(self.proxy_schema))
        if method == "POST" and rest == "tag":
            assert set(body) == {"label"}, body
            tag = {"id": max(t["id"] for t in state["tag"]) + 1, "label": body["label"]}
            state["tag"].append(tag)
            return dict(tag)
        if method in ("POST", "PUT") and kind == "indexerProxy" and getattr(self, "unresolved", False):
            # Prowlarr's own test of the proxy, as seen live on 2026-12-23 (#800)
            raise self.m.Failed(f"{method} http://192.168.0.83:9696/prowlarr/api/v1/{rest}: HTTP 400: "
                                     '[{"errorMessage": "Unable to connect to proxy: Name or service not known '
                                     '(flaresolverr:8191)"}]')
        if method == "POST" and rest == "indexerProxy":
            assert "id" not in body and all(t in [x["id"] for x in state["tag"]] for t in body["tags"]), body
            state["indexerProxy"].append(dict(json.loads(json.dumps(body)), id=max(p["id"] for p in state["indexerProxy"]) + 1))
            return body
        if method == "PUT" and kind == "indexerProxy" and ident:
            assert str(body["id"]) == ident, (ident, body)
            state["indexerProxy"] = [json.loads(json.dumps(body)) if str(p["id"]) == ident else p for p in state["indexerProxy"]]
            return body
        raise AssertionError(f"unexpected {method} prowlarr {rest}")


def load_connect():
    env = {**SECRETS, "MEDIA_ADMIN_USER": "admin", "SEERR_API_KEY": SECRETS["MEDIA_ADMIN_PASSWORD"] + "seerr",
           "MEDIA_TEST_MOVIES": "/data/media/test-movies", "MEDIA_TEST_SERIES": "/data/media/test-series",
           "MEDIA_LIBRARY": "/media/library", "MEDIA_RECYCLE_BIN": "/data/media/recycle", "MEDIA_GPU": "yes",
           "MEDIA_EDGE_PROXIES": "192.168.0.72,192.168.0.73", "MEDIA_ADDRESSES": json.dumps(SERVICES),
           "MEDIA_QBIT_URL": "http://192.168.0.13:8080", "MEDIA_QBIT_USERNAME": "user", "MEDIA_QBIT_PASSWORD": "synthetic-qbit",
           "MEDIA_URL": "https://media.doku-lab.net", "MEDIA_JELLYFIN_URL": "https://jellyfin.doku-lab.net",
           "MEDIA_NAS_LIBRARIES": json.dumps(VARS["media_nas_libraries"])}
    saved = dict(os.environ)
    os.environ.update(env)
    try:
        spec = importlib.util.spec_from_file_location("media_connect", ROOT / "scripts/media-connect.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        os.environ.clear()
        os.environ.update(saved)
    return module


def run_connect(module, fake):
    module.call = fake
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        module.main()
    return output.getvalue()


def test_connections_protect_the_library():
    module = load_connect()
    fake = FakeMedia(module)
    first = run_connect(module, fake)
    radarr, sonarr = fake.arr["radarr"], fake.arr["sonarr"]
    assert [f["path"] for f in radarr["rootfolder"]] == ["/media/library/Movies"], radarr["rootfolder"]
    assert [f["path"] for f in sonarr["rootfolder"]] == ["/media/library/Series", "/media/library/Animes"]
    assert radarr["movie"] == [] and sonarr["series"] == [], "the stale test items are gone from the lists"
    for name, unmonitor in (("radarr", "autoUnmonitorPreviouslyDownloadedMovies"), ("sonarr", "autoUnmonitorPreviouslyDownloadedEpisodes")):
        config = fake.arr[name]["config/mediamanagement"]
        assert config["recycleBin"] == "/data/media/recycle" and config["recycleBinCleanupDays"] == 0
        assert config["deleteEmptyFolders"] is False and config[unmonitor] is True and config["setPermissionsLinux"] is False
        assert config["copyUsingHardlinks"] is True, "left as it is: the applications fall back to a copy"
    assert fake.seerr["radarr"][0]["activeDirectory"] == "/media/library/Movies"
    assert fake.seerr["sonarr"][0]["activeDirectory"] == "/media/library/Series"
    assert fake.seerr["sonarr"][0]["activeAnimeDirectory"] == "/media/library/Animes"
    assert "preventSearch" not in fake.seerr["radarr"][0], "Seerr's own default is left alone"
    assert fake.network["KnownProxies"] == ["192.168.0.72", "192.168.0.73"]
    assert fake.encoding["EnableTonemapping"] is False and fake.encoding["EnableVppTonemapping"] is False
    assert fake.encoding["HardwareAccelerationType"] == "vaapi"
    deletes = [(path, query) for method, path, query, _ in fake.writes if method == "DELETE"]
    assert all(query.get("deleteFiles") == ["false"] for path, query in deletes if "/rootfolder/" not in path), deletes
    assert len(deletes) == 4, deletes
    # Nothing that fetches or adds titles: no indexer, no movie or series added, no import, no command (search).
    for method, path, _, _ in fake.writes:
        assert not re.search(r"/(indexer|command|movie|series|importlist|manualimport|movie/import|series/import)$", path), path
        assert not (method == "POST" and re.search(r"/(movie|series)\b", path)), path
    assert "changed: radarr: root folder /media/library/Movies" in first
    # A second run writes nothing.
    fake.writes.clear()
    second = run_connect(module, fake)
    assert fake.writes == [] and "changed:" not in second, (fake.writes, second)


def test_connections_keep_a_test_folder_with_files():
    module = load_connect()
    fake = FakeMedia(module, test_files=True)
    output = run_connect(module, fake)
    assert [f["path"] for f in fake.arr["radarr"]["rootfolder"]] == ["/data/media/test-movies", "/media/library/Movies"]
    assert fake.arr["radarr"]["movie"] and "review: radarr: test root folder /data/media/test-movies kept" in output
    assert not any(method == "DELETE" and "/radarr/" in path for method, path, _, _ in fake.writes)


def test_connections_flaresolverr_proxy():
    """#800: the tag flaresolverr and one FlareSolverr indexer proxy carrying it, from Prowlarr's schema: created when
    absent, nothing written on a second run, host and tag corrected when they differ (the other fields and tags kept),
    two FlareSolverr proxies refused. The plan reads only and names the tag and the proxy. Indexers and the foreign
    proxy are never written: no PUT, POST or DELETE on /indexer, none on another proxy, no tag removed."""
    module = load_connect()

    def untouched(fake, before):
        assert fake.prowlarr["indexer"] == before["indexer"], "indexers are the operator's"
        assert [p for p in fake.prowlarr["indexerProxy"] if p["id"] == 4] == [p for p in before["indexerProxy"] if p["id"] == 4]
        assert {t["id"] for t in before["tag"]} <= {t["id"] for t in fake.prowlarr["tag"]}, "no tag removed"
        for method, path, _, _ in fake.writes:
            if "/prowlarr/" not in path:
                continue
            assert method != "DELETE", (method, path)
            assert not re.search(r"/api/v1/indexer(/|$)", path), ("an indexer written", method, path)
            assert not path.endswith("/indexerProxy/4"), ("the foreign proxy written", method, path)

    def ours(fake):
        (proxy,) = [p for p in fake.prowlarr["indexerProxy"] if p["implementation"] == "FlareSolverr"]
        return proxy, {f["name"]: f["value"] for f in proxy["fields"]}

    # The plan, before anything exists: reads only, names the tag and the proxy, and nothing else.
    fake = FakeMedia(module)
    before = json.loads(json.dumps(fake.prowlarr))
    module.call = fake
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        module.plan()
    assert fake.writes == [] and all(method == "GET" for method, _, _ in fake.requests), fake.requests
    assert all("/prowlarr/" in path for _, path, _ in fake.requests), "the plan asks Prowlarr only"
    assert output.getvalue().splitlines() == [
        "plan: prowlarr: tag flaresolverr",
        "plan: prowlarr: indexer proxy FlareSolverr (http://flaresolverr:8191/, tag flaresolverr)",
        "plan: 2 change(s) in Prowlarr's tag and indexer proxy; nothing written"], output.getvalue()

    # Created when absent.
    first = run_connect(module, fake)
    tag = next(t for t in fake.prowlarr["tag"] if t["label"] == "flaresolverr")
    proxy, fields = ours(fake)
    assert proxy["name"] == "FlareSolverr" and proxy["tags"] == [tag["id"]] and proxy["configContract"] == "FlareSolverrSettings"
    assert fields == {"host": "http://flaresolverr:8191/", "requestTimeout": 60}, "Prowlarr's default timeout"
    assert "changed: prowlarr: tag flaresolverr" in first
    assert "changed: prowlarr: indexer proxy FlareSolverr (http://flaresolverr:8191/, tag flaresolverr)" in first
    untouched(fake, before)

    # A second run writes nothing; the plan then has nothing to say.
    fake.writes.clear()
    second = run_connect(module, fake)
    assert fake.writes == [] and "changed:" not in second, (fake.writes, second)
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        module.plan()
    assert output.getvalue().splitlines() == ["plan: 0 change(s) in Prowlarr's tag and indexer proxy; nothing written"]

    # The host and the tag corrected when they differ; the timeout an operator changed and another tag kept.
    for p in fake.prowlarr["indexerProxy"]:
        if p["implementation"] == "FlareSolverr":
            p["fields"] = [{"name": "host", "value": "http://192.168.0.86:8191/"}, {"name": "requestTimeout", "value": 90}]
            p["tags"] = [1]
    fake.writes.clear()
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        module.plan()
    assert fake.writes == [] and output.getvalue().splitlines()[0] == \
        "plan: prowlarr: indexer proxy FlareSolverr: host http://192.168.0.86:8191/ -> http://flaresolverr:8191/, tag flaresolverr added"
    third = run_connect(module, fake)
    proxy, fields = ours(fake)
    assert fields == {"host": "http://flaresolverr:8191/", "requestTimeout": 90} and proxy["tags"] == sorted([1, tag["id"]]), proxy
    assert [(m, p.rsplit("/api/v1/", 1)[1]) for m, p, _, _ in fake.writes if "/prowlarr/" in p] == [("PUT", f"indexerProxy/{proxy['id']}")]
    assert "changed: prowlarr: indexer proxy FlareSolverr: host http://192.168.0.86:8191/ -> http://flaresolverr:8191/, tag flaresolverr added" in third
    untouched(fake, before)

    # Prowlarr cannot resolve the name: the run fails at its proxy test with the way to fix it; nothing saved.
    fake = FakeMedia(module)
    fake.unresolved = True
    module.call = fake
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            module.prowlarr_flaresolverr()
        raise AssertionError("an unresolved proxy host accepted")
    except module.Failed as failure:
        assert "Name or service not known (flaresolverr:8191)" in str(failure) and \
            'run make media-configure on Prowlarr\'s container (MEDIA_ANSIBLE_ARGS="--limit prowlarr"' in str(failure), failure
    assert not [p for p in fake.prowlarr["indexerProxy"] if p["implementation"] == "FlareSolverr"]

    # The host is the name the existing mechanism gives (#800 round 2): the media root names its inventory hosts by
    # service, flaresolverr among them, and role media_service writes every host of the media group, under that name,
    # into each container's /etc/hosts, the same mechanism the "inside" URLs of Radarr, Sonarr and Prowlarr use.
    host = urllib.parse.urlsplit(module.FLARESOLVERR["host"])
    assert (host.scheme, host.hostname, host.port) == ("http", "flaresolverr", 8191), host
    assert all(urllib.parse.urlsplit(a["inside"]).hostname == name for name, a in module.ARR.items())
    known = re.search(r'contains\(\[([^\]]+)\], name\)', (ROOT / "terraform/stacks/media/variables.tf").read_text()).group(1)
    assert '"flaresolverr"' in known, known
    assert 'media.hosts["flaresolverr"].media_service == "flaresolverr"' in (ROOT / "terraform/stacks/media/tests/media.tftest.hcl").read_text()
    role = (ROOT / "ansible/roles/media_service/tasks/main.yml").read_text()
    assert 'line: "{{ hostvars[item].ansible_host }} {{ item }}"' in role and \
        "loop: \"{{ groups['media'] | difference([inventory_hostname]) }}\"" in role, "every media container named in the others' /etc/hosts"
    guide = (ROOT / "docs/guides/media-stack.md").read_text()
    assert '--limit\n   flaresolverr"` configures only the new one' not in guide and "--limit flaresolverr" not in guide

    # Two FlareSolverr proxies: refused, nothing written.
    fake = FakeMedia(module)
    fake.prowlarr["indexerProxy"] += [{"id": 5 + i, "name": f"FS{i}", "implementation": "FlareSolverr", "fields": [], "tags": []} for i in range(2)]
    module.call = fake
    try:
        module.prowlarr_flaresolverr()
        raise AssertionError("two FlareSolverr proxies accepted")
    except module.Failed as failure:
        assert "2 indexer proxies of implementation FlareSolverr (FS0, FS1): keep one" in str(failure), failure
    assert fake.writes == [], ("refused before anything is written, the tag included", fake.writes)


def test_connections():
    script = (ROOT / "scripts/media-connect.py").read_text()
    assert '"removeCompletedDownloads": False, "removeFailedDownloads": False' in script, "nothing is removed from the operator's qBittorrent"
    assert "SECRETS = [PASSWORD, QBIT_PASSWORD, *KEYS.values()]" in script and "redact(text)" in script
    assert 'os.environ["MEDIA_QBIT_URL"]' in script and "127.0.0.1:8080" not in script
    assert '"inside": "http://radarr:7878/radarr"' in script, "the applications reach each other by container name"
    hosts = (ROLE / "tasks/main.yml").read_text()
    assert "path: /etc/hosts" in hosts and "/etc/.pve-ignore.hosts" in hosts
    compiled = subprocess.run([str(ROOT / ".venv/bin/python"), "-m", "py_compile", str(ROOT / "scripts/media-connect.py")], capture_output=True)
    assert compiled.returncode == 0


def test_databases_routes_and_names():
    patroni = yaml.safe_load((ROOT / "ansible/roles/patroni_postgresql/defaults/main.yml").read_text())
    assert {"192.168.0.82/31", "192.168.0.84/31"} <= set(patroni["patroni_clients"]), "the four containers with a database, not the range"
    assert "192.168.0.80/32" not in patroni["patroni_clients"], "the retired VM is no client any more"
    apps = yaml.safe_load((ROOT / "ansible/vars/postgresql-apps.yml").read_text())
    names = json.dumps(apps)
    assert all(name in names for name in ("seerr", "radarr_log", "sonarr_log", "prowlarr_log")) and "jellyfin" not in names
    documents = list(yaml.safe_load_all((ROOT / "services/media/access.yaml").read_text()))
    slices = {d["metadata"]["name"]: d["endpoints"][0]["addresses"] for d in documents if d["kind"] == "EndpointSlice"}
    assert slices == {name: [address] for name, address in ROUTED.items()}, slices
    assert not any("qbittorrent" in json.dumps(d) for d in documents), "qBittorrent has no route here"
    routes = [route for d in documents if d["kind"] == "IngressRoute" for route in d["spec"]["routes"]]
    assert all({"name": "admin-lan"} in route["middlewares"] for route in routes), "LAN only"
    tools = [route for route in routes if "media.doku-lab.net" in route["match"]]
    assert len(tools) == 4 and all({"name": "authentik"} in route["middlewares"] for route in tools), "the tools ask Authentik"
    open_names = {re.search(r"Host\(`([^`]+)`\)", r["match"]).group(1) for r in routes if {"name": "authentik"} not in r["middlewares"]}
    assert open_names == {"jellyfin.doku-lab.net", "seerr.doku-lab.net"}
    dns = (ROOT / "ansible/vars/dns.yml").read_text()
    # Jellyfin and Seerr have their own sign-in and answer the edge proxy pair (ADR-020); the tools stay behind Authentik in k3s.
    assert all(f"domain: {name}.doku-lab.net, answer: 192.168.0.21" in dns for name in ("jellyfin", "seerr"))
    assert "domain: media.doku-lab.net, answer: 192.168.0.45" in dns


def test_flaresolverr():
    """#601: Prowlarr's helper against Cloudflare's check, one more container of the same pattern: the pinned release
    archive with its checksum, the bundled browser's libraries checked before the start, no secret, internal only
    (no name, no route, no card, no sign-in), probed from the cluster, outside the backups (no data)."""
    tfvars = (ROOT / "terraform/stacks/media/terraform.tfvars.example").read_text()
    assert 'flaresolverr = { vm_id = 386, ipv4 = "192.168.0.86/24"' in tfvars
    assert '"flaresolverr"], name)' in (ROOT / "terraform/stacks/media/variables.tf").read_text()
    assert "flaresolverr" in (ROOT / "terraform/stacks/media/tests/media.tftest.hcl").read_text()
    media_vars = (ROOT / "ansible/vars/media.yml").read_text()
    assert "# renovate: datasource=github-releases depName=FlareSolverr/FlareSolverr extractVersion=^v(?<version>.+)$\n  flaresolverr: " in media_vars
    defaults = yaml.safe_load(DEFAULTS)
    assert defaults["media_ports"]["flaresolverr"] == 8191 and defaults["media_flaresolverr_settings"]["PORT"] == "8191"
    assert defaults["media_flaresolverr_url"].startswith("https://github.com/FlareSolverr/FlareSolverr/releases/download/v{{ media_versions.flaresolverr }}/")
    assert "xvfb" in defaults["media_flaresolverr_packages"], "it draws into Xvfb on Linux even when headless"
    assert "flaresolverr" not in defaults["media_api_keys"] and "flaresolverr" not in defaults["media_database_passwords"]
    assert "flaresolverr" not in defaults["media_open_services"], "not for the LAN"
    main = (ROLE / "tasks/main.yml").read_text()
    assert "media_service in ['jellyfin', 'flaresolverr'] or (media_api_keys" in main, "no secret asked of it"
    tasks = yaml.safe_load((ROLE / "tasks/flaresolverr.yml").read_text())
    by_name = {t["name"]: t for t in tasks}
    names = [t["name"] for t in tasks]
    assert names.index("Check the bundled browser finds every library it links") < names.index("Start the service")
    ldd = by_name["Check the bundled browser finds every library it links"]
    assert ldd["ansible.builtin.command"]["argv"][0] == "ldd" and "'not found' in" in ldd["failed_when"]
    # #601 review 1: exactly one browser asserted before ldd reads the first; the archive removed after unpacking,
    # downloaded only for a version not yet unpacked; the other versions pruned after the service restarted.
    one = by_name["Check there is exactly one bundled browser"]["ansible.builtin.assert"]
    assert one["that"] == "media_flaresolverr_browser.matched == 1"
    assert names.index("Check there is exactly one bundled browser") < names.index("Check the bundled browser finds every library it links")
    fetch = by_name["Download, unpack and remove the pinned release"]
    assert fetch["when"] == "not media_flaresolverr_unpacked.stat.exists"
    assert [s["name"] for s in fetch["block"]] == ["Download the pinned release", "Unpack it", "Remove the archive"]
    assert fetch["block"][2]["ansible.builtin.file"] == {"path": "/opt/flaresolverr-{{ media_versions.flaresolverr }}.tar.gz", "state": "absent"}
    assert fetch["block"][0]["ansible.builtin.get_url"]["checksum"] == "sha256:{{ media_checksums.flaresolverr }}"
    prune = by_name["Remove the other versions"]
    assert "reject('equalto', '/opt/flaresolverr-' ~ media_versions.flaresolverr)" in prune["loop"]
    assert names.index("Start the service") < names.index("Restart the service on the new version before the old ones go") < names.index("Remove the other versions")
    unit = render("flaresolverr.service.j2", "flaresolverr")
    assert "User=media" in unit and "ExecStart=/opt/flaresolverr/flaresolverr" in unit and "NoNewPrivileges=true" in unit
    assert "Environment=HOME=/var/lib/flaresolverr" in unit and "ProtectHome=true" in unit
    env = dict(line.split("=", 1) for line in render("flaresolverr.env.j2", "flaresolverr").splitlines() if "=" in line and not line.startswith("#"))
    assert env == {"TZ": "America/Toronto", "HOST": "0.0.0.0", "PORT": "8191", "LOG_LEVEL": "warning", "HEADLESS": "true"}, env
    # Internal only: no DNS name, no route, no forward authentication, no card; probed from the cluster like the tools.
    # By its address (#601 review 1): no DNS answer, no edge backend, no route, Service or EndpointSlice in k3s, no
    # Homepage source names 192.168.0.86, whatever the name; the probe (cluster.alloy) is the only consumer outside
    # the media containers.
    address = SERVICES["flaresolverr"]

    def strings(node):
        if isinstance(node, dict):
            for key, value in node.items():
                yield from strings(key)
                yield from strings(value)
        elif isinstance(node, list):
            for value in node:
                yield from strings(value)
        elif isinstance(node, str):
            yield node

    class Tagged(yaml.SafeLoader):
        """Authentik's blueprint tags (!Find, !KeyOf, ...) read as plain values."""

    def untagged(loader, suffix, node):
        if isinstance(node, yaml.MappingNode):
            return loader.construct_mapping(node, deep=True)
        return loader.construct_sequence(node, deep=True) if isinstance(node, yaml.SequenceNode) else loader.construct_scalar(node)

    Tagged.add_multi_constructor("!", untagged)
    declared = [ROOT / "ansible/vars/dns.yml", ROOT / "ansible/vars/edge.yml"] + sorted((ROOT / "services").rglob("*.yaml")) \
        + sorted((ROOT / "services").rglob("*.json"))
    assert ROOT / "services/media/access.yaml" in declared
    for path in declared:
        documents = list(yaml.load_all(path.read_text(), Loader=Tagged)) if path.suffix == ".yaml" or path.suffix == ".yml" else [json.loads(path.read_text())]
        named = [s for d in documents for s in strings(d) if re.search(rf"(?<![0-9.]){re.escape(address)}(?![0-9])", s)]
        assert not named, f"{path.relative_to(ROOT)} names FlareSolverr's address: {named}"
    assert "flaresolverr" not in (ROOT / "ansible/vars/dns.yml").read_text().lower()
    assert not any("flaresolverr" in p.read_text().lower() for p in (ROOT / "services/authentik").rglob("*.yaml"))
    assert "flaresolverr" not in (ROOT / "services/homepage/config/services.yaml").read_text().lower()
    assert 'address = "http://192.168.0.86:8191/health"' in (ROOT / "services/observability/cluster.alloy").read_text()
    status = (ROOT / "scripts/media-status.sh").read_text()
    assert "flaresolverr) echo 8191;;" in status and "flaresolverr) echo /health;;" in status
    jobs = yaml.safe_load((ROOT / "services/pbs/backup-jobs.yaml").read_text())
    assert any(g["vmid"] == 386 and "holds no data" in g["reason"] for g in jobs["excluded"])


def test_make_guards():
    makefile = (ROOT / "Makefile").read_text()
    for gate in ("MEDIA_APPLY_APPROVED", "MEDIA_CONFIGURE_APPROVED", "MEDIA_MOUNTS_APPROVED", "MEDIA_CONNECT_APPROVED", "MEDIA_SECRETS_APPROVED"):
        assert f'test "$({gate})" = yes' in makefile, gate
    env = {key: value for key, value in os.environ.items() if not key.startswith("MEDIA_")}
    for target in ("media-apply", "media-configure", "media-mounts", "media-connect"):
        result = subprocess.run(["make", "-C", str(ROOT), target], capture_output=True, text=True, env=env)
        assert result.returncode != 0 and "APPROVED=yes" in result.stderr, target
    # #1101: parked, no node is prepared for the containers: media-mounts refuses before anything reaches a node, also
    # with an address given by hand while the root does not say it is un-parked (TOFU=false: no output to read).
    result = subprocess.run(["make", "-C", str(ROOT), "media-mounts", "MEDIA_MOUNTS_APPROVED=yes"], capture_output=True, text=True, env=env)
    assert result.returncode != 0 and "no node is prepared for the media stack" in result.stderr and "parked (#1101)" in result.stderr, result.stderr
    result = subprocess.run(["make", "-C", str(ROOT), "media-mounts", "MEDIA_MOUNTS_APPROVED=yes", "MEDIA_NODE_ADDRESS=192.0.2.1", "TOFU=false"],
                            capture_output=True, text=True, env=env)
    assert result.returncode != 0 and "does not say it is un-parked (output parked: none)" in result.stderr, result.stderr
    assert re.search(r"^MEDIA_NODE_ADDRESS :=\s*$", makefile, re.M), "no node address while parked"
    # #800: the plan needs no approval (it reads only) but the same credentials, and passes --plan to the script.
    result = subprocess.run(["make", "-C", str(ROOT), "media-connect", "MEDIA_CONNECT_PLAN=yes"], capture_output=True, text=True, env=env)
    assert result.returncode != 0 and "APPROVED=yes" not in result.stderr and "in the environment" in result.stderr, result.stderr
    assert "$(VENV)/bin/python scripts/media-connect.py $(if $(filter yes,$(MEDIA_CONNECT_PLAN)),--plan)\n" in makefile
    backup =(ROOT / "scripts/media-backup.sh").read_text()
    assert "pg_dump" not in backup and "sqlite3" in backup and "settings.json" in backup, "the databases are in the cluster's backups"
    assert not (ROOT / "ansible/roles/media_stack").exists(), "the Compose role is gone with the VM's stack"


BOOT = ROOT / "ansible/roles/pve_media_boot"
# Stand-ins for the node's commands: state is files in $FAKE (mounted shares, running containers, containers that see
# their share), and every change is written to $FAKE/calls.
FAKES = {
    "mountpoint": 'grep -qx "$2" "$FAKE/mounted"',
    "systemd-escape": 'echo "${@: -1}"',
    "systemctl": """n=$(cat "$FAKE/tries" 2>/dev/null || echo 0); echo $((n + 1)) >"$FAKE/tries"
[ "$n" -ge "$NAS_AFTER" ] || exit 1
echo "$2" >>"$FAKE/mounted"
""",
    "pct": """case "$1" in
  status) grep -qx "$2" "$FAKE/running" && echo "status: running" || echo "status: stopped" ;;
  start) echo "$1 $2" >>"$FAKE/calls"; [ -z "$START_FAILS" ] || exit 1; echo "$2" >>"$FAKE/running"; echo "$2" >>"$FAKE/sees" ;;
  reboot) echo "$1 $2" >>"$FAKE/calls"; echo "$2" >>"$FAKE/running"; case " $NEVER_SEES " in *" $2 "*) ;; *) echo "$2" >>"$FAKE/sees" ;; esac ;;
  exec) [ -z "$HANG_EXEC" ] || sleep 30; grep -qx "$2" "$FAKE/sees" && echo nfs4 || echo ext4 ;;
esac""",
}


def run_boot(containers, running, sees, nas_after, wait=30, **fake):
    """The boot script against a node as the 2026-12-11 restart left it; returns (exit code, changes, output)."""
    with tempfile.TemporaryDirectory() as directory:
        top = Path(directory)
        (top / "lxc").mkdir()
        (top / "bin").mkdir()
        for name, body in FAKES.items():
            (top / "bin" / name).write_text("#!/usr/bin/env bash\n" + body + "\n")
            (top / "bin" / name).chmod(0o755)
        for vmid, text in containers.items():
            (top / "lxc" / f"{vmid}.conf").write_text(text)
        (top / "fstab").write_text("".join(f"192.0.2.13:/export{i} {point} nfs rw,nofail 0 0\n" for i, point in enumerate(
            ("/mnt/media-nas/plex", "/mnt/media-nas/plex-rw", "/mnt/media-nas/downloads-complete"))))
        for name, values in (("running", running), ("sees", sees), ("mounted", ()), ("calls", ())):
            (top / name).write_text("".join(f"{v}\n" for v in values))
        result = subprocess.run(["bash", str(BOOT / "files/media-boot.sh")], capture_output=True, text=True, timeout=60, env={
            **os.environ, "PATH": f"{top / 'bin'}:{os.environ['PATH']}", "FAKE": str(top), "NAS_AFTER": str(nas_after),
            "MEDIA_BOOT_CONF_DIR": str(top / "lxc"), "MEDIA_BOOT_FSTAB": str(top / "fstab"),
            "MEDIA_BOOT_WAIT_SECONDS": str(wait), "MEDIA_BOOT_INTERVAL_SECONDS": "0", "MEDIA_BOOT_SETTLE_SECONDS": "0",
            "MEDIA_BOOT_EXEC_TIMEOUT_SECONDS": "1", "START_FAILS": "", "NEVER_SEES": "", "HANG_EXEC": "", **fake})
        return result.returncode, (top / "calls").read_text().splitlines(), result.stdout + result.stderr


def test_the_containers_come_up_with_their_shares():
    def conf(*binds, onboot=1, tags="media", snapshot=""):
        lines = "".join(f"mp{i}: {source},mp={target}\n" for i, (source, target) in enumerate(binds))
        return f"hostname: x\nonboot: {onboot}\ntags: {tags}\n{lines}{snapshot}"

    node = {
        381: conf(("/mnt/media-nas/plex", "/media/plex"), ("/srv/media-test", "/data/media")),
        382: conf(),
        383: conf(("/mnt/media-nas/downloads-complete", "/downloads/complete"), ("/mnt/media-nas/plex-rw/Movies", "/media/library/Movies")),
        384: conf(("/mnt/media-nas/plex-rw/Series", "/media/library/Series"), tags="homelab;media"),
        385: conf(snapshot="[before]\nmp0: /mnt/media-nas/plex,mp=/old\n"),
        386: conf(("/mnt/media-nas/plex", "/media/plex"), onboot=0),
        400: conf(("/mnt/media-nas/plex", "/media/plex"), tags="other"),
    }
    # The NAS answers only after a while: the two that failed are started, the one without its share restarted.
    code, calls, output = run_boot(node, running=[381, 382, 385], sees=[], nas_after=5)
    assert code == 0 and sorted(calls) == ["reboot 381", "start 383", "start 384"], (code, calls, output)
    # A normal boot: nothing is started or restarted.
    code, calls, output = run_boot(node, running=[381, 382, 383, 384, 385], sees=[381, 383, 384], nas_after=0)
    assert code == 0 and calls == [], (code, calls, output)
    # No NAS within the bound: the unit fails and says which; nothing is started or restarted without its share.
    code, calls, output = run_boot(node, running=[381, 382, 385], sees=[], nas_after=10**6, wait=1)
    assert code == 1 and calls == [] and "gave up after 1 s: CT 381 383 384" in output, (code, calls, output)

    # A check that never passes: one restart, then it is reported and left running (no restart every 15 s).
    code, calls, output = run_boot(node, running=[381, 382, 383, 384, 385], sees=[383, 384], nas_after=0, NEVER_SEES="381")
    assert code == 1 and calls == ["reboot 381"], (code, calls, output)
    assert "failed: CT 381" in output and "left running" in output and "CT 383: running" in output, output
    # A start that always fails: three attempts, then reported; the others are still brought up.
    code, calls, output = run_boot(node, running=[381, 382, 385], sees=[381], nas_after=0, START_FAILS="1")
    assert code == 1 and sorted(calls) == ["start 383"] * 3 + ["start 384"] * 3, (code, calls, output)
    assert "failed: CT 383 384" in output and "not started after 3 attempts" in output, output
    # A container that does not answer `pct exec` is not waited for beyond the timeout, and is named.
    code, calls, output = run_boot({381: node[381]}, running=[381], sees=[381], nas_after=0, wait=3, HANG_EXEC="1")
    assert code == 1 and calls == [] and "gave up after 3 s: CT 381" in output, (code, calls, output)
    script = (BOOT / "files/media-boot.sh").read_text()
    assert 'timeout "$exec_timeout" pct exec' in script and 'exec_timeout="${MEDIA_BOOT_EXEC_TIMEOUT_SECONDS:-20}"' in script
    assert "max_starts=3" in script and 'settle_seconds="${MEDIA_BOOT_SETTLE_SECONDS:-60}"' in script

    unit = (BOOT / "templates/homelab-media-boot.service.j2").read_text()
    assert "After=network-online.target pve-guests.service" in unit and "Type=exec" in unit and "Restart=" not in unit
    tasks = {t["name"]: t for t in yaml.safe_load((BOOT / "tasks/main.yml").read_text())}
    assert "state" not in tasks["Run it at every boot"]["ansible.builtin.systemd_service"], "deploying touches no container"
    plays = yaml.safe_load((ROOT / "ansible/playbooks/configure-media.yml").read_text())
    assert [(p["hosts"], p["roles"]) for p in plays] == [("media", ["media_service"]), ("media_node", ["pve_media_boot"])]
    # #1101: parked, no node is prepared: no inventory names the group, and the play refuses while the containers are parked.
    for inventory in sorted((ROOT / "ansible/inventories").glob("*.yml")):
        assert "media_node" not in inventory.read_text(), f"{inventory.name}: names a media node while the stack is parked"
    boot = plays[1]
    assert boot["vars_files"] == ["../../services/parked-hosts.yaml"], boot
    (guard,) = boot["pre_tasks"]
    that = guard["ansible.builtin.assert"]["that"]
    for name in ("jellyfin", "seerr", "radarr", "sonarr", "prowlarr", "flaresolverr"):
        assert f"'{name}'" in that, name
    assert that.startswith("(parked | map(attribute='host') | intersect(") and that.endswith("| length == 0"), that
    assert 'tags             = ["media"]' in (ROOT / "terraform/stacks/media/containers.tf").read_text(), "how the node finds them"


def main():
    tests = [test_the_containers_come_up_with_their_shares, test_pinned_native_installs, test_settings_and_secrets, test_firewall, test_the_nas_boundary,
             test_connections, test_connections_protect_the_library, test_connections_keep_a_test_folder_with_files,
             test_connections_flaresolverr_proxy,
             test_databases_routes_and_names, test_flaresolverr, test_make_guards]
    # The host-mounts variant (WP #354): the mounts and the device of `make media-mounts` are not planned away.
    assert_container_module(ROOT / "terraform/stacks/media", "service", "lxc-container-host-mounts",
                            "the mounts and the graphics device belong to make media-mounts")
    for test in tests:
        test()
    print(f"PASS: {len(tests)} tests: pinned native installs, settings without secrets in Git, firewall per container, "
          "the NAS boundary (Jellyfin read-only, downloads read-only, three library directories each in its tool), "
          "after a node restart each container comes up with its shares or the unit says so, "
          "connections (library root folders, recycling bin, nothing fetched, second run writes nothing), databases and routes, "
          "FlareSolverr (pinned, libraries checked, internal only, probed, no backup; Prowlarr's proxy and tag, indexers untouched), Make guards")


if __name__ == "__main__":
    main()
