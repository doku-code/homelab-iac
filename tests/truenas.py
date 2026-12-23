#!/usr/bin/env python3
"""Offline tests of the NAS's apps as files: scripts/truenas-apps.py and services/truenas/apps (TASK-037).

No call reaches TrueNAS: the comparison, the placeholders and the masking are exercised on synthetic values, and
the committed files are checked for what must never be in them.
"""
import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("truenas_apps", ROOT / "scripts/truenas-apps.py")
apps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(apps)


class FakeSession:
    """TrueNAS's API as truenas-apps.py uses it, in memory: apps, their configuration, directories, jobs."""

    def __init__(self, installed, directories):
        self.apps = dict(installed)  # name -> (query entry, config)
        # path -> (uid, gid); a plain set of paths means directories owned by TrueNAS's apps user 568:568
        self.directories = dict(directories) if isinstance(directories, dict) else {path: (568, 568) for path in directories}
        self.calls = []

    def call(self, method, *params):
        self.calls.append((method, params))
        if method == "app.query":
            return [entry for entry, _ in self.apps.values()]
        if method == "app.config":
            return json.loads(json.dumps(self.apps[params[0]][1]))
        if method == "filesystem.stat":
            if params[0] not in self.directories:
                raise RuntimeError(f"filesystem.stat: Path {params[0]} not found")
            uid, gid = self.directories[params[0]]
            return {"type": "DIRECTORY", "uid": uid, "gid": gid, "mode": 0o40750, "acl": False, "is_mountpoint": True}
        if method == "app.create":
            payload = params[0]
            config = payload["custom_compose_config"] if payload["custom_app"] else payload["values"]
            self.apps[payload["app_name"]] = ({"name": payload["app_name"], "version": payload.get("version"), "custom_app": payload["custom_app"]}, config)
            return 7
        if method == "app.update":
            return 8
        if method == "core.get_jobs":
            return [{"id": params[0][0][2], "state": "SUCCESS"}]
        raise AssertionError(f"unexpected call {method}")

    def close(self):
        pass


def run(command, session, names, env):
    """A command of truenas-apps.py on the fake session: (exit code, what it printed)."""
    apps.connect = lambda: session
    saved = dict(os.environ)
    os.environ.update(env)
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            command(names)
        code = 0
    except SystemExit as exit:
        code = exit.code
    finally:
        os.environ.clear()
        os.environ.update(saved)
    return code, out.getvalue() + err.getvalue()


SHOWN = {"=": lambda a, b: a == b, "!=": lambda a, b: a != b}


def shown_here(question, siblings):
    return all(SHOWN[op](siblings.get(field), value) for field, op, value in question.get("show_if", []))


def validate(value, question, path, problems):
    """The checks TrueNAS's form applies to a value, on the trimmed schema of services/truenas/schemas."""
    kind = question["type"]
    if value is None and question.get("null"):
        return
    types = {"string": str, "hostpath": str, "path": str, "int": int, "boolean": bool, "dict": dict, "list": list}
    if not isinstance(value, types[kind]) or (kind == "int" and isinstance(value, bool)):
        problems.append(f"{path}: {value!r} is not a {kind}")
        return
    if "enum" in question and value not in question["enum"]:
        problems.append(f"{path}: {value!r} is not one of {question['enum'][:8]}")
    if kind == "int" and ("min" in question and value < question["min"] or "max" in question and value > question["max"]):
        problems.append(f"{path}: {value} is outside {question.get('min')}..{question.get('max')}")
    if kind == "string":
        if "min_length" in question and len(value) < question["min_length"] or "max_length" in question and len(value) > question["max_length"]:
            problems.append(f"{path}: length {len(value)} is outside {question.get('min_length')}..{question.get('max_length')}")
        if "valid_chars" in question and not re.search(question["valid_chars"], value):
            problems.append(f"{path}: {value!r} does not match {question['valid_chars']}")
        if question.get("required") and value == "" and question.get("private"):
            problems.append(f"{path}: required secret is empty")
    if kind == "dict":
        attrs = {a["variable"]: a for a in question.get("attrs", [])}
        for key in set(value) - set(attrs):
            problems.append(f"{path}.{key}: not in the form")
        for key, attr in attrs.items():
            visible = shown_here(attr, value)
            if key in value and not visible:
                problems.append(f"{path}.{key}: set but hidden by {attr['show_if']}")
            elif key in value:
                validate(value[key], attr, f"{path}.{key}", problems)
            elif visible and attr.get("required") and "default" not in attr:
                problems.append(f"{path}.{key}: required")
    if kind == "list" and question.get("items"):
        for index, item in enumerate(value):
            validate(item, question["items"][0], f"{path}[{index}]", problems)


def form_problems(values, schema):
    problems = []
    validate(values, {"type": "dict", "attrs": schema["questions"]}, "values", problems)
    return problems


def garage():
    """The Garage app file: its values pass the catalog form of the pinned version, and the choices of TASK-068."""
    document = yaml.safe_load((ROOT / "services/truenas/apps/garage.yaml").read_text())
    schema = json.loads((ROOT / f"services/truenas/schemas/garage-{document['version']}.json").read_text())
    assert (document["train"], document["version"], schema["app_version"]) == ("community", "1.3.0", "v2.6.0") and schema["train"] == "community"
    assert document["secrets"] == "/garage" and apps.placeholders(document["values"]) == {"GARAGE_ADMIN_TOKEN", "GARAGE_RPC_SECRET", "GARAGE_METRICS_TOKEN"}
    synthetic = {"GARAGE_ADMIN_TOKEN": "synthetic-admin-token", "GARAGE_RPC_SECRET": "0f" * 32, "GARAGE_METRICS_TOKEN": "synthetic-metrics-token"}
    os.environ.update(synthetic)
    values = apps.render(document["values"], set())
    for key in synthetic:
        del os.environ[key]
    problems = form_problems(values, schema)
    assert not problems, problems
    # The validator refuses what the form refuses.
    broken = json.loads(json.dumps(values))
    broken["garage"]["rpc_secret"] = "not-hex"
    broken["network"]["s3_port"]["bind_mode"] = "public"
    broken["storage"]["data"]["ix_volume_config"] = {"dataset_name": "data"}
    broken["resources"]["limits"]["cpus"] = "2"
    broken["extra"] = 1
    found = form_problems(broken, schema)
    assert len(found) == 7, found  # rpc_secret twice (length, characters), bind_mode and the host_ips it hides, ix_volume_config, cpus, extra
    garage_values, network, storage = values["garage"], values["network"], values["storage"]
    assert garage_values["replication_factor"] == 1 and garage_values["region"] == "garage"
    options = {o["path"]: o["value"] for o in garage_values["additional_options"]}
    assert ".s3_api.root_domain" not in options, "path style first: vhost style needs *.s3.doku-lab.net (docs/guides/garage.md)"
    # Hourly since #720: the recursive ZFS snapshot of fast-pool/garage holds a Garage snapshot at most an hour old.
    assert options[".metadata_auto_snapshot_interval"] == "1h" and options[".metadata_fsync"] == "true"
    assert not any("token" in path or "secret" in path for path in options), "secrets only through the form's private fields"
    assert (network["s3_port"]["port_number"], network["admin_port"]["port_number"]) == (30188, 30190)
    assert network["s3_port"]["host_ips"] == network["admin_port"]["host_ips"] == ["192.168.0.13"], "the NAS's LAN address only"
    assert garage_values["additional_envs"] == [{"name": "GARAGE_METRICS_TOKEN", "value": "synthetic-metrics-token"}], "/metrics needs a token"
    # Export of the running app gives the file back: every secret, the environment's included, becomes its placeholder.
    found = {}
    assert apps.extract_secrets("garage", values, found=found) == document["values"] and found == synthetic, found
    assert network["s3_port"]["bind_mode"] == network["admin_port"]["bind_mode"] == "published"
    assert network["s3_web_port"]["bind_mode"] == "exposed", "no anonymous website endpoint on the LAN"
    assert network["rpc_port"]["bind_mode"] == "exposed" and network["host_network"] is False
    assert storage["data"]["host_path_config"]["path"] == "/mnt/fast-pool/garage/data"
    assert storage["metadata"]["host_path_config"]["path"] == "/mnt/fast-pool/garage/meta"
    assert storage["metadata_snapshots"]["host_path_config"]["path"] == "/mnt/fast-pool/garage/metadata-snapshots"
    assert sorted(apps.host_paths(values)) == ["/mnt/fast-pool/garage/data", "/mnt/fast-pool/garage/meta",
                                               "/mnt/fast-pool/garage/metadata-snapshots"]
    # Every host path is a dataset the storage file declares, owned by the app's user, under the recursive snapshot
    # task that the replication sends (#720).
    declared = yaml.safe_load((ROOT / "services/truenas/storage.yaml").read_text())
    owned = {f"/mnt/{d['name']}" for d in declared["datasets"] if d.get("owner", {}).get("user") == values["run_as"]["user"]}
    assert set(apps.host_paths(values)) <= owned, set(apps.host_paths(values)) - owned
    assert any(t["dataset"] == "fast-pool/garage" and t["recursive"] for t in declared["snapshot_tasks"])
    limits = values["resources"]["limits"]
    assert limits["cpus"] <= 2 and limits["memory"] <= 2048, "an N100 with 16 GiB shared with Plex, Nextcloud, Forgejo"
    edge = {s["name"]: s for s in yaml.safe_load((ROOT / "ansible/vars/edge.yml").read_text())["edge_sites"]}
    assert edge["s3"]["backend"] == f"http://192.168.0.13:{network['s3_port']['port_number']}"
    # The admin port is routed only for Garage's administration interface (#777): one name, LAN only, behind Authentik,
    # an explicit path list without the machine endpoints (tests/edge.py holds the exact list).
    admin = f":{network['admin_port']['port_number']}"
    routed = {name for name, s in edge.items() if admin in s["backend"] or any(admin in p["backend"] for p in s.get("paths", []))}
    assert routed == {"garage"}, f"the admin API is routed only for the interface: {routed}"
    ui = edge["garage"]
    assert ui["backend"] == f"http://192.168.0.13{admin}", ui["backend"]
    assert ui["lan_only"] is True and ui["authentik"] is True and ui["allow"], "LAN only, behind Authentik, an explicit path list"
    assert not {"/metrics", "/health", "/check"} & set(ui["allow"]) and not any(p in ("/*", "/v2/*") for p in ui["allow"]), "no machine endpoint, no catch-all"
    return document


def installation():
    """Plan shows an app with a file and no installation; apply installs it only when TRUENAS_APPS_INSTALL names it."""
    plex = {"name": "plex", "version": "1.3.25", "custom_app": False}
    plex_config = yaml.safe_load((ROOT / "services/truenas/apps/plex.yaml").read_text())["values"]
    secrets = {"GARAGE_ADMIN_TOKEN": "synthetic-admin-token", "GARAGE_RPC_SECRET": "0f" * 32, "GARAGE_METRICS_TOKEN": "synthetic-metrics-token"}
    datasets = {"/mnt/fast-pool/garage/data", "/mnt/fast-pool/garage/meta", "/mnt/fast-pool/garage/metadata-snapshots"}

    session = FakeSession({"plex": (plex, plex_config)}, datasets)
    code, out = run(apps.cmd_plan, session, ["plex", "garage"], secrets)
    assert code == 2 and "garage: would install (community catalog app garage 1.3.0)" in out and "plex: no change" in out, out
    assert "host path" not in out and not any(m in ("app.create", "app.update") for m, _ in session.calls)

    # A dataset that does not exist yet (TASK-065) is named; apply refuses to install before it exists.
    session = FakeSession({"plex": (plex, plex_config)}, {"/mnt/fast-pool/garage/data", "/mnt/fast-pool/garage/metadata-snapshots"})
    code, out = run(apps.cmd_plan, session, ["garage"], secrets)
    assert code == 2 and "host path /mnt/fast-pool/garage/meta: filesystem.stat: Path /mnt/fast-pool/garage/meta not found" in out, out
    code, out = run(apps.cmd_apply, session, ["garage"], {**secrets, "TRUENAS_APPS_APPROVED": "yes", "TRUENAS_APPS_INSTALL": "garage"})
    assert code == 1 and "create them first" in out and "app.create" not in [m for m, _ in session.calls], out

    # Datasets as created without an owner (root:root): the app (run_as 568:568) could not write there; refused.
    session = FakeSession({"plex": (plex, plex_config)}, {path: (0, 0) for path in datasets})
    code, out = run(apps.cmd_plan, session, ["garage"], secrets)
    assert code == 2 and out.count("owned by 0:0, the app runs as 568:568; set the dataset's owner in services/truenas/storage.yaml") == 3, out
    code, out = run(apps.cmd_apply, session, ["garage"], {**secrets, "TRUENAS_APPS_APPROVED": "yes", "TRUENAS_APPS_INSTALL": "garage"})
    assert code == 1 and "create them first" in out and "app.create" not in [m for m, _ in session.calls], out

    # An installation runs alone: the selection must be exactly the apps to install, so no other app is updated with it.
    for selected in ([], ["plex", "garage"]):
        session = FakeSession({"plex": (plex, plex_config)}, datasets)
        code, out = run(apps.cmd_apply, session, selected, {**secrets, "TRUENAS_APPS_APPROVED": "yes", "TRUENAS_APPS_INSTALL": "garage"})
        assert code == 1 and "an installation runs alone: select exactly the apps to install (TRUENAS_APPS=garage)" in out, out
        assert not session.calls, "refused before connecting"

    # A missing secret names the app's own store path.
    code, out = run(apps.cmd_plan, FakeSession({}, datasets), ["garage"], {})
    assert code == 1 and "store path /garage" in out and "synthetic" not in out, out

    # Approval alone does not install.
    session = FakeSession({"plex": (plex, plex_config)}, datasets)
    code, out = run(apps.cmd_apply, session, ["plex", "garage"], {**secrets, "TRUENAS_APPS_APPROVED": "yes"})
    assert "garage: not installed; left alone (install it with TRUENAS_APPS_INSTALL=garage" in out, out
    assert "app.create" not in [m for m, _ in session.calls] and code == 0, out

    # Naming an app without a file, or one already installed, is refused before anything changes.
    code, out = run(apps.cmd_apply, FakeSession({}, datasets), [], {**secrets, "TRUENAS_APPS_APPROVED": "yes", "TRUENAS_APPS_INSTALL": "minio"})
    assert code == 1 and "minio: no file" in out
    session = FakeSession({"plex": (plex, plex_config)}, datasets)
    code, out = run(apps.cmd_apply, session, ["plex"], {**secrets, "TRUENAS_APPS_APPROVED": "yes", "TRUENAS_APPS_INSTALL": "plex"})
    assert code == 1 and "already installed" in out and "app.create" not in [m for m, _ in session.calls]

    # Approval and the name: installed once, from the catalog, with the rendered values; then the plan is clean.
    session = FakeSession({"plex": (plex, plex_config)}, datasets)
    code, out = run(apps.cmd_apply, session, ["garage"], {**secrets, "TRUENAS_APPS_APPROVED": "yes", "TRUENAS_APPS_INSTALL": "garage"})
    assert code == 0 and "garage: installed" in out, out
    (payload,) = [p[0] for m, p in session.calls if m == "app.create"]
    assert {k: payload[k] for k in ("app_name", "custom_app", "catalog_app", "train", "version")} == {
        "app_name": "garage", "custom_app": False, "catalog_app": "garage", "train": "community", "version": "1.3.0"}
    assert payload["values"]["garage"]["rpc_secret"] == "0f" * 32 and "${" not in json.dumps(payload)
    assert "0f" * 32 not in out and "synthetic-admin-token" not in out, "secrets are never printed"
    code, out = run(apps.cmd_plan, session, ["garage"], secrets)
    assert code == 0 and "garage: no change" in out, out

    # A custom app is installed from its Compose project.
    custom = {"name": "demo", "kind": "custom", "compose": {"services": {"web": {"image": "example/web:1.0", "volumes": ["/mnt/tank/demo:/data"]}}}}
    assert apps.install_payload("demo", custom, custom["compose"]) == {"app_name": "demo", "custom_app": True, "custom_compose_config": custom["compose"]}
    assert list(apps.host_paths(custom["compose"])) == ["/mnt/tank/demo"]


def main():
    # Export: what looks like a secret leaves the file for a placeholder named after the app and the key.
    found = {}
    live = {"services": {"vpn": {"environment": ["TZ=America/Toronto", "WIREGUARD_PRIVATE_KEY=synthetic-value", "API_TOKEN="], "image": "example/vpn:1.2.3"}},
            "plex": {"claim_token": "synthetic-claim", "limits": {"cpus": 4}}}
    template = apps.extract_secrets("my-app", live, found=found)
    assert found == {"MY_APP_WIREGUARD_PRIVATE_KEY": "synthetic-value", "MY_APP_CLAIM_TOKEN": "synthetic-claim"}, found
    assert "synthetic" not in yaml.safe_dump(template) and template["services"]["vpn"]["environment"][2] == "API_TOKEN=", "an empty value is no secret"
    assert apps.placeholders(template) == set(found)

    # Plan: placeholders come from the environment; a missing one is named, never replaced silently.
    missing = set()
    os.environ.update(found)
    assert apps.render(template, missing) == live and not missing
    del os.environ["MY_APP_CLAIM_TOKEN"]
    apps.render(template, missing)
    assert missing == {"MY_APP_CLAIM_TOKEN"}
    os.environ.update(found)

    # Differences are listed by path, and a value at a placeholder's path is never shown.
    changed = apps.render(template, set())
    changed["services"]["vpn"]["image"] = "example/vpn:1.2.4"
    changed["services"]["vpn"]["environment"][1] = "WIREGUARD_PRIVATE_KEY=another-synthetic"
    listed = list(apps.differences(changed, live))
    assert [path for path, _, _ in listed] == ["services.vpn.environment[1]", "services.vpn.image"], listed
    hidden = set(apps.secret_paths(template))
    assert hidden == {"services.vpn.environment[1]", "plex.claim_token"}
    assert [apps.shown(path, value, hidden) for path, value, _ in listed] == ["<secret>", '"example/vpn:1.2.4"']
    assert not list(apps.differences(live, live))
    # A list of another length, or a key missing on one side, is reported at the parent path: hidden as a whole
    # when a secret lives below it (the whole list would otherwise be printed, secret included).
    longer = apps.render(template, set())
    longer["services"]["vpn"]["environment"].append("EXTRA=1")
    listed = list(apps.differences(longer, live))
    assert [path for path, _, _ in listed] == ["services.vpn.environment"], listed
    assert all(apps.shown(path, side, hidden) == "<secret>" for path, one, other in listed for side in (one, other))
    gone = apps.render(template, set())
    del gone["services"]["vpn"]["environment"]
    listed = list(apps.differences(gone, live))
    assert [apps.shown(path, other, hidden) for path, _, other in listed] == ["<secret>"], listed
    assert "synthetic" not in json.dumps([apps.shown(p, v, hidden) for p, a, b in listed for v in (a, b)])

    # The gates: nothing is applied without the approval, and a key is needed before any connection.
    script = [sys.executable, str(ROOT / "scripts/truenas-apps.py")]
    env = {k: v for k, v in os.environ.items() if not k.startswith("TRUENAS_")}
    refused = subprocess.run(script + ["apply"], capture_output=True, text=True, env=env)
    assert refused.returncode == 1 and "TRUENAS_APPS_APPROVED=yes" in refused.stderr
    no_key = subprocess.run(script + ["plan"], capture_output=True, text=True, env=env)
    assert no_key.returncode == 1 and "TRUENAS_API_KEY" in no_key.stderr
    # its own calls and the job wait's (scripts/truenas_session.py, #362)
    source = (ROOT / "scripts/truenas-apps.py").read_text() + (ROOT / "scripts/truenas_session.py").read_text()
    called = set(re.findall(r'session\.call\("([a-z_.]+)"', source))
    assert called == {"app.query", "app.config", "app.update", "app.upgrade", "app.create", "core.get_jobs", "filesystem.stat"}, \
        "no delete, nothing outside the apps but a read of the host paths"
    installation()
    garage()

    # The committed files.
    files = sorted((ROOT / "services/truenas/apps").glob("*.yaml"))
    assert {path.stem for path in files} >= {"qbit-vpn", "plex", "garage"} and "forgejo" not in {path.stem for path in files}, "Forgejo is left alone"
    for path in files:
        document = yaml.safe_load(path.read_text())
        assert document["name"] == path.stem and document["kind"] in ("custom", "catalog")
        assert re.fullmatch(r"/[a-z0-9-]+", apps.store(document)), f"{path.name}: secrets is a store path"
        body = apps.body(document)
        assert not any(key.startswith("ix_") for key in body), "TrueNAS's own context is not ours to set"
        clean = {}
        apps.extract_secrets(path.stem, body, found=clean)
        assert all(apps.PLACEHOLDER.search(value) for value in clean.values()), f"{path.name}: a secret is written in the file: {sorted(clean)}"
        if document["kind"] == "catalog":
            assert re.fullmatch(r"\d+\.\d+\.\d+", document["version"]) and document["train"] in ("stable", "community", "enterprise")
        else:
            for service in body["services"].values():
                assert ":" in service["image"], "an image names its tag"
    makefile = (ROOT / "Makefile").read_text()
    assert 'test "$(TRUENAS_APPS_APPROVED)" = yes' in makefile and "truenas-apps.py plan" in makefile
    print("PASS: secrets leave the files for placeholders, differences hide them, apply is gated, an app is installed only when "
          "named (host paths checked, never deleted), Garage's values pass its catalog form, committed files hold no secret")


if __name__ == "__main__":
    main()
