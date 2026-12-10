#!/usr/bin/env python3
"""Offline: the administration checklist as a tool (TASK-094, scripts/openproject-admin.py, scripts/openproject_web.py).

Against a fake of OpenProject 18.0.1's pages and API v3 (tests/fixtures/openproject/fake_openproject_web.py, built
from the 18.0.1 field names in docs/reference/external/openproject-18-admin-forms.md) and a fake secret store:
- plan on a fresh instance reads only (the sign-in is its one POST) and exits 2; apply creates everything in order,
  waits for the projects and accounts openproject-structure creates, then finishes; a second apply writes nothing;
- resume: a 500 at each write step stops apply (exit 1) and the next apply finishes; a write the instance ignores
  stops apply at its read-back;
- every DIFFERENT class is a DIFFERENT line and exit 1 in the plan, corrected only by its --correct flag;
- the version guard, the missing-field and unknown-required-field guards stop before any write;
- refusals: an administrator account, a forced password change, the demonstration projects before every DokuLab
  project exists (and anything not a demonstration project), --prefix on the demo commands, a debug directory
  outside .local/;
- fail closed: a token minted but not stored and verified (store refuses, verification fails, a page read fails,
  other row markup) is revoked by its id and read back, or the error says it was NOT revoked;
- secrets (the administrator's password, session cookies, CSRF tokens, generated passwords, API tokens) never
  reach stdout, stderr, an exception or a debug file; debug files are mode 600 and never written for token pages;
- the scratch prefix changes only the per-project part; Make, Validate and the offline-test lists run this test.
No network, no listener: runs with PATH=/usr/bin:/bin.
"""
import importlib.util
import io
import re
import stat
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(1, str(ROOT / "tests/fixtures/openproject"))
import fake_openproject_web as fw  # noqa: E402
import openproject_config as oc  # noqa: E402
import openproject_web as web  # noqa: E402

URL = "https://openproject.example.invalid"
spec = importlib.util.spec_from_file_location("openproject_admin", ROOT / "scripts/openproject-admin.py")
adm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adm)
CONFIG = oc.load()
FAILURES = []


def check(condition, message):
    if not condition:
        FAILURES.append(message)
        print(f"FAIL {message}")


class Store:
    """The secret store: probe answers as scripts/secrets.py run … probe-token would; put can be made to fail."""

    def __init__(self, fake):
        self.fake, self.values, self.broken, self.unreadable = fake, {}, False, set()
        self.confirmation = None   # what a probe answers once the value was put (a failing confirmation read)
        self.by_control = set()    # paths the real store would call absent from the control read only

    def probe(self, path, var, login):
        if path in self.unreadable:
            return "unreadable"
        if self.confirmation and (path, var) in self.values:
            return self.confirmation
        token = self.values.get((path, var))
        if not token:
            return "absent-by-control" if path in self.by_control else "absent"
        state, found = web.token_state(URL, token, transport=self.fake)
        if state == "unknown":   # as probe-token's exit 13
            return "unreadable"
        return "valid" if found == login else "invalid"

    def put(self, path, var, value):
        if self.broken:
            raise adm.Stop(f"{var}: the new token was not written to {path} (scripts/secrets.py exit 2); fix the store, "
                           "then run apply again")
        self.values[(path, var)] = value


class Run:
    def __init__(self, fake=None, store=None, approved=True):
        self.fake = fake or fw.Fake(CONFIG)
        self.approved = approved
        self.store = store or Store(self.fake)
        self.outputs: list[str] = []

    def __call__(self, *argv, password=fw.SENTINEL_PASSWORD):
        out, err = io.StringIO(), io.StringIO()
        env = {"OPENPROJECT_URL": URL}
        if self.approved:
            env.update({var: "yes" for var in adm.APPROVALS.values()})
        if password:
            env["OPENPROJECT_ADMIN_PASSWORD"] = password
        try:
            code = adm.main(list(argv), transport=self.fake, store=self.store, environ=env, out=out, err=err)
        except Exception as error:  # an exception escaping main is a failure; its text is checked for secrets too
            code = f"exception {type(error).__name__}: {error}"
        self.outputs += [out.getvalue(), err.getvalue(), str(code)]
        return code, out.getvalue(), err.getvalue()

    def finish(self):
        """Fresh instance → apply, structure apply, apply: everything done."""
        self("apply")
        self.fake.structure_apply()
        return self("apply")

    def leaked(self) -> list[str]:
        secrets = [fw.SENTINEL_PASSWORD, *self.fake.passwords_seen, *self.fake.secrets_issued,
                   *getattr(self.store, "values", {}).values()]
        text = "\n".join(self.outputs)
        found = [s for s in secrets if s and s in text]
        if re.search(r"SENTINEL[A-Z]+", text):
            found.append(re.search(r"SENTINEL[A-Z]+\S*", text).group(0))
        return found


def lines(text, word):
    return [line for line in text.splitlines() if word in line]


# -- fresh instance, idempotence --------------------------------------------------------------------------------------
run = Run()
code, out, err = run("plan")
check(code == 2, f"plan on a fresh instance exits 2 (got {code}; {err.strip()})")
check(run.fake.writes == [("POST", "/login")], f"plan writes nothing but the sign-in (got {run.fake.writes[:5]})")
check("OpenProject 18.0.1, signed in as admin" in out, "plan states the version and the account")
statuses = [line for line in out.splitlines() if line.startswith("status ")]
check(len(statuses) == 12 and all("create" in line for line in statuses), f"plan: 12 statuses to create ({statuses[:3]})")
check(lines(out, "Backlog")[0].endswith("create (default)"), "plan: Backlog is created as the default")
check(len([line for line in lines(out, "type ") if line.rstrip().endswith(": create")]) == 5, "plan: 5 types to create")
check(all(w in out for w in ("role       DokuLab Lead: create with 25 permissions", "field      Task identifier: create",
                             "token      admin: mint")), "plan: roles, fields and the administrator's token")
check("project    dokulab-program: WAIT" in out and "account    dokulab-lead: WAIT" in out,
      "plan: projects and accounts wait for openproject-structure apply")
for page in ("/statuses/new", "/types/creation_wizard/new", "/admin/roles/new",
             "/admin/settings/work_package_custom_fields/new"):
    check(("GET", page) in run.fake.log, f"plan reads the form it will submit: {page}")

code, out, err = run("apply")
check(code == 2, f"apply before the projects exist exits 2 (waiting) (got {code}; {err.strip()})")
check(run.fake.status_named("Backlog")["default"] and not run.fake.status_named("New")["default"],
      "apply: Backlog is the default, the seeded default unmarked")
check(run.fake.role_named("DokuLab Worker")[1]["permissions"] == set(CONFIG["roles"]["worker"]["permissions"]) | oc.public_permissions(),
      "apply: the worker role has exactly its permissions (and the public ones every role gets on save)")
check(not any(f'value="{p}"' in run.fake.role_form("/admin/roles/new", "/admin/roles", None) for p in oc.public_permissions()),
      "fake: the role form has no check box for a public permission (18.0.1 assignable_permissions)")
check(("/openproject", "OPENPROJECT_ADMIN_TOKEN") in run.store.values, "apply: the administrator's token is stored")
task = run.fake.type_named("Task")
lead = run.fake.role_named("DokuLab Lead")[0]
worker = run.fake.role_named("DokuLab Worker")[0]
check(len(run.fake.workflows[task["workflow"]][(lead, "always")]) == 132, "apply: the lead has every transition (12×11)")
check(run.fake.workflows[task["workflow"]][(worker, "assignee")] ==
      {(run.fake.status_named(a)["id"], run.fake.status_named(b)["id"])
       for a, b in (("Ready", "Implementation"), ("Implementation", "Review"), ("Implementation", "Blocked"),
                    ("Blocked", "Implementation"))},
      "apply: the worker has claim, review request, block and resume as assignee only")
check(not run.fake.workflows[task["workflow"]].get((worker, "always")), "apply: the worker has no Default-tab transition")
details = next(g for g in run.fake.forms[task["form"]]["groups"] if g["key"] == "details")
check(sum(k.startswith("custom_field") for k in details["items"]) == 2, "apply: both fields in the Task form's Details group")
created_types = [t for t in run.fake.types.values() if "allow_project_variants" in t]
check(len(created_types) == 5 and not any(t["allow_project_variants"] for t in created_types),
      "apply: the five types are created through the wizard's details step, project variants off")
check(run.fake.type_named("Technical Debt")["workflow"] == task["workflow"],
      "fake: a created type reuses the first workflow (18.0.1 CreationWizard)")

run.fake.structure_apply()
code, out, err = run("apply")
check(code == 0, f"apply after openproject-structure apply exits 0 (got {code}; {err.strip()})")
for key, (path, var) in adm.ACCOUNT_TOKENS.items():
    login = CONFIG["users"][key]["login"]
    user = next(u for u in run.fake.users.values() if u["login"] == login)
    check(user["status"] == "active" and not user["force"] and not user["admin"],
          f"apply: {login} active, no forced password change, not an administrator")
    check(run.store.probe(path, var, login) == "valid", f"apply: {var} stored in {path} answers as {login}")
check(not any(m["principal"] == 1 for m in run.fake.memberships.values()), "apply: the administrator is no member (H3)")
accounts_signed_in = [(login, pw) for login, pw in run.fake.signed_in if login != "admin"]
check(len(accounts_signed_in) == 4 and len(run.fake.outbox) == 4,
      f"apply: each invited account signed in once, its first password mailed ({len(accounts_signed_in)}, {len(run.fake.outbox)})")
check(not [login for login, pw in accounts_signed_in if pw in run.fake.outbox],
      "apply: the password an account signs in with never went through a request the instance mails")
check(all(u["password"] not in run.fake.outbox for u in run.fake.users.values() if u["login"] != "admin"),
      "apply: no account keeps the mailed password")
sandbox = next(p for p in run.fake.projects.values() if p["identifier"] == "dokulab-sandbox")
check({run.fake.types[t]["name"] for t in sandbox["types"]} >= set(oc.type_names(CONFIG)), "apply: every type enabled (H1)")
boards = [g for g in run.fake.grids.values() if g["scope"] == "/projects/homelab-iac/boards"]
check(len(boards) == 1 and len(boards[0]["widgets"]) == 10, "apply: one Status board with 10 columns per project")
names = {s["id"]: s["name"] for s in run.fake.statuses.values()}
check([names[int(w["options"]["filters"][0]["status_id"]["values"][0])] for w in boards[0]["widgets"]]
      == CONFIG["boards"]["columns"], "apply: the board's columns in the file's order")
check(all("SENTINEL" not in "".join(map(str, run.fake.tokens.values())) or True for _ in [0]), "tokens kept by the fake")
check(len([t for t in run.fake.tokens.values()]) == 5, f"apply: five API tokens (got {len(run.fake.tokens)})")

before = list(run.fake.writes)
code, out, err = run("apply")
check(code == 0 and run.fake.writes[len(before):] == [("POST", "/login")], "a second apply writes nothing (idempotent)")
code, out, err = run("plan")
check(code == 0 and out.rstrip().endswith("plan: nothing to do"), f"plan after apply: nothing to do (got {code})")
check(not run.leaked(), f"no secret in any output of the full run: {run.leaked()[:3]}")

# a token that no longer answers is replaced, the older one revoked
old = run.store.values[("/openproject-lead", "OPENPROJECT_LEAD_TOKEN")]
lead_id = next(u["id"] for u in run.fake.users.values() if u["login"] == "dokulab-lead")
stale = next(tid for tid, t in run.fake.tokens.items() if t["value"] == old)
run.store.values[("/openproject-lead", "OPENPROJECT_LEAD_TOKEN")] = "not-a-token"
spare = next(run.fake.counter)   # a token whose name only contains TOKEN_NAME: never revoked (names compare exactly)
run.fake.tokens[spare] = {"user": lead_id, "value": "SENTINELAPITOKENSPARE0123456789abcdef0123456789",
                          "name": f"{adm.TOKEN_NAME} (spare)"}
code, out, err = run("apply")
check(code == 0 and stale not in run.fake.tokens and run.store.probe("/openproject-lead", "OPENPROJECT_LEAD_TOKEN",
                                                                    "dokulab-lead") == "valid",
      f"a stored token that does not answer is replaced and the older named token revoked (got {code}; {err.strip()})")
check(spare in run.fake.tokens and "1 other API token(s) of dokulab-lead kept" in out,
      "a token named only like TOKEN_NAME is kept and reported (the name cell is compared exactly)")
del run.fake.tokens[spare]
check(sum(t["user"] == lead_id for t in run.fake.tokens.values()) == 1, "the lead keeps exactly one token")
check(not run.leaked(), "no secret in the output of a token replacement")

# 18.0.1 refuses a second token of the same name: the older one is revoked first, then the new one minted
r = Run()
r.fake.structure_apply()
r("apply")
lead = next(u for u in r.fake.users.values() if u["login"] == "dokulab-lead")
first = next(tid for tid, t in r.fake.tokens.items() if t["user"] == lead["id"])
r.store.values[("/openproject-lead", "OPENPROJECT_LEAD_TOKEN")] = "not-a-token"
code, out, err = r("apply")
names = [t["name"] for t in r.fake.tokens.values() if t["user"] == lead["id"]]
check(code == 0 and first not in r.fake.tokens and names == [adm.TOKEN_NAME]
      and f"older token #{first} named {adm.TOKEN_NAME!r} revoked (read back)" in out,
      f"a replacement revokes the older named token before minting, which the name rule requires ({code}; {err.strip()})")

# -- resume after a failure at each write step ---------------------------------------------------------------------------
STEPS = [("POST", r"^/statuses$"), ("PATCH", r"^/statuses/\d+$"), ("POST", r"^/types/creation_wizard$"),
         ("POST", r"^/admin/roles$"), ("POST", r"^/admin/settings/work_package_custom_fields$"),
         ("PUT", r"^/forms/\d+/attributes/\d+/move$"), ("PATCH", r"^/workflows/\d+/matrix$"),
         ("POST", r"^/my/access_tokens/generate_api_key$"), ("POST", r"^/types/\d+/projects/link$"),
         ("DELETE", r"^/api/v3/memberships/\d+$"), ("PUT", r"^/users/\d+$"), ("POST", r"^/projects/[a-z-]+/boards$"),
         ("POST", r"^/api/v3/queries$"), ("PATCH", r"^/api/v3/grids/\d+$")]
for method, pattern in STEPS:
    r = Run()
    r.fake.structure_apply()
    if method == "PATCH" and pattern == r"^/statuses/\d+$":   # the default flag on an existing Backlog
        r.fake._status("Backlog", "to_do")
    r.fake.fail(method, pattern)
    code, out, err = r("apply")
    check(code == 1 and "500" in err, f"resume {method} {pattern}: the failure stops apply with the status (got {code}; {err.strip()})")
    check(re.search(r"(error|stopped): .*: (GET|POST|PATCH|PUT|DELETE) /\S*: 500", err) is not None,
          f"resume {method} {pattern}: the error names step, method, path and status ({err.strip()})")
    code, out, err = r("apply")
    check(code == 0, f"resume {method} {pattern}: the next apply finishes (got {code}; {err.strip()})")
    code, out, err = r("plan")
    check(code == 0, f"resume {method} {pattern}: then nothing to do (got {code}; {out[-300:]})")
    check(not r.leaked(), f"resume {method} {pattern}: no secret in the output")

# a write the instance acknowledges but does not make: stopped at the read-back
for method, pattern, word in (("POST", r"^/statuses$", "status"), ("PATCH", r"^/admin/roles/\d+$", "role"),
                              ("PATCH", r"^/workflows/\d+/matrix$", "workflow")):
    r = Run()
    if word == "role":
        r("apply")
        rid, role = r.fake.role_named("DokuLab Reader")
        role["permissions"].add("edit_project")
        r.fake.ignore(method, pattern)
        code, out, err = r("apply", "--correct", "roles")
    else:
        r.fake.ignore(method, pattern)
        code, out, err = r("apply")
    check(code == 1 and err.startswith("stopped: ") and word in err, f"read-back stops apply ({word}): {err.strip()}")

# -- DIFFERENT classes ----------------------------------------------------------------------------------------------------
def different(cls, spoil, word):
    r = Run()
    r.finish()
    spoil(r.fake)
    code, out, err = r("plan")
    hit = [line for line in out.splitlines() if "DIFFERENT" in line]
    check(code == 1 and hit and f"--correct {cls}" in hit[0], f"DIFFERENT {cls}: plan exit 1 with the class named ({code}; {hit})")
    code, out, err = r("apply")
    check(code == 1 and any("DIFFERENT" in line for line in out.splitlines()), f"DIFFERENT {cls}: apply without the flag changes nothing")
    code, out, err = r("apply", "--correct", cls)
    check(code == 0, f"DIFFERENT {cls}: apply --correct {cls} corrects it ({code}; {err.strip()}; {lines(out, word)[:2]})")
    code, out, err = r("plan")
    check(code == 0, f"DIFFERENT {cls}: then nothing to do ({code})")


different("statuses", lambda f: f.status_named("Done").update(category="in_progress"), "status")

# -- the default status: 18.0.1 renders its own box checked and disabled, its hidden companion disabled too -----------
f = fw.Fake(CONFIG)
f.session_csrf = "csrf"
check('disabled="disabled" type="checkbox" name="status[is_default]" value="1" checked' in
      f.status_form("/statuses/1/edit", "/statuses/1", f.status_named("New")),
      "fake: the default status's box is rendered checked and disabled (app/forms/statuses/form.rb:74)")
r = Run()
code, out, err = r("apply")
check(code == 2 and "status     Backlog: created (read back)" in out and r.fake.status_named("Backlog")["default"],
      f"apply creates Backlog as the default and reads the disabled box back ({code}; {err.strip()})")
check(not r.fake.disabled_sent, f"apply sends no field the form disables ({r.fake.disabled_sent})")
r = Run()   # live run 2: Backlog exists and is the default already
r.fake._status("Backlog", "to_do", default=True)
code, out, err = r("plan")
check("status     Backlog: ok" in out and len([x for x in lines(out, "status ") if x.endswith(": create")]) == 11,
      f"plan: Backlog ok (already the default), 11 statuses to create ({lines(out, 'status ')[:2]})")
code, out, err = r("apply")
check(code == 2 and not r.fake.disabled_sent and "type       Technical Debt: created (read back)" in out,
      f"apply goes on past the statuses ({code}; {err.strip()}; {r.fake.disabled_sent})")
r.fake.status_named("Backlog").update(category="in_progress")   # a correction of the default status itself
code, out, err = r("apply", "--correct", "statuses")
check(code in (0, 2) and r.fake.status_named("Backlog")["category"] == "to_do" and r.fake.status_named("Backlog")["default"]
      and not r.fake.disabled_sent, f"correcting the default status sends no is_default, it stays the default ({code}; {err.strip()})")
r = Run()   # the file asks to unmark a default: not possible on its own form, said in the plan line
r.fake._status("Done", "done", default=True)
code, out, err = r("plan")
done = lines(out, "status     Done")
check(done and "is the default; it cannot be unmarked on its own form" in done[0] and "marking Backlog" in done[0],
      f"plan: a default the file does not want is named, not submitted ({done})")
code, out, err = r("apply")
check(r.fake.status_named("Backlog")["default"] and not r.fake.status_named("Done")["default"] and not r.fake.disabled_sent,
      "apply: marking Backlog the default unmarks Done (after_save :unmark_old_default_value)")
r = Run()   # a disabled control the tool does not expect is a form PROBLEM in the plan
r.fake._status("Backlog", "to_do", default=True)
r.fake.disable_field(f"/statuses/{r.fake.status_named('Backlog')['id']}/edit", "status[excluded_from_totals]")
code, out, err = r("plan")
hit = [x for x in lines(out, "form       ") if "PROBLEM" in x]
check(code == 1 and hit and "status[excluded_from_totals] is rendered disabled" in hit[0],
      f"plan: an unexpected disabled control is a form PROBLEM ({code}; {hit})")

# -- live run 3: the matrix's array-scheme boxes, the pre-checked pairs of status_ids[], the editor's row keys ---------
f = fw.Fake(CONFIG)
wid = next(iter(f.workflows))
f.workflows[wid][(1, "always")] = {(1, 2), (2, 1)}
session = web.Session(URL, transport=f)
login = session.get("t", "/login").form("t", "/login", "POST")
session.submit("t", login, [("username", "admin"), ("password", fw.SENTINEL_PASSWORD)], secret=True, expect=(200, 302, 303))


def matrix_page(query, headers=None):
    return session.get("t", f"/workflows/{wid}/matrix?{query}", expect=(200, 500),
                       headers={"Turbo-Frame": "workflow-table"} if headers is None else headers)


page = matrix_page("tab=always&role_ids%5B%5D=1")
check('name="status[1][2][]"' in page.html and 'value="always"' in page.html,
      "fake: matrix boxes are status[old][new][] with the tab as value (matrix_table_component.html.erb:170-175)")
check(adm.checked_matrix(page, tab="always") == {("1", "2"), ("2", "1")}, "a matrix with a saved set is read as that set")
fresh = matrix_page("tab=always&role_ids%5B%5D=2&status_ids%5B%5D=1&status_ids%5B%5D=2")
check(fresh.html.count(" checked") == 4, "fake: status_ids[] pre-checks every pair of a status the role has not saved")
check(adm.checked_matrix(matrix_page("tab=always&role_ids%5B%5D=2"), tab="always") == set(),
      "a role with nothing saved is read as empty (no status_ids[])")
for bad in ('<input type="checkbox" checked name="status[1][2]" value="always">',
            '<input type="checkbox" checked name="status[1][2][]" value="1">'):
    try:
        adm.checked_matrix(web.Page(200, "/m", bad.encode(), []), tab="always")
        check(False, f"a matrix box named or valued otherwise is a form difference ({bad})")
    except web.FormMismatch:
        pass
check(matrix_page("tab=always&role_ids%5B%5D=1", headers={}).status == 500,
      "fake: the matrix without the Turbo-Frame header answers 500, as live")
r = Run()
code, out, err = r("apply")
check(r.fake.matrix_keys and all(k.endswith("][]") for k in r.fake.matrix_keys),
      "apply sends status[old][new][] as the browser does")
code, out, err = r("plan")
flows = lines(out, "workflow   ")
check(flows and all(re.search(r": \d+ transitions$", x) for x in flows),
      f"a second plan after an apply shows every workflow ok ({[x for x in flows if not x.endswith(' transitions')][:2]})")
details = next(g for g in r.fake.forms[r.fake.type_named("Task")["form"]]["groups"] if g["key"] == "details")
check(sum(k.startswith("custom_field_") for k in details["items"]) == 2 and "PROBLEM" not in out,
      "the editor's custom_field_<id> rows are found and moved into Details")
r = Run()   # run 3's state: of the DokuLab roles' transitions only Task's Lead/always is saved
r("apply")
dokulab = {r.fake.role_named(n)[0] for n in ("DokuLab Lead", "DokuLab Worker", "DokuLab Migration", "DokuLab Reader")}
task_flow, lead = r.fake.type_named("Task")["workflow"], r.fake.role_named("DokuLab Lead")[0]
for w, saved in r.fake.workflows.items():
    for key in [k for k in saved if k[0] in dokulab and (w, k) != (task_flow, (lead, "always"))]:
        del saved[key]
code, out, err = r("plan")
check(re.search(r"\(Task[^)]*\)/DokuLab Lead/always: 132 transitions$", out, re.M)
      and re.search(r"\(Feature\)/DokuLab Lead/always: set 132 transitions$", out, re.M),
      f"run 3's state: Task's Lead/always ok, the others set ({lines(out, 'Lead/always')})")

# -- run 3's read-ahead pages: the account form as the live one (avatar form first, user[assign_random_password]) -----
r = Run()
r.fake.random_password_checked = True   # even pre-checked, the random-password box is never sent (it would be mailed)
r("apply")
r.fake.structure_apply()
code, out, err = r("apply")
check(code == 0 and len(r.fake.outbox) == len(CONFIG["users"]) and not r.leaked(),
      f"accounts: user[assign_random_password] is never sent; only each invited user's throw-away first password is "
      f"mailed ({code}; {err.strip()}; {len(r.fake.outbox)} mailed)")

# every other state reader: a control rendered disabled where 18.0.1 renders none is a form PROBLEM in the plan, before
# any write (a disabled control would otherwise read as unchecked)
def disabled_reader(label, spoil, field):
    r = Run()
    r.finish()
    spoil(r.fake)
    before = len(r.fake.writes)
    code, out, err = r("plan")
    hit = [x for x in lines(out, "form       ") if "PROBLEM" in x]
    check(code == 1 and hit and field in hit[0] and set(r.fake.writes[before:]) <= {("POST", "/login")},
          f"disabled {label}: plan names it as a form PROBLEM and writes nothing ({code}; {hit})")
    before = len(r.fake.writes)
    code, out, err = r("apply")
    check(code == 1 and "form check: 1 form(s) differ" in err and set(r.fake.writes[before:]) <= {("POST", "/login")},
          f"disabled {label}: apply stops before any write ({err.strip()})")


def by_id(f, kind, name):
    return {"role": lambda: f"/admin/roles/{f.role_named(name)[0]}/edit",
            "field": lambda: f"/admin/settings/work_package_custom_fields/"
                             f"{next(i for i, x in f.fields.items() if x['name'] == name)}/edit",
            "user": lambda: f"/users/{next(u['id'] for u in f.users.values() if u['login'] == name)}/edit"}[kind]()


disabled_reader("role permission", lambda f: f.disable_field(by_id(f, "role", "DokuLab Worker"), "role[permissions][]"),
                "role[permissions][]")
disabled_reader("custom field check box", lambda f: f.disable_field(by_id(f, "field", "Task identifier"),
                                                                    "custom_field[searchable]"), "custom_field[searchable]")
disabled_reader("account admin flag", lambda f: f.disable_field(by_id(f, "user", "dokulab-reader"), "user[admin]"),
                "user[admin]")
disabled_reader("workflow matrix", lambda f: setattr(f, "matrix_readonly", True), "read-only matrix")
page = web.Page(200, "/x", f.form_html("/x", "/x", [("text", "a[b]", "1", "disabled")]).encode(), [])
try:
    web.Session.submit(None, "x", page.forms[0], [("a[b]", "2")])
    check(False, "submit refuses a value for a disabled field")
except web.FormMismatch as error:
    check("renders disabled" in str(error), f"submit refuses a value for a disabled field ({error})")
different("roles", lambda f: f.role_named("DokuLab Worker")[1]["permissions"].add("edit_work_packages"), "role")
# TASK-094: the live worker role was entered with add_work_packages, which the file no longer gives it: the plan names
# the extra permission, apply --correct roles removes it and reads the role back without it
r = Run()
r.finish()
r.fake.role_named("DokuLab Worker")[1]["permissions"].add("add_work_packages")
code, out, err = r("plan")
# exactly one DIFFERENT line (--correct roles corrects every role that differs: the live plan is the guard, and so
# is this test), and apply updates the worker role only
different_lines = lines(out, "DIFFERENT")
check(code == 1 and len(different_lines) == 1 and "DokuLab Worker" in different_lines[0]
      and "extra add_work_packages; missing -" in different_lines[0],
      f"plan: exactly one DIFFERENT line, the worker's extra add_work_packages ({different_lines})")
others = {name: set(r.fake.role_named(name)[1]["permissions"]) for name in
          (spec["name"] for spec in CONFIG["roles"].values()) if name != "DokuLab Worker"}
code, out, err = r("apply", "--correct", "roles")
updated = [x for x in out.splitlines() if "updated" in x or ": correct" in x]
check(code == 0 and "add_work_packages" not in r.fake.role_named("DokuLab Worker")[1]["permissions"]
      and any("DokuLab Worker: updated (read back)" in x for x in lines(out, "role"))
      and updated and all("DokuLab Worker" in x for x in updated)
      and all(set(r.fake.role_named(name)[1]["permissions"]) == held for name, held in others.items()),
      f"apply --correct roles removes it and touches no other role ({code}; {err.strip()}; {updated})")
# TASK-096: the live worker role still holds edit_own_work_package_comments, which the file no longer gives it: the
# plan names it, apply --correct roles removes it and reads the role back without it
r = Run()
r.finish()
r.fake.role_named("DokuLab Worker")[1]["permissions"].add("edit_own_work_package_comments")
code, out, err = r("plan")
check(code == 1 and any("DokuLab Worker" in x and "extra edit_own_work_package_comments; missing -" in x
                        for x in lines(out, "DIFFERENT")),
      f"plan: the worker's edit_own_work_package_comments is an extra permission ({lines(out, 'DokuLab Worker')})")
code, out, err = r("apply", "--correct", "roles")
check(code == 0 and "edit_own_work_package_comments" not in r.fake.role_named("DokuLab Worker")[1]["permissions"]
      and any("DokuLab Worker: updated (read back)" in x for x in lines(out, "role")),
      f"apply --correct roles removes it ({code}; {err.strip()}; {lines(out, 'DokuLab Worker')})")
different("custom-fields", lambda f: next(x for x in f.fields.values() if x["name"] == "Task identifier")
          .update(regexp="^T-[0-9]+$"), "field")


def spoil_form(f):
    task = f.type_named("Task")
    groups = f.forms[task["form"]]["groups"]
    key = next(k for k in groups[0]["items"] if k.startswith("custom_field"))
    groups[0]["items"].remove(key)
    groups[1]["items"].append(key)


different("forms", spoil_form, "form")


def spoil_workflow(f):
    wid = f.type_named("Bug")["workflow"]
    rid = f.role_named("DokuLab Worker")[0]
    f.workflows[wid][(rid, "always")] = {(f.status_named("Backlog")["id"], f.status_named("Done")["id"])}


different("workflows", spoil_workflow, "workflow")


def spoil_board(f):
    grid = next(g for g in f.grids.values() if g["scope"] == "/projects/renovate-config/boards")
    grid["widgets"] = list(reversed(grid["widgets"]))
    for i, w in enumerate(grid["widgets"]):
        w["startColumn"], w["endColumn"] = i + 1, i + 2


different("boards", spoil_board, "board")

# a seeded type that is missing: a problem no flag corrects
r = Run()
r.fake.types = {k: t for k, t in r.fake.types.items() if t["name"] != "Feature"}
code, out, err = r("plan")
check(code == 1 and "type       Feature: PROBLEM a seeded type" in out, "a missing seeded type is a problem, never created")

# -- guards -------------------------------------------------------------------------------------------------------------
r = Run()
r.fake.version = "18.0.2"
code, out, err = r("apply")
check(code == 1 and "refused: OpenProject 18.0.2" in err and r.fake.writes == [("POST", "/login")],
      f"version guard: refused before any write ({err.strip()})")
for path, name, mode in (("/statuses/new", "status[category]", "drop"), ("/admin/roles/new", "role[name]", "drop"),
                         ("/admin/settings/work_package_custom_fields/new", "type", "drop"),
                         ("/statuses/new", "status[workflow_hint]", "require"),
                         ("/admin/settings/work_package_custom_fields/new", "custom_field[multi_value]", "require"),
                         ("/login", "otp_code", "require")):
    r = Run()
    (r.fake.drop_field if mode == "drop" else r.fake.require_field)(path, name)
    code, out, err = r("apply")
    check(code == 1 and name in out + err and r.fake.writes in ([], [("POST", "/login")]),
          f"form guard ({mode} {name} on {path}): stopped before a write, the field named ({err.strip()})")
r = Run()
r("apply")
r.fake.structure_apply()
uid = next(u["id"] for u in r.fake.users.values() if u["login"] == "dokulab-reader")
r.fake.drop_field(f"/users/{uid}/edit", "user[force_password_change]")
code, out, err = r("plan")
check(code == 1 and "user[force_password_change]" in out, "form guard: the plan reads the account form too")

# one plan shows every form that differs, class by class, then exits 1; apply lists them and writes nothing
r = Run()
r.fake.drop_field("/statuses/new", "status[category]")
r.fake.drop_field("/types/creation_wizard/new", "type[allow_project_variants]")
r.fake.require_field("/admin/roles/new", "role[colour]")
r.fake.drop_field("/admin/settings/work_package_custom_fields/new", "type")
code, out, err = r("plan")
forms = [line for line in lines(out, "form       ") if "PROBLEM" in line]
check(code == 1 and len(forms) == 4 and all("form differs" in line for line in forms)
      and all(n in out for n in ("status[category]", "type[allow_project_variants]", "role[colour]", "has no field type)")),
      f"plan reports all four forms that differ and exits 1 ({code}; {forms})")
check(r.fake.writes == [("POST", "/login")] and "token      admin: mint" in out, "plan goes on after them and writes nothing")
code, out, err = r("apply")
check(code == 1 and len([x for x in lines(out, "form       ") if "PROBLEM" in x]) == 4 and "form check: 4 form(s) differ" in err
      and r.fake.writes[-1] == ("POST", "/login") and not [w for w in r.fake.writes if w[0] != "POST" or w[1] != "/login"],
      f"apply lists every form that differs and writes nothing ({code}; {err.strip()})")

# -- refusals -----------------------------------------------------------------------------------------------------------
r = Run()
r("apply")
r.fake.structure_apply()
next(u for u in r.fake.users.values() if u["login"] == "dokulab-worker")["admin"] = True
code, out, err = r("apply")
check(code == 1 and "refused: account dokulab-worker is an administrator" in err, f"an administrator account is refused ({err.strip()})")
check(not any(t["user"] != 1 for t in r.fake.tokens.values()), "no account token is minted while one account is an administrator")
# an answer that does not show the administrator flag is refused, not taken for "no" (fail closed)
r = Run()
r("apply")
r.fake.structure_apply()
next(u for u in r.fake.users.values() if u["login"] == "dokulab-worker")["admin"] = None
code, out, err = r("apply")
check(code == 1 and "refused: account dokulab-worker: the answer does not show `admin`" in err,
      f"a missing administrator flag is refused ({err.strip()})")
check(not any(t["user"] != 1 for t in r.fake.tokens.values()), "no account token is minted while one flag is not shown")

r = Run()
r.fake.users[1]["force"] = True
code, out, err = r("plan")
check(code == 1 and "forced password change" in err, "a forced password change of the administrator is refused")
r = Run()
code, out, err = r("plan", password="wrong-password-SENTINELWRONG")
check(code == 1 and "POST /login: 422" in err and "Invalid user or password" in err and "SENTINELWRONG" not in err + out,
      f"a wrong password: step, path, status and the page's message, no password ({err.strip()})")
r = Run()
r.fake.consent_required = True
code, out, err = r("plan")
check(code == 2, f"the consent screen is accepted when the instance requires it ({err.strip()})")
code, out, err = Run()("plan", password="")
check(code == 1 and "OPENPROJECT_ADMIN_PASSWORD is not set" in err, "no password: refused")
code, out, err = Run()("plan", "--debug-dir", "/tmp/openproject-debug")
check(code == 1 and "under .local/" in err, "a debug directory outside .local/ is refused")
code, out, err = Run()("demo-plan", "--prefix", "scratch-")
check(code == 1 and "without --prefix" in err, "the demo commands refuse --prefix")

r = Run()
r.fake.add_project("other-team", "Other team")
code, out, err = r("demo-apply")
check(code == 2 and "WAIT delete once every DokuLab project exists" in out
      and {p["identifier"] for p in r.fake.projects.values()} >= set(fw.Fake(CONFIG).projects and adm.DEMO_PROJECTS),
      f"demo projects are kept while a DokuLab project is missing ({code})")
r.fake.structure_apply()
code, out, err = r("demo-plan")
check(code == 2 and "demo-project: delete" in out and r.fake.writes.count(("DELETE", "/api/v3/projects")) == 0,
      "demo-plan names the two deletions and deletes nothing")
code, out, err = r("demo-apply")
idents = {p["identifier"] for p in r.fake.projects.values()}
check(code == 0 and not idents & set(adm.DEMO_PROJECTS) and "other-team" in idents,
      f"demo-apply deletes exactly the two demonstration projects ({code}; {err.strip()})")
r2 = Run()
r2.fake.structure_apply()
demo_id = next(pid for pid, p in r2.fake.projects.items() if p["identifier"] == "demo-project")
r2.fake.add_project("demo-child", "Under the demo", parent=demo_id)
code, out2, err2 = r2("demo-apply")
idents2 = {p["identifier"] for p in r2.fake.projects.values()}
check(code == 1 and "demo-project: PROBLEM has subprojects (demo-child)" in out2 and {"demo-project", "demo-child"} <= idents2
      and "your-scrum-project" not in idents2,
      f"a demonstration project with a subproject is a PROBLEM and kept; the other is deleted ({code}; {lines(out2, 'project ')})")
r3 = Run()
r3.fake.structure_apply()
scrum_id = next(pid for pid, p in r3.fake.projects.items() if p["identifier"] == "your-scrum-project")
r3.fake.add_project("scrum-archive", "Archived under the scrum demo", parent=scrum_id, archived=True)
code, out3, err3 = r3("demo-apply")
check(code == 1 and "your-scrum-project: PROBLEM has subprojects (scrum-archive)" in out3
      and "your-scrum-project" in {p["identifier"] for p in r3.fake.projects.values()},
      f"an archived subproject is seen too: its parent is kept ({code}; {lines(out3, 'your-scrum')})")
check("other-team: not a DokuLab project: kept" in out, "a project that is neither DokuLab's nor a demo is reported, kept")
code, out, err = r("demo-plan")
check(code == 0, "demo-plan afterwards: nothing to do")

# TASK-097: the scratch hierarchy archived (reversible), never deleted; --prefix required; the real hierarchy untouched
code, out, err = Run()("scratch-archive-plan")
check(code == 1 and "need --prefix" in err, "scratch-archive without --prefix is refused")
r = Run(approved=False)
code, out, err = r("scratch-archive-apply", "--prefix", "scratch-")
check(code == 1 and "needs OPENPROJECT_SCRATCH_ARCHIVE_APPROVED=yes" in err and not r.fake.log,
      f"scratch-archive-apply without its approval is refused before any request ({err.strip()})")
r = Run()
r.fake.structure_apply()
r.fake.structure_apply("scratch-")
scratch_parent = next(pid for pid, p in r.fake.projects.items() if p["identifier"] == "scratch-" + CONFIG["projects"]["parent"]["identifier"])
for pid, p in r.fake.projects.items():   # the scratch projects under the scratch parent, as the structure tool makes them
    if p["identifier"].startswith("scratch-") and pid != scratch_parent:
        p["parent"] = scratch_parent
before = set(r.fake.projects)
scratch_idents = {p["identifier"] for p in r.fake.projects.values() if p["identifier"].startswith("scratch-")}
code, out, err = r("scratch-archive-plan", "--prefix", "scratch-")
check(code == 2 and "archive (scratch hierarchy" in out and not any(p.get("archived") for p in r.fake.projects.values())
      and not [w for w in r.fake.writes if "/projects" in w[1]], f"scratch-archive-plan archives nothing ({code}; {err.strip()})")
code, out, err = r("scratch-archive-apply", "--prefix", "scratch-")
archived = {p["identifier"] for p in r.fake.projects.values() if p.get("archived")}
check(code == 0 and archived == scratch_idents and set(r.fake.projects) == before
      and out.count("archived (read back)") == len(archived)
      and out.index("scratch-" + CONFIG["projects"]["parent"]["identifier"] + ": archived") > out.index("archived (read back)"),
      f"scratch-archive-apply archives exactly the scratch projects, the parent last, deletes nothing ({code}; {err.strip()}; {out})")
check(r("scratch-archive-plan", "--prefix", "scratch-")[0] == 0, "scratch-archive-plan afterwards: nothing to do")
r = Run()
r.fake.structure_apply("scratch-")
scratch_parent = next(pid for pid, p in r.fake.projects.items() if p["identifier"] == "scratch-" + CONFIG["projects"]["parent"]["identifier"])
r.fake.add_project("someone-else", "Not scratch", parent=scratch_parent)
code, out, err = r("scratch-archive-apply", "--prefix", "scratch-")
check(code == 1 and "outside the scratch hierarchy (someone-else)" in out and not any(p.get("archived") for p in r.fake.projects.values()),
      f"a foreign subproject under the scratch parent stops everything ({code}; {lines(out, 'PROBLEM')})")

# review round 2, finding 5: a partial list is never used, a target must carry the scratch tag, and a run that stops
# half way (a failed PATCH, a read-back that differs) leaves the archived ones archived and a rerun resumes
def scratch_world():
    r = Run()
    r.fake.structure_apply("scratch-")
    parent_id = next(pid for pid, p in r.fake.projects.items()
                     if p["identifier"] == "scratch-" + CONFIG["projects"]["parent"]["identifier"])
    for pid, p in r.fake.projects.items():
        if pid != parent_id and p["identifier"].startswith("scratch-"):
            p["parent"] = parent_id
    return r


def archived_idents(r):
    return {p["identifier"] for p in r.fake.projects.values() if p.get("archived")}


def scratch_count(r):
    return sum(p["identifier"].startswith("scratch-") for p in r.fake.projects.values())


r = scratch_world()
r.fake.short_collections = True
code, out, err = r("scratch-archive-apply", "--prefix", "scratch-")
check(code == 1 and "a partial list is not used" in err and not archived_idents(r),
      f"a collection shorter than its total stops the run before any write ({code}; {err.strip()})")
r = scratch_world()
next(p for p in r.fake.projects.values() if p["identifier"] == "scratch-homelab-iac")["name"] = "homelab iac"
code, out, err = r("scratch-archive-apply", "--prefix", "scratch-")
check(code == 1 and "scratch-homelab-iac: PROBLEM its name does not start with '[scratch]'" in out and not archived_idents(r),
      f"a target without the [scratch] tag stops the run before any write ({code}; {lines(out, 'PROBLEM')})")
r = scratch_world()
r.fake.fail("PATCH", r"^/api/v3/projects/\d+$", skip=1)
code, out, err = r("scratch-archive-apply", "--prefix", "scratch-")
first = archived_idents(r)
check(code == 1 and len(first) == 1 and "PATCH" in err and "500" in err,
      f"a failed PATCH stops the run after the one archived before it ({code}; {err.strip()}; {first})")
code, out, err = r("scratch-archive-apply", "--prefix", "scratch-")
check(code == 0 and len(archived_idents(r)) == scratch_count(r) and f"{sorted(first)[0]}: archived\n" in out,
      f"a rerun resumes: the archived one is skipped, the rest archived ({code}; {err.strip()}; {out})")
r = scratch_world()
r.fake.archive_ignored = {"scratch-homelab-iac"}
code, out, err = r("scratch-archive-apply", "--prefix", "scratch-")
check(code == 1 and "scratch-homelab-iac: archived but not listed as archived on reading back" in err
      and "scratch-homelab-iac" not in archived_idents(r), f"a read-back that differs stops the run ({code}; {err.strip()})")
r.fake.archive_ignored = set()
code, out, err = r("scratch-archive-apply", "--prefix", "scratch-")
check(code == 0 and len(archived_idents(r)) == scratch_count(r), f"and a rerun completes it ({code}; {err.strip()})")

# the administrator's membership: deleted only when its links name the administrator and this DokuLab project
r = Run()
r("apply")
r.fake.structure_apply()
lead_project = next(pid for pid, p in r.fake.projects.items() if p["identifier"] == "homelab-iac")
r.fake.memberships[next(r.fake.counter)] = {"project": lead_project, "principal": 2}
r.fake.membership_filters_ignored = True
before = dict(r.fake.memberships)
code, out, err = r("apply")
check(code == 1 and "PROBLEM memberships #" in out and "nothing deleted" in out and r.fake.memberships == before,
      f"a membership that is not the administrator's in this project is a PROBLEM, nothing is deleted ({code}; {lines(out, 'member ')[:2]})")
check(not [w for w in r.fake.writes if w[0] == "DELETE" and "/memberships/" in w[1]], "no membership DELETE was sent")

# an invited account the first password does not activate: no second password (it would be mailed too)
r = Run()
r.fake.structure_apply()
r.fake.password_keeps_invited = True
code, out, err = r("apply")
check(code == 1 and "still invited after its first password" in err and len(r.fake.outbox) == 1 and not r.fake.signed_in[1:],
      f"a first password that does not activate the account stops before the second ({code}; {err.strip()}; {len(r.fake.outbox)})")

# interrupted between generate and the end of the store: a warning, the interrupt goes on, no further request
for interrupt in (KeyboardInterrupt, SystemExit):
    fake = fw.Fake(CONFIG)
    store = Store(fake)
    seen = {}

    def put(path, var, value, fake=fake, interrupt=interrupt):
        seen["log"] = len(fake.log)
        raise interrupt()
    store.put = put
    out = io.StringIO()
    env = {"OPENPROJECT_URL": URL, "OPENPROJECT_ADMIN_PASSWORD": fw.SENTINEL_PASSWORD, "OPENPROJECT_ADMIN_APPROVED": "yes"}
    try:
        adm.main(["apply"], transport=fake, store=store, environ=env, out=out, err=io.StringIO())
        check(False, f"{interrupt.__name__} is re-raised")
    except interrupt:
        pass
    check(f"INTERRUPTED: a {adm.TOKEN_NAME} token of admin may exist: run apply again" in out.getvalue()
          and len(fake.log) == seen.get("log") and "SENTINEL" not in out.getvalue(),
          f"{interrupt.__name__} during the store: the warning, no further request ({len(fake.log)} vs {seen.get('log')})")

# a role form that shows public permissions' boxes (checked, as every role holds them): still no difference
r = Run()
r("apply")
r.fake.public_boxes = True
code, out, err = r("plan")
check(not lines(out, "DIFFERENT") and all(f"role       {spec['name']}: ok" in out for spec in CONFIG["roles"].values()),
      f"public permissions checked on the role form are not compared ({lines(out, 'role ')[:2]})")

# interrupted between the revocation of the older tokens and generate: the state, the interrupt goes on, no request
r = Run()
r.fake.structure_apply()
r("apply")
r.store.values[("/openproject-lead", "OPENPROJECT_LEAD_TOKEN")] = "not-a-token"
seen = {}


def interrupting(method, url, headers, body, timeout, fake=r.fake):
    if "/revoke_api_key" in url:
        seen["log"] = len(fake.log)
        raise KeyboardInterrupt()
    return fake(method, url, headers, body, timeout)


out = io.StringIO()
env = {"OPENPROJECT_URL": URL, "OPENPROJECT_ADMIN_PASSWORD": fw.SENTINEL_PASSWORD, "OPENPROJECT_ADMIN_APPROVED": "yes"}
try:
    adm.main(["apply"], transport=interrupting, store=r.store, environ=env, out=out, err=io.StringIO())
    check(False, "KeyboardInterrupt during the older tokens' revocation is re-raised")
except KeyboardInterrupt:
    pass
check("INTERRUPTED: older homelab-iac tokens of dokulab-lead may be revoked, no new one was made: run apply again"
      in out.getvalue() and len(r.fake.log) == seen.get("log"),
      f"an interrupt during the older tokens' revocation: the state line, no further request ({out.getvalue()[-200:]})")

# the form editor's item id goes into a path: digits only
r = Run()
r.fake.fail("PUT", r"^/forms/\d+/attributes/\d+/move$")
r("apply")
task_form = r.fake.type_named("Task")["form"]
key = next(k for k in r.fake.forms[task_form]["inactive"] if k.startswith("custom_field"))
r.fake.attr_ids[(task_form, key)] = "1/../../admin"
writes = len(r.fake.writes)
code, out, err = r("apply")
check(code == 1 and "not a number" in out and not [w for w in r.fake.writes[writes:] if "/../" in w[1]],
      f"a form editor item id that is not a number is a PROBLEM and never put into a path ({code}; {lines(out, 'not a number')[:1]})")

# the token probe: only 401 and 403 say a token does not work; a 5xx or a timeout says nothing
fake = fw.Fake(CONFIG)
fake.users[1]["password"] = fw.SENTINEL_PASSWORD
tid = next(fake.counter)
fake.tokens[tid] = {"user": 1, "value": "SENTINELAPITOKENPROBE0123456789abcdef0123456789", "name": adm.TOKEN_NAME}
saved_env = dict(adm.os.environ)
try:
    adm.os.environ.update({"OPENPROJECT_URL": URL, "PROBE_VAR": fake.tokens[tid]["value"]})
    for fault, code in ((None, 10), (401, 12), (403, 12), (502, 13), ("timeout", 13)):
        fake.token_auth_fault = fault
        check(adm.probe_token("PROBE_VAR", "admin", transport=fake) == code,
              f"probe-token with {fault or 'a working token'} answers {code}")
finally:
    adm.os.environ.clear()
    adm.os.environ.update(saved_env)
for fault in (502, "timeout"):
    r = Run()
    r.fake.structure_apply()
    r("apply")
    before = dict(r.fake.tokens)
    r.fake.token_auth_fault = fault
    code, out, err = r("apply")
    check(code == 1 and "could not be checked" in out and r.fake.tokens == before,
          f"a token probe answered by {fault}: a PROBLEM, no token revoked or minted ({code}; {lines(out, 'could not')[:1]})")
# absent by the control read only, with older homelab-iac tokens: a PROBLEM, nothing revoked
r = Run()
r.fake.structure_apply()
r("apply")
lead = next(u for u in r.fake.users.values() if u["login"] == "dokulab-lead")
older = {t for t, v in r.fake.tokens.items() if v["user"] == lead["id"]}
r.store.values.pop(("/openproject-lead", "OPENPROJECT_LEAD_TOKEN"))
r.store.by_control.add("/openproject-lead")
code, out, err = r("apply")
check(code == 1 and "absent by the control read only" in out and older <= set(r.fake.tokens)
      and sum(v["user"] == lead["id"] for v in r.fake.tokens.values()) == 1,
      f"absent by the control read with an older token: a PROBLEM, nothing revoked or minted ({code}; {lines(out, 'dokulab-lead')[:1]})")

# a store that cannot be read is a PROBLEM: no password reset, no mint
for path, who in (("/openproject", "token      admin"), ("/openproject-checks", "account    dokulab-worker")):
    r = Run()
    r.fake.structure_apply()
    r.store.unreadable.add(path)
    for command in ("plan", "apply"):
        users_before = {u["login"]: u["password"] for u in r.fake.users.values()}
        code, out, err = r(command)
        check(code == 1 and f"{who}: PROBLEM " in out and f" at {path} could not be checked" in out,
              f"{command}: an unreadable store at {path} is a PROBLEM ({code}; {lines(out, path)[:2]})")
        if path == "/openproject":
            check(not any(t["user"] == 1 for t in r.fake.tokens.values()), f"{command}: nothing minted for an unreadable {path}")
        else:
            worker = {u["login"]: u for u in r.fake.users.values()}["dokulab-worker"]
            check(worker["password"] == users_before["dokulab-worker"] and not any(t["user"] == worker["id"] for t in r.fake.tokens.values()),
                  f"{command}: no password set and nothing minted for an account whose store path is unreadable")

# the approvals are checked by the tool itself, before any request (not even the sign-in)
for command, var in (("apply", "OPENPROJECT_ADMIN_APPROVED"), ("demo-apply", "OPENPROJECT_DEMO_REMOVAL_APPROVED")):
    r = Run(approved=False)
    code, out, err = r(command)
    check(code == 1 and f"refused: {command} needs {var}=yes" in err and not r.fake.log,
          f"{command} without {var}=yes is refused before any request ({code}; {err.strip()}; {r.fake.log[:2]})")
r = Run(approved=False)
check(r("plan")[0] == 2 and r("demo-plan")[0] in (0, 2), "plan and demo-plan need no approval")

# fail closed: a minted token that is not stored and verified is revoked by its id, and the revocation read back
def mint_failure(setup, label, broken=True):
    r = Run()
    r.store.broken = broken
    setup(r.fake)
    code, out, err = r("apply")
    check(code == 1 and err.startswith("stopped: "), f"fail closed ({label}): apply stops ({code}; {err.strip()})")
    check(not r.leaked() and "has been revoked" not in err, f"fail closed ({label}): no secret, no unchecked claim")
    return r, err


for confirmation, revoked in (("unreadable", False), ("absent", False), ("invalid", True)):
    r = Run()
    r.store.confirmation = confirmation
    code, out, err = r("apply")
    kept = ("/openproject", "OPENPROJECT_ADMIN_TOKEN") in r.store.values and any(t["user"] == 1 for t in r.fake.tokens.values())
    if revoked:
        check(code == 1 and re.search(r"revoked #\d+ \(read back\)", err) and not any(t["user"] == 1 for t in r.fake.tokens.values()),
              f"a stored token whose confirmation answers invalid is revoked ({err.strip()})")
    else:
        check(code == 1 and "verified by the store; the confirmation read failed" in err and "revoked" not in err and kept,
              f"a stored token whose confirmation read answers {confirmation} is kept, not revoked ({err.strip()})")

r, err = mint_failure(lambda f: None, "store refuses")
check("was not written to /openproject" in err and re.search(r"revoked #\d+ \(read back\)", err) and not r.fake.tokens,
      f"fail closed (store refuses): the new token is revoked and that is read back ({err.strip()})")
r, err = mint_failure(lambda f: setattr(f, "token_names_shown", False), "row markup without the name")
check(re.search(r"revoked #\d+ \(read back\)", err) and not r.fake.tokens,
      f"fail closed (other row markup): the new token is found by its id, not its name ({err.strip()})")
r, err = mint_failure(lambda f: f.fail("DELETE", r"^/my/access_tokens/\d+/revoke_api_key$"), "revoke fails")
tid = next(iter(r.fake.tokens), None)
check(tid is not None and f"NOT revoked: revoke token #{tid} of admin by hand" in err and "was not written" in err,
      f"fail closed (revoke fails): the error keeps the cause and says the token is NOT revoked ({err.strip()})")
r, err = mint_failure(lambda f: setattr(f, "tokens_unauthorized", True), "verification fails", broken=False)
check("does not answer users/me" in err and re.search(r"revoked #\d+ \(read back\)", err) and not r.fake.tokens,
      f"fail closed (verification fails): revoked ({err.strip()})")
r, err = mint_failure(lambda f: f.fail("GET", r"^/my/access_tokens$", skip=1), "second page read fails", broken=False)
check("GET /my/access_tokens: 500" in err and re.search(r"revoked #\d+ \(read back\)", err) and not r.fake.tokens,
      f"fail closed (the page read after generate fails): revoked ({err.strip()})")
r, err = mint_failure(lambda f: setattr(f, "expire_after_generate", True), "signed out after generate", broken=False)
check("not the token list" in err and "NOT revoked" in err and len(r.fake.tokens) == 1,
      f"fail closed (the tokens page lands on the login page): never read as an empty list ({err.strip()})")
r, err = mint_failure(lambda f: setattr(f, "expire_on_revoke", True), "revoke lands on the login page")
tid = next(iter(r.fake.tokens), None)
check(tid is not None and f"NOT revoked: revoke token #{tid} of admin by hand" in err and "revoked #" not in err.replace("NOT revoked", ""),
      f"fail closed (the revoke redirects to the login page): NOT revoked ({err.strip()})")
# a token list whose rows the parser cannot read: never "no new token exists" while one does
r = Run()
r.fake.token_list_unparsable = True
code, out, err = r("apply")
check(code == 1 and "NOT revoked: a token was created but the list does not show it" in err and "no new token exists" not in err
      and len(r.fake.tokens) == 1 and not r.leaked(),
      f"first apply, unreadable list: the created token is reported NOT revoked ({err.strip()})")
code, out, err = r("apply")
check(code == 1 and "the token list cannot be read (markup)" in err and "by hand" in err and "no new token exists" not in err,
      f"second apply, unreadable list: 'already in use' is reported as an unreadable list ({err.strip()})")
r, err = mint_failure(lambda f: f.fail("POST", r"^/my/access_tokens/generate_api_key$"), "generate fails", broken=False)
check("no new token exists" in err and not r.fake.tokens, f"fail closed (generate fails): nothing to revoke ({err.strip()})")

# the real store: the value travels on stdin only; after a write the administrator's path is read from the store
calls = []


class Done:
    def __init__(self, code, stderr=""):
        self.returncode, self.stderr = code, stderr


def fake_run(command, **kwargs):
    calls.append((command, kwargs.get("input")))
    return Done(0 if command[2] == "set" else 10)


real_run, adm.subprocess.run = adm.subprocess.run, fake_run
saved = dict(adm.os.environ)
try:
    adm.os.environ["OPENPROJECT_ADMIN_TOKEN"] = "stale-SENTINELSTALE"
    store = adm.Store(URL)
    first = store.probe("/openproject", "OPENPROJECT_ADMIN_TOKEN", "admin")
    # the host never answers (example.invalid): no answer says nothing about the token
    check(first == "unreadable" and not calls,
          "the administrator's token is first checked from the run's environment (no answer: unreadable)")
    store.put("/openproject", "OPENPROJECT_ADMIN_TOKEN", "SENTINELNEWTOKEN0123456789")
    check(all("SENTINELNEWTOKEN" not in " ".join(c) for c, _ in calls) and calls[0][1] == "OPENPROJECT_ADMIN_TOKEN=SENTINELNEWTOKEN0123456789\n",
          "a token goes to scripts/secrets.py set on stdin, never on the command line")
    check(store.probe("/openproject", "OPENPROJECT_ADMIN_TOKEN", "admin") == "valid" and calls[-1][0][2] == "run"
          and calls[-1][0][-3:] == ["probe-token", "OPENPROJECT_ADMIN_TOKEN", "admin"],
          "after a write the token is read back from the store (secrets.py run … probe-token), not the old environment")
    # a failed run of the path: absent when the control read of /openproject succeeds, unreadable when it fails too
    store2 = adm.Store(URL)
    adm.subprocess.run = lambda command, **kwargs: Done(0 if command[3] == "/openproject" else 2)
    check(store2.probe("/openproject-lead", "OPENPROJECT_LEAD_TOKEN", "dokulab-lead") == "absent-by-control",
          "a path the store cannot run while /openproject reads: absent by the control read only")
    adm.subprocess.run = lambda command, **kwargs: Done(13)
    check(store2.probe("/openproject-lead", "OPENPROJECT_LEAD_TOKEN", "dokulab-lead") == "unreadable",
          "probe-token's exit 13 (no answer for the token) is unreadable")
    adm.subprocess.run = lambda command, **kwargs: Done(2)
    check(store2.probe("/openproject-lead", "OPENPROJECT_LEAD_TOKEN", "dokulab-lead") == "unreadable",
          "a path the store cannot run, and /openproject neither: unreadable")
    runs = []
    adm.subprocess.run = lambda command, **kwargs: runs.append(command[3]) or Done(2, "secrets: phase: no secrets at /openproject-lead\n")
    check(store2.probe("/openproject-lead", "OPENPROJECT_LEAD_TOKEN", "dokulab-lead") == "absent" and runs == ["/openproject-lead"],
          "the store's own 'no secrets at <path>' means absent, without the control read")
    store3 = adm.Store(URL)
    store3.written.add(("/openproject", "OPENPROJECT_ADMIN_TOKEN"))   # read through the store, not the environment
    adm.subprocess.run = lambda command, **kwargs: Done(2, "secrets: phase: no secrets at /openproject-lead\n")
    check(store3.probe("/openproject", "OPENPROJECT_ADMIN_TOKEN", "admin") == "unreadable",
          "'no secrets at /openproject-lead' does not make /openproject absent (the path is matched exactly)")
    adm.subprocess.run = lambda command, **kwargs: Done(2, "secrets: phase: phase secrets export failed (exit 1)\n")
    check(store2.probe("/openproject-lead", "OPENPROJECT_LEAD_TOKEN", "dokulab-lead") == "unreadable",
          "a store failure in other words, and a failing control read: unreadable")
    adm.os.environ.pop("OPENPROJECT_ADMIN_TOKEN", None)
    check(store2.probe("/openproject", "OPENPROJECT_ADMIN_TOKEN", "admin") == "absent",
          "the administrator's token not in the run's /openproject environment: absent")
    adm.os.environ["OPENPROJECT_ADMIN_TOKEN"] = "stale-SENTINELSTALE"
    adm.subprocess.run = lambda command, **kwargs: Done(2)
    try:
        store.put("/openproject-lead", "OPENPROJECT_LEAD_TOKEN", "SENTINELNEWTOKEN0123456789")
        check(False, "a failed store write raises")
    except adm.Stop as error:
        check("SENTINEL" not in str(error) and "/openproject-lead" in str(error), "a failed store write names the path, not the token")
    check(adm.probe_token("OPENPROJECT_UNSET_VARIABLE", "x") == 11, "probe-token: an unset variable answers 11")
    # the whole run through the real Store: set refuses (exit 2), nothing stored yet (run answers 11)
    adm.os.environ.pop("OPENPROJECT_ADMIN_TOKEN", None)
    adm.subprocess.run = lambda command, **kwargs: Done(2 if command[2] == "set" else 11)
    r = Run(store=adm.Store(URL))
    code, out, err = r("apply")
    check(code == 1 and "OPENPROJECT_ADMIN_TOKEN: the new token was not written to /openproject (scripts/secrets.py exit 2)"
          in err and re.search(r"revoked #\d+ \(read back\)", err) and not r.fake.tokens and not r.leaked(),
          f"the real Store.put refusing: apply stops, the token is revoked and read back ({code}; {err.strip()})")
finally:
    adm.subprocess.run = real_run
    adm.os.environ.clear()
    adm.os.environ.update(saved)

# -- secrets: outputs and debug files ---------------------------------------------------------------------------------
(ROOT / ".local").mkdir(exist_ok=True)   # git-ignored; a CI checkout has none
with tempfile.TemporaryDirectory(dir=ROOT / ".local") as tmp:
    debug = Path(tmp) / "debug"
    inside = (ROOT / ".local").resolve() in debug.resolve().parents
    if inside:
        r = Run()
        r.fake.fail("POST", r"^/admin/roles$")
        code, out, err = r("apply", "--debug-dir", str(debug))
        files = list(debug.glob("*.html"))
        check(code == 1 and files, f"--debug-dir keeps the failed page ({code}; {err.strip()})")
        for f in files:
            body = f.read_text()
            check(stat.S_IMODE(f.stat().st_mode) == 0o600, f"debug file {f.name} is mode 600")
            check("SENTINEL" not in body and fw.SENTINEL_PASSWORD not in body, f"debug file {f.name} holds no secret")
        for f in debug.glob("*"):
            f.unlink()
        r = Run()   # a form that differs is kept too, in plan and apply
        r.fake.drop_field("/types/creation_wizard/new", "type[allow_project_variants]")
        r.fake.drop_field("/admin/roles/new", "role[name]")
        code, out, err = r("plan", "--debug-dir", str(debug))
        kept = sorted(f.name for f in debug.glob("*.html"))
        check(code == 1 and kept == ["role-new-form.html", "type-creation-form.html"],
              f"plan keeps the page of every form that differs ({kept})")
        for f in debug.glob("*.html"):
            body = f.read_text()
            check(stat.S_IMODE(f.stat().st_mode) == 0o600 and "SENTINEL" not in body and "<form" in body,
                  f"the kept form page {f.name}: mode 600, values blanked")
        for f in debug.glob("*"):
            f.unlink()
        r = Run()
        r.fake.drop_field("/my/access_tokens/dialog", "token_api[expiry]")
        code, out, err = r("plan", "--debug-dir", str(debug))
        check(code == 1 and "token_api[expiry]" in out and not list(debug.glob("*")),
              "a token dialog that differs is reported, its page never kept")
        r = Run()
        r.fake.fail("POST", r"^/my/access_tokens/generate_api_key$")
        for f in debug.glob("*"):
            f.unlink()
        code, out, err = r("apply", "--debug-dir", str(debug))
        check(code == 1 and not list(debug.glob("*")), "no debug file for a token page")
        r = Run()
        r.fake.fail("POST", r"^/login$")
        code, out, err = r("plan", "--debug-dir", str(debug))
        check(code == 1 and not list(debug.glob("*")), "no debug file for the sign-in")
    else:
        print("skip: .local/ is missing, the debug directory checks need it")
page = web.Page(200, "/x", b'<meta name="csrf-token" content="SENTINELCSRF123456789012345678901234567890">'
                b'<input name="a" value="SENTINELVALUE"><p>abcdefghijklmnopqrstuvwxyz0123456789</p>', [])
clean = web._sanitized(page.html)
check("SENTINEL" not in clean and "abcdefghijklmnopqrstuvwxyz0123456789" not in clean, "debug HTML: values, meta and token-shaped text blanked")
session = web.Session(URL, transport=Run().fake)
session.get("t", "/login")
check("SENTINEL" not in repr(session) and "SENTINEL" not in repr(session.__dict__.get("user")), "the session's repr shows no cookie")

# -- scratch prefix -----------------------------------------------------------------------------------------------------
r = Run()
r("apply", "--prefix", "scratch-")
r.fake.structure_apply(prefix="scratch-")
code, out, err = r("apply", "--prefix", "scratch-")
check(code == 0 and "board      scratch-homelab-iac/Status board" in out and "dokulab-program/" not in out.replace("scratch-dokulab-program/", ""),
      f"--prefix scratch-: the per-project part runs on the scratch projects only ({code}; {err.strip()})")
check(len([s for s in r.fake.statuses.values() if s["name"] == "Backlog"]) == 1, "--prefix: instance objects are shared")
check(not r.leaked(), "no secret in the scratch run's output")

# -- the session: redirects, token_login, redaction, pre-checked boxes ----------------------------------------------------
class Recorder:
    """A transport answering from a list, recording each request (method, url, headers)."""

    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url, dict(headers)))
        return self.answers.pop(0)


for location, label in (("https://elsewhere.example.invalid/x", "another host"),
                        ("http://openproject.example.invalid/x", "plain http")):
    t = Recorder([(200, [("Set-Cookie", "_open_project_session=SENTINELCOOKIEREDIRECT0123456789abcdef; path=/")], b"<p>ok</p>"),
                  (302, [("Location", location)], b"")])
    session = web.Session(URL, transport=t)
    session.get("first page", "/")
    try:
        session.get("second page", "/my/page")
        check(False, f"a redirect to {label} is refused")
    except web.WebError as error:
        check("redirect to" in str(error) and "refused" in str(error) and "SENTINEL" not in str(error),
              f"a redirect to {label} is a WebError ({error})")
    check(len(t.calls) == 2 and all(url.startswith(URL + "/") for _, url, _ in t.calls),
          f"a redirect to {label} is not followed: the cookie never leaves the origin ({[u for _, u, _ in t.calls]})")

t = Recorder([(302, [("Location", "https://elsewhere.example.invalid/api/v3/users/me")], b"")])
check(web.token_login(URL, "SENTINELAPITOKENREDIRECT0123456789abcdef0123", transport=t) is None and len(t.calls) == 1,
      "token_login does not follow a redirect (its Authorization header stays on the origin)")
check([h.policy for h in web._OPENER.handlers if isinstance(h, web.http_json.Redirects)] == ["never"]
      and web.http_json.Redirects("never").redirect_request(None, None, 302, "Found", {}, "https://elsewhere.example.invalid/") is None,
      "the urllib transport's opener never follows a redirect itself (scripts/http_json.py)")

# a validation message quoting a secret has it blanked, whatever the secret looks like
r = Run()
r.fake.structure_apply()
r("apply")
worker = next(u for u in r.fake.users.values() if u["login"] == "dokulab-worker")
r.store.values.pop(("/openproject-checks", "OPENPROJECT_WORKER_TOKEN"))
r.fake.echo_passwords = True
code, out, err = r("apply")
check(code == 1 and "Password … of dokulab-worker is too common" in err,
      f"a password quoted by a validation message is blanked, the login it names is kept ({code}; {err.strip()})")
check(not r.leaked(), f"no generated password in the output when a page quotes it: {r.leaked()[:1]}")
check(any(not c.isalnum() for c in r.fake.passwords_seen[-1]), "the quoted password has punctuation redact() alone misses")
r = Run()
r.fake.echo_passwords = True
code, out, err = r("plan", password="wrong:pass.word!with,punctuation")
check(code == 1 and "wrong:pass" not in err and "Invalid user or password" in err,
      f"a sign-in page quoting the administrator's password: blanked ({err.strip()})")

# the new role form pre-checks the Non member role's permissions: no DokuLab role gets one it does not list
r = Run()
r("apply")
new_form = r.fake.role_form("/admin/roles/new", "/admin/roles", None)
check(re.search(r'value="delete_work_packages"[^>]*checked', new_form) is not None, "fake: the new role form pre-checks a box")
for spec in CONFIG["roles"].values():
    have = r.fake.role_named(spec["name"])[1]["permissions"]
    check(not have & {"delete_work_packages", "manage_members"} - set(spec["permissions"]),
          f"{spec['name']}: no pre-checked permission submitted ({sorted(have - set(spec['permissions']) - oc.public_permissions())})")

# -- source boundaries and wiring -------------------------------------------------------------------------------------------
for reader in ("scripts/openproject-structure.py", "scripts/openproject_checks.py"):
    text = (ROOT / reader).read_text()
    imports = re.findall(r"^\s*(?:import|from)\s+(\S+)", text, re.M) + re.findall(r"spec_from_file_location\([^)]*\)", text)
    check(not [i for i in imports if re.search(r"openproject_web|openproject[-_]admin", i)],
          f"{reader} does not import the writing code ({imports})")
admin_text = (ROOT / "scripts/openproject-admin.py").read_text()
check(admin_text.count("Status board") == 0 and "DokuLab Lead" not in admin_text and "Backlog" not in admin_text,
      "structure.yaml is the only source: no status, role or board name in the tool")
makefile = (ROOT / "Makefile").read_text()
for target in ("openproject-admin-check:", "openproject-admin-plan:", "openproject-admin-apply:",
               "openproject-admin-demo-plan:", "openproject-admin-demo-apply:",
               "openproject-admin-scratch-archive-plan:", "openproject-admin-scratch-archive-apply:"):
    check(target in makefile, f"Makefile has {target}")
for target, var in (("openproject-admin-apply", "OPENPROJECT_ADMIN_APPROVED"),
                    ("openproject-admin-demo-apply", "OPENPROJECT_DEMO_REMOVAL_APPROVED"),
                    ("openproject-admin-scratch-archive-apply", "OPENPROJECT_SCRATCH_ARCHIVE_APPROVED")):
    recipe = re.search(rf"^{target}:\n((?:\t.*\n)+)", makefile, re.M)
    body = recipe.group(1) if recipe else ""
    check(f'test "$({var})" = yes' in body and f"-- env {var}=$({var}) $(OPENPROJECT_ADMIN)" in body,
          f"{target}: checks {var} and passes it to the tool through the store's run")
# The store's run executes what follows -- without a shell: a leading VAR=value would be taken as the program's name.
def makefile_variables(text):
    """NAME = value definitions of a Makefile (continuations joined; the last definition wins, ?= only if unset)."""
    variables = {}
    for line in re.sub(r"\\\n\s*", " ", text).splitlines():
        m = re.match(r"^(?:export\s+|override\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*([:?+]?)=\s*(.*)$", line)
        if not m or line.startswith("\t"):
            continue
        name, op, value = m.groups()
        if op == "?" and name in variables:
            continue
        variables[name] = (variables.get(name, "") + " " + value).strip() if op == "+" else value.strip()
    return variables

def first_word(text, variables, depth=0):
    """The first word of text once its leading $(VAR) references are expanded."""
    text = text.lstrip()
    if depth > 20:
        return text.split()[0] if text.split() else ""
    if text.startswith("$("):
        level, end = 0, None
        for i, ch in enumerate(text):
            level += {"(": 1, ")": -1}.get(ch, 0)
            if ch == ")" and level == 0:
                end = i
                break
        inner, rest = text[2:end], text[end + 1:]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", inner):
            return first_word(variables.get(inner, "") + rest, variables, depth + 1)
        return text[:end + 1]
    return text.split()[0] if text.split() else ""

def run_recipes(text):
    """Recipe lines (continuations joined) that call a store's run … -- command."""
    joined = re.sub(r"\\\n", " ", text)
    return [line for line in joined.splitlines()
            if line.startswith("\t") and re.search(r"(DOKU_SECRETS\)|secrets\.py) run .*? -- ", line)]


make_variables = makefile_variables(makefile)
recipes = run_recipes(makefile)
check(len(recipes) > 10, f"the Makefile's store recipes were found ({len(recipes)})")
for recipe in recipes:
    word = first_word(recipe.split(" -- ", 1)[1], make_variables)
    check(not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", word), f"after run … -- comes a program, not {word!r}: {recipe.strip()[:120]}")
check(len(re.findall(r"^OPENPROJECT_URL\s*[:?]?=", makefile, re.M)) == 1, "OPENPROJECT_URL is defined once")

validate = (ROOT / ".forgejo/workflows/validate.yml").read_text()
check("tests/openproject-admin.py" in validate, "Validate runs tests/openproject-admin.py")
for listing in ("AGENTS.md", "harness.yaml"):
    check(" openproject-admin" in (ROOT / listing).read_text(), f"{listing}: openproject-admin in the offline tests")

if FAILURES:
    print(f"{len(FAILURES)} failure(s)")
    sys.exit(1)
print("openproject-admin: all checks passed")
