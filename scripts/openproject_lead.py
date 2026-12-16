#!/usr/bin/env python3
"""The lead's OpenProject helper: the lead's one-off writes and reads, as the lead's service account.

  openproject_lead.py new <project> <status> <priority> <subject> <desc file> [--parent N] [--blocked-by N ...]
                      [--assignee ID] [--label NAME] [--notify]
  openproject_lead.py note <wp> <file> [--notify]     a free comment from a file
  openproject_lead.py status <wp> <status>            the work package's form is asked first
  openproject_lead.py state <wp> [n]                  state and the last n comments (3)
  openproject_lead.py desc <wp> [chars]               subject and the description's first chars (1500)
  openproject_lead.py setdesc <wp> <file>             replace the description
  openproject_lead.py last <wp>                       the last comment (nothing, exit 0, when there is none)
  openproject_lead.py operator                        the operator's open work packages

The token is OPENPROJECT_LEAD_TOKEN, from the environment only (never printed); OPENPROJECT_URL names the instance:
  doku-secrets ... run /openproject-lead -- env OPENPROJECT_URL=... .venv/bin/python scripts/openproject_lead.py <command> ...
`new` and `status` accept only the statuses declared in services/openproject/structure.yaml (OpenProject's seeded
`New` and `In progress` have no way out in the DokuLab workflow). Comments are written without notifying anyone
unless --notify. Every failure is one line `openproject_lead: ...` and exit 1; no response body is printed.
Offline test: tests/openproject-lead.py.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import openproject_api as op
import openproject_config as oc

LEAD_TOKEN = oc.TOKEN_ENVS["lead"]
_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


class Refused(Exception):
    """A one-line refusal of this tool (not of OpenProject)."""


def clean(text, limit: int | None = None) -> str:
    """Text from the instance, without control characters (an escape sequence must not reach the terminal)."""
    text = _CONTROL.sub("?", str(text or ""))
    return text if limit is None else text[:limit]


def one(client: op.Client, kind: str, name: str, key: str = "name") -> dict:
    found = [e for e in client.collection(kind) if e.get(key) == name]
    if len(found) != 1:
        raise Refused(f"{kind} {name!r}: {len(found)} found")
    return {"href": f"{op.API}/{kind}/{found[0]['id']}"}


def status_link(client: op.Client, name: str, statuses: list[str]) -> dict:
    if name not in statuses:
        raise Refused(f"status {name!r} is outside the DokuLab workflow: a work package created in it can never change "
                      f"status. Use one of {statuses}")
    return one(client, "statuses", name)


def comments(client: op.Client, wp) -> list[dict]:
    return [a for a in client.collection(f"work_packages/{wp}/activities") if (a.get("comment") or {}).get("raw")]


def read(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as error:
        raise Refused(f"{path}: cannot be read ({type(error).__name__})") from None


def notify_params(notify: bool) -> dict | None:
    return None if notify else {"notify": "false"}


def title(link: dict | None) -> str:
    return clean((link or {}).get("title"))


def new(c: op.Client, a, out, statuses: list[str]) -> None:
    status = status_link(c, a.status, statuses)   # before anything is read or written
    text = read(a.desc)
    dup = [w for w in c.collection("work_packages", [{"subject": {"operator": "~", "values": [a.subject[:50]]}}])
           if w.get("subject") == a.subject]
    if dup:
        raise Refused(f"exists: #{dup[0]['id']}")
    links = {"project": one(c, "projects", a.project, "identifier"), "type": one(c, "types", "Task"), "status": status,
             "priority": one(c, "priorities", a.priority)}
    if a.parent:
        links["parent"] = {"href": f"{op.API}/work_packages/{a.parent}"}
    if a.assignee:
        links["assignee"] = {"href": f"{op.API}/users/{a.assignee}"}
    if a.label:
        links["labels"] = [one(c, "labels", a.label)]
    w = c.post("work_packages", {"subject": a.subject, "description": {"format": "markdown", "raw": text}, "_links": links},
               notify_params(a.notify))
    print(f"created #{w['id']} [{title(w['_links']['status'])}] {clean(w['subject'], 90)}", file=out)
    for blocker in a.blocked_by:
        c.post(f"work_packages/{w['id']}/relations",
               {"type": "blocked", "_links": {"to": {"href": f"{op.API}/work_packages/{blocker}"}}})
        print(f"  blocked by #{blocker}", file=out)


def note(c: op.Client, a, out) -> None:
    r = c.post(f"work_packages/{a.wp}/activities", {"comment": {"raw": read(a.file)}}, notify_params(a.notify))
    print(f"#{a.wp}: comment {r['id']}", file=out)


def allowed_statuses(form_answer: dict) -> list[str]:
    schema = (form_answer.get("_embedded") or {}).get("schema") or {}
    values = ((schema.get("status") or {}).get("_embedded") or {}).get("allowedValues") or []
    return [clean(v.get("name")) for v in values if isinstance(v, dict) and v.get("name")]


def change_status(c: op.Client, a, out, statuses: list[str]) -> None:
    link = status_link(c, a.status, statuses)
    w = c.get(f"work_packages/{a.wp}")
    old = title(w["_links"]["status"])
    payload = {"lockVersion": w["lockVersion"], "_links": {"status": link}}
    answer = c.post(f"work_packages/{a.wp}/form", payload) or {}
    if "status" in ((answer.get("_embedded") or {}).get("validationErrors") or {}):
        allowed = allowed_statuses(answer)
        raise Refused(f"#{a.wp}: {old} -> {a.status} is refused; allowed from {old}: "
                      f"{', '.join(allowed) if allowed else '(none listed)'}")
    w = c.request("PATCH", f"work_packages/{a.wp}", payload, {"notify": "false"})
    print(f"#{a.wp}: {old} -> {title(w['_links']['status'])}", file=out)


def state(c: op.Client, a, out) -> None:
    w = c.get(f"work_packages/{a.wp}")
    links = w["_links"]
    print(f"#{a.wp} [{title(links['status'])}] {title(links['project'])} | assignee {title(links.get('assignee')) or None} "
          f"| {clean(w['subject'], 90)}", file=out)
    for x in (comments(c, a.wp)[-a.n:] if a.n > 0 else []):
        user = op.href_id(x["_links"].get("user")) or "?"
        print(f" - {x['id']} user {user} {clean(x.get('createdAt'), 16)} | {clean(x['comment']['raw'], 700)!r}", file=out)


def desc(c: op.Client, a, out) -> None:
    w = c.get(f"work_packages/{a.wp}")
    print(clean(w["subject"]), file=out)
    print(clean((w.get("description") or {}).get("raw", ""), max(a.chars, 0)), file=out)


def setdesc(c: op.Client, a, out) -> None:
    text = read(a.file)
    c.update(f"work_packages/{a.wp}", {"description": {"format": "markdown", "raw": text}}, {"notify": "false"})
    print(f"#{a.wp}: description replaced", file=out)


def last(c: op.Client, a, out) -> None:
    found = comments(c, a.wp)
    if found:
        print(clean(found[-1]["comment"]["raw"]), file=out)


def operator(c: op.Client, a, out, ids: list[int]) -> None:
    for w in c.collection("work_packages", [{"assignee": {"operator": "=", "values": [str(i) for i in ids]}},
                                            {"status": {"operator": "o", "values": []}}]):
        raw = (w.get("description") or {}).get("raw", "")
        print(f"#{w['id']} [{title(w['_links']['status'])}] {clean(w['subject'], 110)} | updated "
              f"{clean(w.get('updatedAt'), 10)} | {len(raw)} chars", file=out)


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="openproject_lead.py", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new")
    for arg in ("project", "status", "priority", "subject", "desc"):
        n.add_argument(arg)
    n.add_argument("--parent", type=int)
    n.add_argument("--blocked-by", type=int, nargs="*", default=[])
    n.add_argument("--assignee", type=int)
    n.add_argument("--label")
    n.add_argument("--notify", action="store_true")
    t = sub.add_parser("note")
    t.add_argument("wp", type=int)
    t.add_argument("file")
    t.add_argument("--notify", action="store_true")
    s = sub.add_parser("status")
    s.add_argument("wp", type=int)
    s.add_argument("status")
    st = sub.add_parser("state")
    st.add_argument("wp", type=int)
    st.add_argument("n", nargs="?", type=int, default=3)
    d = sub.add_parser("desc")
    d.add_argument("wp", type=int)
    d.add_argument("chars", nargs="?", type=int, default=1500)
    sd = sub.add_parser("setdesc")
    sd.add_argument("wp", type=int)
    sd.add_argument("file")
    la = sub.add_parser("last")
    la.add_argument("wp", type=int)
    sub.add_parser("operator")
    return p


def main(argv: list[str] | None = None, client: op.Client | None = None, out=None, config: dict | None = None) -> int:
    out = out or sys.stdout
    a = parser().parse_args(argv)
    try:
        config = config or oc.load()
        c = client or oc.client(LEAD_TOKEN)
        statuses = [s["name"] for s in config["statuses"]]
        if a.cmd == "new":
            new(c, a, out, statuses)
        elif a.cmd == "status":
            change_status(c, a, out, statuses)
        elif a.cmd == "operator":
            operator(c, a, out, list(config["operator_user_ids"]))
        else:
            {"note": note, "state": state, "desc": desc, "setdesc": setdesc, "last": last}[a.cmd](c, a, out)
    except (Refused, op.OpenProjectError, op.NoToken, oc.ConfigError) as error:   # their text never holds a token or a body
        print(f"openproject_lead: {clean(error)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
