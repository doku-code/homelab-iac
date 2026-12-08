#!/usr/bin/env python3
"""The program's work from Git (and the last Plane export) into OpenProject: plan | apply | verify (TASK-095;
guide: docs/guides/openproject-migration.md).

    openproject-migrate.py [plan] --export FILE --plane-sync-report FILE [--attachments FILE]
    openproject-migrate.py [plan] --prefix scratch- (--export FILE | --no-plane-export) [--decisions FILE]
    openproject-migrate.py apply  [same] [--limit N]      # make openproject-migrate-apply … APPROVED=yes
    openproject-migrate.py verify [same]

Runs as the non-administrator service account dokulab-migration (OPENPROJECT_MIGRATION_TOKEN).

Sources: every task record in tasks/ (each in the project its repository or domain maps to, with the status its
evidence supports: scripts/openproject_config.py) and the final Plane export (`homelab-iac-plane-export/2`, by path,
required). Everything the export carries is compared with Git: title, state, priority, the description (edited in
Plane since the sync wrote it?), labels (any label the sync does not own, and the ones it does), assignees and every
relation kind. Each difference is a CONFLICT line; each Plane-only item, second item for one task, item naming a
missing record, retired moved copy with comments, unknown depends_on or milestone, withheld record and what the
export cannot carry at all (history, comment edits, reactions, comment formatting, dates) is an UNSUPPORTED line.
Every line blocks apply until services/openproject/migration-decisions.yaml (committed, reviewed) holds an entry
with exactly its subject, field, Plane and Git values: `git` (Git's value is written; the Plane value is kept as a
note on the work package), `exclude` or `note` (a Plane-only object: dropped, or kept as a note on a named work
package), `accept` (a loss with its fallback). A value that changed since voids the entry. Plane never wins by a
decision: the task record is corrected in Git first.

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

`plan` writes the manifest .local/openproject/<real|scratch>/manifest.json (its inputs by SHA-256, source counts,
identifiers, the expected destination of each record, every blocking line with its decision) and, for a real run, its
committed copy services/openproject/migration-manifest.json; `apply` and `verify` compute it again and refuse unless
it is the same. `verify` compares OpenProject with it: exit 0 equal, 2 differences (listed), 1 error. Output holds
identifiers, titles and counts only; never a token, a description or a comment.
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
import openproject_text as opt  # noqa: E402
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
DECISION_KEY = "plane-decision"
# API v3 18.0.1 documents `notify` on POST and PATCH work_packages and on POST work_packages/{id}/activities: the
# migration sends no notification and no mail. Relations and attachments document no such parameter.
QUIET = {"notify": "false"}

# -- text sent to OpenProject: scripts/openproject_text.py (plain, neutral, gfm; the tests refuse anything else) --
neutral, quoted, gfm, plain, WORD_JOINER = opt.neutral, opt.quoted, opt.gfm, opt.plain, opt.WORD_JOINER


def key_line(key: str) -> str:
    return f"`{key}`"


def own_note(activity: dict, key_prefix: str, me_id: str) -> str | None:
    """The key of a note the migration wrote: the last line is a key line of this kind and the activity's author is
    the migration account (a key quoted inside imported text is never the last line, and nobody else counts)."""
    if op.href_id(((activity.get("_links") or {}).get("user"))) != str(me_id):
        return None
    lines = [line for line in str((activity.get("comment") or {}).get("raw") or "").strip().split("\n") if line.strip()]
    last = lines[-1].strip() if lines else ""
    match = re.fullmatch(r"`(" + re.escape(key_prefix) + r":[^`\s]+)`", last)
    return match.group(1) if match else None


def note_keys(client: op.Client, wp_id, key_prefix: str, me_id: str) -> list[str]:
    return [k for k in (own_note(a, key_prefix, me_id) for a in client.collection(f"work_packages/{wp_id}/activities")) if k]


def credential_problems(records: list[dict], by_task: dict, lines: list[dict]) -> list[str]:
    """Plane text that would be posted and looks like it holds a credential (scripts/wiki-export.py SENSITIVE): named
    by the hash of its key, never quoted."""
    patterns = [p for _, p in _wiki_export().SENSITIVE]
    flagged = lambda text: any(p.search(str(text or "")) for p in patterns)  # noqa: E731
    out = []
    for task_id, item in sorted(by_task.items()):
        for comment in item.get("comments") or []:
            if flagged(comment.get("text")):
                out.append(f"{task_id}: the Plane comment {hashlib.sha256(comment_key(item['ref'], comment).encode()).hexdigest()[:12]} "
                           "looks like it holds a credential: remove it in Plane (and rotate the credential), export again")
    for entry in lines:
        raw = entry.get("_raw")
        if note_target(entry) and flagged(json.dumps(raw) if not isinstance(raw, str) else raw):
            out.append(f"{entry['subject']}: the Plane {entry['field']} kept as a note "
                       f"({hashlib.sha256(json.dumps([entry['plane'], entry['git']]).encode()).hexdigest()[:12]}) looks like "
                       "it holds a credential: decide exclude, or clean it in Plane and export again")
    return out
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
    publishable = set(wiki.eligible(root, ["tasks"]))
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
            withheld = "the wiki export's rules withhold it (untracked or visibility: private)"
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
            "unknown_milestone": str(milestone) if milestone and milestone not in milestones else None,
            "depends_on": sorted({str(d) for d in task.get("depends_on") or [] if str(d) in statuses and str(d) != task["id"]}),
            "raw_depends_on": [str(d) for d in task.get("depends_on") or []],
            "unknown_depends_on": sorted({str(d) for d in task.get("depends_on") or [] if str(d) not in statuses}),
            "workstream": (task.get("program") or {}).get("workstream") if isinstance(task.get("program"), dict) else None,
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


SYNC_EMPTY = ("operations", "drift", "conflicts", "failed")
# The ownership plane-sync must have run under: git. ADR-022 (Plane owns the work state) was never accepted and is
# superseded by ADR-030 (OpenProject owns it after the cutover), so plane-sync runs under git until the cutover's step 8
# turns its writes off; after that it writes no report and every later plan here is refused.
SYNC_OWNERSHIP = "git"


def _instant(value) -> datetime.datetime | None:
    """An ISO 8601 time with its zone (`Z` or an offset), else None."""
    try:
        moment = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else None


def load_sync_report(path: Path, commit: str | None, export: dict | None = None,
                     now: datetime.datetime | None = None) -> tuple[dict, list[str]]:
    """plane-sync's dry-run report (`make plane-sync-plan` writes .local/plane-sync/report.json): the precondition
    that Plane holds what Git says for the sync-owned labels and the moved copies. Returns (the statement the
    manifest records, problems). A problem: any operation, drift, conflict, failure or stale label; an applied run;
    one rendered at another commit; one made before the export or after this plan; one that compared other
    projects than the export holds; ownership other than git or a harness check that was not clean (plane-sync's
    clean run: Done is judged only when harness check is clean, and Git owns the fields)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Refused(f"{Path(path).name}: not readable as plane-sync's JSON report (make plane-sync-plan)") from None
    problems = []
    if not isinstance(data, dict) or data.get("mode") != "dry-run" or not all(isinstance(data.get(k), list) for k in SYNC_EMPTY):
        return {}, [f"{Path(path).name}: not a plane-sync dry-run report (make plane-sync-plan writes one)"]
    counts = {k: len(data[k]) for k in SYNC_EMPTY}
    rendered = str(((data.get("source_commit") or {}).get("commit")) or "")
    if any(counts.values()):
        problems.append("plane-sync shows differences (" + ", ".join(f"{v} {k}" for k, v in counts.items())
                        + "): the sync-owned labels and the moved copies are compared on the assumption that it shows "
                        "none; settle them (make plane-sync-apply), export again, run make plane-sync-plan, plan again")
    if commit and rendered != commit:
        problems.append(f"plane-sync's report was rendered at {rendered[:12] or 'an unknown commit'}, this plan at "
                        f"{commit[:12]}: run make plane-sync-plan at this commit")
    stale = data.get("stale_labels")
    if not isinstance(stale, list):
        problems.append(f"{Path(path).name}: no stale_labels list (a plane-sync older than this check)")
    for entry in stale or []:
        problems.append(f"plane-sync reports the stale label {str(entry.get('label'))[:60]!r} on "
                        f"{safe_ref(entry.get('external_id'))}: a retired namespace plane-sync never removes; remove it "
                        "in Plane, export again, run make plane-sync-plan")
    if data.get("ownership") != SYNC_OWNERSHIP or data.get("harness_clean") is not True:
        problems.append(f"plane-sync ran with ownership {data.get('ownership')!r} and harness_clean "
                        f"{data.get('harness_clean')!r}: the precondition is a clean run under {SYNC_OWNERSHIP} "
                        "ownership")
    generated = _instant(data.get("generated_at"))
    exported = _instant((export or {}).get("exported_at")) if export is not None else None
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if generated is None:
        problems.append(f"{Path(path).name}: no generated_at (a plane-sync older than this check)")
    elif export is not None and (exported is None or generated < exported):
        problems.append(f"plane-sync's report ({data.get('generated_at')}) is older than the export "
                        f"({(export or {}).get('exported_at')}): the order is export, make plane-sync-plan, then plan")
    elif generated > now:
        problems.append(f"plane-sync's report is dated {data.get('generated_at')}, after this plan: not a report "
                        "plane-sync wrote")
    plane = data.get("plane") if isinstance(data.get("plane"), dict) else {}
    if export is not None:
        # plane-sync reports every project configured in services/plane/projects.yaml (`plane.projects`); the export
        # holds the configured projects that exist in Plane (`projects`). Each difference is one line.
        configured, exported = set(plane.get("projects") or []), set(export.get("projects") or {})
        for ident in sorted(configured - exported):
            problems.append(f"project {safe_ref(ident)}: configured (plane-sync compared it) but not in the export: "
                            "create it in Plane (make plane-sync-apply) or remove it from the configuration, then "
                            "export again")
        for ident in sorted(exported - configured):
            problems.append(f"project {safe_ref(ident)}: in the export but not compared by plane-sync: run make "
                            "plane-sync-plan with the same configuration as the export")
    statement = (f"plane-sync dry run at {rendered[:12]}, {data.get('generated_at')}, {plane.get('host')} "
                 f"{plane.get('workspace')}/{plane.get('project')}: "
                 + ", ".join(f"{v} {k}" for k, v in counts.items()) + f", {len(stale or [])} stale labels")
    return {"sha256": sha256_file(Path(path)), "statement": statement}, problems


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
        name = str(entry.get("file_name") or "")
        if not name or UNSAFE_FILE_NAME.search(name) or plain(name) != name:
            raise Refused(f"attachment of {entry.get('task')}: its file name {name!r} holds a quote, backslash or control "
                          "character, or leading or trailing space: rename the file and its manifest entry")
        if not re.fullmatch(r"[0-9a-f]{64}", str(entry.get("sha256") or "")):
            raise Refused(f"attachment {entry.get('file_name')!r}: sha256 is required")
        out.setdefault(str(entry["task"]), []).append({"file_name": plain(name), "path": str(file),
                                                       "sha256": entry["sha256"]})
    return out


def safe_ref(ref) -> str:
    """A Plane reference as it may stand in a key line: letters, digits and hyphens."""
    return re.sub(r"[^A-Za-z0-9-]", "-", str(ref))[:40] or "-"


def comment_key(ref: str, comment: dict) -> str:
    raw = json.dumps([ref, comment.get("at"), comment.get("author_id"), comment.get("text")], sort_keys=True)
    return f"{COMMENT_KEY}:{safe_ref(ref)}:{hashlib.sha256(raw.encode()).hexdigest()[:12]}"


def comment_note(ref: str, comment: dict) -> opt.Text:
    """A Plane comment as a quoted note: the original author, time and source named; nobody impersonated."""
    who = str(comment.get("author") or "").strip() or "unknown"
    author = f"{neutral(who)} (Plane user {neutral(comment.get('author_id') or '?')})"
    event = f" \\[{neutral(comment['key'])}\\]" if comment.get("key") else ""
    return gfm(f"**Imported comment** from Plane item {neutral(ref)}, written by {author} on "
               f"{neutral(comment.get('at') or '?')}{event}. Posted by the migration; the text is quoted as written:"
               f"\n\n{quoted(comment.get('text'))}\n\n{key_line(comment_key(ref, comment))}")


def token(value) -> str:
    """A value as the decisions file and the manifest hold it: short text as is, anything long, multi-line or
    structured as its SHA-256."""
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True)
    if len(text) > 120 or "\n" in text:
        return "sha256:" + hashlib.sha256(text.encode()).hexdigest()
    return text


def person(user_id) -> str:
    """A Plane user as committed files hold one (manifest, decisions): a short hash of the user id, never a name."""
    return "person:" + hashlib.sha256(str(user_id).encode()).hexdigest()[:12]


def hashed(value) -> str:
    """Free text typed in Plane (a title, a label name) as committed files hold it: its hash."""
    return "sha256:" + hashlib.sha256(str(value or "").encode()).hexdigest()[:12]


def hidden_title(title) -> str:
    """A Plane item's title as committed files hold it: its hash (the ref or the task id stands beside it)."""
    return "title " + hashed(title)


def line(kind: str, subject: str, field: str, plane, git, text: str, choices: tuple[str, ...], *, raw=None,
         ref: str | None = None, display: str | None = None) -> dict:
    """One blocking line of the plan: a CONFLICT (Git and Plane disagree) or an UNSUPPORTED (something the
    migration cannot carry). It blocks apply until migration-decisions.yaml holds an entry with the same subject,
    field, plane and git values and one of `choices`."""
    return {"kind": kind, "subject": subject, "field": field, "plane": token(plane), "git": token(git), "text": text,
            "choices": list(choices), "ref": ref, "_raw": raw, "_display": display or text}


# Every class of Plane fact, with where an export would carry it: ("item", field) on each work item, ("comment",
# field) on each comment, ("export", key) at the top of the file. A class whose field the export in use lacks is a
# blocking UNSUPPORTED line of every run, needing its decision; an export that adds the field (a later format of
# scripts/plane-export.py) removes the line by itself. Today's /2 carries none of these (plane-export.py
# export_project: ref, title, state, priority, labels, assignees, source, times, description, comments as plain text,
# relations; archived, intake and draft items and archived projects excluded by its header).
PLANE_FACTS = (
    ("links", ("item", "links"), "links attached to an item (URL and title)"),
    ("parent and sub-items", ("item", "parent"), "parent and sub-item structure"),
    ("archived items", ("export", "archived_items"), "archived work items (Plane archives closed items automatically)"),
    ("intake and draft items", ("export", "intake_items"), "intake (triage) and draft work items"),
    ("archived projects", ("export", "archived_projects"), "archived projects and their items"),
    ("cycles", ("item", "cycle"), "cycle membership"),
    ("modules", ("item", "modules"), "module membership"),
    ("dates", ("item", "target_date"), "start and due dates"),
    ("estimates", ("item", "estimate_point"), "estimates"),
    ("item type", ("item", "type"), "work item types"),
    ("subscribers", ("item", "subscribers"), "subscribers of an item"),
    ("attachment files", ("item", "attachments"), "attachment files and their metadata"),
    ("activity history", ("item", "activity"), "the activity history (who changed what and when)"),
    ("comment edits", ("comment", "edited_at"), "comment edits and deletions: only each comment's current text"),
    ("comment formatting", ("comment", "html"), "comment formatting, links and mentions (exported as plain text)"),
    ("reactions", ("item", "reactions"), "reactions on items and comments"),
)


def missing_facts(export: dict) -> list[tuple[str, str, str]]:
    """The fact classes the export in use cannot carry: (name, where.field, what)."""
    items = export.get("items") or []
    comments = [c for i in items for c in i.get("comments") or []]
    out = []
    for name, (where, field), what in PLANE_FACTS:
        if where == "export":
            carried = field in export
        elif where == "item":
            carried = bool(items) and all(field in i for i in items)
        else:  # a comment field is shown carried only by comments that have it
            carried = bool(comments) and all(field in c for c in comments)
        if not carried:
            out.append((name, f"{where}.{field}", what))
    return out


LOSS_FALLBACK = "the verified Plane database dump (TASK-093) keeps them"
# The label namespaces plane-sync owns (scripts/plane-sync.py LABEL_PREFIXES, RETIRED_LABEL_PREFIXES, LABEL_GROUPS):
# derived from Git there, so compared with Git here. Any other label was set by a person or a worker in Plane.
SYNC_LABEL_PREFIXES = ("repo:", "milestone:", "approval:", "stage:", "workstream/")
APPROVAL_LABEL = "approval:operator"


def sync_label(label: str) -> bool:
    return label.startswith(SYNC_LABEL_PREFIXES) or label == "workstream"


def description_line(record: dict, item: dict, check) -> dict | None:
    """Whether Plane's description is what the sync renders from Git, checked as plane-sync's verify checks it
    (plane_description.verify, `check`): the body and metadata digests recomputed from the task file, never the
    digest stored in the description trusted. An edit made in Plane (with or without a recomputed digest), or a
    description the sync never wrote, is a conflict: Git's rendering replaces it, so the Plane text is kept as a
    note."""
    html_text = str(item.get("description_html") or "")
    try:
        state = plane_description.inspect(html_text)
        verdict = check(html_text, record["id"])
    except Exception as error:  # noqa: BLE001 (doku-plane missing or its parser failing: say which, never guess)
        raise Refused(f"{record['id']}: Plane's description cannot be checked ({type(error).__name__}: "
                      f"{str(error).splitlines()[0][:120] if str(error) else ''}); doku-plane is needed (make setup-controller)") from None
    if verdict["description_verified"]:
        return None
    why = (verdict["description_check"] if state.get("stored_body") else "not written by the sync")
    return line("CONFLICT", record["id"], "description", f"sha256:{state['body']}",
                f"sync:{state.get('stored_body') or 'none'}", f"{record['id']}: description {why} ({item['ref']})",
                ("git",), raw=str(item.get("description_text") or ""), ref=item["ref"])


def description_checker(root: Path):
    """plane_description.verify bound to the checkout and Plane's content settings (one document index)."""
    import plane_projects

    plane_config, docs = plane_projects.load(), plane_description.doc_index(root)
    return lambda html_text, task_id: plane_description.verify(html_text, task_id, root, plane_config, docs=docs)


def cross_check(records: list[dict], export: dict | None, config: dict, check=None,
                attachments_given: bool = False) -> tuple[dict[str, dict], list[dict], list[str]]:
    """(TASK id → export item, blocking lines, skipped notes). Everything the export carries is compared; nothing
    Plane-originated is dropped without a line."""
    lines: list[dict] = []
    skipped: list[str] = []
    for record in records:
        for dep in record["unknown_depends_on"]:
            lines.append(line("UNSUPPORTED", record["id"], "depends_on", "-", dep,
                              f"{record['id']}: depends_on names {dep}, which has no record (not migrated)", ("accept",)))
        if record["unknown_milestone"]:
            lines.append(line("UNSUPPORTED", record["id"], "milestone", "-", record["unknown_milestone"],
                              f"{record['id']}: milestone {record['unknown_milestone']} has no file in milestones/", ("accept",)))
        if record["withheld"]:
            lines.append(line("UNSUPPORTED", record["id"], "content", "-", f"withheld: {record['withheld']}",
                              f"{record['id']}: content withheld ({record['withheld']}); the work package holds the "
                              "title, fields and a link to the source only", ("accept",)))
    if export is None:
        skipped.append("no Plane export given (scratch run): comments and the cross-check are skipped")
        return {}, lines, skipped
    for name, field, what in missing_facts(export):
        if name == "attachment files" and attachments_given:   # the files come from the attachments manifest
            name, what = "attachment metadata", ("attachment metadata (who uploaded a file, when, its description): "
                                                 "only the files of the attachments manifest are migrated")
            lines.append(line("UNSUPPORTED", "run", name, export.get("format", "?"), field,
                              f"the export ({export.get('format', '?')}) has no {field}: {what}; fallback: "
                              f"{LOSS_FALLBACK}", ("accept",)))
            continue
        lines.append(line("UNSUPPORTED", "run", name, export.get("format", "?"), field,
                          f"the export ({export.get('format', '?')}) has no {field}: {what} not migrated; fallback: "
                          f"{LOSS_FALLBACK}", ("accept",)))
    by_task: dict[str, dict] = {}
    ref_task: dict[str, str] = {}
    known = {r["id"] for r in records}
    for item in export["items"]:
        ref = str(item.get("ref"))
        source, ext = item.get("external_source"), item.get("external_id")
        if source == TASK_SOURCE and ext and ext not in by_task and ext in known:
            by_task[ext] = item
            ref_task[ref] = ext
    for item in export["items"]:
        ref = str(item.get("ref"))
        source, ext = item.get("external_source"), item.get("external_id")
        if by_task.get(str(ext)) is item:
            continue
        # committed files get the title's hash; the terminal gets the title
        summary = f"{hidden_title(item.get('title'))}; state {item.get('state')}; {len(item.get('comments') or [])} comment(s)"
        readable = f" ({item.get('title')!r})"
        if source == f"{TASK_SOURCE}:moved":
            if item.get("comments"):
                lines.append(line("UNSUPPORTED", ref, "moved copy", summary, ext or "-",
                                  f"{ref}: a retired copy of {ext} (moved, TASK-056) with {len(item['comments'])} comment(s)",
                                  ("exclude", "note"), raw=item, ref=ref))
                lines[-1]["_display"] += readable
            else:
                skipped.append(f"{ref}: a retired copy of {ext} (moved), no comments: its live copy is migrated")
        elif source == TASK_SOURCE and ext in by_task:
            lines.append(line("UNSUPPORTED", ref, "second item", summary, ext,
                              f"{ref}: a second Plane item for {ext} ({by_task[ext]['ref']} is the one compared)",
                              ("exclude", "note"), raw=item, ref=ref))
            lines[-1]["_display"] += readable
        elif source == TASK_SOURCE and ext:
            lines.append(line("UNSUPPORTED", ref, "missing record", summary, ext,
                              f"{ref}: names {ext}, which has no record in tasks/", ("exclude", "note"), raw=item, ref=ref))
            lines[-1]["_display"] += readable
        else:
            lines.append(line("UNSUPPORTED", ref, "plane-only item", summary, "-",
                              f"{ref}: exists only in Plane ({hidden_title(item.get('title'))})", ("exclude", "note"),
                              raw=item, ref=ref, display=f"{ref}: exists only in Plane{readable}"))
    published = {r["id"] for r in records if r["program"]}  # Plane held only the program tasks (plane-sync.py)
    for record in records:
        item = by_task.get(record["id"])
        if item is None:
            if record["program"]:
                lines.append(line("CONFLICT", record["id"], "plane item", "-", "present",
                                  f"{record['id']}: in Git with a program block, not in the Plane export", ("git",)))
            continue
        ref = item["ref"]

        def conflict(field, plane, git, raw=None, record=record, ref=ref, shown=None, shown_field=None):
            lines.append(line("CONFLICT", record["id"], field, plane, git,
                              f"{record['id']}: {field} differs (Plane {token(plane)!r}, Git {token(git)!r}; {ref})",
                              ("git",), raw=raw if raw is not None else plane, ref=ref,
                              display=f"{record['id']}: {shown_field or field} differs (Plane {shown!r}, Git "
                                      f"{token(git)!r}; {ref})"
                              if shown is not None else None))
        if str(item.get("title") or "").strip() != record["title"].strip():
            plane_title = str(item.get("title") or "")
            # a withheld record's Git title stays out of committed files (and off the terminal) as well
            git_title = hidden_title(record["title"]) if record["withheld"] else record["title"]
            conflict("title", hidden_title(plane_title), git_title, raw=plane_title, shown=plane_title)
        allowed = PLANE_STATES.get(str(item.get("state")))
        if allowed is None or record["status"] not in allowed:
            conflict("state", str(item.get("state")), record["status"])
        if PLANE_PRIORITIES.get(str(item.get("priority"))) != record["harness_priority"]:
            conflict("priority", str(item.get("priority")), str(record["harness_priority"]))
        if check is None:
            check = description_checker(ROOT)
        found = description_line(record, item, check)
        if found:
            lines.append(found)
        labels = list(item.get("labels") or [])
        for label in sorted(lb for lb in labels if not sync_label(lb)):
            conflict(f"label {hashed(label)}", hashed(label), "-", raw=label, shown=label, shown_field=f"label {label}")
        want = {f"workstream/{record['workstream']}"} if record["workstream"] else set()
        want |= {APPROVAL_LABEL} if config["labels"]["approval"] in record["labels"] else set()
        want |= {f"milestone:{record['milestone']}"} if record["milestone"] else set()
        have = {lb for lb in labels if lb.startswith(("workstream/", "approval:", "milestone:"))}
        if have != want:
            conflict("sync labels", sorted(have), sorted(want))
        if item.get("assignees"):
            readable = [f"{a.get('name') or '?'} ({a.get('id')})" for a in item["assignees"]]
            conflict("assignees", sorted(person(a.get("id")) for a in item["assignees"]), "-", raw=readable,
                     shown=", ".join(readable))
        relations = item.get("relations") or {}
        git_blockers = [d for d in record["depends_on"] if d in published]
        plane_blockers = sorted({ref_task.get(r, r) for r in relations.get("blocked_by") or []})
        if plane_blockers != git_blockers:
            conflict("blocked_by", plane_blockers, git_blockers)
        blocking = sorted({ref_task.get(r, r) for r in relations.get("blocking") or []})
        git_blocking = sorted(r["id"] for r in records if record["id"] in r["depends_on"] and r["id"] in published)
        if blocking != git_blocking:
            conflict("blocking", blocking, git_blocking)
        for kind in sorted(set(relations) - {"blocked_by", "blocking"}):
            if relations[kind]:
                conflict(f"relation {kind}", sorted(ref_task.get(r, r) for r in relations[kind]), "-")
    return by_task, lines, skipped


# -- decisions -----------------------------------------------------------------------------------------------------
DECISIONS_FORMAT = "homelab-iac-openproject-migration-decisions/1"
DECISION_KEYS = ("subject", "field", "plane", "git", "choose", "reason", "date", "by")
CHOICES = ("git", "exclude", "note", "accept", "skip_relation")
SKIP_FIELD = re.compile(r"^relation (TASK-\d{3,})$")


def relation_lines(records: list[dict]) -> tuple[list[dict], list[str], dict]:
    """The depends_on graph explained: (blocking cycle lines, informational lines, counts). Every raw entry is
    either kept or dropped with a line: kept = raw - duplicates - self-references - unknown ids - skipped."""
    info, counts = [], {"raw": 0, "duplicate": 0, "self": 0, "unknown": 0}
    for record in records:
        seen = set()
        for dep in record["raw_depends_on"]:
            counts["raw"] += 1
            if dep == record["id"]:
                counts["self"] += 1
                info.append(f"{record['id']}: depends_on names itself (dropped)")
            elif dep in record["unknown_depends_on"]:
                counts["unknown"] += 1   # an UNSUPPORTED line of its own (cross_check)
            elif dep in seen:
                counts["duplicate"] += 1
                info.append(f"{record['id']}: depends_on lists {dep} more than once (kept once)")
            seen.add(dep)
    graph = {r["id"]: list(r["depends_on"]) for r in records}
    cycles, state, stack = [], {}, []

    def visit(node):
        state[node] = "open"
        stack.append(node)
        for nxt in graph.get(node, []):
            if state.get(nxt) == "open":
                cycles.append(stack[stack.index(nxt):] + [nxt])
            elif nxt not in state:
                visit(nxt)
        stack.pop()
        state[node] = "done"
    for node in sorted(graph):
        if node not in state:
            visit(node)
    blocking = [line("UNSUPPORTED", cycle[0], "depends_on cycle", "-", " → ".join(cycle),
                     f"{cycle[0]}: depends_on cycle {' blocked by '.join(cycle)}: OpenProject refuses a circular "
                     "relation; correct the records in Git, or skip one of these relations by a skip_relation "
                     "decision (subject TASK-A, field relation TASK-B)", ()) for cycle in cycles]
    return blocking, info, counts


def apply_skips(records: list[dict], decisions: dict) -> tuple[list[dict], list[dict]]:
    """The skip_relation decisions: each drops one kept relation (A blocked by B) and adds two decided lines whose
    notes record it on both work packages. Returns (decided lines, entries that match no kept relation)."""
    by_id = {r["id"]: r for r in records}
    lines, unused = [], []
    for entry in decisions["skips"]:
        a, b = str(entry["subject"]), SKIP_FIELD.match(str(entry["field"])).group(1)
        record = by_id.get(a)
        if not record or b not in record["depends_on"]:
            unused.append(entry)
            continue
        record["depends_on"] = [d for d in record["depends_on"] if d != b]
        record.setdefault("skipped_relations", []).append(b)
        decided = {k: str(entry[k]) for k in ("choose", "reason", "date", "by")}
        for subject, other in ((a, b), (b, a)):
            text = f"{a} is blocked by {b} in Git; the relation was not migrated"
            lines.append({**line("SKIPPED", subject, f"relation {other}", "-", "blocked_by", text, ("skip_relation",),
                                 raw=text), "decided": decided})
    return lines, unused


ATTACHMENT_KEYS = ("count", "export_sha256", "counted_by", "counted_on")


def load_decisions(path: Path, known: set[str]) -> tuple[dict, list[str]]:
    """The committed decisions file: (data, problems). Absent: no decisions, and the attachment count is missing."""
    if not path.exists():
        return {"attachments": None, "decisions": [], "skips": []}, []
    import yaml

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    problems = []
    if not isinstance(data, dict) or data.get("format") != DECISIONS_FORMAT:
        return {"attachments": None, "decisions": [], "skips": []}, [f"{path.name}: format must be {DECISIONS_FORMAT}"]
    counted = data.get("attachments")
    if counted is not None:
        if not isinstance(counted, dict) or set(counted) != set(ATTACHMENT_KEYS) or not isinstance(counted["count"], int) \
                or counted["count"] < 0 or not re.fullmatch(r"[0-9a-f]{64}", str(counted["export_sha256"])) \
                or not str(counted["counted_by"] or "").strip() \
                or not re.fullmatch(r"\d{4}-\d\d-\d\d", str(counted["counted_on"])):
            problems.append(f"{path.name}: attachments needs count (a number), export_sha256 (the export it was counted "
                            "with), counted_by and counted_on (YYYY-MM-DD)")
            counted = None
    entries = data.get("decisions") or []
    if not isinstance(entries, list):
        return {"attachments": counted, "decisions": [], "skips": []}, problems + [f"{path.name}: decisions is a list"]
    for n, entry in enumerate(entries, 1):
        if not isinstance(entry, dict) or set(DECISION_KEYS) - set(entry) or set(entry) - set(DECISION_KEYS) - {"target"}:
            problems.append(f"{path.name}: decision {n} needs exactly {', '.join(DECISION_KEYS)} (and target for note)")
            continue
        if entry["choose"] not in CHOICES:
            problems.append(f"{path.name}: decision {n}: choose is one of {', '.join(CHOICES)} (Plane never wins by "
                            "decision: correct the task record in Git instead)")
        if entry["choose"] == "skip_relation" and (not SKIP_FIELD.match(str(entry["field"])) or entry["git"] != "blocked_by"
                                                   or str(entry["plane"]) != "-" or str(entry["subject"]) not in known):
            problems.append(f"{path.name}: decision {n}: skip_relation needs subject TASK-A (the blocked task), field "
                            "`relation TASK-B` (its blocker), plane `-` and git `blocked_by`")
        if entry["choose"] == "note" and str(entry.get("target")) not in known:
            problems.append(f"{path.name}: decision {n}: note needs target: an existing TASK-NNN")
        if not str(entry.get("reason") or "").strip() or not str(entry.get("by") or "").strip() \
                or not re.fullmatch(r"\d{4}-\d\d-\d\d", str(entry.get("date"))):
            problems.append(f"{path.name}: decision {n}: reason, by and date (YYYY-MM-DD) are required")
        for key in ("plane", "git"):
            entry[key] = str(entry[key])
    skips = [e for e in entries if isinstance(e, dict) and e.get("choose") == "skip_relation"
             and SKIP_FIELD.match(str(e.get("field"))) and e.get("git") == "blocked_by" and str(e.get("plane")) == "-"]
    return {"attachments": counted, "decisions": [e for e in entries if e not in skips], "skips": skips}, problems


def decide(lines: list[dict], decisions: dict) -> list[dict]:
    """Attach to each line the entry that matches it exactly (subject, field, plane and git values, an allowed
    choice); the entries that match nothing (stale: a value changed since) are returned."""
    used = set()
    for entry_line in lines:
        entry_line["decided"] = None
        for n, entry in enumerate(decisions["decisions"]):
            if (str(entry.get("subject")), str(entry.get("field")), entry.get("plane"), entry.get("git")) == \
                    (entry_line["subject"], entry_line["field"], entry_line["plane"], entry_line["git"]) \
                    and entry.get("choose") in entry_line["choices"]:
                entry_line["decided"] = {k: str(entry[k]) for k in ("choose", "reason", "date", "by")}
                if entry.get("target"):
                    entry_line["decided"]["target"] = str(entry["target"])
                used.add(n)
                break
    return [entry for n, entry in enumerate(decisions["decisions"]) if n not in used]


def decision_key(entry_line: dict) -> str:
    digest = hashlib.sha256(json.dumps([entry_line["field"], entry_line["plane"], entry_line["git"]]).encode()).hexdigest()
    return f"{DECISION_KEY}:{safe_ref(entry_line['subject'])}:{digest[:12]}"


def decision_note(entry_line: dict, export: dict) -> tuple[str, str]:
    """(key, text) of the note that keeps a Plane value Git replaced, or a Plane item kept on a work package. Every
    value from Plane or the decisions file goes in neutral; the key line is the last line."""
    raw = entry_line["_raw"]
    decided = entry_line["decided"]
    key = decision_key(entry_line)
    if decided["choose"] == "skip_relation":
        body = [str(raw)]
        head = f"**Relation not migrated** (TASK-095): {neutral(entry_line['text'])}."
    elif isinstance(raw, dict):  # a Plane item noted on a work package
        body = [f"Plane item {raw.get('ref')}: {raw.get('title') or ''}", f"State: {raw.get('state') or '?'}; "
                f"priority: {raw.get('priority') or '?'}; labels: {', '.join(raw.get('labels') or []) or '-'}", "",
                str(raw.get("description_text") or "")]
        for comment in raw.get("comments") or []:
            body += ["", f"Comment by {comment.get('author') or '?'} (Plane user {comment.get('author_id') or '?'}) "
                     f"on {comment.get('at') or '?'}:", str(comment.get("text") or "")]
        head = f"**Plane item kept as a note** (TASK-095): {neutral(entry_line['text'])}."
    else:
        body = (raw if isinstance(raw, str) else json.dumps(raw)).split("\n")
        head = (f"**Plane value not migrated** (TASK-095): Plane item {neutral(entry_line['ref'])} held this "
                f"{neutral(entry_line['field'])} in the export of {neutral(export.get('exported_at') or '?')}; Git's value "
                "was kept.")
    head += f" Decided {neutral(decided['date'])} by {neutral(decided['by'])}: {neutral(decided['reason'])}"
    return key, gfm(f"{head}\n\n{quoted(chr(10).join(body))}\n\n{key_line(key)}")


ITEM_FIELDS = ("plane-only item", "second item", "missing record", "moved copy")


def note_target(entry_line: dict) -> str | None:
    """The task whose work package receives the note a decision keeps, or None (no note)."""
    decided = entry_line.get("decided")
    if not decided or decided["choose"] not in ("git", "note", "skip_relation") or entry_line.get("_raw") in (None, "", "-", []):
        return None
    return decided.get("target") if decided["choose"] == "note" else entry_line["subject"]


def text_sha256(text: str) -> str:
    """The SHA-256 of a text as OpenProject may store it: line ends as LF, no trailing white space."""
    return hashlib.sha256(str(text or "").replace("\r\n", "\n").rstrip().encode()).hexdigest()


def manifest_of(records, by_task, lines, skipped, unused, problems, attachments, config, commit, export, prefix, inputs) -> dict:
    """The plan's record of what it will write, bound to its inputs (commit, export, decisions file and attachments
    manifest by SHA-256). No description, comment or withheld title is in it: their SHA-256 stand in (it is
    committed as services/openproject/migration-manifest.json)."""
    count = lambda key: {k: sum(1 for r in records if r[key] == k) for k in sorted({r[key] for r in records})}  # noqa: E731
    expected = {}
    notes: dict[str, int] = {}
    for entry_line in lines:
        target = note_target(entry_line)
        if target:
            notes[target] = notes.get(target, 0) + 1
    for record in records:
        item = by_task.get(record["id"]) or {}
        expected[record["id"]] = {
            "title": None if record["withheld"] else record["title"],
            "title_sha256": text_sha256(record["title"]),
            "description_sha256": text_sha256(description_of(record, by_task.get(record["id"]))),
            "notes": notes.get(record["id"], 0),
            "attachment_sha256": sorted(a["sha256"] for a in attachments.get(record["id"], [])),
            "project": oc.project_spec(record["project"], config)["identifier"],
            "type": record["type"], "status": record["status"], "priority": record["priority"],
            "version": record["milestone"], "labels": record["labels"], "blocked_by": record["depends_on"],
            "comments": len(item.get("comments") or []), "attachments": len(attachments.get(record["id"], [])),
            "acceptance": record["acceptance"], "source": record["source"], "source_link": record["source_link"],
            "withheld": bool(record["withheld"]), "plane": item.get("ref"),
        }
    return {
        "format": MANIFEST_FORMAT, "commit": commit, "prefix": prefix or "", "inputs": inputs,
        "source": {"records": len(records), "with_program": sum(1 for r in records if r["program"]),
                   "without_program": sum(1 for r in records if not r["program"]),
                   "by_project": {oc.project_spec(k, config)["identifier"]: v for k, v in count("project").items()},
                   "by_status": count("status"),
                   "relations": sum(len(r["depends_on"]) for r in records),
                   "relations_raw": sum(len(r["raw_depends_on"]) for r in records),
                   "export": None if export is None else {
                       "sha256": export["_sha256"], "items": len(export["items"]),
                       "comments": sum(len(i.get("comments") or []) for i in export["items"]),
                       "blocked_by": sum(len((i.get("relations") or {}).get("blocked_by") or []) for i in export["items"]),
                       "accounted": accounted(by_task, lines, skipped)},
                   "attachments": sum(len(v) for v in attachments.values())},
        "identifiers": [r["id"] for r in records], "expected": expected,
        "blocking": [{k: v for k, v in entry.items() if not k.startswith("_")} for entry in lines],
        "problems": problems, "skipped": skipped,
        "unused_decisions": [{k: str(v) for k, v in entry.items()} for entry in unused],
    }


def accounted(by_task: dict, lines: list[dict], skipped: list[str]) -> dict:
    """Where every exported item and comment goes: compared with the export's own counts by verify."""
    items = [e for e in lines if e["field"] in ITEM_FIELDS]
    by_choice = lambda choice: [e for e in items if (e.get("decided") or {}).get("choose") == choice]  # noqa: E731
    comments = lambda entries: sum(len((e["_raw"] or {}).get("comments") or []) for e in entries)  # noqa: E731
    return {"items_migrated": len(by_task), "items_noted": len(by_choice("note")), "items_excluded": len(by_choice("exclude")),
            "items_skipped": sum(1 for s in skipped if "retired copy" in s), "items_undecided": len(items) - len(by_choice("note")) - len(by_choice("exclude")),
            "comments_migrated": sum(len(i.get("comments") or []) for i in by_task.values()),
            "comments_noted": comments(by_choice("note")), "comments_excluded": comments(by_choice("exclude"))}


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
    parts = [f"task record created {neutral(record['created'] or 'unknown')}"]
    if item and item.get("created_at"):
        parts.append(f"Plane item {neutral(item['ref'])} created {neutral(item['created_at'])}")
    return "\n\n---\n\n*Migrated from Git (TASK-095): " + "; ".join(parts) + ".*\n"


def description_of(record: dict, item: dict | None) -> opt.Text:
    """The work package's description: the rendered task and the footer, inert to OpenProject's link processing."""
    return gfm(record["description"].rstrip("\n") + "\n" + origin_footer(record, item))


def wp_payload(record: dict, dest: Destination, item: dict | None) -> dict:
    project = dest.projects[record["project"]]
    payload = {
        "subject": plain(record["title"][:255]),
        "description": {"format": "markdown", "raw": description_of(record, item)},
        dest.fields["task_id"]: plain(record["id"]), dest.fields["source"]: plain(record["source"][:255]),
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


UNSAFE_FILE_NAME = re.compile(r'["\\\x00-\x1f\x7f]')


def multipart(file_name: opt.Text, content: bytes) -> tuple[bytes, str]:
    """The upload body. The file name (Plane data) is plain() and has no quote, backslash or control character
    (load_attachments refuses one), so it can stand in the JSON metadata and in the part's `filename="…"`."""
    if not isinstance(file_name, opt.Text) or UNSAFE_FILE_NAME.search(file_name):
        raise Refused("an attachment name must be plain() and hold no quote, backslash or control character")
    boundary = uuid.uuid4().hex
    meta = json.dumps({"fileName": file_name}).encode()
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"metadata\"\r\nContent-Type: application/json\r\n\r\n").encode() \
        + meta + (f"\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{file_name}\"\r\n"
                  f"Content-Type: application/octet-stream\r\n\r\n").encode() + content + f"\r\n--{boundary}--\r\n".encode()
    return opt.body(body, file_name), f"multipart/form-data; boundary={boundary}"


def apply(client, config, records, by_task, attachments, mapping: Mapping, args, out, lines, export) -> int:
    """Apply, every error line naming the record and the step it stopped at."""
    where = {"now": "start", "reopened": set()}
    try:
        return _apply(client, config, records, by_task, attachments, mapping, args, out, lines, export, where)
    except (op.OpenProjectError, Refused) as error:
        text = str(error) + left_open(where["reopened"])
        subject = where["now"].split()[0]
        if str(error).startswith(subject):
            raise Refused(text) from None
        raise Refused(f"{where['now']}: {text}") from None


def left_open(reopened) -> str:
    """A run that stops between reopening a version and step 7 leaves it open: named in the stop line (and in the
    mapping's run record, `reopened`). The next run closes it in step 7 (closing comes from the milestone records)."""
    if not reopened:
        return ""
    return f"; versions reopened by this run stay open until the next run closes them: {', '.join(sorted(reopened))}"


def _apply(client, config, records, by_task, attachments, mapping: Mapping, args, out, lines, export,  # noqa: C901
           where: dict) -> int:
    dest = Destination(client, config)
    me_id = str(dest.me["id"])
    run = {"at": datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat(), "created": 0}
    mapping.data["runs"].append(run)
    say = lambda line: print(line, file=out)  # noqa: E731

    # Every link a write sends, and on a create the subject and the identifier fields (the task identifier is the key a
    # rerun finds a record by), is compared with the answer: OpenProject 18.0.1 drops a link name it does not know
    # without an error (`version`, 2026-12-07). A dropped field is an error line naming the record and the field; the
    # run stops after that record (the next point it can resume from) and never reports "applied". A rerun does not
    # compare an existing work package's links again (a person may have changed its status or priority since):
    # `verify` reports what a stopped run left different.
    ignored = []

    def check_answer(record, answer, sent, values=()):
        for name in op.dropped_links(sent, answer) + op.dropped_values(sent, answer, values):
            ignored.append((record["id"], name))
            say(f"error: {record['id']} {name}: sent, not in OpenProject's answer (the server ignored the field)")

    def checkpoint(where_now: str) -> int | None:
        if not ignored:
            return None
        run["stopped"] = f"at {where_now}: {len(ignored)} field(s) ignored by OpenProject"
        mapping.save()
        say(f"stopped: at {where_now}, {len(ignored)} field(s) OpenProject ignored (error lines above); nothing more "
            "is written: the tool and this server disagree on a field's name" + left_open(where["reopened"]))
        return 1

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
        where["now"] = f"{record['id']} work package"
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
        wp = create_once(lambda: client.post("work_packages", payload, QUIET),
                         lambda record=record: dest.find_work_packages(record["id"]), f"{record['id']} work package", say)
        dest.work_packages[record["id"]] = wp
        created += 1
        run["created"] = created
        remember(record, wp)
        say(f"created    {record['id']} #{wp['id']} {record['title'][:80]}")
        check_answer(record, wp, payload, ["subject"] + [k for k in payload if re.fullmatch(r"customField\d+", k)])
        if checkpoint(where["now"]) is not None:
            return 1
    # 2. relations
    for record in records:
        where["now"] = f"{record['id']} relations"
        a = str(dest.work_packages[record["id"]]["id"])
        if not record["depends_on"]:
            continue
        relations = involved(client, a)
        for dep in record["depends_on"]:
            b = str(dest.work_packages[dep]["id"])
            if relation_exists(relations, a, b):
                continue
            try:
                create_once(lambda a=a, b=b: client.post(f"work_packages/{a}/relations",
                                                         {"type": "blocked", "_links": {"to": href("work_packages", b)}}),
                            lambda a=a, b=b: [r for r in involved(client, a) if relation_exists([r], a, b)],
                            f"{record['id']} blocked by {dep}", say)
            except op.OpenProjectError as error:
                if error.status != 422:
                    raise
                raise Refused(f"{record['id']} blocked by {dep}: OpenProject refused the relation ({error}); to migrate "
                              f"without it, add to migration-decisions.yaml {{subject: {record['id']}, field: relation "
                              f"{dep}, plane: '-', git: blocked_by, choose: skip_relation, reason: …, date: …, by: …}} "
                              "and plan again") from None
            say(f"relation   {record['id']} blocked by {dep}")
    # 3. the target version and 4. labels (people's other labels are kept). OpenProject 18.0.1 has no single version:
    # a work package holds a list of target versions (op.TARGET_VERSIONS). The migration keeps one milestone per
    # record: a work package without a target version gets the milestone's; one that holds other target versions
    # (set by a person) is kept as it is and reported, and verify shows the difference. A closed version takes no
    # new target: one closed by an earlier run is reopened here and closed again in step 7.
    reopened = where["reopened"]
    for record in records:
        where["now"] = f"{record['id']} target version and labels"
        wp_id = dest.work_packages[record["id"]]["id"]
        version = dest.versions.get(record["milestone"]) if record["milestone"] else None
        if record["milestone"] and not version:
            raise Refused(f"version {record['milestone']} is not in the parent project (make openproject-structure-apply)")
        if version and version.get("status") == "closed" and \
                not ((client.get(f"work_packages/{wp_id}") or {}).get("_links") or {}).get(op.TARGET_VERSIONS):
            version.update(client.request("PATCH", f"versions/{version['id']}", {"status": "open"}) or {"status": "open"})
            version["status"] = "open"
            reopened.add(record["milestone"])
            run["reopened"] = sorted(reopened)
            mapping.save()
            say(f"reopened   version {version['name']} (closed by an earlier run; closed again at the end)")
        sent: dict = {}

        def change(current, version=version, record=record, sent=sent):
            links = current.get("_links") or {}
            payload = {"_links": {}}
            sent.clear()
            if version:
                held = [op.href_id(x) for x in links.get(op.TARGET_VERSIONS) or []]
                if not held:
                    payload["_links"][op.TARGET_VERSIONS] = [href("versions", version["id"])]
                elif held != [str(version["id"])]:
                    say(f"kept       {record['id']}: target versions {', '.join(held)} set by a person, not "
                        f"{record['milestone']} (verify shows the difference)")
            held_labels = [op.href_id(x) for x in links.get("labels") or []]
            wanted = [str(dest.labels[n]) for n in record["labels"] if n in dest.labels]
            missing_labels = [n for n in record["labels"] if n not in dest.labels]
            if missing_labels:
                raise Refused(f"labels {', '.join(missing_labels)} do not exist (make openproject-structure-apply)")
            if not set(wanted) <= set(held_labels):
                payload["_links"]["labels"] = [href("labels", i) for i in sorted(set(held_labels) | set(wanted), key=int)]
            if payload["_links"]:
                sent.update(payload)
            return payload if payload["_links"] else None
        answer = client.update(f"work_packages/{wp_id}", change, QUIET)
        if sent:
            check_answer(record, answer, sent)
            if op.TARGET_VERSIONS in sent["_links"] and (record["id"], op.TARGET_VERSIONS) not in ignored:
                say(f"version    {record['id']} {record['milestone']}")
        if checkpoint(where["now"]) is not None:
            return 1
        mapping.entry(record["id"])["fields"] = run["at"]   # only once every write of the record is held
    mapping.save()
    # 5. comments
    for record in records:
        where["now"] = f"{record['id']} comments"
        item = by_task.get(record["id"])
        if not item or not item.get("comments"):
            continue
        wp_id = dest.work_packages[record["id"]]["id"]
        existing = set(note_keys(client, wp_id, COMMENT_KEY, me_id))
        for comment in item["comments"]:
            key = comment_key(item["ref"], comment)
            if key in existing:
                continue
            if any(p.search(str(comment.get("text") or "")) for _, p in _wiki_export().SENSITIVE):
                raise Refused(f"{record['id']}: the Plane comment {hashlib.sha256(key.encode()).hexdigest()[:12]} looks "
                              "like it holds a credential; nothing more imported")
            create_once(lambda wp_id=wp_id, item=item, comment=comment: client.post(
                            f"work_packages/{wp_id}/activities", {"comment": {"raw": comment_note(item["ref"], comment)}}, QUIET),
                        lambda wp_id=wp_id, key=key: [k for k in note_keys(client, wp_id, COMMENT_KEY, me_id) if k == key],
                        f"{record['id']} comment {key}", say)
            say(f"comment    {record['id']} from {item['ref']}")
        mapping.entry(record["id"])["comments"] = len(item["comments"])
        mapping.save()
    # 5b. what the decisions keep: a replaced Plane value, or an excluded Plane item kept as a note
    for entry_line in lines:
        decided = entry_line["decided"]
        target = note_target(entry_line)
        if target not in dest.work_packages:
            continue
        where["now"] = f"{target} decision note"
        wp_id = dest.work_packages[target]["id"]
        key, text = decision_note(entry_line, export or {})
        if key in note_keys(client, wp_id, DECISION_KEY, me_id):
            continue
        create_once(lambda wp_id=wp_id, text=text: client.post(f"work_packages/{wp_id}/activities", {"comment": {"raw": text}}, QUIET),
                    lambda wp_id=wp_id, key=key: [k for k in note_keys(client, wp_id, DECISION_KEY, me_id) if k == key],
                    f"{target} note {key}", say)
        say(f"note       {target}: {entry_line['field']} ({decided['choose']})")
    # 6. attachments
    for record in records:
        where["now"] = f"{record['id']} attachments"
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
        where["now"] = f"{milestone} version"
        if milestone in closing and version.get("status") != "closed":
            client.request("PATCH", f"versions/{version['id']}", {"status": "closed"})
            version["status"] = "closed"
            say(f"closed     version {version['name']}")
    run["finished"] = True
    mapping.save()
    if not args.prefix:
        mapping.save_git_copy()
    say(f"applied: {created} work package(s) created; {len(dest.work_packages)} in OpenProject")
    return 0


# -- verify --------------------------------------------------------------------------------------------------------
def verify(client, config, manifest: dict, out) -> int:  # noqa: C901
    """OpenProject against the manifest, field by field, and the manifest against the export's own counts."""
    dest = Destination(client, config)
    expected = manifest["expected"]
    diffs = []
    actual_ids = set(dest.work_packages)
    diffs += [f"{t}: missing in OpenProject" for t in sorted(set(expected) - actual_ids)]
    diffs += [f"{t}: in OpenProject, not in the manifest" for t in sorted(actual_ids - set(expected))]
    type_name = {str(v): k for k, v in dest.types.items()}
    task_of = {str(wp["id"]): t for t, wp in dest.work_packages.items()}
    by_project, by_status, relations, comments_found = {}, {}, {}, 0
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
                                      ("type", type_name.get(op.href_id(links.get("type"))), want["type"]),
                                      ("priority", dest.priority_name.get(op.href_id(links.get("priority"))), want["priority"])):
            if actual != wanted:
                diffs.append(f"{task_id}: {label} {actual} (expected {wanted})")
        if text_sha256(wp.get("subject")) != want["title_sha256"]:
            diffs.append(f"{task_id}: title differs from the manifest's")
        # the manifest's "version" is the record's milestone; OpenProject holds it as the one target version
        held = sorted(op.href_id(x) or "?" for x in links.get(op.TARGET_VERSIONS) or [])
        named = {str(v["id"]): k for k, v in dest.versions.items()}
        shown = ", ".join(named.get(h, h) for h in held) or "none"
        if want["version"]:
            if want["version"] not in dest.versions:
                diffs.append(f"{task_id}: version {want['version']} does not exist in OpenProject")
            elif held != [str(dest.versions[want["version"]]["id"])]:
                diffs.append(f"{task_id}: target versions {shown} (expected {want['version']} only)")
        elif held:
            diffs.append(f"{task_id}: target versions {shown} (expected none)")
        labels = {dest.label_name.get(op.href_id(x)) for x in links.get("labels") or []}
        if not set(want["labels"]) <= labels:
            diffs.append(f"{task_id}: labels lack {sorted(set(want['labels']) - labels)}")
        raw = str((wp.get("description") or {}).get("raw") or "")
        if text_sha256(raw) != want["description_sha256"]:
            diffs.append(f"{task_id}: description differs from the one the migration wrote")
        if want["acceptance"] and not ACCEPTANCE.search(raw):
            diffs.append(f"{task_id}: acceptance criteria missing from the description")
        if want["source_link"] not in raw:
            diffs.append(f"{task_id}: the source link at the commit is missing from the description")
        if wp.get(dest.fields["source"]) != want["source"]:
            diffs.append(f"{task_id}: source reference {wp.get(dest.fields['source'])!r} (expected {want['source']!r})")
        for rel in involved(client, wp["id"]):
            relations[str(rel.get("id"))] = rel
        activities = client.collection(f"work_packages/{wp['id']}/activities")
        imported = sum(1 for a in activities if own_note(a, COMMENT_KEY, str(dest.me["id"])))
        kept = sum(1 for a in activities if own_note(a, DECISION_KEY, str(dest.me["id"])))
        comments_found += imported
        if imported != want["comments"]:
            diffs.append(f"{task_id}: {imported} imported comment(s) (expected {want['comments']})")
        if kept != want["notes"]:
            diffs.append(f"{task_id}: {kept} decision note(s) (expected {want['notes']})")
        found = client.collection(f"work_packages/{wp['id']}/attachments")
        if len(found) != want["attachments"]:
            diffs.append(f"{task_id}: {len(found)} attachment(s) (expected {want['attachments']})")
        elif found:
            digests = sorted(verify_upload(client, a, "") for a in found)
            if digests != want["attachment_sha256"]:
                diffs.append(f"{task_id}: attachment checksums differ from the manifest's")
    # relations: every blocked-by pair expected, nothing else
    want_pairs = {(t, d) for t, w in expected.items() for d in w["blocked_by"]}
    have_pairs = set()
    for rel in relations.values():
        frm = task_of.get(op.href_id(rel["_links"].get("from")) or "", "?")
        to = task_of.get(op.href_id(rel["_links"].get("to")) or "", "?")
        if rel.get("type") == "blocked":
            have_pairs.add((frm, to))
        elif rel.get("type") == "blocks":
            have_pairs.add((to, frm))
        else:
            diffs.append(f"{frm}: relation {rel.get('type')} with {to} (not in Git)")
    diffs += [f"{t}: not blocked by {d}" for t, d in sorted(want_pairs - have_pairs)]
    diffs += [f"{t}: blocked by {d} (not in Git)" for t, d in sorted(have_pairs - want_pairs)]
    src = manifest["source"]
    if by_project != src["by_project"]:
        diffs.append(f"counts by project {by_project} (expected {src['by_project']})")
    if by_status != src["by_status"]:
        diffs.append(f"counts by status {by_status} (expected {src['by_status']})")
    export = src.get("export")
    if export:
        acc = export["accounted"]
        items = acc["items_migrated"] + acc["items_noted"] + acc["items_excluded"] + acc["items_skipped"]
        if items != export["items"] or acc["items_undecided"]:
            diffs.append(f"export: {export['items']} item(s), {items} accounted for ({acc})")
        comments = acc["comments_migrated"] + acc["comments_noted"] + acc["comments_excluded"]
        if comments != export["comments"]:
            diffs.append(f"export: {export['comments']} comment(s), {comments} accounted for")
        if comments_found != acc["comments_migrated"]:
            diffs.append(f"export: {acc['comments_migrated']} comment(s) to import, {comments_found} in OpenProject")
        print(f"verify: export {export['items']} item(s), {export['comments']} comment(s): {acc['items_migrated']} items "
              f"and {comments_found} comments imported, {acc['items_noted']} item(s) kept as notes, "
              f"{acc['items_excluded']} excluded, {acc['items_skipped']} retired copies skipped", file=out)
    skipped_relations = (src.get("relation_accounting") or {}).get("skipped") or 0
    if skipped_relations:
        print(f"verify: {skipped_relations} relation(s) skipped by decision (absent, a note on both work packages)", file=out)
    print(f"verify: {len(dest.work_packages)} work package(s), {len(expected)} expected; by project {by_project}", file=out)
    for line in diffs:
        print(f"DIFF       {line}", file=out)
    print("verify: equal" if not diffs else f"verify: {len(diffs)} difference(s)", file=out)
    return 0 if not diffs else EXIT_DIFFERENCES


# -- main ----------------------------------------------------------------------------------------------------------
def report_lines(manifest: dict, lines: list[dict], out):
    """The blocking lines in their readable form (names and titles: the terminal only, never a committed file)."""
    for entry in lines:
        state = f"decided: {entry['decided']['choose']}" if entry["decided"] else "UNDECIDED"
        print(f"{entry['kind']:<11} {entry.get('_display') or entry['text']} [{state}]", file=out)
    for problem in manifest["problems"]:
        print(f"PROBLEM    {problem}", file=out)
    for entry in manifest["unused_decisions"]:
        print(f"UNUSED     decision {entry.get('subject')} / {entry.get('field')}: matches no line (a value changed?)", file=out)


def decisions_todo(undecided: list[dict]) -> str:
    """Entries ready to complete: the values exactly as the plan compares them."""
    import yaml

    rows = [{"subject": e["subject"], "field": e["field"], "plane": e["plane"], "git": e["git"],
             "choose": " | ".join(e["choices"]), "reason": "", "date": "", "by": ""} for e in undecided]
    return ("# Undecided lines of the last plan (scripts/openproject-migrate.py). Complete choose, reason, date and by,\n"
            "# then copy the entries into services/openproject/migration-decisions.yaml and plan again.\n"
            + yaml.safe_dump(rows, sort_keys=False, allow_unicode=True, width=120))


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
    by_task, lines, skipped = cross_check(records, export, config,
                                          description_checker(root) if export is not None else None,  # once a plan
                                          attachments_given=bool(args.attachments))
    decisions, problems = load_decisions(decisions_path, {r["id"] for r in records})
    unused = decide(lines, decisions)
    skip_lines, unused_skips = apply_skips(records, decisions)
    cycles, relation_info, relation_counts = relation_lines(records)
    relation_counts["skipped"] = sum(len(r.get("skipped_relations") or []) for r in records)
    lines += cycles + skip_lines
    unused += unused_skips
    problems += credential_problems(records, by_task, lines)
    count = sum(len(v) for v in attachments.values())
    counted = decisions["attachments"]
    if export is not None and counted is None:
        problems.append("migration-decisions.yaml: attachments is required: the number of attachments in Plane, counted "
                        "at the final export, with that export's SHA-256, who counted and when")
    elif export is not None and counted["export_sha256"] != export["_sha256"]:
        problems.append(f"migration-decisions.yaml: the attachments were counted with export {counted['export_sha256'][:12]}…, "
                        f"this plan uses {export['_sha256'][:12]}…: count again for this export")
    elif export is not None and counted["count"] != count:
        problems.append(f"the attachments manifest holds {count} file(s), Plane held {counted['count']} "
                        f"(counted by {counted['counted_by']} on {counted['counted_on']})")
    sync = None
    if args.plane_sync_report:
        sync, sync_problems = load_sync_report(args.plane_sync_report, commit, export)
        problems += sync_problems
    inputs = {"commit": commit, "export_sha256": export["_sha256"] if export else None,
              "plane_sync_report_sha256": (sync or {}).get("sha256"),
              "decisions_sha256": sha256_file(decisions_path) if decisions_path.exists() else None,
              "attachments_sha256": sha256_file(Path(args.attachments)) if args.attachments else None}
    manifest = manifest_of(records, by_task, lines, skipped, unused, problems, attachments, config, commit, export,
                           args.prefix, inputs)
    kept = manifest["source"]["relations"]
    relation_counts["kept"] = kept
    if relation_counts["raw"] - relation_counts["duplicate"] - relation_counts["self"] - relation_counts["unknown"] \
            - relation_counts["skipped"] != kept:   # pragma: no cover (the accounting is closed by construction)
        problems.append(f"relations: the accounting does not close ({relation_counts})")
    manifest["source"]["relation_accounting"] = relation_counts
    manifest["relation_notes"] = relation_info
    manifest["plane_sync"] = (sync or {}).get("statement") or "not required (scratch run)"
    return records, by_task, attachments, manifest, lines, export


def main(argv=None, *, client: op.Client | None = None, root: Path = ROOT, local: Path = LOCAL,  # noqa: C901
         git_copy: Path | None = GIT_COPY, commit: str | None = None, decisions: Path | None = None, out=sys.stdout) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", nargs="?", choices=("plan", "apply", "verify"), default="plan")
    parser.add_argument("--export", type=Path, help="the final plane-export-*.json (required)")
    parser.add_argument("--no-plane-export", action="store_true", help="a scratch run without an export (--prefix only)")
    parser.add_argument("--attachments", type=Path, help="an attachments manifest (homelab-iac-plane-attachments/1)")
    parser.add_argument("--prefix", help="a scratch hierarchy made by openproject-structure.py --prefix")
    parser.add_argument("--limit", type=int, help="stop after N creations (a checkpoint)")
    parser.add_argument("--decisions", type=Path, help="a decisions file of a scratch run (--prefix only)")
    parser.add_argument("--plane-sync-report", type=Path,
                        help="plane-sync's dry-run report, showing no drift (make plane-sync-plan; required, scratch "
                             "runs excepted)")
    args = parser.parse_args(argv)
    args.root = root
    decisions_path = args.decisions or decisions or DECISIONS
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
        if args.decisions and not args.prefix:
            raise Refused("--decisions is for a scratch hierarchy only (--prefix): the real run uses the committed "
                          "services/openproject/migration-decisions.yaml")
        if not args.prefix and not args.plane_sync_report:
            raise Refused("--plane-sync-report is required: the report of make plane-sync-plan "
                          "(.local/plane-sync/report.json), run at this commit and showing no drift; the migration "
                          "trusts plane-sync for the sync-owned labels and the moved copies")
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
        records, by_task, attachments, manifest, lines, export = build(args, root, config, commit, decisions_path)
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
                  f"{src['without_program']} older), {src['relations']} blocked-by relation(s) "
                  f"({src['relations_raw']} depends_on entries in Git), "
                  f"{src['export']['comments'] if src['export'] else 0} comment(s), {src['attachments']} attachment(s)", file=out)
            for project, n in src["by_project"].items():
                print(f"project    {project}: {n}", file=out)
            for status, n in src["by_status"].items():
                print(f"status     {status}: {n}", file=out)
            acc = manifest["source"]["relation_accounting"]
            print(f"relations  {acc['raw']} depends_on entries in Git - {acc['duplicate']} duplicate - {acc['self']} "
                  f"self-reference - {acc['unknown']} unknown id - {acc['skipped']} skipped by decision = {acc['kept']} "
                  "kept", file=out)
            for note in manifest["relation_notes"]:
                print(f"relation   {note}", file=out)
            for note in manifest["skipped"]:
                print(f"skipped    {note}", file=out)
            report_lines(manifest, lines, out)
            undecided = [e for e in lines if not e["decided"]]
            if undecided:
                todo = scope / "decisions-todo.yaml"
                write_atomic(todo, decisions_todo(undecided))
                print(f"plan: {len(undecided)} undecided line(s): entries to complete in {todo.name} "
                      f"(copy them into services/openproject/migration-decisions.yaml)", file=out)
            if client is not None or os.environ.get(op.MIGRATION_TOKEN_ENV):
                dest = Destination(client or op.from_environment(op.MIGRATION_TOKEN_ENV), config)
                todo = [r["id"] for r in records if r["id"] not in dest.work_packages]
                print(f"plan: {len(todo)} to create, {len(records) - len(todo)} already in OpenProject", file=out)
            print(f"plan: manifest {manifest_path.relative_to(root) if manifest_path.is_relative_to(root) else manifest_path}"
                  f" sha256 {hashlib.sha256(text.encode()).hexdigest()[:16]}; {len(undecided)} undecided, "
                  f"{len(manifest['problems'])} problem(s)", file=out)
            return 0
        undecided = [e for e in lines if not e["decided"]]
        if undecided or manifest["problems"]:
            report_lines(manifest, lines, out)
            print(f"refused: {len(undecided)} undecided line(s) and {len(manifest['problems'])} problem(s); "
                  "record each decision in services/openproject/migration-decisions.yaml (guide \"Decisions\"), "
                  "plan again and review", file=out)
            return 1
        mapping = Mapping(scope / "mapping.json", None if args.prefix else git_copy)
        return apply(client or op.from_environment(op.MIGRATION_TOKEN_ENV), config, records, by_task, attachments, mapping,
                     args, out, lines, export)
    except (op.OpenProjectError, op.NoToken, oc.MappingError, Refused) as error:
        print(f"error: {error}", file=out)
        return 1
    except (OSError, ValueError, KeyError) as error:
        print(f"error: {type(error).__name__}: {str(error).splitlines()[0][:200] if str(error) else ''}", file=out)
        return 1


if __name__ == "__main__":
    sys.exit(main())
