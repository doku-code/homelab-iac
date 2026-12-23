#!/usr/bin/env python3
"""What Forgejo's backup has to copy (#761), in sizes and counts only. Read-only: query calls and GET requests.

  truenas   the datasets that hold Forgejo (every dataset whose name has a `forgejo` component): used, by the data
            itself, by its snapshots, the snapshot count and the compression ratio; the app's version and state, its
            containers (compose service and image) and what each mounts from the host; the database dump's size when
            there is one (services/truenas/storage.yaml `dumps`). TRUENAS_API_KEY, TRUENAS_URL and TRUENAS_VERIFY as for
            scripts/truenas-storage.py.
  forgejo   the repositories by class: owner (a public organization or user by name, every other owner together as
            "other owners"), kind (source, fork, mirror: a mirror can be fetched again from its origin, the others
            cannot) and visibility; per class the count, the archived, empty and template ones, the Git size and the
            releases. Per owner class the storage Forgejo's quota accounting reports: LFS objects, release and issue
            attachments, packages, Actions artifacts. FORGEJO_TOKEN: a site administrator's token with the scopes
            read:admin, read:organization, read:repository and read:user (environment only, sent as a header,
            never printed); without one this part refuses, since an anonymous read sees neither the private
            repositories nor the quota.
  (none)    both

Never printed: the name of a private repository or of an owner that is not public, a token, an e-mail address. The
Forgejo origin is services/forgejo/external-wiki.yaml's (https, nothing in the environment replaces it); a redirect to
another origin is refused (scripts/http_json.py). Exit 0 when every part was read, 1 otherwise (each part says why).
"""
import os
import re
import sys
import urllib.error
import urllib.parse
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import http_json  # noqa: E402 - the scripts' HTTP client and redirect rule
import truenas_session  # noqa: E402 - the exporter's WebSocket session

ROOT = Path(__file__).resolve().parent.parent
STORAGE = ROOT / "services/truenas/storage.yaml"
WIKI = ROOT / "services/forgejo/external-wiki.yaml"
GiB, MiB = 1024 ** 3, 1024 ** 2
PAGE = 50          # Forgejo's default maximum page size
MAX_PAGES = 400    # 20,000 repositories: more is refused rather than half counted
APP = "forgejo"
DATASET_PROPERTIES = ["used", "usedbydataset", "usedbysnapshots", "compressratio"]
QUOTA_FIELDS = (("LFS", ("git", "LFS")), ("release attachments", ("assets", "attachments", "releases")),
                ("issue attachments", ("assets", "attachments", "issues")), ("packages", ("assets", "packages", "all")),
                ("artifacts", ("assets", "artifacts")))


class Unreadable(RuntimeError):
    pass


def die(message):
    raise Unreadable(message)


def human(count):
    count = float(count or 0)
    return f"{count / GiB:.2f} GiB" if count >= GiB else f"{count / MiB:.1f} MiB" if count >= MiB else f"{int(count)} B"


def table(header, rows):
    widths = [max(len(str(x)) for x in column) for column in zip(header, *rows)]
    line = lambda cells: "| " + " | ".join(str(c).ljust(w) for c, w in zip(cells, widths)) + " |"
    return "\n".join([line(header), "|" + "|".join("-" * (w + 2) for w in widths) + "|"] + [line(r) for r in rows])


def raw(value):
    """A dataset property as pool.dataset.query answers it ({"rawvalue": "123", "parsed": ...}) as a number."""
    if isinstance(value, dict):
        value = value.get("rawvalue", value.get("parsed"))
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


# --- TrueNAS -------------------------------------------------------------------------------------------------------

def forgejo_dataset(name):
    return any(part.startswith("forgejo") for part in name.split("/"))


def truenas_part(session, dumps):
    out = []
    datasets = session.call("pool.dataset.query", [], {"extra": {"flat": True, "properties": DATASET_PROPERTIES}})
    rows = []
    for d in sorted((d for d in datasets if forgejo_dataset(d["id"])), key=lambda d: d["id"]):
        snapshots = session.call("pool.snapshot.query", [["dataset", "=", d["id"]]], {"count": True})
        rows.append((d["id"], human(raw(d.get("used"))), human(raw(d.get("usedbydataset"))), human(raw(d.get("usedbysnapshots"))),
                     snapshots if isinstance(snapshots, int) else len(snapshots or []), f"{raw(d.get('compressratio')):.2f}x"))
    out.append(table(("dataset", "used", "data", "snapshots", "snapshot count", "compression"), rows) if rows else
               "No dataset named forgejo.")
    apps = session.call("app.query", [["name", "=", APP]])
    if not apps:
        out.append(f"No app {APP} on TrueNAS.")
    for app in apps:
        workloads = app.get("active_workloads") or {}
        out.append(f"App {app['name']}: {app.get('human_version') or app.get('version')} ({app.get('state')}), "
                   f"upgrade available: {bool(app.get('upgrade_available'))}")
        details = workloads.get("container_details") or []
        out.append(table(("service", "image", "state"), [(c.get("service_name"), c.get("image"), c.get("state")) for c in details])
                   if details else "No running container.")
        mounts = sorted({(v.get("source"), v.get("destination"), v.get("mode") or "") for v in workloads.get("volumes") or []
                         if str(v.get("source") or "").startswith("/mnt/")})
        out.append(table(("host path", "in the container", "mode"), mounts) if mounts else "No host path mounted.")
    for dump in dumps:
        directory, name = f"/mnt/{dump['target']}", f"{dump['name']}.dump"
        found = session.call("filesystem.listdir", directory, [["name", "=", name]]) if any(
            d["id"] == dump["target"] for d in datasets) else []
        if found:
            stat = session.call("filesystem.stat", f"{directory}/{name}")
            out.append(f"Database dump {dump['name']}: {human(stat.get('size'))}")
        else:
            out.append(f"Database dump {dump['name']}: none yet")
    return out


# --- Forgejo -------------------------------------------------------------------------------------------------------

class Forgejo:
    """GET only, JSON; the token as an unredirected `Authorization: token` header."""

    def __init__(self, url, token, timeout=60):
        self.url, self.token, self.timeout, self.opener = url.rstrip("/"), token, timeout, None

    def get(self, path, query=None):
        """(status, JSON or None, headers)."""
        self.opener = self.opener or http_json.opener("same-origin")
        url = f"{self.url}/api/v1{path}" + (f"?{urllib.parse.urlencode(query)}" if query else "")
        try:
            answer = http_json.request("GET", url, via=self.opener, auth=f"token {self.token}", timeout=self.timeout,
                                       headers={"User-Agent": "homelab-iac forgejo-inventory"})
        except (urllib.error.URLError, OSError) as error:
            die(f"GET {path}: {getattr(error, 'reason', error)}")
        if answer.status >= 400:
            return answer.status, None, answer.headers
        return answer.status, answer.json(invalid="raise"), answer.headers


def repositories(api):
    seen, out = set(), []
    for page in range(1, MAX_PAGES + 1):
        status, found, headers = api.get("/repos/search", {"private": "true", "limit": PAGE, "page": page})
        if status != 200 or not isinstance(found, dict) or not found.get("ok", True):
            die(f"/repos/search page {page}: HTTP {status}")
        batch = found.get("data") or []
        for repo in batch:
            if repo["id"] not in seen:
                seen.add(repo["id"])
                out.append(repo)
        if len(batch) < PAGE:
            total = {k.lower(): v for k, v in (headers or {}).items()}.get("x-total-count")
            if total is not None and str(total).isdigit() and int(total) != len(out):
                die(f"/repos/search: {len(out)} repositories read, the server counts {total}")
            return out
    die(f"more than {MAX_PAGES * PAGE} repositories: refused rather than half counted")


def owner_class(owner):
    """An owner by name only when Forgejo says it is public; a missing or unknown visibility counts as private."""
    return owner["login"] if owner.get("visibility") == "public" else "other owners"


def kind(repo):
    return "mirror" if repo.get("mirror") else "fork" if repo.get("fork") else "source"


def dig(data, path):
    for key in path:
        data = (data or {}).get(key) if isinstance(data, dict) else None
    return data


def forgejo_part(api):
    repos = repositories(api)
    classes = {}
    for repo in repos:
        key = (owner_class(repo["owner"]), kind(repo), "private" if repo.get("private") or repo.get("internal") else "public")
        c = classes.setdefault(key, {"count": 0, "archived": 0, "empty": 0, "template": 0, "size": 0, "releases": 0})
        c["count"] += 1
        for flag in ("archived", "empty", "template"):
            c[flag] += bool(repo.get(flag))
        c["size"] += int(repo.get("size") or 0) * 1024   # KiB in the API
        c["releases"] += int(repo.get("release_counter") or 0)
    rows = [(*key, c["count"], c["archived"], c["empty"], c["template"], human(c["size"]), c["releases"]) for key, c in sorted(classes.items())]
    sums = {f: sum(c[f] for c in classes.values()) for f in ("count", "archived", "empty", "template", "size", "releases")}
    rows.append(("all", "", "", sums["count"], sums["archived"], sums["empty"], sums["template"], human(sums["size"]), sums["releases"]))
    out = [table(("owner", "kind", "visibility", "repositories", "archived", "empty", "template", "Git size", "releases"), rows)]
    by_kind = {k: sum(c["size"] for key, c in classes.items() if key[1] == k) for k in ("source", "fork", "mirror")}
    out.append("Git size by kind: " + ", ".join(f"{k} {human(v)}" for k, v in by_kind.items()))
    usage, unread = {}, []
    owners = {repo["owner"]["login"]: repo["owner"] for repo in repos}
    for login, owner in sorted(owners.items()):
        quoted = urllib.parse.quote(login, safe="")
        status, _, _ = api.get(f"/orgs/{quoted}")
        path = f"/orgs/{quoted}/quota" if status == 200 else f"/admin/users/{quoted}/quota"
        status, info, _ = api.get(path)
        if status != 200 or not isinstance(info, dict):
            unread.append(f"{owner_class(owner)} (HTTP {status})")
            continue
        totals = usage.setdefault(owner_class(owner), dict.fromkeys((f for f, _ in QUOTA_FIELDS), 0))
        for field, where in QUOTA_FIELDS:
            totals[field] += int(dig(info.get("used") or {}, ("size", *where)) or 0)
    if usage:
        rows = [(name, *(human(t[f]) for f, _ in QUOTA_FIELDS)) for name, t in sorted(usage.items())]
        rows.append(("all", *(human(sum(t[f] for t in usage.values())) for f, _ in QUOTA_FIELDS)))
        out.append(table(("owner", *(f for f, _ in QUOTA_FIELDS)), rows))
    if unread:
        out.append("Quota usage not read for: " + ", ".join(sorted(set(unread))))
    return out


def main(argv):
    parts = argv[1:] or ["truenas", "forgejo"]
    if any(p not in ("truenas", "forgejo") for p in parts):
        print(__doc__, file=sys.stderr)
        return 1
    failed = False
    if "truenas" in parts:
        print("## TrueNAS\n")
        try:
            dumps = (yaml.safe_load(STORAGE.read_text()) or {}).get("dumps") or []
            session = truenas_session.connect(die)
            try:
                print("\n\n".join(truenas_part(session, dumps)) + "\n")
            finally:
                session.close()
        except Exception as error:  # noqa: BLE001 - one part's failure is reported, the other still runs
            print(f"forgejo-inventory: TrueNAS not read: {type(error).__name__}: {error}", file=sys.stderr)
            failed = True
    if "forgejo" in parts:
        print("## Forgejo\n")
        token = os.environ.get("FORGEJO_TOKEN") or ""
        try:
            if not token:
                die("FORGEJO_TOKEN is not set (a site administrator's read-only token: an anonymous read misses the "
                    "private repositories and the quota)")
            url = str((yaml.safe_load(WIKI.read_text()) or {}).get("forgejo") or "")
            if not re.fullmatch(r"https://[a-z0-9.-]+", url):
                die(f"{WIKI.relative_to(ROOT)}: forgejo is not an https origin")
            print("\n\n".join(forgejo_part(Forgejo(url, token))) + "\n")
        except Exception as error:  # noqa: BLE001
            print(f"forgejo-inventory: Forgejo not read: {http_json.redact(str(error), [token])}", file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
