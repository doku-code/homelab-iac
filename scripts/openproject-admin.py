#!/usr/bin/env python3
"""The OpenProject administration checklist as a tool (TASK-094, docs/guides/openproject-structure.md "Administration").

What `make openproject-structure-checklist` asks a person to click in OpenProject 18.0.1 is done here through the web
interface as a browser does it (scripts/openproject_web.py): sign in as the instance administrator with
OPENPROJECT_ADMIN_PASSWORD, read each page's form and CSRF token, submit the fields the 18.0.1 templates submit.
API v3 is used where it offers the operation (reading, boards, memberships, project deletion), with the same session.
Every page and field relied on: docs/reference/external/openproject-18-admin-forms.md.

  plan          reads only: sign-in, version guard, every form the apply would submit ("form check"); one line per
                object; exit 0 nothing to do, 2 changes, 1 a problem or a DIFFERENT object
  apply         creates what is missing in order (statuses, types, roles, custom fields and forms, workflows, the
                administrator's API token, then per project: types, the administrator's membership, the accounts'
                passwords and tokens, boards); reads back after every write and stops at the first object not as sent
  demo-plan     the seeded demonstration projects (demo-project, your-scrum-project): what demo-apply would delete
  demo-apply    deletes those two, by exact identifier, once every DokuLab project of structure.yaml exists
  scratch-archive-plan   (--prefix required) the scratch hierarchy's projects: what scratch-archive-apply would archive
  scratch-archive-apply  archives them (API v3 `active: false`), subprojects before their parent; reversible
                (Administration -> Projects, filter Active off, Unarchive); deletes nothing (TASK-097)
  probe-token   (internal, run under `scripts/secrets.py run <path>`) exit 10 when the token in the named variable
                answers users/me as the named login, 11 when the variable is unset, 12 otherwise; prints nothing

structure.yaml is the only source of statuses, types, roles, permissions, transitions, custom fields, boards and
accounts. Nothing is archived but the scratch hierarchy's projects (scratch-archive-apply). Nothing is deleted or renamed but the two demonstration projects and the administrator's own membership in a
DokuLab project (checklist H3). A DokuLab object that exists with other settings is a DIFFERENT line; `--correct
<class>` corrects that class (see CORRECTABLE). Secrets (the password, session cookies, CSRF tokens, generated
passwords, API tokens) are never printed, written to a file or part of an error.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import string
import subprocess
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import openproject_config as oc  # noqa: E402
import openproject_web as web  # noqa: E402

ROOT = oc.ROOT
VERSION = "18.0.1"
PASSWORD_ENV = "OPENPROJECT_ADMIN_PASSWORD"
LOGIN_ENV = "OPENPROJECT_ADMIN_LOGIN"   # the administrator's login, "admin" unless set
URL_ENV = "OPENPROJECT_URL"
TOKEN_NAME = "homelab-iac"            # the name of every API token this tool mints (and the only ones it revokes)
DEMO_PROJECTS = ("demo-project", "your-scrum-project")
# The approvals, checked by the tool itself as scripts/garage-buckets.py and scripts/pbs-proxmox.py do (the Make
# targets check them too and pass them through the store's run).
APPROVALS = {"apply": "OPENPROJECT_ADMIN_APPROVED", "demo-apply": "OPENPROJECT_DEMO_REMOVAL_APPROVED",
             "scratch-archive-apply": "OPENPROJECT_SCRATCH_ARCHIVE_APPROVED"}
# Where each account's API token lives (the guide's table; the tools that read them: openproject_api.py).
ADMIN_TOKEN = ("/openproject", "OPENPROJECT_ADMIN_TOKEN")
ACCOUNT_TOKENS = {
    "lead": ("/openproject-lead", "OPENPROJECT_LEAD_TOKEN"),
    "worker": ("/openproject-checks", "OPENPROJECT_WORKER_TOKEN"),
    "reader": ("/openproject-checks", "OPENPROJECT_READER_TOKEN"),
    "migration": ("/openproject-migration", "OPENPROJECT_MIGRATION_TOKEN"),
}
# DIFFERENT classes and what correcting does (the guide repeats this table).
CORRECTABLE = {
    "statuses": "sets the category, 'excluded from totals' and 'read-only' of a DokuLab status (safe: the status is "
                "DokuLab's; work packages keep their status, totals and closed/open follow the new category)",
    "roles": "sets a DokuLab role's permissions to exactly the file's (safe: only DokuLab accounts hold these roles)",
    "custom-fields": "sets a DokuLab field's format-independent settings (name kept): maximum length, regular "
                     "expression, searchable, required (not always safe: existing values that break a new rule stay "
                     "until their work package is next saved, which then fails)",
    "forms": "moves a DokuLab field into the Details group of a form configuration (safe: presentation only)",
    "workflows": "replaces a DokuLab role's transitions in a workflow with the file's (safe: other roles' "
                 "transitions are untouched; a work package keeps its status)",
    "boards": "sets the columns of a project's board (boards.name) to the file's (safe: a column is a query; removed "
              "columns' queries stay, no work package changes)",
}
TABS = ("always", "author", "assignee")
# Only an absent or an invalid stored token leads to a new password and a new token; a store that cannot be read
# says nothing about the token in it.
UNREADABLE = ("{var} at {path} could not be checked (the store could not be read, or OpenProject gave no answer for "
              "the token: a 5xx, a timeout): nothing revoked, nothing minted; check the store (.local/secret-store, "
              "its login) and the instance, then run again")
MINTABLE = ("absent", "invalid", "absent-by-control")
_RNG = random.SystemRandom()   # `secrets` would be scripts/secrets.py on this path
CHARS = string.ascii_lowercase + string.ascii_uppercase + string.digits + "-_.,:;!?+*=#%"


class _Null:
    def write(self, _text):
        return 0

    def flush(self):
        pass


class Refused(RuntimeError):
    """A rule of the tool forbids going on (version, an administrator account, a missing project)."""


class Stop(RuntimeError):
    """Apply stopped: a read-back differs from what was sent, or a store write failed."""


class Held(Stop):
    """Older TOKEN_NAME tokens exist while the store's answer for the path came from the control read only."""


class Unconfirmed(Stop):
    """A token the store wrote and compared, whose confirming read then failed: stopped, never revoked."""


# -- output -------------------------------------------------------------------------------------------------------
class Report:
    def __init__(self, out):
        self.out = out
        self.changes = self.problems = self.waits = 0

    def line(self, kind: str, name: str, state: str):
        print(f"{kind:<10} {name}: {state}", file=self.out, flush=True)

    def ok(self, kind, name, state="ok"):
        self.line(kind, name, state)

    def change(self, kind, name, state):
        self.changes += 1
        self.line(kind, name, state)

    def wait(self, kind, name, reason):
        self.waits += 1
        self.line(kind, name, f"WAIT {reason}")

    def different(self, kind, name, detail, cls):
        self.problems += 1
        self.line(kind, name, f"DIFFERENT {detail} (--correct {cls})")

    def problem(self, kind, name, detail):
        self.problems += 1
        self.line(kind, name, f"PROBLEM {detail}")

    def code(self) -> int:
        return 1 if self.problems else (2 if self.changes or self.waits else 0)


# -- the secret store -----------------------------------------------------------------------------------------------
class Store:
    """The secret store through scripts/secrets.py, as scripts/garage-buckets.py writes a key: KEY=VALUE on stdin,
    nothing printed. Reading happens in a child process (`secrets.py run <path> -- … probe-token`) that answers with
    its exit code only, so a token never comes back into this process."""

    def __init__(self, base_url: str):
        self.base_url = base_url
        self.written: set[tuple[str, str]] = set()

    def probe(self, path: str, var: str, login: str) -> str:
        """'valid', 'absent', 'invalid' or 'unreadable'.

        `secrets.py run` fails alike for a path that does not exist yet and for a store that cannot be read. When the
        path's run fails, a control run of ADMIN_TOKEN's path (the one this tool was started under, so it exists)
        decides: it succeeds, so the store answers and the path has no secrets yet ('absent'); it fails too
        ('unreadable')."""
        if path == ADMIN_TOKEN[0] and (path, var) not in self.written:
            # the run already holds /openproject; after this run wrote the key, only the store has the new value
            if var not in os.environ:
                return "absent"
            state, found = web.token_state(self.base_url, os.environ[var])
            if state == "unknown":
                return "unreadable"
            return "valid" if found == login else "invalid"
        code, said = self._run(path, [str(Path(__file__).resolve()), "probe-token", var, login])
        if code in (10, 11, 12, 13):
            return {10: "valid", 11: "absent", 12: "invalid", 13: "unreadable"}[code]
        # doku_secrets EmptyPathError (and the Infisical branch): "<store>: no secrets at <path>"; a store failure
        # (StoreCommandError) says otherwise. The control read stays the fallback for other wording.
        # the exact path: /openproject must not match the message of /openproject-lead
        if re.search(rf"no secrets at {re.escape(path)}(?![A-Za-z0-9/_-])", said):
            return "absent"
        # absent by the control read only: minting may go on, revoking older tokens first may not (mint's hold)
        return "absent-by-control" if self._run(ADMIN_TOKEN[0], ["-c", ""])[0] == 0 else "unreadable"

    def _run(self, path: str, args: list[str]) -> tuple[int, str]:
        """The run's exit code and its standard error (the store's messages name stores, paths and keys only)."""
        command = [sys.executable, str(ROOT / "scripts/secrets.py"), "run", path, "--", sys.executable, *args]
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                text=True, cwd=ROOT, env={**os.environ, URL_ENV: self.base_url})
        return result.returncode, result.stderr or ""

    def put(self, path: str, var: str, value: str):
        result = subprocess.run([sys.executable, str(ROOT / "scripts/secrets.py"), "set", path], input=f"{var}={value}\n",
                                text=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, cwd=ROOT)
        self.written.add((path, var))
        if result.returncode != 0:
            raise Stop(f"{var}: the new token was not written to {path} (scripts/secrets.py exit {result.returncode}); "
                       "fix the store (.local/secret-store, the store's login), then run apply again")


def probe_token(var: str, login: str, transport=None) -> int:
    """10 answers as login; 11 unset; 12 refused (401, 403) or answers as another account; 13 no answer (a 5xx, a
    timeout, …): that says nothing about the token, so it is neither revoked nor replaced."""
    token = os.environ.get(var)
    if not token:
        return 11
    state, found = web.token_state(os.environ.get(URL_ENV, ""), token, transport=transport)
    if state == "unknown":
        return 13
    return 10 if found == login else 12


# -- reading helpers ----------------------------------------------------------------------------------------------
def elements(answer) -> list[dict]:
    return ((answer or {}).get("_embedded") or {}).get("elements") or []


def collection(s: web.Session, step: str, path: str, filters: list | None = None) -> list[dict]:
    """Every element, page by page, or Stop: the answer's `total` must be stated and met exactly (a server that caps
    the page size, an empty page while elements remain, a total that moves or more elements than it are refused, so
    nothing decides on a partial list)."""
    out, offset, first = [], 1, None
    while True:
        params = {"pageSize": "200", "offset": str(offset)}
        if filters is not None:
            params["filters"] = json.dumps(filters, separators=(",", ":"))
        answer = s.api(step, "GET", f"{path}?{urllib.parse.urlencode(params)}") or {}
        page = elements(answer)
        out += page
        total = answer.get("total")
        if not isinstance(total, int) or isinstance(total, bool):
            raise Stop(f"{step}: GET {path}: the answer states no total; a partial list is not used")
        first = total if first is None else first
        if total != first:
            raise Stop(f"{step}: GET {path}: the total changed from {first} to {total} while reading; run again")
        if len(out) >= total or not page:
            if len(out) != total:
                raise Stop(f"{step}: GET {path}: read {len(out)} of {total} element(s); a partial list is not used")
            return out
        offset += 1


def checked_matrix(page: web.Page, step: str = "workflow: matrix", path: str = "",
                   tab: str | None = None) -> set[tuple[str, str]]:
    """The checked boxes of a workflow matrix. 18.0.1 matrix_table_component.html.erb:170-176 renders
    `Primer::Alpha::CheckBox.new(scheme: :array, name: "status[old][new]", value: tab)`: the name is
    `status[old][new][]`, the value the tab (seen live, run 3). A box named otherwise or carrying another value is a
    form PROBLEM, as is a disabled one: the boxes are disabled only when the whole matrix is read-only (line 176,
    matrix_context.rb:73: a variant's tab or the wizard), never on the standalone /workflows/:id/matrix."""
    found = set()
    for attrs in page.with_attr("name", r"^status\[\d+\]\[\d+\]"):
        m = re.fullmatch(r"status\[(\d+)\]\[(\d+)\]\[\]", attrs["name"])
        if m is None or (tab is not None and attrs.get("value") != tab):
            raise web.FormMismatch(step, "GET", path, None, detail=f"a matrix box is {attrs['name']!r} with value "
                                   f"{attrs.get('value', '')[:20]!r}, not status[<old>][<new>][] = {tab}")
        if "disabled" in attrs:
            raise web.FormMismatch(step, "GET", path, None,
                                   detail="the matrix boxes are rendered disabled (a read-only matrix)")
        if "checked" in attrs:
            found.add((m.group(1), m.group(2)))
    return found


def form_lists(page: web.Page) -> dict[str, dict]:
    """The form configuration editor (18.0.1 group_component.rb, inactive_attributes_list_component.rb,
    attribute_item_data.rb), read in document order: {attribute key: {item, list, group, group_id}} and the groups
    {group key: {id, last item}}. A list starts at an element with data-sortable-lists--list-type-value; its items
    follow it."""
    attrs, groups = {}, {}
    current = {"list": None, "group": None, "group_id": None}
    group_key = None
    for _, a in page.elements:
        if "data-group-key" in a:
            group_key = a["data-group-key"]
        kind = a.get("data-sortable-lists--list-type-value")
        if kind == "attribute":
            gid = a.get("data-sortable-lists--list-id-value")
            current = {"list": "attribute", "group": group_key, "group_id": gid}
            groups.setdefault(group_key, {"id": gid, "last": ""})
        elif kind == "inactive_attribute":
            current = {"list": "inactive", "group": None, "group_id": None}
        key = a.get("data-attr-key")
        if key and a.get("data-sortable-lists--item-id-value"):
            item = a["data-sortable-lists--item-id-value"]
            attrs[key] = {"item": item, **current}
            if current["list"] == "attribute" and current["group"] in groups:
                groups[current["group"]]["last"] = item
    return {"attributes": attrs, "groups": groups}


def token_rows(page: web.Page) -> list[tuple[str, str | None]]:
    """(token id, its name) of each API token on /my/access_tokens. 18.0.1 my/access_token/api/table_component.rb
    makes token_name the main column, which op_primer/border_box_row_component.html.erb renders first in the row as
    the cell with role="rowheader"; the revoke path follows in the row's action cell. The name is that cell's text
    (None when the row has no such cell), compared exactly, never searched for in the row."""
    import html as html_lib
    import re

    out, name = [], None
    pattern = r'<div\b[^>]*\brole="rowheader"[^>]*>(.*?)</div>|/my/access_tokens/(\d+)/revoke_api_key'
    for match in re.finditer(pattern, page.html, re.S):
        if match.group(2) is None:
            name = " ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", match.group(1))).split())
            continue
        out.append((match.group(2), name))
        name = None
    return out


def random_password() -> str:
    """40 characters with every class the password rules can ask for (18.0.1 default: lowercase, uppercase, numeric,
    special; minimum length 10)."""
    while True:
        value = "".join(_RNG.choice(CHARS) for _ in range(40))
        if (any(c.islower() for c in value) and any(c.isupper() for c in value) and any(c.isdigit() for c in value)
                and any(not c.isalnum() for c in value)):
            return value


# -- the run ------------------------------------------------------------------------------------------------------
class Admin:
    def __init__(self, session: web.Session, config: dict, report: Report, *, apply: bool, correct: set[str],
                 store, login: str, password: str, session_factory=None):
        self.s, self.config, self.r = session, config, report
        self.apply, self.correct, self.store = apply, correct, store
        self.login, self._password = login, password
        self.new_session = session_factory
        self.ids: dict[str, dict[str, str]] = {"statuses": {}, "types": {}, "roles": {}, "fields": {}}
        self.mismatches: list[str] = []   # the form check: every form that differs from 18.0.1, read without writing
        self.admin_id: str | None = None

    def __repr__(self):
        return "Admin(…)"

    # sign-in, version --------------------------------------------------------------------------------------------
    def sign_in(self, s: web.Session, login: str, password: str, step: str) -> dict:
        page = s.get(f"{step}: login page", "/login")
        form = page.form(f"{step}: login page", "/login", "POST")
        form.require(f"{step}: login form", "/login", ["username", "password"], known=["back_url", "autologin"])
        page = s.submit(f"{step}: sign in", form, [("username", login), ("password", password)], secret=True)
        if page.path.startswith("/account/consent"):
            consent = page.form(f"{step}: consent", "/account/confirm_consent", "POST")
            consent.require(f"{step}: consent form", "/account/confirm_consent", ["consent_check"])
            page = s.submit(f"{step}: consent", consent, [("consent_check", "1")])
        if any(f.name in ("new_password", "password_confirmation") for form_ in page.forms for f in form_.fields):
            raise Refused(f"{step}: OpenProject asks {login} for a new password (forced password change); the tool "
                          "does not answer it")
        if page.path.startswith(("/two_factor_authentication", "/login/")) or page.path == "/login":
            raise web.WebError(f"{step}: sign in", "POST", "/login", page.status, page.messages([password]),
                               detail="still on the login page (wrong password, locked, or a second factor)")
        me = s.api(f"{step}: who am I", "GET", "users/me") or {}
        if me.get("login") != login:
            raise Refused(f"{step}: the session answers as {me.get('login') or 'anonymous'}, not {login}")
        s.user = login
        return me

    def start(self):
        me = self.sign_in(self.s, self.login, self._password, "administrator")
        if not me.get("admin"):
            raise Refused(f"{self.login} is not an administrator")
        self.admin_id = str(me.get("id"))
        root = self.s.api("version", "GET", "/api/v3") or {}
        version = root.get("coreVersion")
        if version != VERSION:
            raise Refused(f"OpenProject {version or '(version not shown)'}: this tool knows the forms of {VERSION} only")
        self.r.ok("instance", self.s.base, f"OpenProject {version}, signed in as {self.login}")

    # B: statuses -------------------------------------------------------------------------------------------------
    STATUS_FIELDS = ["status[name]", "status[category]", "status[is_default]", "status[is_readonly]",
                     "status[excluded_from_totals]", "status[default_done_ratio]"]
    STATUS_KNOWN = ["status[color_id]"]

    def status_state(self, sid: str) -> tuple[web.Form, dict]:
        """The state as the edit page shows it. 18.0.1 app/forms/statuses/form.rb renders `is_default` disabled on the
        status that is the default (lines 74, 126-128: it cannot be unmarked on its own form) and `is_readonly`
        disabled without the Enterprise feature or on the default status (lines 85, 130-135); both carry state, so
        they are read as shown. Any other control rendered disabled is a form PROBLEM."""
        path = f"/statuses/{sid}/edit"
        page = self.s.get("status: edit page", path)
        form = page.form("status: edit page", f"/statuses/{sid}")
        form.require("status: edit form", f"/statuses/{sid}", self.STATUS_FIELDS, self.STATUS_KNOWN)
        shown = lambda name, locked=False: form.shown("status: edit form", path, name, allow_disabled=locked)  # noqa: E731
        return form, {"name": shown("status[name]"), "category": shown("status[category]"),
                      "default": shown("status[is_default]", True) == "1",
                      "excluded": shown("status[excluded_from_totals]") == "1",
                      "readonly": shown("status[is_readonly]", True) == "1"}

    def status_values(self, spec: dict, default: bool, form: web.Form) -> list[tuple[str, str]]:
        """What a browser sends: nothing for a control the form disables (the default status's own `is_default`
        stays as it is; `is_readonly` without the Enterprise feature)."""
        values = [("status[name]", spec["name"]), ("status[category]", spec["category"]),
                  ("status[is_default]", "1" if default else "0"), ("status[is_readonly]", "0"),
                  ("status[excluded_from_totals]", "1" if spec.get("excluded_from_totals") else "0")]
        return [(n, v) for n, v in values if not form.disabled(n)]

    def statuses(self):
        found = {str(e.get("name")): str(e["id"]) for e in collection(self.s, "statuses", "statuses")}
        page = self.s.get("status: new page", "/statuses/new")
        new = page.form("status: new page", "/statuses", "POST")
        new.require("status: new form", "/statuses", self.STATUS_FIELDS, self.STATUS_KNOWN)
        offered = {f.value for f in new.fields if f.name == "status[category]"}
        for spec in self.config["statuses"]:
            if spec["category"] not in offered:
                raise web.FormMismatch("status: new form", "GET", "/statuses/new", None,
                                       detail=f"no category {spec['category']!r} (offered: {', '.join(sorted(offered))})")
        for spec in self.config["statuses"]:
            name, want_default = spec["name"], bool(spec.get("default"))
            if name not in found:
                self.r.change("status", name, "create" + (" (default)" if want_default else ""))
                if self.apply:
                    page = self.s.get("status: new page", "/statuses/new")
                    form = page.form("status: new page", "/statuses", "POST")
                    form.require("status: new form", "/statuses", self.STATUS_FIELDS, self.STATUS_KNOWN)
                    self.s.submit(f"status {name}: create", form, self.status_values(spec, want_default, form),
                                  as_offered=True)
                    found = {str(e.get("name")): str(e["id"]) for e in collection(self.s, "statuses", "statuses")}
                    if name not in found:
                        raise Stop(f"status {name}: created, but the status list does not show it")
                    self.check_status(found[name], spec, want_default)
                    self.r.ok("status", name, "created (read back)")
                continue
            form, state = self.status_state(found[name])
            wrong = []
            if state["category"] != spec["category"]:
                wrong.append(f"category {state['category']} (wanted {spec['category']})")
            if state["excluded"] != bool(spec.get("excluded_from_totals")):
                wrong.append(f"excluded from totals {state['excluded']}")
            if state["readonly"]:
                wrong.append("read-only")
            if state["default"] and not want_default:
                # 18.0.1 disables the default status's own box: it is unmarked only by marking another one
                default = next((s["name"] for s in self.config["statuses"] if s.get("default")), None)
                self.r.ok("status", name, f"is the default; it cannot be unmarked on its own form (18.0.1): "
                          + (f"marking {default} as the default unmarks it" if default else "mark another status as "
                             "the default by hand"))
                if not wrong:
                    continue
            if wrong and "statuses" not in self.correct:
                self.r.different("status", name, ", ".join(wrong), "statuses")
            elif wrong and state["readonly"] and form.disabled("status[is_readonly]"):
                self.r.problem("status", name, "read-only, and its form disables the read-only box: unmark it by hand")
            elif wrong or (want_default and not state["default"]):
                what = ("correct " + ", ".join(wrong)) if wrong else "make it the default (unmarks the seeded one)"
                self.r.change("status", name, what)
                if self.apply:
                    self.s.submit(f"status {name}: update", form,
                                  self.status_values(spec, want_default or state["default"], form), as_offered=True)
                    self.check_status(found[name], spec, want_default or state["default"])
                    self.r.ok("status", name, "updated (read back)")
            else:
                self.r.ok("status", name)
        self.ids["statuses"] = found

    def check_status(self, sid, spec, default):
        _, state = self.status_state(sid)
        want = {"name": spec["name"], "category": spec["category"], "default": default,
                "excluded": bool(spec.get("excluded_from_totals")), "readonly": False}
        diff = [k for k in want if state[k] != want[k]]
        if diff:
            raise Stop(f"status {spec['name']}: read back differs in {', '.join(diff)}")

    # C: types ----------------------------------------------------------------------------------------------------
    # 18.0.1 creation_wizard_controller#new: without `step` it renders the first step, `start` (no form); the details
    # form is `?step=details` (Wizard::Steps::FIRST_EDITABLE). Its POST creates the type (create_type) and redirects
    # to the next step; the remaining steps (defaults, form configuration, workflows, …) are optional.
    WIZARD = "/types/creation_wizard/new?step=details"
    TYPE_FIELDS = ["type[name]", "type[allow_project_variants]"]
    TYPE_KNOWN = ["type[description]", "type[color_id]", "type[is_milestone]", "type[is_in_roadmap]"]

    def type_form(self) -> web.Form:
        page = self.s.get("type: creation wizard", self.WIZARD)
        form = page.form("type: creation wizard", "/types/creation_wizard", "POST")
        form.require("type: creation form", self.WIZARD, self.TYPE_FIELDS, self.TYPE_KNOWN)
        return form

    def types(self):
        found = {str(e.get("name")): str(e["id"]) for e in collection(self.s, "types", "types")}
        self.type_form()
        for name in oc.type_names(self.config):
            if name in found:
                self.r.ok("type", name)
                continue
            if name in self.config["types"]["reuse"]:
                self.r.problem("type", name, "a seeded type that this instance does not have (checklist C1)")
                continue
            self.r.change("type", name, "create")
            if self.apply:
                form = self.type_form()
                # project variants stay off (structure.yaml asks for none); the other fields as the wizard offers
                self.s.submit(f"type {name}: create", form, [("type[name]", name), ("type[allow_project_variants]", "0")],
                              as_offered=True)
                found = {str(e.get("name")): str(e["id"]) for e in collection(self.s, "types", "types")}
                if name not in found:
                    raise Stop(f"type {name}: created, but the type list does not show it")
                self.r.ok("type", name, "created (read back)")
        self.ids["types"] = found

    # E: roles ----------------------------------------------------------------------------------------------------
    def role_permissions(self, rid: str) -> tuple[web.Form, set[str]]:
        page = self.s.get("role: edit page", f"/admin/roles/{rid}/edit")
        form = page.form("role: edit page", f"/admin/roles/{rid}")
        form.require("role: edit form", f"/admin/roles/{rid}", ["role[name]", "role[permissions][]"],
                     ["role[assignable]", "role[move_to]"])
        # public permissions are never compared, even if a page showed their boxes (every role holds them)
        # 18.0.1 app/views/roles/_permissions.html.erb:66 renders no box disabled; one that is is a form PROBLEM
        boxes = form.shown_all("role: edit form", f"/admin/roles/{rid}/edit", "role[permissions][]")
        return form, {v for v in boxes if v} - oc.public_permissions()

    def roles(self):
        found = {str(e.get("name")): str(e["id"]) for e in collection(self.s, "roles", "roles")}
        page = self.s.get("role: new page", "/admin/roles/new")
        new = page.form("role: new page", "/admin/roles", "POST")
        new.require("role: new form", "/admin/roles", ["role[name]", "role[permissions][]"],
                    ["global_role", "copy_workflow_from", "role[assignable]"])
        offered = {f.value for f in new.fields if f.name == "role[permissions][]" and f.kind == "checkbox"}
        # Public permissions (view_project, search_project, view_project_activity, …) have no check box and every
        # project role holds them after a save: never submitted, never compared (reference, "Roles").
        public = oc.public_permissions()
        for spec in self.config["roles"].values():
            missing = sorted(set(spec["permissions"]) - public - offered)
            if missing:
                raise web.FormMismatch("role: new form", "GET", "/admin/roles/new", None,
                                       detail=f"no permission checkbox {', '.join(missing)}")
        for spec in self.config["roles"].values():
            name, wanted = spec["name"], set(spec["permissions"]) - public
            values = [("role[name]", name)] + [("role[permissions][]", p) for p in spec["permissions"] if p in wanted]
            if name not in found:
                self.r.change("role", name, f"create with {len(wanted)} permissions")
                if self.apply:
                    page = self.s.get("role: new page", "/admin/roles/new")
                    form = page.form("role: new page", "/admin/roles", "POST")
                    self.s.submit(f"role {name}: create", form, values + [("copy_workflow_from", "")])
                    found = {str(e.get("name")): str(e["id"]) for e in collection(self.s, "roles", "roles")}
                    if name not in found:
                        raise Stop(f"role {name}: created, but the role list does not show it")
                    self.check_role(found[name], name, wanted)
                    self.r.ok("role", name, "created (read back)")
                continue
            form, have = self.role_permissions(found[name])
            if have == wanted:
                self.r.ok("role", name)
                continue
            detail = (f"permissions differ: extra {', '.join(sorted(have - wanted)) or '-'}; "
                      f"missing {', '.join(sorted(wanted - have)) or '-'}")
            if "roles" not in self.correct:
                self.r.different("role", name, detail, "roles")
                continue
            self.r.change("role", name, "correct " + detail)
            if self.apply:
                self.s.submit(f"role {name}: update", form, values)
                self.check_role(found[name], name, wanted)
                self.r.ok("role", name, "updated (read back)")
        self.ids["roles"] = {key: found[spec["name"]] for key, spec in self.config["roles"].items() if spec["name"] in found}

    def check_role(self, rid, name, wanted):
        _, have = self.role_permissions(rid)
        if have != wanted:
            raise Stop(f"role {name}: read back with other permissions (extra {sorted(have - wanted)}, "
                       f"missing {sorted(wanted - have)})")

    # D: custom fields --------------------------------------------------------------------------------------------
    CF_BASE = "/admin/settings/work_package_custom_fields"
    CF_FIELDS = ["custom_field[name]", "custom_field[field_format]", "custom_field[max_length]",
                 "custom_field[regexp]", "custom_field[searchable]", "custom_field[is_required]"]
    CF_KNOWN = ["type", "custom_field[min_length]", "custom_field[default_value]", "custom_field[is_filter]",
                "custom_field[admin_only]", "custom_field[content_right_to_left]"]

    def field_values(self, spec) -> list[tuple[str, str]]:
        return [("custom_field[name]", spec["name"]), ("custom_field[max_length]", str(spec.get("max_length") or "")),
                ("custom_field[regexp]", spec.get("regexp") or ""),
                ("custom_field[searchable]", "1" if spec.get("searchable") else "0"),
                ("custom_field[is_required]", "1" if spec.get("required") else "0")]

    def field_state(self, fid) -> tuple[web.Form, dict]:
        path = f"{self.CF_BASE}/{fid}/edit"
        page = self.s.get("custom field: edit page", path)
        form = page.form("custom field: edit page", f"{self.CF_BASE}/{fid}")
        form.require("custom field: edit form", path, [f for f in self.CF_FIELDS if f != "custom_field[field_format]"],
                     self.CF_KNOWN + ["custom_field[field_format]"])
        # 18.0.1 app/forms/custom_fields/details_form.rb renders none of these disabled (only the Enterprise radios
        # of project_specific_value_restriction, 217 and 225, which the tool neither reads nor sends)
        shown = lambda name: form.shown("custom field: edit form", path, name)  # noqa: E731
        return form, {"format": shown("custom_field[field_format]"),
                      "max_length": shown("custom_field[max_length]") or "",
                      "regexp": shown("custom_field[regexp]") or "",
                      "searchable": shown("custom_field[searchable]") == "1",
                      "required": shown("custom_field[is_required]") == "1"}

    def field_differences(self, state, spec) -> list[str]:
        wrong = []
        if state["format"] not in (None, spec["format"]):
            wrong.append(f"format {state['format']} (wanted {spec['format']}; not correctable: a new field is needed)")
        for key, want in (("max_length", str(spec.get("max_length") or "")), ("regexp", spec.get("regexp") or ""),
                          ("searchable", bool(spec.get("searchable"))), ("required", bool(spec.get("required")))):
            if state[key] != want:
                wrong.append(f"{key} {state[key]!r} (wanted {want!r})")
        return wrong

    def field_ids(self) -> dict[str, str]:
        page = self.s.get("custom fields: list", self.CF_BASE)
        return page.link_ids(r"^/admin/settings/work_package_custom_fields/(\d+)/edit$")

    def custom_fields(self):
        found = self.field_ids()
        new_path = f"{self.CF_BASE}/new?type=WorkPackageCustomField&field_format=string"
        page = self.s.get("custom field: new page", new_path)
        # the create action reads the class from a top-level `type` (permitted_params.custom_field_type): required
        page.form("custom field: new page", self.CF_BASE, "POST").require(
            "custom field: new form", new_path, self.CF_FIELDS + ["type"], self.CF_KNOWN)
        for key, spec in self.config["custom_fields"].items():
            name = spec["name"]
            if name not in found:
                self.r.change("field", name, "create")
                if self.apply:
                    page = self.s.get("custom field: new page", new_path)
                    form = page.form("custom field: new page", self.CF_BASE, "POST")
                    self.s.submit(f"field {name}: create", form, self.field_values(spec), as_offered=True)
                    found = self.field_ids()
                    if name not in found:
                        raise Stop(f"field {name}: created, but the custom field list does not show it")
                    _, state = self.field_state(found[name])
                    if self.field_differences(state, spec):
                        raise Stop(f"field {name}: read back differs: {'; '.join(self.field_differences(state, spec))}")
                    self.r.ok("field", name, "created (read back)")
                continue
            form, state = self.field_state(found[name])
            wrong = self.field_differences(state, spec)
            if not wrong:
                self.r.ok("field", name)
            elif "custom-fields" not in self.correct or state["format"] not in (None, spec["format"]):
                self.r.different("field", name, "; ".join(wrong), "custom-fields")
            else:
                self.r.change("field", name, "correct " + "; ".join(wrong))
                if self.apply:
                    self.s.submit(f"field {name}: update", form, self.field_values(spec), as_offered=True)
                    _, state = self.field_state(found[name])
                    if self.field_differences(state, spec):
                        raise Stop(f"field {name}: read back differs after the update")
                    self.r.ok("field", name, "updated (read back)")
        self.ids["fields"] = {key: found[spec["name"]] for key, spec in self.config["custom_fields"].items()
                              if spec["name"] in found}

    # D3-D10: form configurations ---------------------------------------------------------------------------------
    def type_reference(self, tid: str, tab: str) -> str | None:
        """The named workflow or form configuration a type's default variant uses (18.0.1: the read-only banner
        of the type's tab links /workflows/<id>/edit or /forms/<id>/edit)."""
        if tab == "form":
            page = self.s.get("type: form configuration tab", f"/types/{tid}/form_configuration/edit")
            ids = page.ids(r"^/forms/(\d+)/edit$")
        else:
            any_role = next(iter(self.ids["roles"].values()), None) or self.any_role
            query = urllib.parse.urlencode([("tab", "always"), ("role_ids[]", any_role)])
            page = self.s.get("type: workflow tab", f"/types/{tid}/workflow/matrix?{query}",
                              headers={"Turbo-Frame": "workflow-table"})
            ids = page.ids(r"^/workflows/(\d+)/edit$")
        return ids[0] if ids else None

    def forms(self):
        names = oc.type_names(self.config)
        forms: dict[str, list[str]] = {}
        for name in names:
            tid = self.ids["types"].get(name)
            if tid is None:
                self.r.wait("form", name, "the type is created first")
                continue
            fid = self.type_reference(tid, "form")
            if fid is None:
                self.r.problem("form", name, f"the type's form configuration tab (/types/{tid}/form_configuration/edit) "
                               "links no form configuration")
                continue
            forms.setdefault(fid, []).append(name)
        for fid, users in forms.items():
            label = f"#{fid} ({', '.join(users)})"
            path = f"/forms/{fid}/edit"
            lists = form_lists(self.s.get("form configuration: editor", path))
            details = lists["groups"].get("details")
            if details is None:
                self.r.problem("form", label, "no Details group (data-group-key=\"details\") in the editor")
                continue
            for key, spec in self.config["custom_fields"].items():
                cf = self.ids["fields"].get(key)
                name = f"{label}/{spec['name']}"
                if cf is None:
                    self.r.wait("form", name, "the custom field is created first")
                    continue
                entry = lists["attributes"].get(f"custom_field_{cf}")   # CustomField#attribute_name (live run 3)
                if entry is None:
                    self.r.problem("form", name, f"the editor shows no movable row custom_field_{cf}")
                    continue
                if not entry["item"].isdigit():   # it goes into the move request's path
                    self.r.problem("form", name, f"the editor's row custom_field_{cf} has the item id "
                                   f"{entry['item'][:40]!r}, not a number")
                    continue
                if entry["list"] == "attribute" and entry["group"] == "details":
                    self.r.ok("form", name, "in Details")
                    continue
                if entry["list"] == "attribute" and "forms" not in self.correct:
                    self.r.different("form", name, f"in group {entry['group']}, not Details", "forms")
                    continue
                self.r.change("form", name, "add to Details")
                if self.apply:
                    self.s.action(f"form {name}: move", "PUT", f"/forms/{fid}/attributes/{entry['item']}/move",
                                  [("list_type", "attribute"), ("list_id", details["id"]), ("prev_id", details["last"])])
                    lists = form_lists(self.s.get("form configuration: editor", path))
                    entry = lists["attributes"].get(f"custom_field_{cf}") or {}
                    if entry.get("group") != "details" or entry.get("list") != "attribute":
                        raise Stop(f"form {name}: read back not in Details")
                    details = lists["groups"]["details"]
                    self.r.ok("form", name, "in Details (read back)")

    # F: workflows ------------------------------------------------------------------------------------------------
    def wanted_transitions(self, role_key: str) -> dict[str, set[tuple[str, str]]]:
        spec = self.config["workflows"].get(role_key, [])
        ids = self.ids["statuses"]
        names = [s["name"] for s in self.config["statuses"]]
        out = {tab: set() for tab in TABS}
        if spec == "all":
            out["always"] = {(ids[a], ids[b]) for a in names for b in names if a != b and a in ids and b in ids}
            return out
        for item in spec or []:
            tab = "assignee" if item.get("assignee") else ("author" if item.get("author") else "always")
            out[tab].add((ids[item["from"]], ids[item["to"]]))
        return out

    def matrix(self, wid, rid, tab) -> set[tuple[str, str]]:
        """The saved transitions of one role on one tab. No `status_ids[]`: 18.0.1 matrix_context.rb renders every
        pair touching a requested status the role has nothing saved for as checked (`newly_added?`); without it the
        axes are the role's saved statuses on that tab and a checked box is a saved transition (live run 3)."""
        query = [("tab", tab), ("role_ids[]", rid)]
        page = self.s.get("workflow: matrix", f"/workflows/{wid}/matrix?{urllib.parse.urlencode(query)}",
                          headers={"Turbo-Frame": "workflow-table"})
        return checked_matrix(page, "workflow: matrix", f"/workflows/{wid}/matrix", tab)

    def workflows(self):
        missing_status = [s["name"] for s in self.config["statuses"] if s["name"] not in self.ids["statuses"]]
        workflows: dict[str, list[str]] = {}
        for name in oc.type_names(self.config):
            tid = self.ids["types"].get(name)
            if tid is None:
                self.r.wait("workflow", name, "the type is created first")
                continue
            wid = self.type_reference(tid, "workflow")
            if wid is None:
                self.r.problem("workflow", name, f"the type's workflow tab (/types/{tid}/workflow/matrix) links no workflow")
                continue
            workflows.setdefault(wid, []).append(name)
        for wid, users in workflows.items():
            for role_key, spec in self.config["roles"].items():
                label = f"#{wid} ({', '.join(users)})/{spec['name']}"
                rid = self.ids["roles"].get(role_key)
                if rid is None or missing_status:
                    self.r.wait("workflow", label, "its role and every DokuLab status are created first")
                    continue
                wanted = self.wanted_transitions(role_key)
                for tab in TABS:
                    have = self.matrix(wid, rid, tab)
                    if have == wanted[tab]:
                        if wanted[tab]:
                            self.r.ok("workflow", f"{label}/{tab}", f"{len(have)} transitions")
                        continue
                    if have and "workflows" not in self.correct:
                        self.r.different("workflow", f"{label}/{tab}", f"{len(have)} transitions, "
                                         f"{len(have - wanted[tab])} not in the file, {len(wanted[tab] - have)} missing",
                                         "workflows")
                        continue
                    self.r.change("workflow", f"{label}/{tab}", f"set {len(wanted[tab])} transitions")
                    if self.apply:
                        # what the browser sends: the array-scheme box, its value the tab (the server reads the keys)
                        values = [("role_ids[]", rid), ("tab", tab)] + [(f"status[{a}][{b}][]", tab)
                                                                       for a, b in sorted(wanted[tab])]
                        self.s.action(f"workflow {label}/{tab}: save", "PATCH", f"/workflows/{wid}/matrix", values)
                        if self.matrix(wid, rid, tab) != wanted[tab]:
                            raise Stop(f"workflow {label}/{tab}: read back with other transitions")
                        self.r.ok("workflow", f"{label}/{tab}", f"{len(wanted[tab])} transitions (read back)")

    # API tokens --------------------------------------------------------------------------------------------------
    def mint(self, s: web.Session, login: str, path: str, var: str, hold_older: bool = False):
        """Revoke the account's older tokens named TOKEN_NAME, then mint an API token as the signed-in account, verify
        it and store it. 18.0.1 refuses a second token of the same name for one user (APITokens::CreateContract
        #token_name_is_unique), so the older ones go first. They are revoked only when the store said the path holds
        no token ("no secrets at <path>", or the variable unset) or the stored token was refused (401, 403, or it
        answers as another account): then none of them is the one in use. A token that got no answer (a 5xx, a
        timeout) or a store that could not be read never comes here; `hold_older` (the path is absent by the control
        read only) stops with Held instead of revoking any. The token stays in this function's locals. Fail closed:
        from the generate call to the store's read back, any failure revokes the new
        token (the one id the tokens page gained) and says whether that was read back; the token's value is never
        part of the message."""
        before_rows = self.token_list(s, login)
        old = [tid for tid, name in before_rows if name == TOKEN_NAME]
        if old and hold_older:
            raise Held(f"the store did not say {path} is empty (absent by the control read only) and {len(old)} older "
                       f"{TOKEN_NAME!r} token(s) of {login} exist: none revoked, nothing minted; check {path} in the "
                       "store, then run again")
        try:
            for tid in old:
                self.revoke(s, login, tid)
            if old:
                before_rows = self.token_list(s, login, {t for t, _ in before_rows} - set(old))
                if {tid for tid, _ in before_rows} & set(old):
                    raise Stop(f"token {login}: older {TOKEN_NAME!r} tokens still listed after their revocation")
                for tid in old:
                    self.r.ok("token", login, f"older token #{tid} named {TOKEN_NAME!r} revoked (read back)")
            dialog = s.get(f"token {login}: new token dialog", "/my/access_tokens/dialog?token_type=api",
                           headers={"Accept": web.TURBO}, secret=True)
            form = dialog.form(f"token {login}: new token dialog", "/my/access_tokens/generate_api_key", "POST")
            form.require(f"token {login}: new token form", "/my/access_tokens/generate_api_key",
                         ["token_api[token_name]", "token_api[expiry]"], ["token_api[expires_on_date]"])
        except (KeyboardInterrupt, SystemExit):   # no further request, only the state
            if old:
                self.r.line("token", login, f"INTERRUPTED: older {TOKEN_NAME} tokens of {login} may be revoked, no new "
                            "one was made: run apply again")
            raise
        known = {tid for tid, _ in before_rows}
        token, after_rows, shown_token = "", [], False
        by_hand = f"revoke the {TOKEN_NAME!r} token of {login} by hand (My account → Access tokens)"
        try:
            page = s.submit(f"token {login}: generate", form, [("token_api[token_name]", TOKEN_NAME),
                                                               ("token_api[expiry]", "never")], turbo=True, secret=True)
            shown = [a.get("value", "") for a in page.with_attr("name", r"^openproject_api_access_token$")]
            token = (shown or [""])[0]
            shown_token = len(token) >= 32
            del shown, page
            after_rows = self.token_list(s, login, known)
            new_ids = sorted({tid for tid, _ in after_rows} - known)
            if len(new_ids) != 1:
                raise Stop(f"token {login}: the tokens page gained {len(new_ids)} tokens, not exactly one")
            if len(token) < 32 or any(c.isspace() for c in token):
                raise Stop(f"token {login}: the created-token dialog shows no token (input openproject_api_access_token)")
            if web.token_login(s.base, token, transport=s.transport) != login:
                raise Stop(f"token {login}: the new token does not answer users/me as {login}")
            self.store.put(path, var, token)
            token = ""
            state = self.store.probe(path, var, login)
            if state in ("absent", "unreadable"):
                # the store already read the value back and compared it: a failed confirmation is no reason to
                # revoke the token it holds
                raise Unconfirmed(f"token {login}: stored in {path} as {var} and verified by the store; the "
                                  f"confirmation read failed ({state}): run plan again")
            if state != "valid":
                raise Stop(f"token {login}: stored in {path}, but the store's {var} does not answer as {login}")
        except Unconfirmed:
            raise
        except Exception as error:
            token = ""
            cause = str(error) if isinstance(error, (web.WebError, Refused, Stop)) else f"{type(error).__name__}"
            if isinstance(error, web.WebError) and any("already in use" in m for m in error.messages):
                # the list read (and the older tokens revoked) showed no TOKEN_NAME token, OpenProject has one
                raise Stop(f"{cause}; the token list cannot be read (markup): it shows no {TOKEN_NAME!r} token, "
                           f"OpenProject has one; {by_hand}") from None
            raise Stop(f"{cause}; {self.revoke_new(s, login, known, shown_token)}") from None
        except BaseException:   # KeyboardInterrupt, SystemExit: no further request, only the warning
            token = ""
            self.r.line("token", login, f"INTERRUPTED: a {TOKEN_NAME} token of {login} may exist: run apply again "
                        f"(it revokes older {TOKEN_NAME} tokens)")
            raise
        finally:
            token = ""
        others = [tid for tid, name in after_rows if name != TOKEN_NAME]
        if others:
            self.r.ok("token", login, f"{len(others)} other API token(s) of {login} kept (not named {TOKEN_NAME!r})")

    def revoke_new(self, s, login, known: set[str], shown_token: bool = False) -> str:
        """After a failed mint: revoke the one token the tokens page gained since `known`, and read the page back.
        `shown_token`: the generate call answered with a token, so one exists even when the list shows no new id."""
        try:
            created = sorted({tid for tid, _ in self.token_list(s, login, known)} - known)
        except Exception:
            return (f"NOT revoked: the tokens page could not be read; revoke the {TOKEN_NAME!r} token of {login} "
                    "created now by hand (My account, Access tokens)")
        if not created and shown_token:
            return (f"NOT revoked: a token was created but the list does not show it; revoke the {TOKEN_NAME!r} token "
                    f"of {login} by hand (My account → Access tokens)")
        if not created:
            return "no new token exists (nothing to revoke)"
        if len(created) > 1:
            return (f"NOT revoked: {len(created)} new tokens ({', '.join('#' + t for t in created)}); revoke the one "
                    f"of {login} created now by hand")
        tid = created[0]
        try:
            self.revoke(s, login, tid)
            gone = tid not in {t for t, _ in self.token_list(s, login, known)}
        except Exception:
            gone = False
        return f"revoked #{tid} (read back)" if gone else f"NOT revoked: revoke token #{tid} of {login} by hand"

    def token_list(self, s, login, known: set[str] = frozenset()) -> list[tuple[str, str | None]]:
        """The rows of /my/access_tokens, only from the list itself: a read that ends anywhere else after the
        redirects (the login page of an expired session answers 200 too) or that lacks a token known to exist is a
        WebError, never an empty list."""
        step = f"token {login}: tokens page"
        page = s.get(step, "/my/access_tokens", secret=True)
        if page.path != "/my/access_tokens":
            raise web.WebError(step, "GET", "/my/access_tokens", page.status,
                               detail=f"answered from {page.path}, not the token list (signed out?)")
        rows = token_rows(page)
        missing = sorted(set(known) - {tid for tid, _ in rows})
        if missing:
            raise web.WebError(step, "GET", "/my/access_tokens", page.status,
                               detail=f"tokens {', '.join('#' + t for t in missing)} known to exist are not listed")
        return rows

    def revoke(self, s, login, tid):
        step = f"token {login}: revoke #{tid}"
        page = s.action(step, "DELETE", f"/my/access_tokens/{tid}/revoke_api_key", [], turbo=False, secret=True)
        if page.path != "/my/access_tokens":   # access_tokens_controller redirects to the list after a revocation
            raise web.WebError(step, "DELETE", f"/my/access_tokens/{tid}/revoke_api_key", page.status,
                               detail=f"answered from {page.path}, not the token list (signed out?)")

    def admin_token(self):
        path, var = ADMIN_TOKEN
        state = self.store.probe(path, var, self.login)
        if state == "valid":
            self.r.ok("token", self.login, f"{var} in {path} answers as {self.login}")
            return
        if state not in MINTABLE:
            self.r.problem("token", self.login, UNREADABLE.format(path=path, var=var))
            return
        self.r.change("token", self.login, f"mint, store in {path} as {var} (token in the store: {state})")
        if not self.apply:   # form check: the dialog every account's token goes through
            dialog = self.s.get("token: new token dialog", "/my/access_tokens/dialog?token_type=api",
                                headers={"Accept": web.TURBO}, secret=True)
            dialog.form("token: new token dialog", "/my/access_tokens/generate_api_key", "POST").require(
                "token: new token form", "/my/access_tokens/generate_api_key",
                ["token_api[token_name]", "token_api[expiry]"], ["token_api[expires_on_date]"])
        if self.apply:
            try:
                self.mint(self.s, self.login, path, var, hold_older=state == "absent-by-control")
            except Held as held:
                self.r.problem("token", self.login, str(held))
                return
            self.r.ok("token", self.login, f"stored in {path} (read back)")

    # H: per project ----------------------------------------------------------------------------------------------
    def projects(self) -> dict[str, dict]:
        found = {}
        for key in oc.project_keys(self.config):
            ident = oc.project_spec(key, self.config)["identifier"]
            answer = self.s.api(f"project {ident}", "GET", f"projects/{ident}", expect=(200, 404))
            if not answer or answer.get("_type") == "Error":
                self.r.wait("project", ident, "make openproject-structure-apply creates it")
            else:
                found[ident] = answer
        return found

    def project_types(self, projects: dict[str, dict]):
        missing: dict[str, list[dict]] = {}
        for ident, project in projects.items():
            have = {str(e.get("name")) for e in collection(self.s, f"project {ident}: types", f"projects/{project['id']}/types")}
            for name in oc.type_names(self.config):
                if name in have:
                    continue
                if name not in self.ids["types"]:
                    self.r.wait("type", f"{ident}/{name}", "the type is created first")
                    continue
                missing.setdefault(name, []).append(project)
            if not set(oc.type_names(self.config)) - have:
                self.r.ok("type", f"{ident}/*", f"all {len(oc.type_names(self.config))} types enabled")
        for name, wanting in missing.items():
            tid = self.ids["types"][name]
            page = self.s.get(f"type {name}: projects tab", f"/types/{tid}/projects/edit")
            for project in wanting:
                self.r.change("type", f"{project['identifier']}/{name}", "enable")
            if self.apply:
                values = [("project_ids[]", json.dumps({"nodeId": str(p["id"])})) for p in wanting]
                del page
                self.s.action(f"type {name}: enable in projects", "POST", f"/types/{tid}/projects/link", values)
                for project in wanting:
                    have = {str(e.get("name")) for e in collection(self.s, "project types", f"projects/{project['id']}/types")}
                    if name not in have:
                        raise Stop(f"type {project['identifier']}/{name}: read back not enabled")
                    self.r.ok("type", f"{project['identifier']}/{name}", "enabled (read back)")

    def admin_membership(self, projects: dict[str, dict]):
        for ident, project in projects.items():
            filters = [{"project": {"operator": "=", "values": [str(project["id"])]}},
                       {"principal": {"operator": "=", "values": [self.admin_id]}}]
            found = collection(self.s, f"project {ident}: members", "memberships", filters)
            if not found:
                self.r.ok("member", f"{ident}/{self.login}", "not a member")
                continue
            # delete only what is provably the administrator's membership in this DokuLab project
            dokulab = {str(p["id"]) for p in projects.values()}
            foreign = [str(m.get("id")) for m in found if not self.admin_membership_of(m, str(project["id"]), dokulab)]
            if foreign:
                self.r.problem("member", f"{ident}/{self.login}", f"memberships {', '.join('#' + f for f in foreign)} "
                               f"are not the administrator's in this DokuLab project: nothing deleted")
                continue
            self.r.change("member", f"{ident}/{self.login}", "remove the administrator's membership (checklist H3)")
            if self.apply:
                for membership in found:
                    self.s.api(f"member {ident}/{self.login}: remove", "DELETE", f"memberships/{membership['id']}")
                if collection(self.s, f"project {ident}: members", "memberships", filters):
                    raise Stop(f"member {ident}/{self.login}: read back still a member")
                self.r.ok("member", f"{ident}/{self.login}", "removed (read back)")

    def admin_membership_of(self, membership: dict, project_id: str, dokulab: set[str]) -> bool:
        links = membership.get("_links") or {}
        principal = str((links.get("principal") or {}).get("href") or "")
        project = str((links.get("project") or {}).get("href") or "")
        return (principal.endswith(f"/users/{self.admin_id}") and project.endswith(f"/projects/{project_id}")
                and project_id in dokulab)

    # live step 8: the accounts -----------------------------------------------------------------------------------
    def accounts(self):
        users = {}
        for key, spec in self.config["users"].items():
            login = spec["login"]
            found = [u for u in collection(self.s, f"user {login}", "users",
                                           [{"login": {"operator": "=", "values": [login]}}]) if u.get("login") == login]
            if not found:
                self.r.wait("account", login, "make openproject-structure-apply creates it")
                continue
            if "admin" not in found[0]:   # fail closed: an answer without the flag is not taken for "no"
                raise Refused(f"account {login}: the answer does not show `admin`: whether it is an administrator "
                              "is not known")
            if found[0]["admin"]:
                raise Refused(f"account {login} is an administrator: a DokuLab account never is; remove the "
                              "administrator flag by hand, then run again")
            users[key] = found[0]
        for key, user in users.items():
            login = user["login"]
            if key not in ACCOUNT_TOKENS:
                self.r.problem("account", login, "no secret store path for this account")
                continue
            path, var = ACCOUNT_TOKENS[key]
            if user.get("status") not in ("active", "invited"):
                self.r.problem("account", login, f"status {user.get('status')} (locked or registered: unlock it by hand)")
                continue
            edit = self.s.get(f"account {login}: edit page", f"/users/{user['id']}/edit")
            form = edit.form(f"account {login}: edit page", f"/users/{user['id']}")
            form.require(f"account {login}: edit form", f"/users/{user['id']}",
                         ["user[password]", "user[password_confirmation]", "user[force_password_change]"],
                         ["user[login]", "user[firstname]", "user[lastname]", "user[mail]", "user[admin]",
                          "user[ldap_auth_source_id]", "user[language]", "user[department_id]",
                          "user[assign_random_password]", "send_information"])
            # attributes_form.rb:73 disables the box only on the administrator's own account: read as shown, and a
            # disabled one is a form PROBLEM (a DokuLab account is never the signed-in administrator)
            if form.shown(f"account {login}: edit form", f"/users/{user['id']}/edit", "user[admin]") == "1":
                raise Refused(f"account {login}: its form has 'Administrator' checked")
            state = self.store.probe(path, var, login)
            if state == "valid":
                self.r.ok("account", login, f"{user.get('status')}; {var} in {path} answers as {login}")
                continue
            if state not in MINTABLE:
                self.r.problem("account", login, UNREADABLE.format(path=path, var=var))
                continue
            self.r.change("account", login, f"{user.get('status')}; set a password, mint a token, store it in {path} as "
                          f"{var} (token in the store: {state})")
            if self.apply:
                try:
                    self.enable_account(user, path, var, hold_older=state == "absent-by-control")
                except Held as held:
                    self.r.problem("account", login, str(held))

    def enable_account(self, user: dict, path: str, var: str, hold_older: bool = False):
        login, uid = user["login"], user["id"]
        # never sent, whatever the page pre-checks: the random password is mailed, and so is send_information's. Live
        # run 3: authentication_form.rb scopes the first to the model (user[assign_random_password]), not the second
        skip = {"send_information", "user[assign_random_password]", "assign_random_password"}
        # An invited user's first password activates the account, forces a change and is mailed (reference,
        # users_controller#update): it is thrown away; the second round (the account is active, send_information is
        # never sent) sets a fresh password, the only one that ever signs in.
        rounds = 2 if user.get("status") == "invited" else 1
        password = ""
        for attempt in range(rounds):
            if attempt:   # the second password is mailed too unless the first one activated the account
                again = [u for u in collection(self.s, f"user {login}", "users",
                                               [{"login": {"operator": "=", "values": [login]}}]) if u.get("login") == login]
                if not again or again[0].get("status") != "active":
                    raise Stop(f"account {login}: still {again[0].get('status') if again else 'not found'} after its "
                               "first password; a second one would be mailed too: activate it by hand, then run again")
            password = random_password()
            edit = self.s.get(f"account {login}: edit page", f"/users/{uid}/edit")
            form = edit.form(f"account {login}: edit page", f"/users/{uid}")
            form.fields = [f for f in form.fields if f.name not in skip]
            values = [("user[force_password_change]", "0"), ("user[password]", password),
                      ("user[password_confirmation]", password)]
            self.s.submit(f"account {login}: set password", form, values, as_offered=True, secret=True)
        edit = self.s.get(f"account {login}: edit page", f"/users/{uid}/edit")
        form = edit.form(f"account {login}: edit page", f"/users/{uid}")
        current = [u for u in collection(self.s, f"user {login}", "users",
                                         [{"login": {"operator": "=", "values": [login]}}]) if u.get("login") == login]
        forced = form.shown(f"account {login}: edit form", f"/users/{uid}/edit", "user[force_password_change]")
        if forced == "1" or not current or current[0].get("status") != "active":
            raise Stop(f"account {login}: read back not active, or a password change is still forced")
        if current[0].get("admin", True):   # a missing flag is refused as one set
            raise Refused(f"account {login} is an administrator, or the answer does not show `admin`")
        account = self.new_session()
        try:
            self.sign_in(account, login, password, f"account {login}")
            password = ""
            self.mint(account, login, path, var, hold_older=hold_older)
            account.get(f"account {login}: sign out", "/logout")
        finally:
            password = ""
            account.forget()
        self.r.ok("account", login, f"active; token stored in {path} as {var} (read back); password not kept")

    # boards ------------------------------------------------------------------------------------------------------
    def board_columns(self, grid: dict) -> list[str]:
        """The status id of each column, left to right (each widget's options: the status filter the 18.0.1
        StatusBoardCreateService writes)."""
        out = []
        for widget in sorted(grid.get("widgets") or [], key=lambda w: w.get("startColumn") or 0):
            sid = ""
            for flt in (widget.get("options") or {}).get("filters") or []:
                for name, cond in (flt or {}).items():
                    if name in ("status", "status_id", "statusId") and (cond or {}).get("values"):
                        sid = str(cond["values"][0])
            out.append(sid)
        return out

    def boards(self, projects: dict[str, dict]):
        board = self.config["boards"]
        names = board["columns"]
        if any(n not in self.ids["statuses"] for n in names):
            self.r.wait("board", "*", "every status is created first")
            return
        wanted = [self.ids["statuses"][n] for n in names]
        grids = collection(self.s, "boards", "grids")
        for ident, project in projects.items():
            label = f"{ident}/{board['name']}"
            scopes = {f"/projects/{ident}/boards", f"/projects/{project['id']}/boards"}
            mine = [g for g in grids if str(((g.get("_links") or {}).get("scope") or {}).get("href") or "") in scopes
                    and g.get("name") == board["name"]]
            page = self.s.get(f"board {label}: new page", f"/projects/{ident}/boards/new")
            form = page.form(f"board {label}: new page", f"/projects/{ident}/boards", "POST")
            form.require(f"board {label}: new form", f"/projects/{ident}/boards", ["boards_grid[name]", "boards_grid[attribute]"])
            if "status" not in {f.value for f in form.fields if f.name == "boards_grid[attribute]"}:
                raise web.FormMismatch(f"board {label}: new form", "GET", f"/projects/{ident}/boards/new", None,
                                       detail="no board type 'status'")
            if len(mine) > 1:
                self.r.problem("board", label, f"{len(mine)} boards of that name")
                continue
            if not mine:
                self.r.change("board", label, f"create with {len(wanted)} columns")
                if not self.apply:
                    continue
                self.s.submit(f"board {label}: create", form, [("boards_grid[name]", board["name"]),
                                                              ("boards_grid[attribute]", "status")])
                mine = [g for g in collection(self.s, "boards", "grids")
                        if str(((g.get("_links") or {}).get("scope") or {}).get("href") or "") in scopes
                        and g.get("name") == board["name"]]
                if len(mine) != 1:
                    raise Stop(f"board {label}: created, but the grids list shows {len(mine)}")
            grid = self.s.api(f"board {label}", "GET", f"grids/{mine[0]['id']}") or {}
            have = self.board_columns(grid)
            if have == wanted:
                self.r.ok("board", label, f"{len(wanted)} columns")
                continue
            if have != wanted[:len(have)] and "boards" not in self.correct:
                self.r.different("board", label, f"columns {self.column_names(have)}", "boards")
                continue
            self.r.change("board", label, f"set columns ({len(have)} of {len(wanted)} in place)")
            if self.apply:
                self.set_columns(label, project, grid, wanted)

    def column_names(self, ids):
        names = {v: k for k, v in self.ids["statuses"].items()}
        return ", ".join(names.get(i, f"#{i or '?'}") for i in ids) or "none"

    def set_columns(self, label, project, grid, wanted):
        widgets = sorted(grid.get("widgets") or [], key=lambda w: w.get("startColumn") or 0)
        if not widgets:
            raise Stop(f"board {label}: has no column to copy the column settings from")
        by_status = dict(zip(self.board_columns(grid), widgets))
        template = widgets[0]
        new = []
        for index, sid in enumerate(wanted):
            widget = by_status.get(sid)
            if widget is None:
                name = next(k for k, v in self.ids["statuses"].items() if v == sid)
                query = self.s.api(f"board {label}: column {name}", "POST", "queries", json.dumps({
                    "name": name, "public": True, "hidden": True,
                    "_links": {"project": {"href": f"/api/v3/projects/{project['id']}"},
                               "sortBy": [{"href": "/api/v3/queries/sort_bys/manualSorting-asc"},
                                          {"href": "/api/v3/queries/sort_bys/id-asc"}]},
                    "filters": [{"_links": {"filter": {"href": "/api/v3/queries/filters/status"},
                                            "operator": {"href": "/api/v3/queries/operators/="},
                                            "values": [{"href": f"/api/v3/statuses/{sid}"}]}}]}).encode(),
                    expect=(201, 200)) or {}
                options = json.loads(json.dumps(template.get("options") or {}))
                options["queryId"] = str(query.get("id"))
                filters = options.get("filters") or [{"status_id": {"operator": "=", "values": [sid]}}]
                options["filters"] = [{k: {**(v or {}), "values": [sid]} for k, v in (f or {}).items()} for f in filters]
                widget = {"_type": "GridWidget", "id": None, "identifier": template.get("identifier"), "options": options}
            new.append({**{k: widget.get(k) for k in ("_type", "id", "identifier", "options")},
                        "startRow": 1, "endRow": 2, "startColumn": index + 1, "endColumn": index + 2})
        self.s.api(f"board {label}: columns", "PATCH", f"grids/{grid['id']}", json.dumps(
            {"rowCount": 1, "columnCount": len(wanted), "widgets": new}).encode())
        again = self.s.api(f"board {label}", "GET", f"grids/{grid['id']}") or {}
        if self.board_columns(again) != wanted:
            raise Stop(f"board {label}: read back with columns {self.column_names(self.board_columns(again))}")
        self.r.ok("board", label, f"{len(wanted)} columns (read back)")

    # the run -----------------------------------------------------------------------------------------------------
    def run(self):
        self.start()
        if self.apply:
            # The form check: a read-only pass over every step first, so a page that differs from 18.0.1 (a missing
            # field, an unknown required one, a refusal) stops the run before the first write.
            dry = Admin(self.s, self.config, Report(_Null()), apply=False, correct=self.correct, store=self.store,
                        login=self.login, password="", session_factory=self.new_session)
            dry.admin_id = self.admin_id
            dry.steps()
            if dry.mismatches:
                for line in dry.mismatches:
                    self.r.problem("form", line.split(":", 1)[0], line)
                raise Stop(f"form check: {len(dry.mismatches)} form(s) differ from {VERSION} (listed above); "
                           "nothing written")
        self.steps()

    def checked(self, step, *args):
        """Run one step. In a read-only pass (plan, apply's form check) a form that differs from 18.0.1 is recorded
        as a PROBLEM and the next step runs, so one plan shows every form that differs; a writing pass stops."""
        if self.apply:
            return step(*args)
        try:
            return step(*args)
        except web.FormMismatch as mismatch:
            self.s.keep_last(mismatch.step)
            self.mismatches.append(str(mismatch))
            self.r.problem("form", str(mismatch).split(":", 1)[0], str(mismatch))
            return None

    def steps(self):
        self.any_role = next((str(e["id"]) for e in collection(self.s, "roles", "roles")), "")
        for step in (self.statuses, self.types, self.roles, self.custom_fields, self.forms, self.workflows,
                     self.admin_token):
            self.checked(step)
        projects = self.projects()
        self.checked(self.project_types, projects)
        self.checked(self.admin_membership, projects)
        self.checked(self.accounts)
        self.checked(self.boards, projects)

    def demo(self):
        self.start()
        # active and archived (an archived subproject is deleted with its parent too); one read per value, so a
        # boolean filter that takes a single value still sees both
        projects = list({str(p.get("id")): p for value in ("t", "f") for p in collection(
            self.s, "projects", "projects", [{"active": {"operator": "=", "values": [value]}}])}.values())
        dokulab = {oc.project_spec(k, self.config)["identifier"] for k in oc.project_keys(self.config)}
        present = {str(p.get("identifier")): p for p in projects}
        absent = sorted(dokulab - set(present))
        # deleting a project deletes its subprojects: a demonstration project with any child is not deleted
        children: dict[str, list[str]] = {}
        for p in projects:
            parent = str((((p.get("_links") or {}).get("parent") or {}).get("href")) or "")
            if parent:
                children.setdefault(parent.rstrip("/").rsplit("/", 1)[-1], []).append(str(p.get("identifier")))
        for ident, project in sorted(present.items()):
            if ident in dokulab:
                continue
            if ident not in DEMO_PROJECTS:
                self.r.ok("project", ident, "not a DokuLab project: kept (this tool deletes only "
                          + " and ".join(DEMO_PROJECTS) + ")")
                continue
            subprojects = children.get(str(project.get("id")), [])
            if subprojects:
                self.r.problem("project", ident, f"has subprojects ({', '.join(sorted(subprojects))}), which its "
                               "deletion would delete: not deleted (move or delete them by hand first)")
                continue
            if absent:
                self.r.wait("project", ident, f"delete once every DokuLab project exists (missing: {', '.join(absent)})")
                continue
            self.r.change("project", ident, "delete (seeded demonstration project)")
            if self.apply:
                self.s.api(f"project {ident}: delete", "DELETE", f"projects/{project['id']}")
                again = self.s.api(f"project {ident}", "GET", f"projects/{project['id']}", expect=(200, 404)) or {}
                gone = again.get("_type") == "Error" or not again
                self.r.ok("project", ident, "deleted (read back)" if gone else
                          "deletion scheduled (OpenProject deletes in a background job; demo-plan shows it gone)")
        for ident in DEMO_PROJECTS:
            if ident not in present:
                self.r.ok("project", ident, "absent")


    def scratch_archive(self, prefix: str):
        """The scratch hierarchy out of every non-administrator's work package queries without deleting anything
        (TASK-097): an archived project's work packages are outside every permission scope but the administrator's
        (18.0.1 app/models/projects/scopes/allowed_to.rb joins projects.active = true; the reference document). The
        projects are the configuration's, prefixed; a subproject that is not one of them stops everything (archiving
        a parent archives its active subprojects), and so does a target whose name lacks the scratch tag `[<prefix
        without its dash>] ` that the structure tool gives every scratch project (openproject_config.with_prefix).
        The lists are read whole or not at all (collection). Subprojects first, the parent last; each read back, so a
        run that stops leaves the archived ones archived and a rerun resumes."""
        self.start()
        listed = {value: collection(self.s, "projects", "projects", [{"active": {"operator": "=", "values": [value]}}])
                  for value in ("t", "f")}
        projects = list({str(p.get("id")): p for value in ("t", "f") for p in listed[value]}.values())
        archived = {str(p.get("id")) for p in listed["f"]}
        scratch = [oc.project_spec(k, self.config)["identifier"] for k in oc.project_keys(self.config)]
        present = {str(p.get("identifier")): p for p in projects}
        ids = {str(present[i]["id"]) for i in scratch if i in present}
        strangers = []
        for p in projects:
            parent = str((((p.get("_links") or {}).get("parent") or {}).get("href")) or "").rstrip("/").rsplit("/", 1)[-1]
            if parent in ids and str(p.get("id")) not in ids:
                strangers.append(str(p.get("identifier")))
        if strangers:
            self.r.problem("project", self.config["projects"]["parent"]["identifier"],
                           f"has subprojects outside the scratch hierarchy ({', '.join(sorted(strangers))}), which "
                           "archiving would archive too: nothing archived")
            return
        tag = f"[{prefix.rstrip('-')}] "
        untagged = sorted(i for i in scratch if i in present and not str(present[i].get("name") or "").startswith(tag))
        if untagged:
            for ident in untagged:
                self.r.problem("project", ident, f"its name does not start with {tag.strip()!r}: not a scratch project "
                               "the structure tool made; nothing archived")
            return
        parent = scratch[0]
        for ident in [*scratch[1:], parent]:
            project = present.get(ident)
            if project is None:
                self.r.ok("project", ident, "absent")
                continue
            if str(project["id"]) in archived:
                self.r.ok("project", ident, "archived")
                continue
            self.r.change("project", ident, "archive (scratch hierarchy; reversible, nothing deleted)")
            if self.apply:
                self.s.api(f"project {ident}: archive", "PATCH", f"projects/{project['id']}",
                           json.dumps({"active": False}).encode())
                again = {str(p.get("id")) for p in collection(
                    self.s, f"project {ident} (read back)", "projects", [{"active": {"operator": "=", "values": ["f"]}}])}
                if str(project["id"]) not in again:
                    raise Stop(f"project {ident}: archived but not listed as archived on reading back")
                self.r.ok("project", ident, "archived (read back)")


def main(argv=None, *, transport=None, store=None, environ=None, out=None, err=None) -> int:
    out, err = out or sys.stdout, err or sys.stderr
    environ = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("plan", "apply", "demo-plan", "demo-apply", "scratch-archive-plan",
                                            "scratch-archive-apply", "probe-token"))
    parser.add_argument("args", nargs="*", help=argparse.SUPPRESS)
    parser.add_argument("--prefix", help="a scratch hierarchy for the per-project part (guide \"Scratch run\")")
    parser.add_argument("--correct", action="append", default=[], choices=sorted(CORRECTABLE),
                        help="correct one DIFFERENT class (repeatable)")
    parser.add_argument("--debug-dir", type=Path, help="keep a failed page's HTML, values blanked (under .local/)")
    parser.add_argument("--config", type=Path, help="another structure file (tests)")
    args = parser.parse_args(argv)
    if args.command == "probe-token":
        if len(args.args) != 2:
            return 2
        return probe_token(*args.args)
    debug = None
    if args.debug_dir:
        debug = args.debug_dir.resolve()
        local = (ROOT / ".local").resolve()
        if local not in debug.parents and debug != local:
            print("error: --debug-dir must be under .local/", file=err)
            return 1
    approval = APPROVALS.get(args.command)
    if approval and environ.get(approval) != "yes":
        print(f"refused: {args.command} needs {approval}=yes in its environment (look at "
              f"{args.command.replace('-apply', '-plan')} first)", file=err)
        return 1
    if args.command.startswith("demo") and args.prefix:
        print("error: the demonstration projects are the instance's: demo-plan and demo-apply run without --prefix",
              file=err)
        return 1
    if args.command.startswith("scratch-archive") and not args.prefix:
        print("error: scratch-archive-plan and scratch-archive-apply need --prefix (the scratch hierarchy, e.g. scratch-); "
              "the real hierarchy is never archived by this tool", file=err)
        return 1
    password = environ.get(PASSWORD_ENV) or ""
    if not password:
        print(f"error: {PASSWORD_ENV} is not set (run under scripts/secrets.py run /openproject)", file=err)
        return 1
    base = environ.get(URL_ENV, "")
    report = Report(out)
    try:
        config = oc.with_prefix(oc.load(args.config), args.prefix)
        session = web.Session(base, transport=transport, debug_dir=debug)
        admin = Admin(session, config, report, apply=args.command in ("apply", "demo-apply", "scratch-archive-apply"), correct=set(args.correct),
                      store=store or Store(session.base), login=environ.get(LOGIN_ENV) or "admin", password=password,
                      session_factory=lambda: web.Session(base, transport=transport, debug_dir=debug))
        password = ""
        if args.command.startswith("demo"):
            admin.demo()
        elif args.command.startswith("scratch-archive"):
            admin.scratch_archive(args.prefix)
        else:
            admin.run()
    except (web.WebError, Refused, Stop, oc.ConfigError) as error:
        if isinstance(error, web.FormMismatch) and "session" in locals():
            session.keep_last(error.step)
        kind = {Refused: "refused", Stop: "stopped"}.get(type(error), "error")
        print(f"{kind}: {error}", file=err)
        return 1
    finally:
        password = ""
    applying = args.command in ("apply", "demo-apply", "scratch-archive-apply")
    summary = (f"{report.changes} change(s){' made' if applying else ''}, {report.waits} waiting, "
               f"{report.problems} problem(s)")
    print(f"{args.command}: {summary if report.code() else 'nothing to do'}", file=out)
    if applying:
        return 1 if report.problems else (2 if report.waits else 0)
    return report.code()


if __name__ == "__main__":
    sys.exit(main())
