"""A fake OpenProject 18.0.1 web interface and the API v3 subset scripts/openproject-admin.py uses (no listener).

An instance is the transport of scripts/openproject_web.py: `fake(method, url, headers, body, timeout)` returns
(status, headers, body) and never follows a redirect. The pages carry the form fields, routes and data attributes
of the 18.0.1 templates the tool relies on (docs/reference/external/openproject-18-admin-forms.md): Rails CSRF
(`authenticity_token`, the `csrf-token` meta tag, `X-CSRF-Token`), `_method` for PATCH/PUT/DELETE, the session
cookie, the Turbo-Frame header the workflow matrix needs, the `Sec-Fetch-Site: same-origin` a session needs for an
API write. The model follows 18.0.1: a type's default variant uses a named workflow and a named form configuration;
a created type reuses the first workflow and form configuration in use (WorkPackageTypes::CreationWizard).

Secrets are sentinels (SENTINEL…) so a test can look for them in every output. Faults: `fail(method, regex)` answers
500 to the next matching request; `ignore(method, regex)` answers success but changes nothing (a read-back test);
`version`, `drop_field(path, name)` and `require_field(path, name)` change what the pages show.
"""
from __future__ import annotations

import base64
import html
import itertools
import json
import random
import re
import string
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
import openproject_config as oc  # noqa: E402

SENTINEL_PASSWORD = "SENTINELPASSWORD-admin-0123456789"
API = "/api/v3"


def esc(value) -> str:
    return html.escape(str(value), quote=True)


class Fake:
    def __init__(self, config: dict):
        self.config = config
        self.version = "18.0.1"
        self.counter = itertools.count(1000)
        self.log: list[tuple[str, str]] = []
        self.writes: list[tuple[str, str]] = []
        self.passwords_seen: list[str] = []          # every password the fake was sent (sentinel check)
        self.secrets_issued: list[str] = []          # cookies, CSRF tokens, API tokens the fake handed out
        self.outbox: list[str] = []                  # every password a mail of OpenProject's would carry
        self.signed_in: list[tuple[str, str]] = []   # (login, password) of each successful sign-in
        self.failures: list[tuple[str, re.Pattern]] = []
        self.ignored: list[tuple[str, re.Pattern]] = []
        self.short_collections = False   # a fault: an API collection answers one element fewer than its total
        self.archive_ignored: set[str] = set()   # a fault: a PATCH active:false of these identifiers answers 200, archives nothing
        self.dropped: dict[str, set[str]] = {}
        self.required: dict[str, set[str]] = {}
        self.random_password_checked = False        # a variant: the random-password box rendered checked
        self.matrix_keys: list[str] = []             # the box names every matrix PATCH sent
        self.matrix_readonly = False                 # a variant: every matrix box disabled (a read-only matrix)
        self.disabled: dict[str, set[str]] = {}       # a variant: controls a page renders disabled (path → names)
        self.consent_required = False
        self.readonly_enterprise = False             # Status.can_readonly?: the Enterprise feature readonly_work_packages
        self.disabled_sent: list[tuple[str, str, str]] = []   # a field sent that the form rendered disabled
        self.token_auth_fault = None                 # 502, 401, 403 or "timeout" for every API-token request
        self.public_boxes = False                    # a variant: the role form shows the public permissions' boxes too
        self.password_keeps_invited = False          # a fault: a first password does not activate an invited user
        self.expire_after_generate = False           # a fault: the session ends right after a token is generated
        self.expire_on_revoke = False                # a fault: a revocation lands on the login page, nothing revoked
        self.echo_passwords = False                  # a fault: validation messages quote the submitted password
        self.membership_filters_ignored = False      # /api/v3/memberships answers every membership (a fault)
        self.tokens_unauthorized = False             # every API token answers 401 (a verification that fails)
        self.token_names_shown = True                # False: the tokens page shows no token names (other markup)
        self.token_list_unparsable = False           # True: neither names nor revoke paths in the list (other markup)
        self.sessions: dict[str, dict] = {}
        self.users = {1: {"id": 1, "login": "admin", "password": SENTINEL_PASSWORD, "admin": True, "status": "active",
                          "force": False, "firstname": "Open", "lastname": "Admin", "mail": "admin@example.invalid"}}
        self.tokens: dict[int, dict] = {}            # id -> {user, value, name}
        self.statuses = {}
        self.categories = ["to_do", "in_progress", "closed"]
        for name, category in (("New", "to_do"), ("In progress", "in_progress"), ("Closed", "closed"),
                               ("Rejected", "closed")):
            self._status(name, category, default=(name == "New"))
        self.workflows: dict[int, dict] = {}         # id -> {(role, tab): {(old, new)}}
        self.forms: dict[int, dict] = {}             # id -> {groups: [{key, id, items}], inactive: [items]}
        self.attr_ids: dict[tuple[int, str], int] = {}
        self.types: dict[int, dict] = {}
        for name in ("Task", "Milestone", "Feature", "Epic", "User story", "Bug"):
            self._type(name, seeded=True)
        self.roles: dict[int, dict] = {}
        for name in ("Non member", "Anonymous", "Member", "Reader", "Project admin"):
            self.roles[next(self.counter)] = {"name": name, "permissions": {"view_project"}}
        # roles_controller#new pre-checks the Non member role's permissions: ones no DokuLab role holds
        self.role_named("Non member")[1]["permissions"] = {"view_project", "delete_work_packages", "manage_members"}
        self.fields: dict[int, dict] = {}
        self.projects: dict[int, dict] = {}
        for ident in ("demo-project", "your-scrum-project"):
            self._project(ident, ident.replace("-", " ").title(), types=["Task", "Milestone", "Bug"])
        self.memberships: dict[int, dict] = {}
        self.grids: dict[int, dict] = {}
        self.queries: dict[int, dict] = {}
        # the role form's boxes: 18.0.1 assignable_permissions, public ones left out; a save adds every public one
        self.public = oc.public_permissions()
        self.permissions = sorted(({p for spec in config["roles"].values() for p in spec["permissions"]}
                                   | {"view_work_packages", "delete_work_packages", "manage_members", "edit_project"})
                                  - self.public)

    # -- model -----------------------------------------------------------------------------------------------------
    def _status(self, name, category, default=False, excluded=False):
        sid = next(self.counter)
        if default:
            for s in self.statuses.values():
                s["default"] = False
        self.statuses[sid] = {"id": sid, "name": name, "category": category, "default": default,
                              "excluded": excluded, "readonly": False, "done_ratio": "0", "color": ""}
        return sid

    def _type(self, name, seeded=False):
        tid = next(self.counter)
        if seeded:   # the seeder gives each seeded type its own workflow and form configuration
            wid, fid = next(self.counter), next(self.counter)
            self.workflows[wid] = {}
            self.forms[fid] = {"groups": [{"key": "details", "id": next(self.counter), "items": ["priority"]},
                                          {"key": "people", "id": next(self.counter), "items": ["assignee"]}],
                               "inactive": []}
        else:        # CreationWizard: reuse the first workflow in use and the first form configuration
            wid = min(t["workflow"] for t in self.types.values())
            fid = min(self.forms)
        self.types[tid] = {"id": tid, "name": name, "workflow": wid, "form": fid}
        return tid

    def _project(self, ident, name, types=()):
        pid = next(self.counter)
        self.projects[pid] = {"id": pid, "identifier": ident, "name": name,
                              "types": {t["id"] for t in self.types.values() if t["name"] in types}}
        return pid

    def add_project(self, ident, name, admin_member=False, parent=None, archived=False):
        pid = self._project(ident, name, types=["Task", "Bug"])
        self.projects[pid]["parent"] = parent
        self.projects[pid]["archived"] = archived
        if admin_member:
            self.memberships[next(self.counter)] = {"project": pid, "principal": 1}
        return pid

    def add_user(self, login, status="invited", admin=False):
        uid = next(self.counter)
        self.users[uid] = {"id": uid, "login": login, "password": None, "admin": admin, "status": status,
                           "force": False, "firstname": "DokuLab", "lastname": login, "mail": f"{login}@agents.invalid"}
        return uid

    def structure_apply(self, prefix: str = ""):
        """What make openproject-structure-apply leaves: the projects and the invited accounts."""
        projects = self.config["projects"]
        idents = [projects["parent"]["identifier"]] + [s["identifier"] for s in projects["repositories"].values()]
        for ident in idents:
            if not any(p["identifier"] == prefix + ident for p in self.projects.values()):   # a scratch name is tagged
                self.add_project(prefix + ident, (f"[{prefix.rstrip('-')}] " if prefix else "") + ident, admin_member=True)
        for spec in self.config["users"].values():
            if not any(u["login"] == spec["login"] for u in self.users.values()):
                self.add_user(spec["login"])

    def form_attr(self, fid, key) -> int:
        if (fid, key) not in self.attr_ids:
            self.attr_ids[(fid, key)] = next(self.counter)
        return self.attr_ids[(fid, key)]

    # -- faults ----------------------------------------------------------------------------------------------------
    def fail(self, method, pattern, skip=0):
        """Answer 500 once to the request that matches, after `skip` matching requests went through."""
        self.failures.append([method, re.compile(pattern), skip])

    def ignore(self, method, pattern):
        self.ignored.append((method, re.compile(pattern)))

    def drop_field(self, path, name):
        self.dropped.setdefault(path, set()).add(name)

    def require_field(self, path, name):
        self.required.setdefault(path, set()).add(name)

    def disable_field(self, path, name):
        self.disabled.setdefault(path, set()).add(name)

    # -- HTTP --------------------------------------------------------------------------------------------------------
    def __call__(self, method, url, headers, body, timeout):
        parts = urllib.parse.urlsplit(url)
        path, query = parts.path, urllib.parse.parse_qs(parts.query, keep_blank_values=True)
        headers = {k.lower(): v for k, v in headers.items()}
        self.log.append((method, path))
        form = urllib.parse.parse_qs((body or b"").decode(), keep_blank_values=True) \
            if headers.get("content-type", "").startswith("application/x-www-form-urlencoded") else {}
        verb = (form.get("_method", [method])[0] or method).upper()
        for i, (m, rx, skip) in enumerate(self.failures):
            if m == verb and rx.search(path):
                if skip:
                    self.failures[i][2] -= 1
                    break
                del self.failures[i]
                return self.page(500, "<p class=\"flash error\">Internal error</p>", None)
        self.session_id = None
        cookie = headers.get("cookie", "")
        match = re.search(r"_open_project_session=([^;]+)", cookie)
        session = self.sessions.get(match.group(1)) if match else None
        self.session = session
        self.user = self.users.get(session["user"]) if session and session.get("user") else None
        if path.startswith(API):
            return self.api(verb, path[len(API):] or "/", query, headers, body)
        if verb != "GET":
            token = (form.get("authenticity_token") or [headers.get("x-csrf-token")])[0]
            if not session or token != session["csrf"]:
                return self.page(422, "<p class=\"flash error\">Invalid authenticity token</p>", session)
            self.writes.append((verb, path))
            for i, (m, rx) in enumerate(self.ignored):
                if m == verb and rx.search(path):
                    del self.ignored[i]
                    return self.redirect("/", session)
        if path in ("/login",):
            return self.login(verb, form, session)
        if session is None:
            session = self.new_session()
        if not self.user:
            return self.redirect("/login", session)
        return self.route(verb, path, query, form, headers, session)

    def new_session(self, user=None):
        sid = f"SENTINELCOOKIE{next(self.counter)}abcdefghijklmnopqrstuvwxyz"
        csrf = f"SENTINELCSRF{next(self.counter)}ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef+/="
        self.secrets_issued += [sid, csrf]
        self.sessions[sid] = {"id": sid, "csrf": csrf, "user": user, "new": True}
        return self.sessions[sid]

    def cookie(self, session):
        if session and session.pop("new", False):
            return [("Set-Cookie", f"_open_project_session={session['id']}; path=/; HttpOnly; secure")]
        return []

    def page(self, status, content, session, full=True):
        meta = f'<meta name="csrf-token" content="{esc(session["csrf"])}">' if session and full else ""
        text = f"<html><head>{meta}</head><body>{content}</body></html>" if full else content
        return status, [("Content-Type", "text/html")] + self.cookie(session), text.encode()

    def redirect(self, location, session, status=302):
        return status, [("Location", location)] + self.cookie(session), b""

    def form_html(self, path, action, fields, method="post", rails_method=None):
        """fields: (kind, name, value, extra); dropped/required fields per page path applied."""
        out = [f'<form action="{esc(action)}" method="{method}">',
               f'<input type="hidden" name="authenticity_token" value="{esc(self.session_csrf)}">']
        if rails_method:
            out.append(f'<input type="hidden" name="_method" value="{rails_method}">')
        for kind, name, value, extra in fields:
            if name in self.dropped.get(path, set()):
                continue
            off = ' disabled="disabled"' if (extra == "disabled" or name in self.disabled.get(path, set())) else ""
            if kind == "checkbox":   # disabled: the box and its hidden companion (as 18.0.1 renders them)
                out.append(f'<input type="hidden" name="{esc(name)}" value="0"{off}>'
                           f'<input{off} type="checkbox" name="{esc(name)}" value="1"{" checked" if value else ""}>')
            elif kind == "box":       # a checkbox of a list (role[permissions][])
                out.append(f'<input{off} type="checkbox" name="{esc(name)}" value="{esc(value)}"'
                           f'{" checked" if extra else ""}>')
            elif kind == "textarea":
                out.append(f'<textarea{off} name="{esc(name)}">{esc(value)}</textarea>')
            elif kind == "radio":
                out.append(f'<input{off} type="radio" name="{esc(name)}" value="{esc(value)}"{" checked" if extra else ""}>')
            elif kind == "select":
                opts = "".join(f'<option value="{esc(v)}"{" selected" if v == value else ""}>{esc(v)}</option>'
                               for v in extra)
                out.append(f'<select{off} name="{esc(name)}">{opts}</select>')
            else:
                req = " required" if extra == "required" else ""
                out.append(f'<input{off if kind != "hidden" else ""} type="{kind}" name="{esc(name)}" value="{esc(value)}"{req}>')
        for name in self.required.get(path, set()):
            out.append(f'<input type="text" name="{esc(name)}" value="" required>')
        out.append('<input type="submit" name="commit" value="Save"></form>')
        return "".join(out)

    # -- sign-in -----------------------------------------------------------------------------------------------------
    def login(self, verb, form, session):
        if verb == "GET":
            session = session or self.new_session()
            self.session_csrf = session["csrf"]
            return self.page(200, self.form_html("/login", "/login", [("text", "username", "", "required"),
                                                                     ("password", "password", "", "required"),
                                                                     ("hidden", "back_url", "/", None)]), session)
        password = form.get("password", [""])[0]
        self.passwords_seen.append(password)
        user = next((u for u in self.users.values() if u["login"] == form.get("username", [""])[0]), None)
        if not user or user["password"] is None or user["password"] != password or user["status"] != "active":
            self.session_csrf = session["csrf"]
            quoted = f" ({esc(password)})" if self.echo_passwords else ""
            return self.page(422, f'<div class="op-toast--content">Invalid user or password{quoted}</div>' +
                             self.form_html("/login", "/login", [("text", "username", "", None),
                                                                ("password", "password", "", None)]), session)
        if user["force"]:
            self.session_csrf = session["csrf"]
            return self.page(200, self.form_html("/login", "/account/change_password", [
                ("password", "password", "", None), ("password", "new_password", "", None),
                ("password", "new_password_confirmation", "", None)]), session)
        self.signed_in.append((user["login"], password))
        del self.sessions[session["id"]]
        fresh = self.new_session(user["id"])
        if self.consent_required:
            fresh["consent"] = False
            return self.redirect("/account/consent", fresh)
        return self.redirect("/my/page", fresh)

    # -- web routes ----------------------------------------------------------------------------------------------------
    def route(self, verb, path, query, form, headers, session):
        self.session_csrf = session["csrf"]
        admin = self.user["admin"]
        frame = "turbo-frame" in headers

        def ok(content, full=True):
            return self.page(200, content, session, full)

        def deny():
            return self.page(403, "<p class=\"flash error\">You are not authorized</p>", session)

        if path == "/my/page" or path == "/":
            return ok("<h1>My page</h1>")
        if path == "/account/consent":
            return ok(f'<form action="/account/confirm_consent" method="post"><input type="hidden" '
                      f'name="authenticity_token" value="{esc(session["csrf"])}"><input type="checkbox" '
                      'name="consent_check" value="1" required><input type="submit" value="Agree"></form>')
        if path == "/account/confirm_consent" and verb == "POST":
            if not form.get("consent_check", [""])[0]:
                return self.redirect("/logout", session)
            return self.redirect("/my/page", session)
        if path == "/logout":
            self.sessions.pop(session["id"], None)
            return self.redirect("/login", None)
        # access tokens (any signed-in user, their own)
        if path == "/my/access_tokens" and self.token_list_unparsable:
            rows = "".join(f'<li>{esc(t["name"])}<button data-token="{tid}">Revoke</button></li>'
                           for tid, t in self.tokens.items() if t["user"] == self.user["id"])
            return ok(f"<h1>Access tokens</h1><ul>{rows}</ul>")
        if path == "/my/access_tokens":
            # op_primer/border_box_row_component.html.erb: the main column (token_name) first, as the row header
            rows = "".join(f'<div class="Box-row"><div class="op-border-box-grid__row-item token_name" '
                           f'role="{"rowheader" if self.token_names_shown else "cell"}" aria-colindex="1">'
                           f'{esc(t["name"])}</div><div class="op-border-box-grid__row-item created_at" role="cell" '
                           f'aria-colindex="2">12/07/2026 10:00 AM</div><div class="op-border-box-grid__row-action" '
                           f'role="cell"><a href="/my/access_tokens/{tid}/revoke_api_key"'
                           f' data-turbo-method="delete">Revoke</a></div></div>'
                           for tid, t in self.tokens.items() if t["user"] == self.user["id"])
            return ok(f"<h1>Access tokens</h1>{rows}")
        if path == "/my/access_tokens/dialog":
            return ok("<turbo-stream action=\"dialog\"><template>" + self.form_html(
                path, "/my/access_tokens/generate_api_key",
                [("text", "token_api[token_name]", "", "required"),
                 ("select", "token_api[expiry]", "2027-01-06", ["2027-01-06", "custom", "never"])]) +
                "</template></turbo-stream>", full=False)
        if path == "/my/access_tokens/generate_api_key" and verb == "POST":
            if form.get("token_api[expiry]", [""])[0] != "never" or not form.get("token_api[token_name]", [""])[0]:
                return self.page(400, "<p class=\"flash error\">Name can't be blank</p>", session, False)
            name = form["token_api[token_name]"][0]
            if any(t["user"] == self.user["id"] and t["name"] == name for t in self.tokens.values()):
                # api_tokens/create_contract.rb#token_name_is_unique
                return self.page(400, '<div class="FormControl-inlineValidation">This token name is already in use, please select a different one</div>',
                                 session, False)
            tid = next(self.counter)
            value = f"SENTINELAPITOKEN{tid:06d}0123456789abcdef0123456789abcdef0123456789"
            self.secrets_issued.append(value)
            self.tokens[tid] = {"user": self.user["id"], "value": value, "name": form["token_api[token_name]"][0]}
            if self.expire_after_generate:   # a fault: the session ends right after the token is made
                self.sessions.pop(session["id"], None)
            return ok(f'<turbo-stream action="dialog"><template><input type="text" name="openproject_api_access_token" '
                      f'value="{value}" readonly></template></turbo-stream>', full=False)
        m = re.fullmatch(r"/my/access_tokens/(\d+)/revoke_api_key", path)
        if m and verb == "DELETE":
            token = self.tokens.get(int(m.group(1)))
            if not token or token["user"] != self.user["id"]:
                return self.page(404, "not found", session)
            if self.expire_on_revoke:   # a fault: the session ended; the revocation is not made
                self.sessions.pop(session["id"], None)
                return self.redirect("/login", None, 303)
            del self.tokens[int(m.group(1))]
            return self.redirect("/my/access_tokens", session, 303)
        if not admin:
            return deny()
        # statuses
        if path == "/statuses/new":
            return ok(self.status_form(path, "/statuses", None))
        if path == "/statuses" and verb == "POST":
            name = form.get("status[name]", [""])[0]
            if not name or any(s["name"] == name for s in self.statuses.values()):
                return self.page(422, '<div class="errorExplanation">Name has already been taken</div>', session)
            if "status[is_readonly]" in form and not self.readonly_enterprise:
                self.disabled_sent.append(("POST", path, "status[is_readonly]"))
            sid = self._status(name, form["status[category]"][0], form.get("status[is_default]", ["0"])[-1] == "1",
                               form.get("status[excluded_from_totals]", ["0"])[-1] == "1")
            self.statuses[sid]["readonly"] = (self.readonly_enterprise
                                              and form.get("status[is_readonly]", ["0"])[-1] == "1")
            return self.redirect("/statuses", session)
        if path == "/statuses":
            return ok("<h1>Statuses</h1>")
        m = re.fullmatch(r"/statuses/(\d+)(/edit)?", path)
        if m:
            status = self.statuses[int(m.group(1))]
            if m.group(2):
                return ok(self.status_form(path, f"/statuses/{status['id']}", status))
            if verb == "PATCH":
                # a browser sends nothing for a disabled box; the fake records it if the tool does
                if "status[is_default]" in form and status["default"]:
                    self.disabled_sent.append(("PATCH", path, "status[is_default]"))
                if "status[is_readonly]" in form and (status["default"] or not self.readonly_enterprise):
                    self.disabled_sent.append(("PATCH", path, "status[is_readonly]"))
                if form.get("status[is_default]", ["0"])[-1] == "1":   # after_save :unmark_old_default_value
                    for s in self.statuses.values():
                        s["default"] = False
                    status["default"] = True
                status.update(name=form["status[name]"][0], category=form["status[category]"][0],
                              excluded=form.get("status[excluded_from_totals]", ["0"])[-1] == "1")
                if self.readonly_enterprise and not status["default"]:
                    status["readonly"] = form.get("status[is_readonly]", ["0"])[-1] == "1"
                return self.redirect("/statuses", session, 303)
        # types
        if path == "/types/creation_wizard/new":   # creation_wizard_controller#new: the start step has no form
            if query.get("step", [""])[0] != "details":
                return ok('<h1>New type</h1><a href="/types">Cancel</a>'
                          '<a href="/types/creation_wizard/new?step=details">Next</a>')
            return ok(self.form_html(path, "/types/creation_wizard", [   # the fields the live wizard showed
                ("text", "type[name]", "", "required"), ("textarea", "type[description]", "", None),
                ("hidden", "type[color_id]", "", None), ("checkbox", "type[is_milestone]", False, None),
                ("checkbox", "type[is_in_roadmap]", True, None),
                ("checkbox", "type[allow_project_variants]", True, None)]))   # pre-checked: the tool must say no
        if path == "/types/creation_wizard" and verb == "POST":
            name = form.get("type[name]", [""])[0]
            if not name or any(t["name"] == name for t in self.types.values()):
                return self.page(422, '<div class="errorExplanation">Name has already been taken</div>', session)
            tid = self._type(name)
            self.types[tid]["allow_project_variants"] = form.get("type[allow_project_variants]", ["0"])[-1] == "1"
            return self.redirect(f"/types/{tid}/creation_wizard?step=defaults", session, 303)
        m = re.fullmatch(r"/types/(\d+)/creation_wizard", path)
        if m:   # the next step (defaults); the type exists already
            return ok("<h1>Defaults</h1>")
        m = re.fullmatch(r"/types/(\d+)/form_configuration/edit", path)
        if m:
            t = self.types[int(m.group(1))]
            return ok(f'<div class="inset"><a href="/forms/{t["form"]}/edit" data-turbo-frame="_top">Edit form</a></div>')
        m = re.fullmatch(r"/types/(\d+)/workflow/matrix", path)
        if m:
            if not frame:
                return self.redirect(f"/types/{m.group(1)}/workflow/edit", session)
            t = self.types[int(m.group(1))]
            return ok(f'<div class="inset"><a href="/workflows/{t["workflow"]}/edit" data-turbo-frame="_top">Edit</a></div>',
                      full=False)
        m = re.fullmatch(r"/types/(\d+)/projects/edit", path)
        if m:
            return ok("<h1>Projects</h1>")
        m = re.fullmatch(r"/types/(\d+)/projects/link", path)
        if m and verb == "POST":
            tid = int(m.group(1))
            ids = [int(json.loads(v)["nodeId"]) for v in form.get("project_ids[]", [])]
            if not ids:
                return self.page(422, "<p class=\"flash error\">Select a project</p>", session, False)
            for pid in ids:
                self.projects[pid]["types"].add(tid)
            return ok('<turbo-stream action="update"></turbo-stream>', full=False)
        # roles
        if path == "/admin/roles/new":
            return ok(self.role_form(path, "/admin/roles", None))
        if path == "/admin/roles" and verb == "POST":
            name = form.get("role[name]", [""])[0]
            if not name or any(r["name"] == name for r in self.roles.values()):
                return self.page(422, '<div class="errorExplanation">Name has already been taken</div>', session)
            permissions, unmet = self.role_save(form)
            if unmet:
                return self.page(422, f'<div class="errorExplanation">{esc(unmet)}</div>', session)
            self.roles[next(self.counter)] = {"name": name, "permissions": permissions}
            return self.redirect("/admin/roles", session)
        if path == "/admin/roles":
            return ok("<h1>Roles</h1>")
        m = re.fullmatch(r"/admin/roles/(\d+)(/edit)?", path)
        if m:
            role = self.roles[int(m.group(1))]
            if m.group(2):
                return ok(self.role_form(path, f"/admin/roles/{m.group(1)}", role))
            if verb == "PATCH":
                permissions, unmet = self.role_save(form)
                if unmet:
                    return self.page(422, f'<div class="errorExplanation">{esc(unmet)}</div>', session)
                role.update(name=form["role[name]"][0], permissions=permissions)
                return self.redirect("/admin/roles", session, 303)
        # custom fields
        base = "/admin/settings/work_package_custom_fields"
        if path == base and verb == "GET":
            links = "".join(f'<a href="{base}/{fid}/edit">{esc(f["name"])}</a>' for fid, f in self.fields.items())
            return ok(f"<h1>Custom fields</h1>{links}")
        if path == f"{base}/new":
            return ok(self.field_form(path, base, None))
        if path == base and verb == "POST":
            if form.get("type", [""])[0] != "WorkPackageCustomField":
                return self.page(422, '<div class="errorExplanation">Type is invalid</div>', session)
            fid = next(self.counter)
            self.fields[fid] = self.field_from(form)
            return self.redirect(f"{base}/{fid}/edit", session)
        m = re.fullmatch(base + r"/(\d+)(/edit)?", path)
        if m:
            field = self.fields[int(m.group(1))]
            if m.group(2):
                return ok(self.field_form(path, f"{base}/{m.group(1)}", field))
            if verb == "PATCH":
                field.update({k: v for k, v in self.field_from(form).items() if k != "format"})
                return self.redirect(f"{base}/{m.group(1)}/edit", session, 303)
        # form configurations
        m = re.fullmatch(r"/forms/(\d+)/edit", path)
        if m:
            return ok(self.form_editor(int(m.group(1))))
        m = re.fullmatch(r"/forms/(\d+)/attributes/(\d+)/move", path)
        if m and verb == "PUT":
            fid, aid = int(m.group(1)), int(m.group(2))
            key = next((k for (f, k), i in self.attr_ids.items() if f == fid and i == aid), None)
            group = next((g for g in self.forms[fid]["groups"] if str(g["id"]) == form.get("list_id", [""])[0]), None)
            if key is None or group is None or form.get("list_type", [""])[0] != "attribute" or "prev_id" not in form:
                return self.page(422, '<p class="flash error">Invalid move</p>', session, False)
            for g in self.forms[fid]["groups"]:
                if key in g["items"]:
                    g["items"].remove(key)
            if key in self.forms[fid]["inactive"]:
                self.forms[fid]["inactive"].remove(key)
            group["items"].append(key)
            return ok('<turbo-stream action="morph"></turbo-stream>', full=False)
        # workflows
        m = re.fullmatch(r"/workflows/(\d+)/matrix", path)
        if m:
            wid = int(m.group(1))
            if wid not in self.workflows:   # live: an unknown workflow answers 500
                return self.page(500, "<h1>Internal error</h1>", session)
            if verb == "GET":
                if not frame:               # live: without the Turbo-Frame header, 500 (run 3)
                    return self.page(500, "<h1>Internal error</h1>", session)
                rid, tab = int(query["role_ids[]"][0]), query.get("tab", ["always"])[0]
                have = self.workflows[wid].get((rid, tab), set())
                # matrix_context.rb: the axes are the role's saved statuses on the tab plus the requested ones; a pair
                # touching a requested status not saved (added_status_ids) is rendered checked (newly_added?)
                saved = sorted({s for pair in have for s in pair})
                added = [int(s) for s in query.get("status_ids[]", []) if int(s) not in saved]
                shown = saved + added
                off = " disabled" if self.matrix_readonly else ""   # matrix_table_component.html.erb:176
                boxes = "".join(f'<input id="status_{a}_{b}" data-checkable-target="checkbox" type="checkbox"{off} '
                                f'value="{tab}"{" checked" if (a, b) in have or a in added or b in added else ""} '
                                f'name="status[{a}][{b}][]">'
                                for a in shown for b in shown)
                return ok(f'<turbo-frame id="workflow-table">{boxes}</turbo-frame>', full=False)
            if verb == "PATCH":
                rids, tab = [int(r) for r in form.get("role_ids[]", [])], form.get("tab", [""])[0]
                if tab not in ("always", "author", "assignee") or not rids:
                    return self.page(422, '<p class="flash error">Unsuccessful update</p>', session, False)
                pairs = set()
                for key in form:   # matrix_update_service.rb#matrix: only the keys count (both forms work)
                    mm = re.fullmatch(r"status\[(\d+)\]\[(\d+)\](\[\])?", key)
                    if mm:
                        pairs.add((int(mm.group(1)), int(mm.group(2))))
                        self.matrix_keys.append(key)
                for rid in rids:
                    self.workflows[wid][(rid, tab)] = pairs
                return ok('<turbo-stream action="update"></turbo-stream>', full=False)
        # users
        m = re.fullmatch(r"/users/(\d+)(/edit)?", path)
        if m:
            user = self.users[int(m.group(1))]
            if m.group(2):   # as live run 3 read it: the avatar form first, then the account form
                own = user["id"] == self.user["id"]   # attributes_form.rb:73, and the login on one's own account
                avatar = self.form_html(path, f"/users/{user['id']}/avatar/update_settings", [
                    ("radio", "avatar_type", "gravatar", True), ("radio", "avatar_type", "text", False),
                    ("text", "avatar_text", "", None)], rails_method="patch")
                return ok(avatar + self.form_html(path, f"/users/{user['id']}", [
                    ("text", "user[login]", user["login"], "disabled" if own else "required"),
                    ("checkbox", "user[admin]", user["admin"], "disabled" if own else None),
                    ("text", "user[firstname]", user["firstname"], None),
                    ("text", "user[lastname]", user["lastname"], None), ("text", "user[mail]", user["mail"], None),
                    ("select", "user[language]", "", ["", "en", "de"]), ("select", "user[department_id]", "", [""]),
                    ("select", "user[ldap_auth_source_id]", "", [""]),
                    ("box", "user[assign_random_password]", "1", self.random_password_checked),
                    ("password", "user[password]", "", None), ("password", "user[password_confirmation]", "", None),
                    ("box", "send_information", "1", False),
                    ("checkbox", "user[force_password_change]", user["force"], None),
                    ("select", "pref[time_zone]", "", ["", "Etc/UTC"]), ("select", "pref[theme]", "light", ["light", "dark"]),
                    ("checkbox", "pref[disable_keyboard_shortcuts]", False, None)], rails_method="put"))
            if verb == "PUT":   # users/_general.html.erb: settings_primer_form_with(method: :put)
                password = form.get("user[password]", [""])[0]
                if form.get("user[assign_random_password]", ["0"])[-1] == "1":   # the server generates and mails one
                    password = "".join(random.choice(string.ascii_letters) for _ in range(16))
                    self.outbox.append(password)
                    form["user[password_confirmation]"] = [password]
                if form.get("user[admin]", ["0"])[-1] == "1":
                    user["admin"] = True
                user["force"] = form.get("user[force_password_change]", ["0"])[-1] == "1"
                if password:
                    self.passwords_seen.append(password)
                    if password != form.get("user[password_confirmation]", [""])[0] or len(password) < 10:
                        return self.page(422, '<div class="errorExplanation">Password is invalid</div>', session)
                    if self.echo_passwords:   # a fault: the validation message quotes the password
                        return self.page(422, f'<div class="errorExplanation">Password {esc(password)} of '
                                         f'{esc(user["login"])} is too common</div>', session)
                    user["password"] = password
                    if user["status"] == "invited":   # users_controller#update: activates, forces a change, mails it
                        user["status"] = "invited" if self.password_keeps_invited else "active"
                        user["force"] = True
                        self.outbox.append(password)
                    elif form.get("send_information", ["0"])[-1] == "1":
                        self.outbox.append(password)
                return self.redirect(f"/users/{user['id']}/edit", session)
        # boards
        m = re.fullmatch(r"/projects/([a-z0-9-]+)/boards(/new|/\d+)?", path)
        if m:
            project = next((p for p in self.projects.values() if p["identifier"] == m.group(1)), None)
            if project is None:
                return self.page(404, "not found", session)
            if m.group(2) == "/new":
                return ok(self.form_html(path, f"/projects/{project['identifier']}/boards", [
                    ("text", "boards_grid[name]", "", "required")] + [
                    ("radio", "boards_grid[attribute]", v, v == "basic")   # boards_helper.rb#board_types
                    for v in ("basic", "status", "assignee", "version", "subproject", "subtasks")]))
            if m.group(2) is None and verb == "POST":
                if form.get("boards_grid[attribute]", [""])[0] != "status":
                    return self.page(422, "unsupported", session)
                default = next(s for s in self.statuses.values() if s["default"])
                qid = next(self.counter)
                self.queries[qid] = {"name": default["name"], "project": project["id"], "status": default["id"]}
                gid = next(self.counter)
                self.grids[gid] = {"id": gid, "name": form["boards_grid[name]"][0],
                                   "scope": f"/projects/{project['identifier']}/boards", "rowCount": 1, "columnCount": 4,
                                   "widgets": [{"_type": "GridWidget", "id": next(self.counter),
                                                "identifier": "work_package_query", "startRow": 1, "endRow": 2,
                                                "startColumn": 1, "endColumn": 2,
                                                "options": {"queryId": qid, "filters": [
                                                    {"status_id": {"operator": "=", "values": [str(default["id"])]}}]}}]}
                return self.redirect(f"/projects/{project['identifier']}/boards/{gid}", session)
            return ok("<h1>Board</h1>")
        return self.page(404, "<p class=\"flash error\">Not found</p>", session)

    def status_form(self, path, action, status):
        status = status or {"name": "", "category": "to_do", "default": False, "excluded": False, "readonly": False,
                            "done_ratio": "0", "color": ""}
        return self.form_html(path, action, [
            ("text", "status[name]", status["name"], "required"),
            ("number", "status[default_done_ratio]", status["done_ratio"], "required"),
            *[("radio", "status[category]", c, c == status["category"]) for c in self.categories],
            # app/forms/statuses/form.rb: the default status's box is disabled (74, 126-128); read-only is disabled
            # without the Enterprise feature or on the default status (85, 130-135)
            ("checkbox", "status[is_default]", status["default"], "disabled" if status["default"] else None),
            ("checkbox", "status[is_readonly]", status["readonly"],
             "disabled" if status["default"] or not self.readonly_enterprise else None),
            ("checkbox", "status[excluded_from_totals]", status["excluded"], None),
            ("select", "status[color_id]", status["color"], ["", "1", "2"])],
            rails_method="patch" if status["name"] else None)

    def role_save(self, form) -> tuple[set[str], str]:
        """Roles::SetAttributesService adds every public permission; BaseContract refuses an unmet dependency."""
        permissions = {p for p in form.get("role[permissions][]", []) if p} | self.public
        catalogue = oc.permission_catalogue()
        for p in sorted(permissions):
            for d in (catalogue.get(p) or {}).get("dependencies", []):
                if d not in permissions:
                    return permissions, f"Permissions: {p} needs {d}"
        return permissions, ""

    def role_form(self, path, action, role):
        have = role["permissions"] if role else self.role_named("Non member")[1]["permissions"]
        fields = [("text", "role[name]", role["name"] if role else "", "required"),
                  ("hidden", "role[permissions][]", "", None),
                  *[("box", "role[permissions][]", p, p in have)
                    for p in self.permissions + (sorted(self.public) if self.public_boxes else [])]]
        if role is None:
            fields += [("checkbox", "global_role", False, None),
                       ("select", "copy_workflow_from", "", ["", *[str(r) for r in self.roles]])]
        return self.form_html(path, action, fields, rails_method="patch" if role else None)

    def field_form(self, path, action, field):
        field = field or {"name": "", "format": "string", "max_length": "", "regexp": "", "searchable": False,
                          "required": False, "is_filter": False}
        new = [("hidden", "type", "WorkPackageCustomField", None), ("hidden", "custom_field[field_format]", "string", None)]
        return self.form_html(path, action, (new if not field["name"] else []) + [   # custom_fields/details_form.rb
            ("text", "custom_field[name]", field["name"], "required"),
            ("number", "custom_field[min_length]", "", None),
            ("number", "custom_field[max_length]", field["max_length"], None),
            ("text", "custom_field[regexp]", field["regexp"], None),
            ("text", "custom_field[default_value]", "", None),
            ("checkbox", "custom_field[is_required]", field["required"], None),
            ("checkbox", "custom_field[is_filter]", field["is_filter"], None),
            ("checkbox", "custom_field[searchable]", field["searchable"], None),
            ("checkbox", "custom_field[admin_only]", False, None)],
            rails_method="patch" if field["name"] else None)

    def field_from(self, form):
        return {"name": form["custom_field[name]"][0], "format": form.get("custom_field[field_format]", ["string"])[0],
                "max_length": form.get("custom_field[max_length]", [""])[0],
                "regexp": form.get("custom_field[regexp]", [""])[0],
                "searchable": form.get("custom_field[searchable]", ["0"])[-1] == "1",
                "required": form.get("custom_field[is_required]", ["0"])[-1] == "1",
                "is_filter": form.get("custom_field[is_filter]", ["0"])[-1] == "1"}

    def form_editor(self, fid):
        conf = self.forms[fid]
        placed = {k for g in conf["groups"] for k in g["items"]}
        for cf in self.fields:     # reconcile_editor_records: a new custom field starts inactive
            key = f"custom_field_{cf}"   # CustomField#attribute_name, as the live editor shows it
            if key not in placed and key not in conf["inactive"]:
                conf["inactive"].append(key)
        out = []
        for g in conf["groups"]:
            items = "".join(f'<li data-attr-key="{k}" data-sortable-lists--item-id-value="{self.form_attr(fid, k)}">{k}</li>'
                            for k in g["items"])
            out.append(f'<div data-group-key="{g["key"]}" data-sortable-lists--item-id-value="{g["id"]}">'
                       f'<ul data-sortable-lists--list-type-value="attribute" data-sortable-lists--list-id-value="{g["id"]}">'
                       f'{items}</ul></div>')
        inactive = "".join(f'<li data-attr-key="{k}" data-sortable-lists--item-id-value="{self.form_attr(fid, k)}">{k}</li>'
                           for k in conf["inactive"])
        out.append(f'<div data-sortable-lists--list-type-value="inactive_attribute"><ul>{inactive}</ul></div>')
        return "".join(out)

    # -- API v3 ------------------------------------------------------------------------------------------------------
    def api(self, verb, path, query, headers, body):
        user = self.user
        auth = headers.get("authorization", "")
        if auth.startswith("Basic ") and self.token_auth_fault:   # a fault on every token-authenticated request
            if self.token_auth_fault == "timeout":
                raise TimeoutError("timed out")
            return self.json(self.token_auth_fault, {"_type": "Error", "message": "fault"})
        if auth.startswith("Basic "):
            login, _, value = base64.b64decode(auth[6:]).decode().partition(":")
            token = next((t for t in self.tokens.values() if t["value"] == value), None) if login == "apikey" else None
            if token is None or self.tokens_unauthorized:
                return self.json(401, {"_type": "Error", "message": "unauthenticated"})
            user = self.users[token["user"]]
        elif verb != "GET" and headers.get("sec-fetch-site") != "same-origin":
            user = None
        if user is None:
            return self.json(401, {"_type": "Error", "message": "unauthenticated"})
        if verb != "GET":
            self.writes.append((verb, API + path))
        payload = json.loads(body.decode()) if body else {}
        filters = json.loads(query.get("filters", ["[]"])[0])

        def coll(items):
            shown = items[:-1] if self.short_collections and items else items
            return self.json(200, {"_type": "Collection", "total": len(items), "count": len(shown),
                                   "_embedded": {"elements": shown}})

        if path == "/users/me":
            return self.json(200, self.user_json(user))
        if not user["admin"]:
            return self.json(403, {"_type": "Error", "message": "forbidden"})
        if path == "/":
            return self.json(200, {"_type": "Root", "instanceName": "fake", "coreVersion": self.version})
        if path == "/statuses":
            return coll([{"id": s["id"], "name": s["name"], "isDefault": s["default"]} for s in self.statuses.values()])
        if path == "/types":
            return coll([{"id": t["id"], "name": t["name"]} for t in self.types.values()])
        if path == "/roles":
            return coll([{"id": rid, "name": r["name"]} for rid, r in self.roles.items()])
        if path == "/users":
            login = next((f["login"]["values"][0] for f in filters if "login" in f), None)
            return coll([self.user_json(u) for u in self.users.values() if login in (None, u["login"])])
        if path == "/projects":   # without an `active` filter only active projects (the open question, pessimistic)
            active = next((f["active"]["values"] for f in filters if "active" in f), ["t"])
            return coll([self.project_json(p) for p in self.projects.values()
                         if ("f" if p.get("archived") else "t") in active])
        m = re.fullmatch(r"/projects/([^/]+)", path)
        if m:
            project = next((p for p in self.projects.values() if m.group(1) in (p["identifier"], str(p["id"]))), None)
            if project is None:
                return self.json(404, {"_type": "Error", "errorIdentifier": "NotFound"})
            if verb == "DELETE":
                del self.projects[project["id"]]
                return 204, [], b""
            if verb == "PATCH":   # only archiving is modelled: `active` (18.0.1 archives active subprojects with it)
                assert set(payload) == {"active"}, payload
                if payload["active"] is False and project["identifier"] in self.archive_ignored:
                    pass
                elif payload["active"] is False:
                    todo = [project["id"]]
                    while todo:
                        pid = todo.pop()
                        self.projects[pid]["archived"] = True
                        todo += [c["id"] for c in self.projects.values() if c.get("parent") == pid and not c.get("archived")]
                else:
                    project["archived"] = False
            return self.json(200, self.project_json(project))
        m = re.fullmatch(r"/projects/(\d+)/types", path)
        if m:
            return coll([{"id": t, "name": self.types[t]["name"]} for t in sorted(self.projects[int(m.group(1))]["types"])])
        if path == "/memberships":
            pid = next((int(f["project"]["values"][0]) for f in filters if "project" in f), None)
            principal = next((int(f["principal"]["values"][0]) for f in filters if "principal" in f), None)
            if self.membership_filters_ignored:   # a fault: the filters are not applied
                pid = principal = None
            return coll([{"id": mid, "_links": {"principal": {"href": f"{API}/users/{m_['principal']}"},
                                                "project": {"href": f"{API}/projects/{m_['project']}"}}}
                         for mid, m_ in self.memberships.items()
                         if pid in (None, m_["project"]) and principal in (None, m_["principal"])])
        m = re.fullmatch(r"/memberships/(\d+)", path)
        if m and verb == "DELETE":
            self.memberships.pop(int(m.group(1)), None)
            return 204, [], b""
        if path == "/grids":
            return coll([self.grid_json(g) for g in self.grids.values()])
        m = re.fullmatch(r"/grids/(\d+)", path)
        if m:
            grid = self.grids[int(m.group(1))]
            if verb == "PATCH":
                for w in payload["widgets"]:
                    if w.get("id") is None:
                        w["id"] = next(self.counter)
                    if not self.queries.get(int(w["options"]["queryId"])):
                        return self.json(422, {"_type": "Error", "message": "query not found"})
                grid.update(rowCount=payload["rowCount"], columnCount=payload["columnCount"], widgets=payload["widgets"])
            return self.json(200, self.grid_json(grid))
        if path == "/queries" and verb == "POST":
            qid = next(self.counter)
            values = payload["filters"][0]["_links"]["values"]
            self.queries[qid] = {"name": payload["name"], "status": int(values[0]["href"].rsplit("/", 1)[1])}
            return self.json(201, {"_type": "Query", "id": qid, "name": payload["name"]})
        return self.json(404, {"_type": "Error", "errorIdentifier": "NotFound"})

    def json(self, status, data):
        return status, [("Content-Type", "application/hal+json")], json.dumps(data).encode()

    def user_json(self, u):
        shown = {"_type": "User", "id": u["id"], "login": u["login"], "admin": u["admin"], "status": u["status"]}
        if u["admin"] is None:   # a test's answer without the flag (the admin tool must fail closed)
            shown.pop("admin")
        return shown

    def project_json(self, p):
        parent = {"href": f"{API}/projects/{p['parent']}"} if p.get("parent") else {"href": None}
        return {"_type": "Project", "id": p["id"], "identifier": p["identifier"], "name": p["name"],
                "_links": {"parent": parent}}

    def grid_json(self, g):
        return {"_type": "Grid", "id": g["id"], "name": g["name"], "rowCount": g["rowCount"],
                "columnCount": g["columnCount"], "widgets": g["widgets"], "_links": {"scope": {"href": g["scope"]}}}

    # -- views for the tests -------------------------------------------------------------------------------------------
    def status_named(self, name):
        return next(s for s in self.statuses.values() if s["name"] == name)

    def role_named(self, name):
        return next((rid, r) for rid, r in self.roles.items() if r["name"] == name)

    def type_named(self, name):
        return next(t for t in self.types.values() if t["name"] == name)
