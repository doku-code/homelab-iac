#!/usr/bin/env python3
"""The backup coverage matrix (TASK-070, docs/architecture/backup-and-recovery.md) names every service.

Fails when an Argo CD application (services/argocd/apps/*.yaml) or a service with services/<name>/service.yaml has no
row, when a service of TASK-070 is missing, when a guest of the PBS jobs or a Garage bucket is not mentioned, or when
a row lacks a column or a known state; and the storage policy (#685) where it is cheap to check: no copy on a volume
served from a compute node, every backup dataset of backup-pool named in a row. The placement policy (#749): nothing
live mounts backup-pool; only the backup and recovery workloads below do, and every other file that names a path on it
is a known tool or a known violation with its work package. Offline: reads files only.
"""
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs/architecture/backup-and-recovery.md"
COLUMNS = ["Service", "Data lives", "Covered by", "Consistency", "Restore (one line)", "Needs first", "State today",
           "Outside `backup-pool`"]
# The services TASK-070 names, and the ones its brief adds (one key each).
REQUIRED = {"postgresql", "plane", "forgejo", "phase", "authentik", "vaultwarden", "netbox", "opentofu-state", "wiki",
            "windmill", "grafana", "victoriametrics", "loki", "home-assistant", "dns", "edge", "k3s", "argocd"}
STATES = ("covered", "designed", "blocked", "out of scope")
# The placement policy (the operator's decision of 2026-12-22, #749; docs/architecture/data-services.md, "Placement
# policy"): no live application may need backup-pool. The k3s workloads that may mount one of its exports, by kind,
# namespace and name: backup and recovery jobs only. A new one is added here on purpose, with its reason.
BACKUP_WORKLOADS = {
    ("CronJob", "penpot", "penpot-assets-copy"): "the hourly copy of Penpot's assets (#685)",
    ("CronJob", "penpot", "penpot-assets-verify"): "the daily check of that copy",
    ("Job", "penpot", "penpot-assets-copy-init"): "the copy's marker, written once",
    ("Job", "penpot-restore", "penpot-restore-copy"): "the Penpot restore exercise, read-only",
}
BACKUP_MOUNT = "/mnt/backup-pool"
# Every other file that names a path on backup-pool, and why it may. A new one fails until it is placed here, and an
# entry whose file (or, for a prefix ending in /, every file under it) no longer names backup-pool fails too, so a
# reason cannot outlive what it explains.
BACKUP_POOL_FILES = {
    "services/truenas/storage.yaml": "declares backup-pool's datasets and exports",
    "services/storage/backup-copies.yaml": "the PersistentVolume of Penpot's copy, mounted by backup jobs only (checked)",
    "services/penpot/restore-copy.yaml": "the Penpot restore exercise (checked)",
    "scripts/penpot-restore.py": "the Penpot restore exercise",
    "scripts/garage-restore.py": "Garage's restore exercise: clones of the replica on a disposable VM",
    "ansible/playbooks/restore-exercise-garage.yml": "Garage's restore exercise",
    "scripts/forgejo-restore.py": "Forgejo's restore exercise: clones of the copies on a disposable VM (#761)",
    "ansible/playbooks/restore-exercise-forgejo.yml": "Forgejo's restore exercise (#761)",
    "services/pbs/pbs.yaml": "declared exception: PBS's installer ISO in backup-pool/media (#757)",
    "services/truenas/vms/pbs.yaml": "declared exception: PBS's installer ISO in backup-pool/media, the CD-ROM a reinstallation declares (#787) (#757)",
    "scripts/pve-media-storage.py": "declared exception: the Proxmox storage media on backup-pool/media (#757)",
    "terraform/stacks/pve-media-storage/": "declared exception: the Proxmox storage media on backup-pool/media (#757)",
}
# The one declared exception (the operator's decision of 2026-12-22, #757): the installation and recovery media stay
# on backup-pool/media. Its files are this fixed list (review 1 of #757: a new file whose reason reads "declared
# exception" is not accepted by itself). Each may name backup-pool/media; the values are what else on backup-pool it
# may name, and why.
MEDIA_EXCEPTION = "backup-pool/media"
MEDIA_EXCEPTION_FILES = {
    "services/pbs/pbs.yaml": {},
    "services/truenas/vms/pbs.yaml": {"backup-pool/pbs-datastore": "the PBS VM's datastore disk: the backup service itself"},
    "scripts/pve-media-storage.py": {},
    "terraform/stacks/pve-media-storage/": {},
}
# A path on backup-pool in any form: its mount (/mnt/backup-pool/...), a zvol (/dev/zvol/backup-pool/...), an NFS
# export (host:/mnt/backup-pool/...) or the dataset's bare name (backup-pool/...). The pool's name alone is prose, its
# mount alone is a path.
POOL_NAME = re.compile(r"(?<![\w.-])backup-pool(/[^\s\"'`),;]*)?")


def outside_exception(text, allowed=()):
    """The paths on backup-pool a file of the declared exception names outside backup-pool/media and its allowed
    datasets, and every path with a '..' component, whatever it points at."""
    found = set()
    for match in POOL_NAME.finditer(text):
        before = text[:match.start()]
        prefix = next((p for p in ("/dev/zvol/", "/mnt/") if before.endswith(p)), "")
        rest = (match.group(1) or "").rstrip(".:")
        if not rest and prefix != "/mnt/":
            continue
        dataset = "backup-pool" + rest.rstrip("/")
        parts = dataset.split("/")
        inside = any(dataset == d or dataset.startswith(d + "/") for d in (MEDIA_EXCEPTION, *allowed))
        if ".." in parts or not inside:
            found.add(prefix + "backup-pool" + rest)
    return sorted(found)


def unlisted_and_stale(naming, allowed):
    """The files naming backup-pool without an entry, and the entries no file naming it matches any more."""
    def matches(name, key):
        return name == key or (key.endswith("/") and name.startswith(key))
    unknown = sorted(n for n in naming if not any(matches(n, k) for k in allowed))
    stale = sorted(k for k in allowed if not any(matches(n, k) for n in naming))
    return unknown, stale


def matrix(text):
    """The rows of the table under '## Coverage matrix': a list of cell lists, the header checked."""
    section = text.split("## Coverage matrix", 1)[1].split("\n## ", 1)[0]
    lines = [line for line in section.splitlines() if line.startswith("|")]
    header = [cell.strip() for cell in lines[0].strip("|").split("|")]
    assert header == COLUMNS, header
    assert set(lines[1].replace("|", "").strip()) <= {"-", " "}, "separator line"
    return [[cell.strip() for cell in line.strip().strip("|").split("|")] for line in lines[2:]]


def keys(rows):
    found = {}
    for row in rows:
        for key in re.findall(r"`([a-z0-9-]+)`", row[0]):
            assert key not in found, f"key {key} in two rows"
            found[key] = row
    return found


def expected_services(root=ROOT):
    apps = {yaml.safe_load(path.read_text())["metadata"]["name"] for path in (root / "services/argocd/apps").glob("*.yaml")}
    described = {path.parent.name for path in (root / "services").glob("*/service.yaml")}
    return apps, described


def missing(rows, apps, described):
    found = keys(rows)
    return sorted((apps | described | REQUIRED) - set(found))


GUEST_IDS = re.compile(r"\b(?:VMs?|CTs?) (\d{3}(?:(?:[–/-]|, )\d{3})*)")


def mentioned_numbers(rows):
    """The guest ids the matrix names in its "Data lives" column, after "VM", "VMs", "CT" or "CTs" (lists like
    "VMs 302, 303", "370/371" and ranges like "361–363" expanded). Any other three-digit number (a size, a port, a
    task, a follow-up) is not a guest."""
    column = COLUMNS.index("Data lives")
    numbers = set()
    for row in rows:
        for group in GUEST_IDS.findall(row[column]):
            for part in re.split(r", |/", group):
                ends = re.split(r"[–-]", part)
                numbers |= set(range(int(ends[0]), int(ends[-1]) + 1))
    return numbers


def manifests(root=ROOT):
    """(path, document) of every Kubernetes object in the YAML files under services/ and gitops/ (templates that do not
    parse are skipped: they are not applied as they stand)."""
    listed = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", "services", "gitops"], check=True,
                            capture_output=True, text=True).stdout.split("\0")
    found = []
    for name in listed:
        if not name.endswith((".yaml", ".yml")):
            continue
        try:
            documents = list(yaml.safe_load_all((root / name).read_text()))
        except yaml.YAMLError:
            continue
        found += [(name, d) for d in documents if isinstance(d, dict) and isinstance(d.get("metadata"), dict) and "kind" in d]
    return found


def pod_spec(document):
    spec = document.get("spec") or {}
    kind = document["kind"]
    if kind == "Pod":
        return spec
    if kind == "CronJob":
        spec = (spec.get("jobTemplate") or {}).get("spec") or {}
    elif kind not in ("Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Job"):
        return None
    return (spec.get("template") or {}).get("spec") or {}


def backup_pool_mounts(documents):
    """The PersistentVolumes on backup-pool's exports, and every workload whose pods mount one (through a claim bound to
    it, or an inline NFS volume): {(kind, namespace, name): path}."""
    volumes = {d["metadata"]["name"]: d for _, d in documents if d["kind"] == "PersistentVolume"
               and str(((d.get("spec") or {}).get("nfs") or {}).get("path", "")).startswith(BACKUP_MOUNT)}
    claims = {(v["spec"]["claimRef"]["namespace"], v["spec"]["claimRef"]["name"]) for v in volumes.values() if v["spec"].get("claimRef")}
    claims |= {(d["metadata"].get("namespace"), d["metadata"]["name"]) for _, d in documents
               if d["kind"] == "PersistentVolumeClaim" and (d.get("spec") or {}).get("volumeName") in volumes}
    users = {}
    for path, d in documents:
        spec = pod_spec(d)
        namespace = d["metadata"].get("namespace")
        for volume in (spec or {}).get("volumes") or []:
            claim = (volume.get("persistentVolumeClaim") or {}).get("claimName")
            inline = str((volume.get("nfs") or {}).get("path", ""))
            if (namespace, claim) in claims or inline.startswith(BACKUP_MOUNT):
                users[(d["kind"], namespace, d["metadata"]["name"])] = path
    return volumes, users


def placement(text):
    """#749: the policy stated once (data services), linked from here; nothing live mounts backup-pool."""
    services_doc = (ROOT / "docs/architecture/data-services.md").read_text()
    assert "### Placement policy" in services_doc and "No live application may need `backup-pool`" in services_doc
    assert "### Known placement violations" in services_doc
    assert "data-services.md#placement-policy" in text, "the storage policy links to the placement policy"
    documents = manifests()
    volumes, users = backup_pool_mounts(documents)
    assert volumes, "the PersistentVolumes on backup-pool are found"
    for name, volume in volumes.items():
        assert "soft" in volume["spec"].get("mountOptions", []), f"{name}: a backup-pool outage must fail the I/O, not hang it"
    strays = sorted(set(users) - set(BACKUP_WORKLOADS))
    assert not strays, f"workloads that mount backup-pool but are not backup or recovery jobs: {strays}"
    assert set(users) == set(BACKUP_WORKLOADS), f"listed but not found: {sorted(set(BACKUP_WORKLOADS) - set(users))}"
    # Penpot (verified on the cluster on 2026-12-22): its Deployments mount nothing from the copy.
    penpot = [d for path, d in documents if path.startswith("services/penpot/") and d["kind"] in ("Deployment", "StatefulSet")]
    assert penpot and not [d for d in penpot if (d["kind"], d["metadata"].get("namespace"), d["metadata"]["name"]) in users]
    # The check itself: a Deployment mounting the copy's claim, or an inline NFS volume on backup-pool, is found.
    claim = {"kind": "PersistentVolumeClaim", "metadata": {"namespace": "penpot", "name": "penpot-assets-copy"},
             "spec": {"volumeName": "penpot-assets-copy"}}
    app = {"kind": "Deployment", "metadata": {"namespace": "penpot", "name": "penpot-backend"}, "spec": {"template": {"spec": {
        "volumes": [{"name": "x", "persistentVolumeClaim": {"claimName": "penpot-assets-copy"}}]}}}}
    inline = {"kind": "StatefulSet", "metadata": {"namespace": "x", "name": "y"}, "spec": {"template": {"spec": {
        "volumes": [{"name": "x", "nfs": {"server": "192.0.2.1", "path": BACKUP_MOUNT + "/media"}}]}}}}
    pv = [(p, d) for p, d in documents if d["kind"] == "PersistentVolume" and d["metadata"]["name"] == "penpot-assets-copy"]
    probe = backup_pool_mounts([*pv, ("x", claim), ("x", app), ("x", inline)])[1]
    assert set(probe) == {("Deployment", "penpot", "penpot-backend"), ("StatefulSet", "x", "y")}, probe
    # Outside k3s: every file naming a path on backup-pool is a backup or recovery tool, the declaration, or a known
    # violation whose work package the violations table names.
    listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], check=True, capture_output=True, text=True).stdout.split("\0")
    naming = set()
    for name in listed:
        if not name or name.startswith(("docs/", "tasks/", "milestones/", "history/", "tests/")) or name.endswith(".md"):
            continue
        try:
            if BACKUP_MOUNT in (ROOT / name).read_text():
                naming.add(name)
        except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
            continue
    unknown, stale = unlisted_and_stale(naming, BACKUP_POOL_FILES)
    assert not unknown, f"files that name a path on backup-pool without a reason in BACKUP_POOL_FILES: {unknown}"
    assert not stale, f"entries of BACKUP_POOL_FILES whose files no longer name backup-pool: {stale}"
    # Self-test (review 1999 of #749): an entry left behind after its file stopped naming the path, a prefix with
    # nothing under it, and a new file, each reported; a prefix still matched is not stale.
    assert unlisted_and_stale({"a/x.py", "new.yml"}, {"a/": "r", "gone.py": "r", "empty/": "r"}) == (
        ["new.yml"], ["empty/", "gone.py"])
    violations = services_doc.split("### Known placement violations", 1)[1].split("\n### ", 1)[0]
    for reason in BACKUP_POOL_FILES.values():
        for package in re.findall(r"#\d+", reason) if reason.startswith("known violation") else []:
            assert package in violations, f"{package}: a known violation the table does not name"
    # The declared exception (#757): the document names it, and its files name backup-pool/media and nothing else.
    exception = services_doc.split("### Declared exception: installation media on `backup-pool`", 1)[1].split("\n### ", 1)[0]
    assert "#757" in exception and "`backup-pool/media`" in exception and "`backup-pool/media`" not in violations, \
        "the media are the declared exception, not a known violation"
    excepted = {k for k, reason in BACKUP_POOL_FILES.items() if reason.startswith("declared exception")}
    assert excepted == set(MEDIA_EXCEPTION_FILES), \
        f"the media exception's files are the fixed list MEDIA_EXCEPTION_FILES: {sorted(excepted ^ set(MEDIA_EXCEPTION_FILES))}"
    assert all("(#757)" in BACKUP_POOL_FILES[k] for k in excepted)
    for key, allowed in sorted(MEDIA_EXCEPTION_FILES.items()):
        files = [n for n in listed if n and (n == key or (key.endswith("/") and n.startswith(key)))]
        assert files, f"{key}: in the media exception, no such file"
        for name in files:
            try:
                text = (ROOT / name).read_text()
            except UnicodeDecodeError:
                continue
            assert not outside_exception(text, allowed), \
                f"{name}: part of the media exception, names another path on backup-pool: {outside_exception(text, allowed)}"
    # Self-test: the media and their files pass; a sibling with a longer name, another dataset and the pool's root do not.
    assert outside_exception("export /mnt/backup-pool/media\n path: /mnt/backup-pool/media/template/iso/x.iso\n") == []
    assert outside_exception('a: "/mnt/backup-pool/media-old/x" b: /mnt/backup-pool/backups/y c: /mnt/backup-pool') == [
        "/mnt/backup-pool", "/mnt/backup-pool/backups/y", "/mnt/backup-pool/media-old/x"]
    # Review 1 of #757, one refusal each: a '..' that leaves the media, a zvol, the dataset's bare name (also behind an
    # export's host), and an allowance that covers its own dataset only. Prose naming the pool and a dataset name at
    # the end of a sentence are not paths outside.
    assert outside_exception("iso: /mnt/backup-pool/media/../backups/x.iso") == ["/mnt/backup-pool/media/../backups/x.iso"]
    assert outside_exception("iso: /mnt/backup-pool/media/template/../iso/x.iso") == ["/mnt/backup-pool/media/template/../iso/x.iso"]
    assert outside_exception("path: /dev/zvol/backup-pool/pbs-datastore") == ["/dev/zvol/backup-pool/pbs-datastore"]
    assert outside_exception("dataset: backup-pool/garage-replica") == ["backup-pool/garage-replica"]
    assert outside_exception("export: 192.168.0.13:/mnt/backup-pool/backups") == ["/mnt/backup-pool/backups"]
    assert outside_exception("disk: /dev/zvol/backup-pool/pbs-datastore", {"backup-pool/pbs-datastore": "r"}) == []
    assert outside_exception("disk: /dev/zvol/backup-pool/pbs-datastore-2", {"backup-pool/pbs-datastore": "r"}) == [
        "/dev/zvol/backup-pool/pbs-datastore-2"]
    assert outside_exception("# the datastore on backup-pool (one USB disk); the dataset backup-pool/media.") == []
    assert outside_exception("disk: /dev/zvol/fast-backup-pool/x and my-backup-pool/y") == []
    return len(users), len(naming)


def load(name, path):
    import importlib.util
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def etcd_snapshots(text):
    """#723: k3s's etcd snapshots go to Garage's bucket k3s-etcd-snapshots, whose data the replication to backup-pool
    copies; the switch is off, the metrics are held, and the rules fire only as meant."""
    section = text.split("## k3s etcd snapshots in Garage\n", 1)[1].split("\n## ", 1)[0]
    for needed in ("`k3s-etcd-snapshots`", "### Restore from the `backup-pool` copy alone", "--etcd-s3=false",
                   "`make k3s-etcd-snapshot-s3-check`", "### Rollout", "**Rollback.**", "every server, one at a time",
                   "decision work package", "K3S_ETCD_S3_SWITCH_APPROVED=yes", "snapshot-storage-node=s3"):
        assert needed in section, f"the etcd snapshot design names {needed}"
    # Declared only at the rollout, after the operator's decision on the new bucket and key (#723 review): until then a
    # declared bucket would break make garage-restore-exercise and ride along with any other garage-buckets-apply.
    buckets = yaml.safe_load((ROOT / "services/garage/buckets.yaml").read_text())
    assert "k3s-etcd-snapshots" not in buckets["buckets"] and "k3s-etcd-snapshots" not in buckets["keys"], \
        "the bucket and key wait for the operator's decision"
    # The bucket's data is inside what garage-to-backup-pool copies: Garage's data path on fast-pool/garage, replicated
    # recursively to a dataset on backup-pool.
    app = yaml.safe_load((ROOT / "services/truenas/apps/garage.yaml").read_text())
    paths = []
    def walk(node):
        if isinstance(node, dict):
            if "path" in node and isinstance(node["path"], str):
                paths.append(node["path"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk(app)
    assert "/mnt/fast-pool/garage/data" in paths, paths
    storage = yaml.safe_load((ROOT / "services/truenas/storage.yaml").read_text())
    (replication,) = [r for r in storage["replications"] if r["name"] == "garage-to-backup-pool"]
    assert replication["source"] == "fast-pool/garage" and replication["recursive"] is True
    assert replication["target"].startswith("backup-pool/backups/garage/"), replication["target"]

    # Off by default, and the metrics held until the rollout.
    defaults = yaml.safe_load((ROOT / "ansible/roles/k3s/defaults/main.yml").read_text())
    assert defaults["k3s_etcd_s3"] is False and defaults["k3s_etcd_s3_bucket"] == "k3s-etcd-snapshots"
    held = ROOT / "services/observability/kube-state-metrics-etcd-snapshots.yaml"
    apps = (ROOT / "services/argocd/apps/monitoring.yaml").read_text()
    assert held.name not in apps, "held: not in the valueFiles until the rollout (#723)"
    base = yaml.safe_load((ROOT / "services/observability/kube-state-metrics.yaml").read_text())
    extra = yaml.safe_load(held.read_text())
    names = ["k3s_etcd_snapshot_created_timestamp_seconds", "k3s_etcd_snapshot_error_timestamp_seconds"]
    assert extra["metricAllowlist"] == base["metricAllowlist"] + names, "Helm replaces the list: the base one plus the two"
    (resource,) = extra["customResourceState"]["config"]["spec"]["resources"]
    assert resource["groupVersionKind"] == {"group": "k3s.cattle.io", "version": "v1", "kind": "ETCDSnapshotFile"}
    assert resource["metricNamePrefix"] + "_" + resource["metrics"][0]["name"] == names[0]
    assert resource["metricNamePrefix"] + "_" + resource["metrics"][1]["name"] == names[1]
    assert extra["rbac"]["extraRules"] == [{"apiGroups": ["k3s.cattle.io"], "resources": ["etcdsnapshotfiles"], "verbs": ["list", "watch"]}]

    # The rules, evaluated offline (tests/observability.py's PromQL) on fixture series.
    obs = load("observability_checks", ROOT / "tests/observability.py")
    rules = {r["alert"]: r for g in yaml.safe_load((ROOT / "services/observability/alerts.yml").read_text())["groups"]
             if g["name"] == "k3s-etcd-snapshots" for r in g["rules"]}
    assert set(rules) == {"K3sEtcdSnapshotS3Stale", "K3sEtcdSnapshotS3ServerMissing", "K3sEtcdSnapshotFailed",
                          "K3sEtcdSnapshotUnobserved"}
    for rule in rules.values():
        obs.PromQL(rule["expr"])
        assert obs.balanced(rule["expr"]), rule["alert"]
        assert set(re.findall(r"\bk3s_etcd_snapshot_[a-z_]+", rule["expr"])) <= set(names), rule["alert"]
    day = 86400
    now = 10 * day

    # The series as k3s v1.35.8 records them: snapshot "<name>-<server>-<unix time>" (pkg/etcd/snapshot.go); node the
    # server for a local copy; for one in the bucket the uploading server, or "s3" when the object lacks k3s's
    # node-name metadata or the client failed (pkg/etcd/s3/s3.go, snapshot/types.go). The rules must hold for both.
    def snapshot(server, taken, bucket="", name="etcd-snapshot", node=None):
        labels = {"__name__": names[0], "node": node or server, "snapshot": f"{name}-{server}-{taken}"}
        if bucket:
            labels["bucket"] = bucket
        return obs.series_of(now - 2 * day, now, labels, value=float(taken), step=300)

    nodes = ("k3s-server-01", "k3s-server-02", "k3s-server-03")
    local = [snapshot(n, now - 3 * 3600) for n in nodes]
    uploaded = [snapshot(n, now - 3 * 3600, "k3s-etcd-snapshots", node="s3") for n in nodes]
    uploaded_named = [snapshot(n, now - 3 * 3600, "k3s-etcd-snapshots") for n in nodes]

    def fires(alert, series):
        return {dict(k).get("server") for k in obs.firing(rules[alert], series, now)}

    for case, series in (("before the rollout", local), ("after it", local + uploaded), ("after it, node named", local + uploaded_named),
                         ("an on-demand check only", local + [snapshot("k3s-server-01", now - 3600, "k3s-etcd-snapshots", "s3-check")])):
        assert all(not fires(a, series) for a in rules), case
    stale = [snapshot(n, now - 20 * 3600, "k3s-etcd-snapshots") for n in nodes]
    assert fires("K3sEtcdSnapshotS3Stale", local + stale) == {None}, "the newest upload older than 14 hours"
    assert fires("K3sEtcdSnapshotS3ServerMissing", local + stale) == set(nodes)
    check = snapshot("k3s-server-01", now - 3600, "k3s-etcd-snapshots", "s3-check")
    assert fires("K3sEtcdSnapshotS3Stale", local + stale + [check]) == {None}, "an on-demand check hides no missed schedule"
    assert fires("K3sEtcdSnapshotS3ServerMissing", local + uploaded[:1] + uploaded[2:]) == {"k3s-server-02"}
    assert fires("K3sEtcdSnapshotS3ServerMissing", local + uploaded_named[1:]) == {"k3s-server-01"}
    assert fires("K3sEtcdSnapshotS3ServerMissing", local + uploaded[:2] + uploaded_named[2:]) == set(), "both shapes at once"
    assert not fires("K3sEtcdSnapshotS3Stale", local + uploaded[:1] + uploaded[2:])
    error = obs.series_of(now - 2 * day, now, {"__name__": names[1], "node": "s3", "bucket": "k3s-etcd-snapshots",
                                               "snapshot": f"etcd-snapshot-k3s-server-03-{now - 3600}"},
                          value=float(now - 3600), step=300)
    assert fires("K3sEtcdSnapshotFailed", local + uploaded + [error]) == {"k3s-server-03"}, "the server, not s3"
    old_error = (error[0], [(t, float(now - 3 * day)) for t, _ in error[1]])
    assert not fires("K3sEtcdSnapshotFailed", local + uploaded + [old_error])
    # Uploads seen, then gone: the metrics' absence is reported; never seen (before the rollout) is not.
    gone = [(labels, [(t, v) for t, v in samples if t < now - 2 * 3600]) for labels, samples in uploaded]
    assert fires("K3sEtcdSnapshotUnobserved", local + gone) == {None}
    assert not fires("K3sEtcdSnapshotUnobserved", local) and not fires("K3sEtcdSnapshotUnobserved", local + uploaded)


def main():
    text = DOC.read_text()
    rows = matrix(text)
    assert len(rows) >= len(REQUIRED) - 4, len(rows)
    for row in rows:
        assert len(row) == len(COLUMNS), f"{row[0]}: {len(row)} cells"
        assert all(cell for cell in row), f"{row[0]}: an empty cell (write — for none)"
        assert re.findall(r"`[a-z0-9-]+`", row[0]), f"{row[0]}: no key in backticks"
        assert row[6].startswith(STATES), f"{row[0]}: state {row[6]!r} starts with one of {STATES}"
    apps, described = expected_services()
    assert apps, "the Argo CD applications are found"
    gaps = missing(rows, apps, described)
    assert not gaps, f"services without a row in {DOC.relative_to(ROOT)}: {gaps}"

    # Every guest the PBS jobs back up (or leave out) is named, so the matrix and the jobs cannot drift apart silently.
    jobs = yaml.safe_load((ROOT / "services/pbs/backup-jobs.yaml").read_text())
    guests = {g["vmid"]: g["name"] for job in jobs["jobs"] for g in job["guests"]}
    guests.update({g["vmid"]: g["name"] for g in jobs.get("excluded", []) if not str(g["name"]).startswith("w11")
                   and "Windows" not in g.get("reason", "")})
    numbers = mentioned_numbers(rows)
    # Only the column counts: a number elsewhere in a row, or a guest word in another column, names no guest.
    probe = [[""] * len(COLUMNS)]
    probe[0][COLUMNS.index("Data lives")] = "VMs 361–363, data disk 300 GiB, port 8008; CTs 372/373; VMs 302, 303; VM 100"
    probe[0][COLUMNS.index("Covered by")] = "VM 999"
    assert mentioned_numbers(probe) == {361, 362, 363, 372, 373, 302, 303, 100}, mentioned_numbers(probe)
    unnamed = sorted(f"{vmid} {name}" for vmid, name in guests.items() if vmid not in numbers)
    assert not unnamed, f"PBS guests the matrix does not mention: {unnamed}"
    # Every `make <target>` the document names exists: a restore line never points at a target that is gone.
    targets = set(re.findall(r"^([a-z0-9][a-z0-9-]*):", (ROOT / "Makefile").read_text(), re.M))
    stale = sorted(set(re.findall(r"`make ([a-z0-9][a-z0-9-]*)", text)) - targets)
    assert not stale, f"make targets named in the document but not in the Makefile: {stale}"
    # Penpot (#685): database and assets are rehearsed by the exercise; the assets' copy is on backup-pool.
    (penpot,) = [row for row in rows if "`penpot`" in row[0]]
    assert "`make penpot-restore-exercise`" in penpot[2] and "`backup-pool/backups/penpot-assets`" in penpot[2], penpot[2]
    assert "**none**" not in penpot[2], penpot[2]

    # Storage policy (operator, #685): durable backups land on TrueNAS, backup-pool mandatory, never a repository on a
    # Proxmox compute node or a volume served from one. Checked where it is cheap: the section exists, no row's
    # "Covered by" names a volume of storage-01 (nvme-shared) as its copy, and every backup dataset the NAS declares
    # (backup-pool/backups/<service>) is named in a row's "Covered by".
    assert "### Storage policy" in text and "**Durable backups land on TrueNAS.**" in text
    covered = COLUMNS.index("Covered by")
    on_compute = [row[0] for row in rows if "nvme-shared" in row[covered]]
    assert not on_compute, f"rows whose copy is on a volume served from a compute node: {on_compute}"
    storage = yaml.safe_load((ROOT / "services/truenas/storage.yaml").read_text())
    copies = [d["name"] for d in storage["datasets"] if d["name"].startswith("backup-pool/backups/")]
    assert copies, "the backup datasets are declared on backup-pool"
    for name in copies:
        assert any(f"`{name}`" in row[covered] for row in rows), f"{name}: a backup dataset no row's 'Covered by' names"
    assert not [d["name"] for d in storage["datasets"] if "/backups/" in d["name"] and not d["name"].startswith("backup-pool/")], \
        "backup datasets live on backup-pool only"
    # Every consumer bucket in Garage is named (the self-test's are not data).
    buckets = yaml.safe_load((ROOT / "services/garage/buckets.yaml").read_text())["buckets"]
    for bucket in buckets:
        if not bucket.startswith("garage-selftest"):
            assert f"`{bucket}`" in text, f"bucket {bucket} is not in the matrix's document"

    # The shared failure domain is said plainly, with the data that needs another copy.
    assert "not 3-2-1" in text and "**single USB disk**" in text and "**single NVMe disk**" in text and "one chassis" in text
    assert "### Data that needs a copy outside `backup-pool`" in text
    # Follow-ups referenced in the matrix exist in the list.
    listed = {int(n) for n in re.findall(r"^(\d+)\. \*\*", text.split("## Follow-up tasks", 1)[1], re.M)}
    for number in re.findall(r"follow-up (\d+)", text):
        assert int(number) in listed, f"follow-up {number} is referenced but not listed"

    mounts, naming = placement(text)

    # The check itself: a service added without a row is found.
    assert missing(rows, apps | {"new-thing"}, described) == ["new-thing"]
    assert missing(rows, apps, described | {"another"}) == ["another"]
    etcd_snapshots(text)
    print(f"PASS: {len(rows)} rows cover {len(apps)} Argo CD applications, {len(described)} service.yaml files, the "
          f"{len(REQUIRED)} services of TASK-070, {len(guests)} PBS guests and every consumer bucket; one-disk failure "
          "domain stated; follow-ups listed; backup-pool mounted by "
          f"{mounts} backup or recovery workloads only, {naming} files naming it all accounted for (#749); k3s's etcd snapshots designed into "
          "Garage inside its replication, off, their rules evaluated (#723)")


if __name__ == "__main__":
    sys.exit(main())
