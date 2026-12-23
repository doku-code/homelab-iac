#!/usr/bin/env python3
"""Connects the applications of the media stack to each other through their own APIs (TASK-036).

Run from the workstation by `make media-connect`, with the credentials in the environment and the containers'
addresses in MEDIA_ADDRESSES. Every step looks first and writes only what is missing, so a second run changes
nothing ("changed: " lines say what was written). No credential is ever printed.

  Jellyfin   first administrator (the setup wizard's own endpoints), the libraries of the test area and of
             the NAS share, hardware transcoding (tone mapping off) when the container has the graphics device,
             the edge proxies as known proxies
  Radarr     its administrator, the library's Movies as root folder, the NAS's qBittorrent as download client,
             the settings that protect the library's files; the test root folder retired when nothing is in it
  Sonarr     the same with the library's Series and Animes
  Prowlarr   its administrator, Radarr and Sonarr as applications (indexers are then pushed to both), the tag
             flaresolverr and FlareSolverr as an indexer proxy carrying it (#800; which indexers get the tag stays
             the operator's choice); `--plan` prints what this step would write and writes nothing
  Seerr      first administrator (the Jellyfin one), Jellyfin's libraries, Radarr and Sonarr with the library's
             folders

What it never does: add or edit an indexer, remove a proxy or a tag, add a movie or a series, import the existing
library ("library import"), delete a file (every removal passes deleteFiles=false), or change anything in the NAS's
qBittorrent.
"""
import json
import os
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import http_json  # noqa: E402 - the scripts' HTTP client, redirect rule and redaction (scripts/http_json.py)

ADMIN = os.environ["MEDIA_ADMIN_USER"]
PASSWORD = os.environ["MEDIA_ADMIN_PASSWORD"]
KEYS = {name: os.environ[f"{name.upper()}_API_KEY"] for name in ("radarr", "sonarr", "prowlarr", "seerr")}
TEST_MOVIES = os.environ["MEDIA_TEST_MOVIES"]
TEST_SERIES = os.environ["MEDIA_TEST_SERIES"]
# The library's directories bound read-write into the tool that files into them (scripts/pve-media-mounts.sh).
LIBRARY = os.environ["MEDIA_LIBRARY"].rstrip("/")
RECYCLE_BIN = os.environ["MEDIA_RECYCLE_BIN"].rstrip("/")
EDGE_PROXIES = [address for address in os.environ.get("MEDIA_EDGE_PROXIES", "").split(",") if address]
NAS_LIBRARIES = json.loads(os.environ.get("MEDIA_NAS_LIBRARIES") or "[]")
GPU = os.environ.get("MEDIA_GPU") == "yes"
GPU_DEVICE = os.environ.get("MEDIA_GPU_DEVICE", "/dev/dri/renderD128")
NAS_LIBRARY = os.environ.get("MEDIA_NAS_LIBRARY", "/media/plex")
ADDRESSES = json.loads(os.environ["MEDIA_ADDRESSES"])
QBITTORRENT = urllib.parse.urlsplit(os.environ["MEDIA_QBIT_URL"])
QBIT_USER, QBIT_PASSWORD = os.environ["MEDIA_QBIT_USERNAME"], os.environ["MEDIA_QBIT_PASSWORD"]
MEDIA_URL = os.environ.get("MEDIA_URL", "")
JELLYFIN_URL = os.environ.get("MEDIA_JELLYFIN_URL", "")
SECRETS = [PASSWORD, QBIT_PASSWORD, *KEYS.values()]
# "local" is how this script reaches an application; "inside" is how the applications reach each other: by the
# container's name, which every container has in its /etc/hosts (role media_service).
ARR = {
    "radarr": {"local": f"http://{ADDRESSES['radarr']}:7878/radarr", "inside": "http://radarr:7878/radarr", "api": "api/v3", "port": 7878,
               "roots": [f"{LIBRARY}/Movies"], "test": TEST_MOVIES, "category_field": "movieCategory",
               "items": "movie", "unmonitor": "autoUnmonitorPreviouslyDownloadedMovies"},
    "sonarr": {"local": f"http://{ADDRESSES['sonarr']}:8989/sonarr", "inside": "http://sonarr:8989/sonarr", "api": "api/v3", "port": 8989,
               "roots": [f"{LIBRARY}/Series", f"{LIBRARY}/Animes"], "test": TEST_SERIES, "category_field": "tvCategory",
               "items": "series", "unmonitor": "autoUnmonitorPreviouslyDownloadedEpisodes"},
    "prowlarr": {"local": f"http://{ADDRESSES['prowlarr']}:9696/prowlarr", "inside": "http://prowlarr:9696/prowlarr", "api": "api/v1", "port": 9696},
}
JELLYFIN = f"http://{ADDRESSES['jellyfin']}:8096"
SEERR = f"http://{ADDRESSES['seerr']}:5055/api/v1"
CLIENT = 'MediaBrowser Client="homelab-iac", Device="workstation", DeviceId="homelab-iac-media-connect", Version="1"'


class Failed(Exception):
    pass


def redact(text):
    return http_json.redact(text, SECRETS)


def changed(message):
    print(f"changed: {message}")


def call(method, url, body=None, headers=None, opener=None, expect=(200, 201, 202, 204), form=False):
    try:
        answer = http_json.request(method, url, body=None if form else body, form=body if form else None,
                                   headers=headers, via=opener, accept=None)
    except http_json.RedirectRefused as error:
        raise Failed(f"{method} {url.split('?')[0]}: {error.reason}") from None
    status, text = answer.status, answer.text
    if status not in expect:
        raise Failed(f"{method} {url.split('?')[0]}: HTTP {status}: {redact(text)[:300]}")
    return answer.json()


# ── Servarr tools ─────────────────────────────────────────────────────────────────────────────────────────

def arr(name, method, path, body=None):
    app = ARR[name]
    return call(method, f"{app['local']}/{app['api']}/{path}", body, {"X-Api-Key": KEYS[name]})


def arr_administrator(name):
    """The application's own sign-in (Forms). The method and when it is asked come from the environment."""
    host = arr(name, "GET", "config/host")
    if host.get("username") == ADMIN:
        return
    host.update({"username": ADMIN, "password": PASSWORD, "passwordConfirmation": PASSWORD})
    if "allowedHosts" in host:
        # Newer releases want the names the application is called by when its sign-in is not asked everywhere:
        # the published name (Traefik), the container's name (the other containers) and its address.
        published = urllib.parse.urlsplit(MEDIA_URL).hostname
        host["allowedHosts"] = ",".join(filter(None, [published, name, ADDRESSES[name], "localhost", "127.0.0.1"]))
    arr(name, "PUT", f"config/host/{host['id']}", host)
    changed(f"{name}: administrator {ADMIN} created (password: store path /media)")


def arr_root_folders(name):
    """The library's directories as root folders. Adding one lists what is in it as "unmapped": nothing is added
    or imported from it (that would be the library import, which this script never calls)."""
    folders = [folder["path"].rstrip("/") for folder in arr(name, "GET", "rootfolder")]
    for wanted in ARR[name]["roots"]:
        if wanted not in folders:
            arr(name, "POST", "rootfolder", {"path": wanted})
            changed(f"{name}: root folder {wanted} (the library)")


# What protects the files already in the library: a file the application replaces (an upgrade) or deletes goes to
# the recycling bin outside the library; no folder is removed because it looks empty; a deleted file is not
# fetched again; no permission is changed on the NAS. "Copy using hard links" is left as it is: downloads and
# library are on different filesystems, so the application copies.
def media_management(name):
    return {"recycleBin": RECYCLE_BIN, "recycleBinCleanupDays": 0, "deleteEmptyFolders": False,
            ARR[name]["unmonitor"]: True, "setPermissionsLinux": False}


def arr_media_management(name):
    config = arr(name, "GET", "config/mediamanagement")
    wanted = media_management(name)
    missing = [key for key in wanted if key not in config]
    if missing:
        raise Failed(f"{name}: media management has no {', '.join(missing)}: this release names its settings otherwise; nothing written")
    if all(config[key] == value for key, value in wanted.items()):
        return
    config.update(wanted)
    arr(name, "PUT", f"config/mediamanagement/{config['id']}", config)
    changed(f"{name}: recycling bin {RECYCLE_BIN} (never emptied by itself), empty folders kept, deleted files unmonitored, permissions untouched")


def arr_retire_test_folder(name):
    """The test root folder and the test items in it go, only when the application knows no file in it: they are
    removed from the application's list with deleteFiles=false; the directories of the test area stay."""
    test = ARR[name]["test"]
    folders = [folder for folder in arr(name, "GET", "rootfolder") if folder["path"].rstrip("/") == test]
    if not folders:
        return
    items = [item for item in arr(name, "GET", ARR[name]["items"]) if (item.get("path") or "").startswith(test + "/")]
    statistics = [item.get("statistics") or {} for item in items]
    with_files = [item["title"] for item, stats in zip(items, statistics)
                  if item.get("hasFile") or item.get("sizeOnDisk") or stats.get("sizeOnDisk") or stats.get("episodeFileCount")]
    unmapped = [entry.get("name") or entry.get("path") for folder in folders for entry in folder.get("unmappedFolders") or []]
    if with_files or unmapped:
        print(f"review: {name}: test root folder {test} kept: files in {with_files or unmapped}")
        return
    for item in items:
        arr(name, "DELETE", f"{ARR[name]['items']}/{item['id']}?deleteFiles=false&addImportExclusion=false")
        changed(f"{name}: test item {item['title']} removed from the list (no file; nothing deleted on disk)")
    for folder in folders:
        arr(name, "DELETE", f"rootfolder/{folder['id']}")
        changed(f"{name}: test root folder {test} removed from the list (the directory stays)")


def arr_download_client(name):
    if any(client["implementation"] == "QBittorrent" for client in arr(name, "GET", "downloadclient")):
        return
    (schema,) = [s for s in arr(name, "GET", "downloadclient/schema") if s["implementation"] == "QBittorrent"]
    values = {"host": QBITTORRENT.hostname, "port": QBITTORRENT.port, "useSsl": QBITTORRENT.scheme == "https",
              "username": QBIT_USER, "password": QBIT_PASSWORD, ARR[name]["category_field"]: name}
    for field in schema["fields"]:
        if field["name"] in values:
            field["value"] = values[field["name"]]
    # The client is the operator's own, with their torrents: nothing is ever removed from it.
    schema.update({"name": "qBittorrent (NAS)", "enable": True, "priority": 1,
                   "removeCompletedDownloads": False, "removeFailedDownloads": False})
    # The application tests the connection before it saves: a wrong password or an absent client fails here.
    arr(name, "POST", "downloadclient", schema)
    changed(f"{name}: download client qBittorrent on the NAS, category {name}")


# FlareSolverr (#601) as Prowlarr's indexer proxy (#800, the operator's decision on #795): reached by the container's
# name, as the applications reach each other: role media_service writes every container of the media group into each
# one's /etc/hosts, so Prowlarr resolves `flaresolverr` once media-configure has run on Prowlarr's container since
# FlareSolverr joined the group (a run limited to flaresolverr does not do it). Prowlarr sends through it only the requests of indexers that carry the
# tag; tagging an indexer is the operator's choice in the interface, never this script's.
FLARESOLVERR = {"name": "FlareSolverr", "implementation": "FlareSolverr", "host": "http://flaresolverr:8191/",
                "tag": "flaresolverr"}
UNRESOLVED = ("Name or service not known", "Temporary failure in name resolution", "No such host is known")


def save_proxy(method, path, proxy):
    """Prowlarr tests the proxy before it saves it; a name it cannot resolve gets the way to fix it (#800)."""
    try:
        return arr("prowlarr", method, path, proxy)
    except Failed as failure:
        if any(text in str(failure) for text in UNRESOLVED):
            raise Failed(f"{failure}; Prowlarr's container does not resolve flaresolverr: role media_service names every "
                         "media container in each one's /etc/hosts, so run make media-configure on Prowlarr's container "
                         "(MEDIA_ANSIBLE_ARGS=\"--limit prowlarr\", a --check run first), then make media-connect again") from None
        raise


def prowlarr_flaresolverr(apply=True):
    """The tag and the one proxy of implementation FlareSolverr: created when absent, its host and tag corrected when
    they differ (its other fields, such as the request timeout, and its other tags left as they are), nothing written
    otherwise. With apply=False only reads, and prints the "plan:" lines of what a run would write. The proxy comes
    from Prowlarr's own schema (indexerProxy/schema): every field at Prowlarr's default but the host."""
    lines = []
    report = (lambda line: (changed(f"prowlarr: {line}"), lines.append(line))) if apply else \
        (lambda line: (print(f"plan: prowlarr: {line}"), lines.append(line)))
    tag = next((t for t in arr("prowlarr", "GET", "tag") if t["label"].lower() == FLARESOLVERR["tag"]), None)
    proxies = [p for p in arr("prowlarr", "GET", "indexerProxy") if p["implementation"] == FLARESOLVERR["implementation"]]
    if len(proxies) > 1:  # refused before anything is written
        raise Failed(f"prowlarr: {len(proxies)} indexer proxies of implementation FlareSolverr "
                     f"({', '.join(p['name'] for p in proxies)}): keep one in the interface, then run again")
    if tag is None:
        if apply:
            tag = arr("prowlarr", "POST", "tag", {"label": FLARESOLVERR["tag"]})
        report(f"tag {FLARESOLVERR['tag']}")
    if not proxies:
        if apply:
            (proxy,) = [s for s in arr("prowlarr", "GET", "indexerProxy/schema") if s["implementation"] == FLARESOLVERR["implementation"]]
            for field in proxy["fields"]:
                if field["name"] == "host":
                    field["value"] = FLARESOLVERR["host"]
            proxy.update({"name": FLARESOLVERR["name"], "tags": [tag["id"]]})
            # Prowlarr tests the proxy before it saves: FlareSolverr not answering from Prowlarr fails here.
            save_proxy("POST", "indexerProxy", proxy)
        report(f"indexer proxy {FLARESOLVERR['name']} ({FLARESOLVERR['host']}, tag {FLARESOLVERR['tag']})")
        return lines
    (proxy,) = proxies
    host = next((f.get("value") for f in proxy["fields"] if f["name"] == "host"), None)
    fixes = []
    if host != FLARESOLVERR["host"]:
        fixes.append(f"host {host} -> {FLARESOLVERR['host']}")
    if tag is None or tag["id"] not in proxy.get("tags", []):
        fixes.append(f"tag {FLARESOLVERR['tag']} added")
    if fixes:
        if apply:
            for field in proxy["fields"]:
                if field["name"] == "host":
                    field["value"] = FLARESOLVERR["host"]
            proxy["tags"] = sorted(set(proxy.get("tags", [])) | {tag["id"]})
            save_proxy("PUT", f"indexerProxy/{proxy['id']}", proxy)
        report(f"indexer proxy {proxy['name']}: {', '.join(fixes)}")
    return lines


def prowlarr_application(name):
    if any(application["implementation"].lower() == name for application in arr("prowlarr", "GET", "applications")):
        return
    (schema,) = [s for s in arr("prowlarr", "GET", "applications/schema") if s["implementation"].lower() == name]
    values = {"prowlarrUrl": ARR["prowlarr"]["inside"], "baseUrl": ARR[name]["inside"], "apiKey": KEYS[name]}
    for field in schema["fields"]:
        if field["name"] in values:
            field["value"] = values[field["name"]]
    schema.update({"name": name.capitalize(), "syncLevel": "fullSync"})
    arr("prowlarr", "POST", "applications", schema)
    changed(f"prowlarr: application {name.capitalize()} (indexers are pushed to it)")


# ── Jellyfin ──────────────────────────────────────────────────────────────────────────────────────────────

def jellyfin(method, path, body=None, token=None, expect=(200, 204)):
    authorization = CLIENT + (f', Token="{token}"' if token else "")
    return call(method, f"{JELLYFIN}{path}", body, {"Authorization": authorization}, expect=expect)


def jellyfin_administrator():
    """The setup wizard, through the endpoints the wizard itself calls; only while it has never been completed."""
    if jellyfin("GET", "/System/Info/Public")["StartupWizardCompleted"]:
        return
    jellyfin("POST", "/Startup/Configuration", {"UICulture": "en-US", "MetadataCountryCode": "CA", "PreferredMetadataLanguage": "en"})
    jellyfin("GET", "/Startup/User")  # creates the first user, which the next call names
    jellyfin("POST", "/Startup/User", {"Name": ADMIN, "Password": PASSWORD})
    jellyfin("POST", "/Startup/RemoteAccess", {"EnableRemoteAccess": True, "EnableAutomaticPortMapping": False})
    jellyfin("POST", "/Startup/Complete")
    changed(f"jellyfin: setup completed, administrator {ADMIN} created (password: store path /media)")


def jellyfin_libraries(token):
    wanted = [("Test movies", "movies", TEST_MOVIES), ("Test series", "tvshows", TEST_SERIES)]
    wanted += [(library["name"], library["type"], NAS_LIBRARY + "/" + library["path"].strip("/")) for library in NAS_LIBRARIES]
    existing = {folder["Name"]: folder.get("Locations", []) for folder in jellyfin("GET", "/Library/VirtualFolders", token=token)}
    for name, kind, path in wanted:
        if name in existing:
            if path not in existing[name]:
                print(f"review: jellyfin library {name} exists with {existing[name]}, not {path}; left as it is")
            continue
        query = urllib.parse.urlencode({"name": name, "collectionType": kind, "refreshLibrary": "true"})
        # Real-time monitoring works on the node's own disk; a network share is found by the scheduled scan.
        options = {"PathInfos": [{"Path": path}], "EnableRealtimeMonitor": not path.startswith(NAS_LIBRARY + "/")}
        jellyfin("POST", f"/Library/VirtualFolders?{query}", {"LibraryOptions": options}, token=token)
        changed(f"jellyfin: library {name} ({kind}) on {path}")


def jellyfin_transcoding(token):
    """VA-API on the node's graphics device. Jasper Lake encodes in low-power mode only; no AV1 on this chip."""
    if not GPU:
        return
    encoding = jellyfin("GET", "/System/Configuration/encoding", token=token)
    wanted = {
        "HardwareAccelerationType": "vaapi", "VaapiDevice": GPU_DEVICE, "EnableHardwareEncoding": True,
        "EnableIntelLowPowerH264HwEncoder": True, "EnableIntelLowPowerHevcHwEncoder": True,
        "HardwareDecodingCodecs": ["h264", "hevc", "mpeg2video", "vc1", "vp8", "vp9"],
        "EnableDecodingColorDepth10Hevc": True, "EnableDecodingColorDepth10Vp9": True,
        "AllowHevcEncoding": False, "AllowAv1Encoding": False,
        # No tone mapping (HDR to SDR): this graphics device's VA-API driver has no HDR processing (with VPP tone
        # mapping on, every transcode of an HDR film failed: "VAAPI driver doesn't support HDR", seen 2026-12-09),
        # and the other path needs an OpenCL runtime Debian 13 does not package.
        "EnableTonemapping": False, "EnableVppTonemapping": False,
    }
    if all(encoding.get(key) == value for key, value in wanted.items()):
        return
    encoding.update(wanted)
    jellyfin("POST", "/System/Configuration/encoding", encoding, token=token)
    changed(f"jellyfin: hardware transcoding through VA-API on {GPU_DEVICE}, low-power encoders, no tone mapping")


def jellyfin_known_proxies(token):
    """The edge proxies (ansible/vars/edge.yml) forward the requests: Jellyfin then sees the client's address."""
    if not EDGE_PROXIES:
        return
    network = jellyfin("GET", "/System/Configuration/network", token=token)
    if "KnownProxies" not in network:
        raise Failed("jellyfin: its network configuration has no KnownProxies: nothing written")
    if sorted(network["KnownProxies"] or []) == sorted(EDGE_PROXIES):
        return
    network["KnownProxies"] = EDGE_PROXIES
    jellyfin("POST", "/System/Configuration/network", network, token=token)
    changed(f"jellyfin: known proxies {', '.join(EDGE_PROXIES)}; effective after Jellyfin restarts (systemctl restart jellyfin in its container)")


# ── Seerr ─────────────────────────────────────────────────────────────────────────────────────────────────

def seerr(method, path, body=None, opener=None):
    headers = {} if opener else {"X-Api-Key": KEYS["seerr"]}
    return call(method, f"{SEERR}/{path}", body, headers, opener=opener)


def seerr_setup():
    """First sign-in with Jellyfin's administrator: Seerr then knows Jellyfin and has its own administrator."""
    if seerr("GET", "settings/public")["initialized"]:
        return
    session = http_json.opener("same-origin", cookies=True)
    first = {"username": ADMIN, "password": PASSWORD, "hostname": "jellyfin", "port": 8096, "useSsl": False, "urlBase": "",
             "email": f"{ADMIN}@doku-lab.net", "serverType": 2}
    try:
        # Nobody exists yet, so nothing but this sign-in is allowed (the API key belongs to the first user).
        seerr("POST", "auth/jellyfin", first, opener=session)
        changed("seerr: connected to Jellyfin, its administrator is Jellyfin's")
    except Failed:
        # A run that stopped between the sign-in and the end of the setup: Jellyfin is already known.
        seerr("POST", "auth/jellyfin", {"username": ADMIN, "password": PASSWORD}, opener=session)
    seerr("POST", "settings/initialize", opener=session)
    changed("seerr: setup completed")


def seerr_libraries():
    """Seerr reads Jellyfin's libraries again (new ones appear, enabled ones stay so) and every one is enabled."""
    libraries = seerr("POST", "settings/jellyfin/library/sync")
    for library in libraries:
        if not library["enabled"]:
            seerr("PUT", f"settings/jellyfin/library/{library['id']}", {"enabled": True})
            changed(f"seerr: Jellyfin library {library['name']} enabled")


def seerr_external_address():
    settings = seerr("GET", "settings/jellyfin")
    if not JELLYFIN_URL or settings.get("externalHostname") == JELLYFIN_URL:
        return
    writable = ("ip", "port", "useSsl", "urlBase", "jellyfinForgotPasswordUrl", "apiKey")
    seerr("POST", "settings/jellyfin", {**{key: settings[key] for key in writable if key in settings}, "externalHostname": JELLYFIN_URL})
    changed(f"seerr: links to Jellyfin lead to {JELLYFIN_URL}")


def seerr_folders(name):
    """Where a request is filed: the library's folders (series: Series, anime: Animes)."""
    folders = {"activeDirectory": ARR[name]["roots"][0]}
    if name == "sonarr":
        folders["activeAnimeDirectory"] = ARR[name]["roots"][1]
    return folders


def seerr_arr(name):
    """Requests go to the library's folders, with the application's standard 1080p profile. preventSearch is left
    as Seerr has it (false: Radarr or Sonarr searches when a request is approved); without an indexer the search
    finds nothing (guide, "Automatic acquisition")."""
    servers = seerr("GET", f"settings/{name}")
    if servers:
        for server in servers:
            wanted = seerr_folders(name)
            if all(server.get(key) == value for key, value in wanted.items()):
                continue
            server.update(wanted)
            # Seerr 3.5.2 refuses a body that carries the server's own id ("request/body/id is read-only").
            seerr("PUT", f"settings/{name}/{server['id']}", {key: value for key, value in server.items() if key != "id"})
            changed(f"seerr: {server['name']} files requests in {', '.join(wanted.values())}")
        return
    profiles = arr(name, "GET", "qualityprofile")
    profile = next((p for p in profiles if p["name"] == "HD-1080p"), profiles[0])
    server = {"name": name.capitalize(), "hostname": name, "port": ARR[name]["port"], "apiKey": KEYS[name], "useSsl": False,
              "baseUrl": f"/{name}", "activeProfileId": profile["id"], "activeProfileName": profile["name"],
              **seerr_folders(name), "is4k": False, "isDefault": True, "syncEnabled": True,
              "externalUrl": f"{MEDIA_URL}/{name}" if MEDIA_URL else ""}
    if name == "radarr":
        server["minimumAvailability"] = "released"
    else:
        server.update({"seriesType": "standard", "animeSeriesType": "anime", "enableSeasonFolders": True})
    seerr("POST", f"settings/{name}", server)
    changed(f"seerr: {name.capitalize()} with {', '.join(seerr_folders(name).values())} and profile {profile['name']}")


def qbittorrent_sign_in():
    """Only checks that the NAS's qBittorrent accepts the sign-in of the store; nothing is changed in it."""
    base = QBITTORRENT.geturl().rstrip("/")
    try:
        # 204 since qBittorrent 5.2, "Ok." with 200 before; a wrong password answers 401 (or "Fails." with 200).
        answer = call("POST", f"{base}/api/v2/auth/login", {"username": QBIT_USER, "password": QBIT_PASSWORD}, form=True,
                      headers={"Referer": base}, expect=(200, 204))
    except Failed:
        answer = "Fails."
    if isinstance(answer, str) and not answer.startswith("Ok"):
        raise Failed("qbittorrent: the NAS's qBittorrent refuses the sign-in of the store (path /homepage)")


def main():
    qbittorrent_sign_in()
    for name in ("radarr", "sonarr", "prowlarr"):
        arr_administrator(name)
    for name in ("radarr", "sonarr"):
        arr_root_folders(name)
        arr_media_management(name)
        arr_download_client(name)
        prowlarr_application(name)
    prowlarr_flaresolverr()
    jellyfin_administrator()
    token = jellyfin("POST", "/Users/AuthenticateByName", {"Username": ADMIN, "Pw": PASSWORD})["AccessToken"]
    try:
        jellyfin_libraries(token)
        jellyfin_transcoding(token)
        jellyfin_known_proxies(token)
    finally:
        jellyfin("POST", "/Sessions/Logout", token=token)
    seerr_setup()
    seerr_libraries()
    seerr_external_address()
    for name in ("radarr", "sonarr"):
        seerr_arr(name)
        arr_retire_test_folder(name)
    print("connected: qBittorrent (NAS) <- Radarr, Sonarr <- Prowlarr; Jellyfin <- Seerr -> Radarr, Sonarr")


def plan():
    """Read only: what prowlarr_flaresolverr() would write (#800). The other steps are not planned: each looks first
    and writes only what is missing, and a run names what it wrote ("changed:" lines)."""
    lines = prowlarr_flaresolverr(apply=False)
    print(f"plan: {len(lines)} change(s) in Prowlarr's tag and indexer proxy; nothing written")


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--plan"]):
        sys.exit("usage: media-connect.py [--plan]")
    try:
        plan() if sys.argv[1:] == ["--plan"] else main()
    except Failed as failure:
        print(f"media-connect: {failure}", file=sys.stderr)
        sys.exit(1)
