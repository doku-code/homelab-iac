#!/usr/bin/env python3
"""The program's work from Git (and the last Plane export) into OpenProject: plan | apply | verify (TASK-095;
guide: docs/guides/openproject-migration.md).

    openproject-migrate.py [plan] [--export FILE] [--attachments FILE] [--prefix scratch-]
    openproject-migrate.py apply  [same] [--limit N] [--accept-conflicts]   # make … APPROVED=yes
    openproject-migrate.py verify [--prefix scratch-]

Sources: every task record in tasks/ (each in the project its repository or domain maps to, with the status its
evidence supports: scripts/openproject_config.py) and the newest Plane export (`homelab-iac-plane-export/2`, by path):
its comments, its states, priorities, titles and blocked-by relations to cross-check, and what Git lacks. A
difference between Git and the export is a **conflict** line: listed in the plan and the manifest, never resolved
silently; apply refuses while there is one unless the lead passes --accept-conflicts (Git's value is then written,
the Plane value stays in the manifest). An item that exists only in Plane is listed as unsupported, never invented.

One work package per record, self-contained: the description is the task rendered by scripts/plane_content.py in
its GitHub-flavoured Markdown mode (tables, task lists and code blocks kept; links pinned to the source commit; the
Wiki.js page where one exists). A record the wiki export would not publish (untracked, `visibility: private`, or
text that looks like a credential: scripts/wiki-export.py's rules) or that the harness content scan flags is not
rendered; a link into a hidden folder (`.local/`) becomes its text.

Identity: the custom field "Task identifier" holds TASK-NNN. Before creating, the tool reads every work package of
the hierarchy that has the field set; a record already there is not created again; two work packages with one
identifier are an error. Order: work packages, relations (depends_on as `blocked`), versions (milestone), labels,
comments (a quoted note naming the original author, time and source: nobody is impersonated), attachments
(SHA-256 compared after upload: the API's digest when it is SHA-256, else a download), then the versions of closed
milestones are closed. `--limit N` stops after N creations (a checkpoint); a second run resumes and creates nothing
twice. The mapping (.local/openproject/mapping.json, written atomically after every change; a copy without the run
evidence in services/openproject/mapping.yaml for Git, real runs only) records TASK id, Plane item, OpenProject
project and work package, source path and commit, status and the last run.

`plan` writes the manifest .local/openproject/manifest.json (source counts, identifiers, the expected destination of
each record, unsupported mappings with their fallback, conflicts). `verify` compares OpenProject with it: exit 0
equal, 2 differences (listed), 1 error. Output holds identifiers, titles and counts only; never a token, a
description or a comment.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import openproject_api as op  # noqa: E402
import openproject_config as oc  # noqa: E402
import plane_content  # noqa: E402
import plane_description  # noqa: E402

ROOT = HERE.parent
LOCAL = ROOT / ".local/openproject"
GIT_COPY = ROOT / "services/openproject/mapping.yaml"
DECISIONS = ROOT / "services/openproject/migration-decisions.yaml"
EXPORT_FORMAT = "homelab-iac-plane-export/2"
ATTACHMENTS_FORMAT = "homelab-iac-plane-attachments/1"
MANIFEST_FORMAT = "homelab-iac-openproject-manifest/1"
MAPPING_FORMAT = "homelab-iac-openproject-mapping/1"
TASK_SOURCE = "homelab-iac/tasks"
# Plane's state (the nine of TASK-056) → the OpenProject statuses it is consistent with.
PLANE_STATES = {
    "Backlog": {"Backlog"}, "Ready": {"Ready"}, "Blocked / Waiting for Approval": {"Blocked", "Waiting for Approval"},
    "Implementation": {"Implementation"}, "Review": {"Review"}, "Waiting for CI": {"Waiting for CI"},
    "Integration / Operational Verification": {"Publication", "Integration / Operational Verification"},
    "Done": {"Done"}, "Cancelled": {"Cancelled", "Superseded"},
}
PLANE_PRIORITIES = {"urgent": "critical", "high": "high", "medium": "medium", "low": "low"}
ACCEPTANCE = re.compile(r"^#{2,3}\s+Acceptance criteria\s*$", re.M | re.I)
COMMENT_KEY = "plane-comment"
EXIT_DIFFERENCES = 2
EXIT_CHECKPOINT = 3


class Refused(RuntimeError):
    pass


def _wiki_export():
    spec = importlib.util.spec_from_file_location("wiki_export", HERE / "wiki-export.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def head_commit(root: Path) -> str | None:
    try:
        answer = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    commit = answer.stdout.strip()
    return commit if answer.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", commit) else None


def hidden(path: str) -> bool:
    return any(part.startswith(".") for part in path.split("/"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_atomic(path: Path, text: str, mode: int = 0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(temporary, mode)
    os.replace(temporary, path)


# -- the source ----------------------------------------------------------------------------------------------------
def render_records(root: Path, config: dict, commit: str | None) -> list[dict]:
    """Every task record with its destination fields and its description."""
    wiki = _wiki_export()
    publishable = set(wiki.sources(root))
    docs = plane_description.doc_index(root)
    links = {"forgejo": config["content"]["forgejo"], "wiki": config["content"]["wiki"], "exclude": hidden}
    tasks = oc.task_records(root)
    statuses = {str(t.get("id")): t.get("status") for t in tasks}
    milestones = {m["id"]: m for m in oc.milestone_records(root)}
    out = []
    for task in tasks:
        path = task["_path"]
        text = (root / path).read_text(encoding="utf-8")
        meta, body = plane_description.split_task(text)
        withheld = None
        if path not in publishable:
            withheld = "the wiki export does not publish it (untracked or visibility: private)"
        else:
            try:
                wiki.check_sensitive(path, text)
            except ValueError:
                withheld = "it looks like it holds a credential (scripts/wiki-export.py SENSITIVE)"
        source_link = plane_content.source_url(links["forgejo"], path, commit)
        if withheld:
            description = (f"**Content withheld**: {withheld}. Fix the record in Git; the source: "
                           f"[{path}]({source_link}).")
        else:
            description = plane_content.render(meta, body, path, links=links, commit=commit, docs=docs,
                                               flagged=plane_description.secret_findings(text) or None, gfm=True)
        milestone = task.get("milestone")
        out.append({
            "id": task["id"], "path": path, "title": str(task.get("title") or task["id"]),
            "project": oc.project_of(task, config), "status": oc.status_of(task, statuses, config),
            "priority": oc.priority_of(task, config), "type": oc.type_of(task, config),
            "labels": oc.labels_of(task, config),
            "milestone": milestone if milestone in milestones else None,
            "depends_on": sorted({str(d) for d in task.get("depends_on") or [] if str(d) in statuses and str(d) != task["id"]}),
            "source": f"homelab-iac:{path}@{commit}" if commit else f"homelab-iac:{path}@main",
            "source_link": source_link, "description": description, "withheld": withheld,
            "acceptance": bool(ACCEPTANCE.search(description)), "created": str(task.get("created") or ""),
            "harness_status": task.get("status"), "harness_priority": task.get("priority"),
            "program": isinstance(task.get("program"), dict),
        })
    return out


def load_export(path: Path | None) -> dict | None:
    if path is None:
        return None
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("format") != EXPORT_FORMAT or not isinstance(data.get("items"), list):
        raise Refused(f"{path}: not a {EXPORT_FORMAT} file")
    data["_sha256"] = sha256_file(Path(path))
    return data


def load_attachments(path: Path | None) -> dict[str, list[dict]]:
    """TASK id → [{file_name, path (absolute), sha256}] from an attachments manifest (paths inside its folder)."""
    if path is None:
        return {}
    path = Path(path).resolve()
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("format") != ATTACHMENTS_FORMAT:
        raise Refused(f"{path.name}: not a {ATTACHMENTS_FORMAT} file")
    out: dict[str, list[dict]] = {}
    for entry in data.get("attachments") or []:
        file = (path.parent / str(entry["path"])).resolve()
        if path.parent not in file.parents or not file.is_file():
            raise Refused(f"attachment {entry.get('file_name')!r}: its path leaves the manifest's folder or is missing")
        if not re.fullmatch(r"[0-9a-f]{64}", str(entry.get("sha256") or "")):
            raise Refused(f"attachment {entry.get('file_name')!r}: sha256 is required")
        out.setdefault(str(entry["task"]), []).append({"file_name": str(entry["file_name"]), "path": str(file),
                                                       "sha256": entry["sha256"]})
    return out


def comment_key(ref: str, comment: dict) -> str:
    raw = json.dumps([ref, comment.get("at"), comment.get("author_id"), comment.get("text")], sort_keys=True)
    return f"{COMMENT_KEY}:{ref}:{hashlib.sha256(raw.encode()).hexdigest()[:12]}"


def comment_note(ref: str, comment: dict) -> str:
    """A Plane comment as a quoted note: the original author, time and source named; nobody impersonated."""
    who = str(comment.get("author") or "").strip() or "unknown"
    author = f"{who} (Plane user {comment.get('author_id') or '?'})"
    quoted = "\n".join(f"> {line}" if line else ">" for line in str(comment.get("text") or "").split("\n"))
    event = f" [{comment['key']}]" if comment.get("key") else ""
    return (f"**Imported comment** from Plane item {ref}, written by {author} on {comment.get('at') or '?'}"
            f"{event}. Posted by the migration; "
            f"the text is quoted as written:\n\n{quoted}\n\n`{comment_key(ref, comment)}`")


def cross_check(records: list[dict], export: dict | None) -> tuple[dict[str, dict], list[str], list[dict]]:
    """(TASK id → export item, conflicts, unsupported)."""
    if export is None:
        return {}, [], [{"what": "no Plane export given", "fallback": "comments and the cross-check are skipped; "
                         "give --export with the newest plane-export-*.json"}]
    by_task: dict[str, dict] = {}
    unsupported = []
    ref_task = {}
    for item in export["items"]:
        if item.get("external_source") == TASK_SOURCE and item.get("external_id"):
            if item["external_id"] in by_task:
                unsupported.append({"what": f"{item['ref']}: a second Plane item for {item['external_id']}",
                                    "fallback": f"not migrated; {by_task[item['external_id']]['ref']} is used"})
                continue
            by_task[item["external_id"]] = item
            ref_task[item["ref"]] = item["external_id"]
        elif item.get("external_source") == f"{TASK_SOURCE}:moved":
            continue  # a retired copy of a moved task (TASK-056): its live copy is exported too
        else:
            unsupported.append({"what": f"{item.get('ref')} exists only in Plane ({item.get('title')!r})",
                                "fallback": "not migrated: the lead creates it by hand or promotes it into a task first"})
    known = {r["id"] for r in records}
    for task_id, item in by_task.items():
        if task_id not in known:
            unsupported.append({"what": f"{item['ref']} names {task_id}, which has no record in tasks/",
                                "fallback": "not migrated: restore or promote the record first"})
    conflicts = []
    published = {r["id"] for r in records if r["program"]}  # Plane held only the program tasks (plane-sync.py)
    for record in records:
        item = by_task.get(record["id"])
        if item is None:
            if record["program"]:
                conflicts.append(f"{record['id']}: in Git with a program block, not in the Plane export")
            continue
        if str(item.get("title") or "").strip() != record["title"].strip():
            conflicts.append(f"{record['id']}: title differs (Plane {item.get('title')!r}, Git {record['title']!r})")
        allowed = PLANE_STATES.get(str(item.get("state")))
        if allowed is None or record["status"] not in allowed:
            conflicts.append(f"{record['id']}: state differs (Plane {item.get('state')!r}, Git → {record['status']!r})")
        plane_priority = PLANE_PRIORITIES.get(str(item.get("priority")))
        if plane_priority != record["harness_priority"]:
            conflicts.append(f"{record['id']}: priority differs (Plane {item.get('priority')!r}, Git {record['harness_priority']!r})")
        plane_blockers = sorted({ref_task.get(r, r) for r in (item.get("relations") or {}).get("blocked_by") or []})
        git_blockers = [d for d in record["depends_on"] if d in published]
        if plane_blockers != git_blockers:
            missing = sorted(set(git_blockers) - set(plane_blockers))
            extra = sorted(set(plane_blockers) - set(git_blockers))
            conflicts.append(f"{record['id']}: blocked-by differs (only in Git: {', '.join(missing) or '-'}; "
                             f"only in Plane: {', '.join(extra) or '-'})")
    return by_task, conflicts, unsupported


def manifest_of(records, by_task, conflicts, unsupported, attachments, config, commit, export, prefix, inputs) -> dict:
    """The plan's record of what it will write, bound to its inputs (commit, export, decisions file and attachments
    manifest by SHA-256). No description, comment or withheld title is in it: their SHA-256 stand in (it is
    committed as services/openproject/migration-manifest.json)."""
    count = lambda key: {k: sum(1 for r in records if r[key] == k) for k in sorted({r[key] for r in records})}  # noqa: E731
    expected = {}
    for record in records:
        item = by_task.get(record["id"]) or {}
        expected[record["id"]] = {
            "title": None if record["withheld"] else record["title"],
            "title_sha256": hashlib.sha256(record["title"].encode()).hexdigest(),
            "description_sha256": hashlib.sha256(description_of(record, by_task.get(record["id"])).encode()).hexdigest(),
            "project": oc.project_spec(record["project"], config)["identifier"],
            "type": record["type"], "status": record["status"], "priority": record["priority"],
            "version": record["milestone"], "labels": record["labels"], "blocked_by": record["depends_on"],
            "comments": len(item.get("comments") or []), "attachments": len(attachments.get(record["id"], [])),
            "acceptance": record["acceptance"], "source": record["source"], "source_link": record["source_link"],
            "withheld": bool(record["withheld"]), "plane": item.get("ref"),
        }
    for record in records:
        if record["withheld"]:
            unsupported.append({"what": f"{record['id']}: content withheld ({record['withheld']})",
                                "fallback": "the work package holds the title, fields and a link to the source only"})
    return {
        "format": MANIFEST_FORMAT, "commit": commit, "prefix": prefix or "", "inputs": inputs,
        "source": {"records": len(records), "with_program": sum(1 for r in records if r["program"]),
                   "without_program": sum(1 for r in records if not r["program"]),
                   "by_project": {oc.project_spec(k, config)["identifier"]: v for k, v in count("project").items()},
                   "by_status": count("status"),
                   "relations": sum(len(r["depends_on"]) for r in records),
                   "export": None if export is None else {
                       "sha256": export["_sha256"], "items": len(export["items"]),
                       "comments": sum(len(i.get("comments") or []) for i in export["items"]),
                       "blocked_by": sum(len((i.get("relations") or {}).get("blocked_by") or []) for i in export["items"])},
                   "attachments": sum(len(v) for v in attachments.values())},
        "identifiers": [r["id"] for r in records], "expected": expected,
        "unsupported": unsupported, "conflicts": conflicts,
    }


# -- the destination -----------------------------------------------------------------------------------------------
class Destination:
    """What exists in OpenProject: projects, statuses, types, priorities, versions, labels, the custom fields and
    every work package of the hierarchy that carries a task identifier."""

    def __init__(self, client: op.Client, config: dict):
        self.client, self.config = client, config
        self.me = op.identity(client, admin=False)
        projects = {p.get("identifier"): p for p in client.collection("projects")}
        self.projects = {}
        for key in oc.project_keys(config):
            ident = oc.project_spec(key, config)["identifier"]
            if ident not in projects:
                raise Refused(f"project {ident} does not exist: run make openproject-structure-apply first")
            self.projects[key] = projects[ident]
        self.identifier_of = {str(p["id"]): p["identifier"] for p in self.projects.values()}
        self.statuses = {s["name"]: s["id"] for s in client.collection("statuses")}
        self.status_name = {str(v): k for k, v in self.statuses.items()}
        self.types = {t["name"]: t["id"] for t in client.collection("types")}
        self.priorities = {p["name"]: p["id"] for p in client.collection("priorities")}
        self.priority_name = {str(v): k for k, v in self.priorities.items()}
        self.labels = {lb["name"]: lb["id"] for lb in client.collection("labels")}
        self.label_name = {str(v): k for k, v in self.labels.items()}
        missing = [n for n in oc.all_statuses(config) if n not in self.statuses]
        missing += [n for n in oc.type_names(config) if n not in self.types]
        missing += [n for n in set(config["priorities"].values()) if n not in self.priorities]
        if missing:
            raise Refused(f"missing in OpenProject: {', '.join(sorted(missing))} (the administration checklist: make openproject-structure-checklist)")
        parent = self.projects[oc.PARENT]
        self.versions = {}
        for version in client.collection(f"projects/{parent['id']}/versions"):
            if op.href_id(version["_links"].get("definingProject")) == str(parent["id"]):
                self.versions[str(version["name"]).split(" ", 1)[0]] = version
        schema = client.get(f"work_packages/schemas/{parent['id']}-{self.types[config['types']['default']]}") or {}
        names = {v.get("name"): k for k, v in schema.items() if k.startswith("customField") and isinstance(v, dict)}
        self.fields = {}
        for key, spec in config["custom_fields"].items():
            if spec["name"] not in names:
                raise Refused(f"custom field {spec['name']} is not in the work package schema (checklist section D)")
            self.fields[key] = names[spec["name"]]
        self.reload_work_packages()

    def find_work_packages(self, task_id: str) -> list[dict]:
        """Every work package of the hierarchy whose task identifier is `task_id` (any status)."""
        ids = [str(p["id"]) for p in self.projects.values()]
        return self.client.collection("work_packages", [{self.fields["task_id"]: {"operator": "=", "values": [task_id]}},
                                                        {"status": {"operator": "*", "values": []}},
                                                        {"project": {"operator": "=", "values": ids}}])

    def reload_work_packages(self):
        field = self.fields["task_id"]
        ids = [str(p["id"]) for p in self.projects.values()]
        found = self.client.collection("work_packages", [{field: {"operator": "*", "values": []}},
                                                         {"status": {"operator": "*", "values": []}},
                                                         {"project": {"operator": "=", "values": ids}}])
        self.work_packages: dict[str, dict] = {}
        duplicates = []
        for wp in found:
            task_id = str(wp.get(field) or "")
            if not task_id:
                continue
            if task_id in self.work_packages:
                duplicates.append(f"{task_id} (#{self.work_packages[task_id]['id']} and #{wp['id']})")
            self.work_packages[task_id] = wp
        if duplicates:
            raise Refused("duplicate task identifiers in OpenProject: " + ", ".join(sorted(duplicates)))


def create_once(create, lookup, what: str, say):
    """POST once; after an uncertain failure (5xx, timeout, lost connection: OpenProject may have committed it) look
    the object up: present once → adopt it; absent → create it once more; present twice → refuse."""
    for attempt in (1, 2):
        try:
            return create()
        except op.Uncertain as error:
            found = lookup()
            if len(found) == 1:
                say(f"adopted    {what}: created although the answer was lost ({error.status or 'no answer'})")
                return found[0]
            if len(found) > 1:
                raise Refused(f"{what}: {len(found)} copies after an uncertain create; remove the extra by hand") from None
            if attempt == 2:
                raise Refused(f"{what}: not created after two uncertain attempts ({error})") from None
            say(f"retry      {what}: absent after an uncertain create; creating it once more")
    raise AssertionError("unreachable")  # pragma: no cover


# -- mapping and checkpoint ----------------------------------------------------------------------------------------
class Mapping:
    def __init__(self, path: Path, git_copy: Path | None):
        self.path, self.git_copy = path, git_copy
        if path.exists():
            self.data = json.loads(path.read_text(encoding="utf-8"))
            if self.data.get("format") != MAPPING_FORMAT:
                raise Refused(f"{path}: not a {MAPPING_FORMAT} file")
        else:
            self.data = {"format": MAPPING_FORMAT, "runs": [], "tasks": {}}

    def entry(self, task_id: str) -> dict:
        return self.data["tasks"].setdefault(task_id, {})

    def save(self):
        write_atomic(self.path, json.dumps(self.data, indent=1, sort_keys=True) + "\n")

    def save_git_copy(self):
        if not self.git_copy:
            return
        lines = ["# The migration's mapping (TASK-095), without run evidence: written by scripts/openproject-migrate.py",
                 "# apply. TASK id → Plane item, OpenProject project and work package, source and status.",
                 f"format: {MAPPING_FORMAT}", "tasks:"]
        for task_id in sorted(self.data["tasks"], key=lambda t: int(t.split("-")[1])):
            e = self.data["tasks"][task_id]
            fields = ", ".join(f"{k}: {json.dumps(e.get(k))}" for k in ("plane", "project", "work_package", "source", "status"))
            lines.append(f"  {task_id}: {{{fields}}}")
        write_atomic(self.git_copy, "\n".join(lines) + "\n", 0o644)


# -- apply ---------------------------------------------------------------------------------------------------------
def href(kind: str, ident) -> dict:
    return {"href": f"{op.API}/{kind}/{ident}"}


def origin_footer(record: dict, item: dict | None) -> str:
    """The original creation times, kept in the description: setting createdAt needs an administrator and the
    `apiv3_write_readonly_attributes` setting (18.0.1), and the migration runs as a non-administrator."""
    parts = [f"task record created {record['created'] or 'unknown'}"]
    if item and item.get("created_at"):
        parts.append(f"Plane item {item['ref']} created {item['created_at']}")
    return "\n\n---\n\n*Migrated from Git (TASK-095): " + "; ".join(parts) + ".*\n"


def description_of(record: dict, item: dict | None) -> str:
    return record["description"].rstrip("\n") + "\n" + origin_footer(record, item)


def wp_payload(record: dict, dest: Destination, item: dict | None) -> dict:
    project = dest.projects[record["project"]]
    payload = {
        "subject": record["title"][:255],
        "description": {"format": "markdown", "raw": description_of(record, item)},
        dest.fields["task_id"]: record["id"], dest.fields["source"]: record["source"][:255],
        "_links": {"project": href("projects", project["id"]), "type": href("types", dest.types[record["type"]]),
                   "status": href("statuses", dest.statuses[record["status"]]),
                   "priority": href("priorities", dest.priorities[record["priority"]])},
    }
    return payload


def involved(client: op.Client, wp_id) -> list[dict]:
    """The relations a work package takes part in: GET /relations filtered by `involved` (API v3 18.0.1 documents
    only POST on /work_packages/{id}/relations)."""
    return client.collection("relations", [{"involved": {"operator": "=", "values": [str(wp_id)]}}])


def relation_exists(relations: list[dict], a: str, b: str) -> bool:
    """Whether work package a is blocked by b (either direction of the canonical pair)."""
    for rel in relations:
        frm, to = op.href_id(rel["_links"].get("from")), op.href_id(rel["_links"].get("to"))
        if (rel.get("type") == "blocked" and (frm, to) == (a, b)) or (rel.get("type") == "blocks" and (frm, to) == (b, a)):
            return True
    return False


def verify_upload(client: op.Client, attachment: dict, expected: str) -> str:
    digest = attachment.get("digest") or {}
    if str(digest.get("algorithm") or "").lower().replace("-", "") == "sha256":
        return str(digest.get("hash") or "").lower()
    location = ((attachment.get("_links") or {}).get("downloadLocation") or {}).get("href")
    if not location:
        raise Refused(f"attachment {attachment.get('fileName')!r}: no downloadLocation to verify")
    content = client.request("GET", location, accept_json=False)
    return hashlib.sha256(content or b"").hexdigest()


def multipart(file_name: str, content: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    meta = json.dumps({"fileName": file_name}).encode()
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"metadata\"\r\nContent-Type: application/json\r\n\r\n").encode() \
        + meta + (f"\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{file_name}\"\r\n"
                  f"Content-Type: application/octet-stream\r\n\r\n").encode() + content + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def apply(client, config, records, by_task, attachments, mapping: Mapping, args, out) -> int:  # noqa: C901
    dest = Destination(client, config)
    run = {"at": datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat(), "created": 0}
    mapping.data["runs"].append(run)
    say = lambda line: print(line, file=out)  # noqa: E731

    def remember(record, wp, **extra):
        entry = mapping.entry(record["id"])
        entry.update({"plane": (by_task.get(record["id"]) or {}).get("ref"),
                      "project": oc.project_spec(record["project"], config)["identifier"],
                      "work_package": wp["id"], "source": record["source"], "status": record["status"],
                      "last_run": run["at"]}, **extra)
        mapping.save()

    # 1. work packages
    created = 0
    for record in records:
        wp = dest.work_packages.get(record["id"])
        if wp:
            if mapping.entry(record["id"]).get("work_package") != wp["id"]:
                remember(record, wp)
            continue
        if args.limit is not None and created >= args.limit:
            run["stopped"] = f"after {created} creations (--limit)"
            mapping.save()
            say(f"checkpoint: stopped after {created} creation(s); run again to resume")
            return EXIT_CHECKPOINT
        payload = wp_payload(record, dest, by_task.get(record["id"]))
        wp = create_once(lambda: client.post("work_packages", payload),
                         lambda record=record: dest.find_work_packages(record["id"]), f"{record['id']} work package", say)
        dest.work_packages[record["id"]] = wp
        created += 1
        run["created"] = created
        remember(record, wp)
        say(f"created    {record['id']} #{wp['id']} {record['title'][:80]}")
    # 2. relations
    for record in records:
        a = str(dest.work_packages[record["id"]]["id"])
        if not record["depends_on"]:
            continue
        relations = involved(client, a)
        for dep in record["depends_on"]:
            b = str(dest.work_packages[dep]["id"])
            if relation_exists(relations, a, b):
                continue
            create_once(lambda a=a, b=b: client.post(f"work_packages/{a}/relations",
                                                     {"type": "blocked", "_links": {"to": href("work_packages", b)}}),
                        lambda a=a, b=b: [r for r in involved(client, a) if relation_exists([r], a, b)],
                        f"{record['id']} blocked by {dep}", say)
            say(f"relation   {record['id']} blocked by {dep}")
    # 3. versions and 4. labels (people's other labels and a version a person set are kept)
    for record in records:
        wp_id = dest.work_packages[record["id"]]["id"]
        version = dest.versions.get(record["milestone"]) if record["milestone"] else None
        if record["milestone"] and not version:
            raise Refused(f"version {record['milestone']} is not in the parent project (make openproject-structure-apply)")

        def change(current, version=version, record=record):
            links = current.get("_links") or {}
            payload = {"_links": {}}
            if version:
                held = op.href_id(links.get("version"))
                if held is None:
                    payload["_links"]["version"] = href("versions", version["id"])
                elif held != str(version["id"]):
                    say(f"kept       {record['id']}: version set by a person ({held}), not {record['milestone']}")
            held_labels = [op.href_id(x) for x in links.get("labels") or []]
            wanted = [str(dest.labels[n]) for n in record["labels"] if n in dest.labels]
            missing_labels = [n for n in record["labels"] if n not in dest.labels]
            if missing_labels:
                raise Refused(f"labels {', '.join(missing_labels)} do not exist (make openproject-structure-apply)")
            if not set(wanted) <= set(held_labels):
                payload["_links"]["labels"] = [href("labels", i) for i in sorted(set(held_labels) | set(wanted), key=int)]
            return payload if payload["_links"] else None
        client.update(f"work_packages/{wp_id}", change)
        mapping.entry(record["id"])["fields"] = run["at"]
    mapping.save()
    # 5. comments
    for record in records:
        item = by_task.get(record["id"])
        if not item or not item.get("comments"):
            continue
        wp_id = dest.work_packages[record["id"]]["id"]
        existing = " ".join(str((a.get("comment") or {}).get("raw") or "") for a in client.collection(f"work_packages/{wp_id}/activities"))
        for comment in item["comments"]:
            key = comment_key(item["ref"], comment)
            if key in existing:
                continue
            if any(p.search(str(comment.get("text") or "")) for _, p in _wiki_export().SENSITIVE):
                raise Refused(f"{record['id']}: a Plane comment looks like it holds a credential; nothing more imported")
            create_once(lambda wp_id=wp_id, item=item, comment=comment: client.post(
                            f"work_packages/{wp_id}/activities", {"comment": {"raw": comment_note(item["ref"], comment)}}),
                        lambda wp_id=wp_id, key=key: [a for a in client.collection(f"work_packages/{wp_id}/activities")
                                                      if key in str((a.get("comment") or {}).get("raw") or "")],
                        f"{record['id']} comment {key}", say)
            say(f"comment    {record['id']} from {item['ref']}")
        mapping.entry(record["id"])["comments"] = len(item["comments"])
        mapping.save()
    # 6. attachments
    for record in records:
        files = attachments.get(record["id"]) or []
        if not files:
            continue
        wp_id = dest.work_packages[record["id"]]["id"]
        present = {a.get("fileName"): a for a in client.collection(f"work_packages/{wp_id}/attachments")}
        for spec in files:
            content = Path(spec["path"]).read_bytes()
            if hashlib.sha256(content).hexdigest() != spec["sha256"]:
                raise Refused(f"{record['id']}: {spec['file_name']} does not match its manifest's sha256 (source changed)")
            attachment = present.get(spec["file_name"])
            if attachment is None:
                body, ctype = multipart(spec["file_name"], content)
                attachment = create_once(
                    lambda wp_id=wp_id, body=body, ctype=ctype: client.request(
                        "POST", f"work_packages/{wp_id}/attachments", raw=body, content_type=ctype),
                    lambda wp_id=wp_id, name=spec["file_name"]: [
                        a for a in client.collection(f"work_packages/{wp_id}/attachments") if a.get("fileName") == name],
                    f"{record['id']} attachment {spec['file_name']}", say)
                say(f"attachment {record['id']} {spec['file_name']}")
            observed = verify_upload(client, attachment, spec["sha256"])
            if observed != spec["sha256"]:
                raise Refused(f"{record['id']}: {spec['file_name']}: checksum mismatch after upload "
                              f"(expected {spec['sha256'][:12]}…, OpenProject holds {observed[:12]}…); attachment #{attachment.get('id')}")
        mapping.entry(record["id"])["attachments"] = len(files)
        mapping.save()
    # 7. the versions of closed milestones
    closing = {m["id"] for m in oc.milestone_records(args.root)
               if config["versions"]["status_by_milestone"].get(m.get("status")) == "closed"}
    for milestone, version in sorted(dest.versions.items()):
        if milestone in closing and version.get("status") != "closed":
            client.request("PATCH", f"versions/{version['id']}", {"status": "closed"})
            say(f"closed     version {version['name']}")
    run["finished"] = True
    mapping.save()
    if not args.prefix:
        mapping.save_git_copy()
    say(f"applied: {created} work package(s) created; {len(dest.work_packages)} in OpenProject")
    return 0


# -- verify --------------------------------------------------------------------------------------------------------
def verify(client, config, manifest: dict, out) -> int:  # noqa: C901
    dest = Destination(client, config)
    expected = manifest["expected"]
    diffs = []
    actual_ids = set(dest.work_packages)
    diffs += [f"{t}: missing in OpenProject" for t in sorted(set(expected) - actual_ids)]
    diffs += [f"{t}: in OpenProject, not in the manifest" for t in sorted(actual_ids - set(expected))]
    by_project, by_status = {}, {}
    for task_id, want in sorted(expected.items()):
        wp = dest.work_packages.get(task_id)
        if not wp:
            continue
        links = wp.get("_links") or {}
        project = dest.identifier_of.get(op.href_id(links.get("project")), "?")
        status = dest.status_name.get(op.href_id(links.get("status")), "?")
        by_project[project] = by_project.get(project, 0) + 1
        by_status[status] = by_status.get(status, 0) + 1
        for label, actual, wanted in (("project", project, want["project"]), ("status", status, want["status"]),
                                      ("priority", dest.priority_name.get(op.href_id(links.get("priority"))), want["priority"])):
            if actual != wanted:
                diffs.append(f"{task_id}: {label} {actual} (expected {wanted})")
        version = op.href_id(links.get("version"))
        wanted_version = str(dest.versions[want["version"]]["id"]) if want["version"] in dest.versions else None
        if want["version"] and version != wanted_version:
            diffs.append(f"{task_id}: version {version} (expected {want['version']})")
        labels = {dest.label_name.get(op.href_id(x)) for x in links.get("labels") or []}
        if not set(want["labels"]) <= labels:
            diffs.append(f"{task_id}: labels lack {sorted(set(want['labels']) - labels)}")
        raw = str((wp.get("description") or {}).get("raw") or "")
        if want["acceptance"] and not ACCEPTANCE.search(raw):
            diffs.append(f"{task_id}: acceptance criteria missing from the description")
        if want["source_link"] not in raw:
            diffs.append(f"{task_id}: the source link at the commit is missing from the description")
        if wp.get(dest.fields["source"]) != want["source"]:
            diffs.append(f"{task_id}: source reference {wp.get(dest.fields['source'])!r} (expected {want['source']!r})")
        if want["blocked_by"]:
            relations = involved(client, wp["id"])
            for dep in want["blocked_by"]:
                other = dest.work_packages.get(dep)
                if not other or not relation_exists(relations, str(wp["id"]), str(other["id"])):
                    diffs.append(f"{task_id}: not blocked by {dep}")
        if want["comments"]:
            notes = [a for a in client.collection(f"work_packages/{wp['id']}/activities")
                     if f"{COMMENT_KEY}:" in str((a.get("comment") or {}).get("raw") or "")]
            if len(notes) != want["comments"]:
                diffs.append(f"{task_id}: {len(notes)} imported comment(s) (expected {want['comments']})")
        if want["attachments"]:
            found = client.collection(f"work_packages/{wp['id']}/attachments")
            if len(found) < want["attachments"]:
                diffs.append(f"{task_id}: {len(found)} attachment(s) (expected {want['attachments']})")
    src = manifest["source"]
    if by_project != src["by_project"]:
        diffs.append(f"counts by project {by_project} (expected {src['by_project']})")
    if by_status != src["by_status"]:
        diffs.append(f"counts by status {by_status} (expected {src['by_status']})")
    print(f"verify: {len(dest.work_packages)} work package(s), {len(expected)} expected; by project {by_project}", file=out)
    for line in diffs:
        print(f"DIFF       {line}", file=out)
    print("verify: equal" if not diffs else f"verify: {len(diffs)} difference(s)", file=out)
    return 0 if not diffs else EXIT_DIFFERENCES


# -- main ----------------------------------------------------------------------------------------------------------
def manifest_text(manifest: dict) -> str:
    return json.dumps(manifest, indent=1, sort_keys=True) + "\n"


def manifest_differences(stored: dict, fresh: dict, limit: int = 8) -> list[str]:
    out = []
    for key in sorted(set(stored) | set(fresh)):
        if key == "expected":
            for task in sorted(set(stored.get(key) or {}) | set(fresh.get(key) or {})):
                if (stored.get(key) or {}).get(task) != (fresh.get(key) or {}).get(task):
                    out.append(f"expected.{task}")
        elif stored.get(key) != fresh.get(key):
            out.append(key)
    return out[:limit] + ([f"… {len(out) - limit} more"] if len(out) > limit else [])


def build(args, root: Path, config: dict, commit: str | None, decisions_path: Path):
    """Everything the manifest is computed from, and the manifest: the same inputs give the same bytes."""
    records = render_records(root, config, commit)
    export = None if args.no_plane_export else load_export(args.export)
    attachments = load_attachments(args.attachments)
    by_task, conflicts, unsupported = cross_check(records, export)
    inputs = {"commit": commit, "export_sha256": export["_sha256"] if export else None,
              "decisions_sha256": sha256_file(decisions_path) if decisions_path.exists() else None,
              "attachments_sha256": sha256_file(Path(args.attachments)) if args.attachments else None}
    manifest = manifest_of(records, by_task, conflicts, unsupported, attachments, config, commit, export, args.prefix, inputs)
    return records, by_task, attachments, manifest


def main(argv=None, *, client: op.Client | None = None, root: Path = ROOT, local: Path = LOCAL,  # noqa: C901
         git_copy: Path | None = GIT_COPY, commit: str | None = None, decisions: Path | None = None, out=sys.stdout) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", nargs="?", choices=("plan", "apply", "verify"), default="plan")
    parser.add_argument("--export", type=Path, help="the final plane-export-*.json (required)")
    parser.add_argument("--no-plane-export", action="store_true", help="a scratch run without an export (--prefix only)")
    parser.add_argument("--attachments", type=Path, help="an attachments manifest (homelab-iac-plane-attachments/1)")
    parser.add_argument("--prefix", help="a scratch hierarchy made by openproject-structure.py --prefix")
    parser.add_argument("--limit", type=int, help="stop after N creations (a checkpoint)")
    parser.add_argument("--accept-conflicts", action="store_true", help="write Git's values despite listed conflicts")
    args = parser.parse_args(argv)
    args.root = root
    decisions_path = decisions or DECISIONS
    try:
        config = oc.with_prefix(oc.load(), args.prefix)
    except oc.ConfigError as error:
        print(f"configuration error: {error}", file=out)
        return 1
    scope = local / (args.prefix.rstrip("-") if args.prefix else "real")
    manifest_path = scope / "manifest.json"
    try:
        if args.no_plane_export and (not args.prefix or args.export):
            raise Refused("--no-plane-export is for a scratch hierarchy only (--prefix), and never with --export")
        if not args.export and not args.no_plane_export:
            raise Refused("--export is required: the final plane-export-*.json (make plane-export), the same file "
                          "for plan, apply and verify")
        if args.command == "plan":
            commit = commit or head_commit(root)
            stored_text = None
        else:
            if not manifest_path.exists():
                raise Refused(f"no manifest at {manifest_path}: run plan first")
            stored_text = manifest_path.read_text(encoding="utf-8")
            commit = json.loads(stored_text)["commit"]  # render at the commit the plan was made from
        records, by_task, attachments, manifest = build(args, root, config, commit, decisions_path)
        text = manifest_text(manifest)
        if stored_text is not None and text != stored_text:
            changed = manifest_differences(json.loads(stored_text), manifest)
            raise Refused("the inputs differ from the plan's manifest (" + ", ".join(changed) + "): plan again and "
                          "review the plan before apply or verify")
        if args.command == "verify":
            return verify(client or op.from_environment(op.MIGRATION_TOKEN_ENV), config, manifest, out)
        if args.command == "plan":
            write_atomic(manifest_path, text)
            if git_copy and not args.prefix:
                # the audit trail the lead commits beside the mapping: no withheld content (see manifest_of)
                write_atomic(git_copy.parent / "migration-manifest.json", text, 0o644)
                write_atomic(git_copy.parent / "migration-manifest.sha256",
                             f"{hashlib.sha256(text.encode()).hexdigest()}  migration-manifest.json\n", 0o644)
            src = manifest["source"]
            print(f"plan: {src['records']} record(s) ({src['with_program']} with a program block, "
                  f"{src['without_program']} older), {src['relations']} blocked-by relation(s), "
                  f"{src['export']['comments'] if src['export'] else 0} comment(s), {src['attachments']} attachment(s)", file=out)
            for project, n in src["by_project"].items():
                print(f"project    {project}: {n}", file=out)
            for status, n in src["by_status"].items():
                print(f"status     {status}: {n}", file=out)
            for entry in manifest["unsupported"]:
                print(f"UNSUPPORTED {entry['what']} → {entry['fallback']}", file=out)
            for line in manifest["conflicts"]:
                print(f"CONFLICT   {line}", file=out)
            if client is not None or os.environ.get(op.MIGRATION_TOKEN_ENV):
                dest = Destination(client or op.from_environment(op.MIGRATION_TOKEN_ENV), config)
                todo = [r["id"] for r in records if r["id"] not in dest.work_packages]
                print(f"plan: {len(todo)} to create, {len(records) - len(todo)} already in OpenProject", file=out)
            print(f"plan: manifest {manifest_path.relative_to(root) if manifest_path.is_relative_to(root) else manifest_path}"
                  f" sha256 {hashlib.sha256(text.encode()).hexdigest()[:16]}; {len(manifest['conflicts'])} conflict(s)", file=out)
            return 0
        conflicts = manifest["conflicts"]
        if conflicts and not args.accept_conflicts:
            for line in conflicts:
                print(f"CONFLICT   {line}", file=out)
            print(f"refused: {len(conflicts)} conflict(s) between Git and the Plane export; decide, then rerun with "
                  "--accept-conflicts (Git's values are written)", file=out)
            return 1
        mapping = Mapping(scope / "mapping.json", None if args.prefix else git_copy)
        return apply(client or op.from_environment(op.MIGRATION_TOKEN_ENV), config, records, by_task, attachments, mapping, args, out)
    except (op.OpenProjectError, op.NoToken, oc.MappingError, Refused) as error:
        print(f"error: {error}", file=out)
        return 1
    except (OSError, ValueError, KeyError) as error:
        print(f"error: {type(error).__name__}: {str(error).splitlines()[0][:200] if str(error) else ''}", file=out)
        return 1


if __name__ == "__main__":
    sys.exit(main())
