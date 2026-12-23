#!/usr/bin/env python3
"""scripts/forgejo-inventory.py (#761) offline: a fake TrueNAS session and a fake Forgejo API. Sizes and counts by
class, every page read, the quota of each owner asked where Forgejo answers it, read-only calls only, and never a
private repository's or a non-public owner's name, nor the token, in what it prints."""
import contextlib
import importlib.util
import io
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("forgejo_inventory", ROOT / "scripts/forgejo-inventory.py")
inventory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inventory)
GiB, MiB = 1024 ** 3, 1024 ** 2
TOKEN = "fake-token-6f1c2d"


def prop(value):
    return {"rawvalue": str(value), "parsed": value}


class NAS:
    def __init__(self):
        self.calls = []
        self.datasets = [
            {"id": "fast-pool/apps", "used": prop(9 * GiB)},
            {"id": "fast-pool/apps/forgejo", "used": prop(3 * GiB), "usedbydataset": prop(0), "usedbysnapshots": prop(0), "compressratio": prop(1.0)},
            {"id": "fast-pool/apps/forgejo/data", "used": prop(2 * GiB), "usedbydataset": prop(GiB), "usedbysnapshots": prop(GiB), "compressratio": prop(1.31)},
            {"id": "fast-pool/apps/forgejo/postgres", "used": prop(GiB), "usedbydataset": prop(800 * MiB), "usedbysnapshots": prop(224 * MiB), "compressratio": prop(2.5)},
            {"id": "tank/forgejo_repos", "used": prop(49 * GiB), "usedbydataset": prop(48 * GiB), "usedbysnapshots": prop(GiB), "compressratio": prop(1.02)},
            {"id": "backup-pool/backups/forgejo/database-dump", "used": prop(5 * MiB)},
            {"id": "tank/notforgejo", "used": prop(GiB)},
        ]
        self.dump = True

    def call(self, method, *params):
        self.calls.append(method)
        if method == "pool.dataset.query":
            assert params == ([], {"extra": {"flat": True, "properties": inventory.DATASET_PROPERTIES}}), params
            return self.datasets
        if method == "pool.snapshot.query":
            ((filters,), options) = params
            assert filters[:2] == ["dataset", "="] and options == {"count": True}, params
            return {"fast-pool/apps/forgejo/data": 62, "tank/forgejo_repos": 62}.get(filters[2], 0)
        if method == "app.query":
            assert params == ([["name", "=", "forgejo"]],)
            return [{"name": "forgejo", "state": "RUNNING", "human_version": "11.0.1_1.2.3", "upgrade_available": False,
                     "active_workloads": {"container_details": [
                         {"service_name": "forgejo", "image": "codeberg.org/forgejo/forgejo:11.0.1", "state": "running"},
                         {"service_name": "postgres", "image": "postgres:17", "state": "running"}],
                         "volumes": [{"source": "/mnt/fast-pool/apps/forgejo/data", "destination": "/var/lib/gitea", "mode": "rw"},
                                     {"source": "/mnt/tank/forgejo_repos", "destination": "/var/lib/gitea/git", "mode": "rw"},
                                     {"source": "/etc/localtime", "destination": "/etc/localtime", "mode": "ro"}]}}]
        if method == "filesystem.listdir":
            assert params == ("/mnt/backup-pool/backups/forgejo/database-dump", [["name", "=", "forgejo.dump"]]), params
            return [{"name": "forgejo.dump"}] if self.dump else []
        if method == "filesystem.stat":
            return {"size": 7 * MiB}
        raise AssertionError(f"not a read call this tool makes: {method}")

    def close(self):
        pass


def repo(id_, owner, name, **flags):
    return {"id": id_, "name": name, "full_name": f"{owner['login']}/{name}", "owner": owner, "size": flags.pop("size", 1024),
            "release_counter": flags.pop("releases", 0), **flags}


PUBLIC_ORG = {"login": "oss-archive", "visibility": "public", "email": "org@example.invalid"}
PUBLIC_USER = {"login": "dev", "visibility": "public", "email": "dev@example.invalid"}
HIDDEN_ORG = {"login": "secret-org", "visibility": "private"}
LIMITED_USER = {"login": "quiet-user", "visibility": "limited"}
REPOS = ([repo(i, PUBLIC_ORG, f"mirror-{i}", mirror=True, size=10 * 1024) for i in range(1, 61)]
         + [repo(100, PUBLIC_USER, "tool", releases=3, size=2048), repo(101, PUBLIC_USER, "tool-fork", fork=True),
            repo(102, PUBLIC_USER, "private-notes", private=True, archived=True),
            repo(200, HIDDEN_ORG, "hidden-project", private=True, releases=2, size=4096),
            repo(201, LIMITED_USER, "limited-thing", empty=True, size=0)])


class API:
    """Forgejo's answers: /repos/search in pages of inventory.PAGE with X-Total-Count; quota per owner."""

    def __init__(self, repos=REPOS):
        self.repos, self.paths, self.total = list(repos), [], None
        self.quota = {"/orgs/oss-archive/quota": {"git": {"LFS": GiB}, "assets": {"attachments": {"releases": 0, "issues": 0}}},
                      "/admin/users/dev/quota": {"git": {"LFS": 0}, "assets": {"attachments": {"releases": 30 * MiB, "issues": MiB},
                                                                               "packages": {"all": 200 * MiB}, "artifacts": 5 * MiB}},
                      "/orgs/secret-org/quota": {"git": {"LFS": 2 * GiB}},
                      "/admin/users/quiet-user/quota": {}}

    def get(self, path, query=None):
        self.paths.append(path)
        if path == "/repos/search":
            assert query["private"] == "true" and query["limit"] == inventory.PAGE, query
            page = self.repos[(query["page"] - 1) * inventory.PAGE: query["page"] * inventory.PAGE]
            return 200, {"ok": True, "data": page}, {"X-Total-Count": str(self.total if self.total is not None else len(self.repos))}
        if path in ("/orgs/oss-archive", "/orgs/secret-org"):
            return 200, {}, {}
        if path.startswith("/orgs/") and path.count("/") == 2:
            return 404, None, {}
        if path in self.quota:
            return 200, {"used": {"size": self.quota[path]}}, {}
        return 403, None, {}


def run(argv, nas=None, api=None, env=None):
    out, err = io.StringIO(), io.StringIO()
    saved = (inventory.truenas_session.connect, inventory.Forgejo, dict(os.environ))
    inventory.truenas_session.connect = lambda fail: nas
    inventory.Forgejo = lambda url, token: (api.__setattr__("seen", (url, token)) or api)
    os.environ.pop("FORGEJO_TOKEN", None)
    os.environ.update(env if env is not None else {"FORGEJO_TOKEN": TOKEN})
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = inventory.main(["forgejo-inventory.py", *argv])
    finally:
        inventory.truenas_session.connect, inventory.Forgejo = saved[:2]
        os.environ.clear()
        os.environ.update(saved[2])
    return code, out.getvalue(), err.getvalue()


def rows(text):
    """Every table row of the output as its stripped cells."""
    return [[c.strip() for c in line.strip().strip("|").split("|")] for line in text.splitlines()
            if line.startswith("| ") and not line.startswith("|-")]


def never_disclosed(text):
    for secret in ("private-notes", "hidden-project", "secret-org", "limited-thing", "quiet-user", TOKEN, "@example.invalid"):
        assert secret not in text, f"{secret!r} printed"


def main():
    nas, api = NAS(), API()
    code, out, err = run([], nas, api)
    assert code == 0 and not err, err
    never_disclosed(out)
    # TrueNAS: only the datasets named forgejo, their sizes and snapshot counts; the app's services and host mounts.
    table = rows(out)
    assert ["fast-pool/apps/forgejo/data", "2.00 GiB", "1.00 GiB", "1.00 GiB", "62", "1.31x"] in table, out
    assert ["tank/forgejo_repos", "49.00 GiB", "48.00 GiB", "1.00 GiB", "62", "1.02x"] in table
    assert "backup-pool/backups/forgejo/database-dump" in out and "tank/notforgejo" not in out
    assert not [r for r in table if r[0] == "fast-pool/apps"]
    assert "App forgejo: 11.0.1_1.2.3 (RUNNING)" in out and "| postgres " in out and "postgres:17" in out
    assert "/mnt/tank/forgejo_repos" in out and "/etc/localtime" not in out, "host paths of datasets only"
    assert "Database dump forgejo: 7.0 MiB" in out
    assert set(nas.calls) == {"pool.dataset.query", "pool.snapshot.query", "app.query", "filesystem.listdir", "filesystem.stat"}
    # Forgejo: two pages read; classes by public owner, kind and visibility; hidden owners together.
    assert api.paths.count("/repos/search") == 2 and api.seen == ("https://git.doku-lab.net", TOKEN)
    table = rows(out)
    assert ["oss-archive", "mirror", "public", "60", "0", "0", "0", "600.0 MiB", "0"] in table, out
    assert ["dev", "source", "public", "1", "0", "0", "0", "2.0 MiB", "3"] in table
    assert ["dev", "source", "private", "1", "1", "0", "0", "1.0 MiB", "0"] in table and ["dev", "fork", "public", "1", "0", "0", "0", "1.0 MiB", "0"] in table
    assert ["other owners", "source", "private", "1", "0", "0", "0", "4.0 MiB", "2"] in table
    assert ["other owners", "source", "public", "1", "0", "1", "0", "0 B", "0"] in table, "a limited owner is not named"
    assert ["all", "", "", "65", "1", "1", "0", "608.0 MiB", "5"] in table, out
    assert "Git size by kind: source 7.0 MiB, fork 1.0 MiB, mirror 600.0 MiB" in out, out
    # Quota: an organization's at /orgs/{org}/quota, a user's at /admin/users/{user}/quota; non-public owners summed.
    assert "/orgs/oss-archive/quota" in api.paths and "/admin/users/dev/quota" in api.paths and "/admin/users/quiet-user/quota" in api.paths
    assert ["oss-archive", "1.00 GiB", "0 B", "0 B", "0 B", "0 B"] in table and ["dev", "0 B", "30.0 MiB", "1.0 MiB", "200.0 MiB", "5.0 MiB"] in table
    assert ["other owners", "2.00 GiB", "0 B", "0 B", "0 B", "0 B"] in table and ["all", "3.00 GiB", "30.0 MiB", "1.0 MiB", "200.0 MiB", "5.0 MiB"] in table

    # A quota Forgejo refuses (disabled, or the token lacks a scope): named by class, the rest still printed; exit 0.
    api = API()
    del api.quota["/orgs/secret-org/quota"]
    code, out, err = run(["forgejo"], NAS(), api)
    assert code == 0 and "Quota usage not read for: other owners (HTTP 403)" in out and "## TrueNAS" not in out, out
    never_disclosed(out)
    # Counts that do not add up are refused, not printed.
    api = API()
    api.total = 70
    code, out, err = run(["forgejo"], NAS(), api)
    assert code == 1 and "65 repositories read, the server counts 70" in err and not [r for r in rows(out) if r[0] == "all"], err
    # No token: refused (an anonymous read misses the private repositories); TrueNAS still read.
    code, out, err = run([], NAS(), API(), env={})
    assert code == 1 and "FORGEJO_TOKEN is not set" in err and "App forgejo" in out, err
    # Without a dump yet.
    nas = NAS()
    nas.dump = False
    code, out, _ = run(["truenas"], nas, API())
    assert code == 0 and "Database dump forgejo: none yet" in out and "filesystem.stat" not in nas.calls
    # A TrueNAS failure is reported; the Forgejo part still runs.
    class Broken(NAS):
        def call(self, method, *params):
            raise RuntimeError("synthetic")
    code, out, err = run([], Broken(), API())
    assert code == 1 and "TrueNAS not read: RuntimeError: synthetic" in err and [r for r in rows(out) if r[0] == "all"]
    # The token is redacted from an error message that carries it.
    class Leaky(API):
        def get(self, path, query=None):
            inventory.die(f"GET {path}: refused with token {TOKEN}")
    code, out, err = run(["forgejo"], NAS(), Leaky())
    assert code == 1 and TOKEN not in err and "***" in err, err
    assert run(["everything"], NAS(), API())[0] == 1
    # An owner whose visibility is missing or unknown is not named (fail closed): only "public" is.
    for owner in ({"login": "no-visibility"}, {"login": "odd-visibility", "visibility": "Public "}, {"login": "null", "visibility": None}):
        assert inventory.owner_class(owner) == "other owners", owner
    assert inventory.owner_class(PUBLIC_USER) == "dev"
    # Read-only by construction: the Forgejo client has a get and nothing else.
    source = (ROOT / "scripts/forgejo-inventory.py").read_text()
    assert '"GET"' in source and not any(f'"{m}"' in source for m in ("POST", "PUT", "PATCH", "DELETE"))
    makefile = (ROOT / "Makefile").read_text()
    recipe = makefile.split("\nforgejo-inventory:", 1)[1].split("\n\n", 1)[0]
    assert "scripts/forgejo-inventory.py $(FORGEJO_INVENTORY_PARTS)" in recipe, recipe
    # The token comes from the store (secrets.py run), never typed on a command line in the documented commands.
    block = makefile.split("# What Forgejo's backup has to copy", 1)[1].split("\nforgejo-restore-cleanup:", 1)[0]
    for text in (block, (ROOT / "docs/guides/forgejo-backup.md").read_text()):
        assert "FORGEJO_TOKEN=..." not in text and "FORGEJO_TOKEN=…" not in text, "the token typed on a command line"
    print("PASS: Forgejo's inventory (#761): datasets, app, dump size; repositories by owner, kind and visibility, every "
          "page, quota per owner; refusals; no private name, e-mail address or token printed; GET and query calls only")


if __name__ == "__main__":
    main()
