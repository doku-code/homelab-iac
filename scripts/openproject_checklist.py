"""The administration checklist of the DokuLab structure in OpenProject 18.0.1 (TASK-094, review item 1).

Statuses, types, work package custom fields, roles with their permissions and workflows have no write API in
OpenProject 18.0.1. scripts/openproject-admin.py enters them through the administration interface as a browser does
(`make openproject-admin-apply`); this checklist, generated from services/openproject/structure.yaml, is the
human-readable statement of what that tool does and the fallback by hand. Nothing writes them through the database or
the application's internals. `openproject-structure.py plan` then verifies what API v3 can read (statuses with
category, default and totals flag; types; the custom fields in every project and type schema) and blocks apply until
it matches; role permissions and workflow transitions are verified with the permission and transition table of the
guide, run with non-administrator accounts.

Labels shown are those of OpenProject 18.0.1's English locale (config/locales/en.yml and the boards module's); menu
paths follow the administration guide and are on the guide's list of things to confirm live.
"""
from __future__ import annotations

import openproject_config as oc

CATEGORY_LABELS = {"to_do": "To-do", "in_progress": "In progress", "closed": "Closed"}  # status/category in en.yml


def checklist(config: dict) -> str:  # noqa: C901
    lines: list[str] = []
    step = {"section": "", "n": 0}

    def section(letter: str, title: str):
        step["section"], step["n"] = letter, 0
        lines.extend(["", f"{letter}. {title}"])

    def item(text: str):
        step["n"] += 1
        lines.append(f"{step['section']}{step['n']}. {text}")

    statuses = config["statuses"]
    types = config["types"]
    type_names = oc.type_names(config)
    fields = config["custom_fields"]
    roles = config["roles"]
    catalogue = oc.permission_catalogue()
    public = oc.public_permissions()
    lines.append("OpenProject 18.0.1 administration checklist for the DokuLab structure (generated from "
                 "services/openproject/structure.yaml by `make openproject-structure-checklist`; `make "
                 "openproject-admin-apply` does these steps, this text says what it does and is the fallback by hand: "
                 "enter exactly these values and change nothing else)")

    section("A", "Before you start")
    item("Log in as the instance administrator. Keep everything OpenProject seeded as it is: its statuses, types, "
         "priorities and roles (" + ", ".join(oc.BUILTIN_ROLES) + "). Unmark, rename or delete nothing.")
    item("The seeded roles are given to nobody in DokuLab's projects (openproject-structure apply assigns only the "
         "DokuLab roles). Their workflows do not know the DokuLab statuses: a work package under a seeded role "
         "could not change its status (18.0.1 applies a role's workflow to changes, not at creation). A person who "
         "needs access gets a DokuLab role.")

    section("B", "Statuses (Administration → Work packages → Status → + Status), in this order")
    for spec in statuses:
        flags = [f"Name \"{spec['name']}\"", f"Category \"{CATEGORY_LABELS[spec['category']]}\"",
                 f"Default: {'checked' if spec.get('default') else 'unchecked'}",
                 "Exclude from calculation of totals in hierarchy: "
                 + ("checked" if spec.get("excluded_from_totals") else "unchecked"),
                 "Work package read-only: unchecked", "% Complete and colour: leave as offered"]
        item("; ".join(flags) + "; Save.")
    default = next(s["name"] for s in statuses if s.get("default"))
    item(f"Making {default} the default unmarks the seeded default (New): that is the only change to a seeded object.")

    section("C", "Types (Administration → Work packages → Types)")
    item("Keep " + ", ".join(types["reuse"]) + " as seeded (name, colour, settings).")
    for name in types["add"]:
        item(f"+ Type: Name \"{name}\"; leave every other field as offered; Create.")

    section("D", "Work package custom fields (Administration → Custom fields → Work packages → + Custom field)")
    for key, spec in fields.items():
        parts = [f"Format \"Text\"", f"Name \"{spec['name']}\""]
        if spec.get("max_length"):
            parts.append(f"Maximum length {spec['max_length']}")
        parts.append(f"Regular expression {spec['regexp']}" if spec.get("regexp") else "Regular expression: empty")
        parts += ["Required: unchecked", f"Searchable: {'checked' if spec.get('searchable') else 'unchecked'}",
                  "every other field as offered"]
        item("; ".join(parts) + "; Save.")
    item("18.0.1 has no \"For all projects\" for a work package field: a field is offered in a project through the "
         "form configuration of each type enabled there (the next steps and H1).")
    item("Form configurations: each type uses a named form configuration (Types → <type> → Form configuration names it "
         "and links \"Edit\"; several types may share one: the types of step C reuse the first one in use). For each "
         "form configuration used by " + ", ".join(f"\"{t}\"" for t in type_names) + ": move "
         + " and ".join(f"\"{f['name']}\"" for f in fields.values())
         + " from the inactive attributes into the Details group (it saves on drop).")

    section("E", "Roles (Administration → Users and permissions → Roles and permissions → + Role)")
    for key, role in roles.items():
        perms = [p for p in role["permissions"] if p not in public]
        item(f"Name \"{role['name']}\"; Global role: unchecked; Copy workflow from: none; check exactly these "
             f"{len(perms)} permissions and no other:")
        for perm in perms:
            lines.append(f"     - {catalogue[perm]['label']} ({perm})")
        held = [p for p in role["permissions"] if p in public]
        if held:
            lines.append(f"   Public, no check box (every role holds them): {', '.join(held)}.")
        lines.append("   Create.")

    section("F", "Workflows (Administration → Work packages → Workflows → <workflow> → Edit)")
    names = [s["name"] for s in statuses]
    item("Each type uses a named workflow (Types → <type> → Workflow names it and links \"Edit\"; several types may "
         "share one: the types of step C reuse the first one in use). Do F2 to F" + str(len(roles) + 1)
         + " in every workflow used by " + ", ".join(f"\"{t}\"" for t in type_names) + ".")
    for key, role in roles.items():
        rule = config["workflows"].get(key)
        if rule == "all":
            item(f"Role \"{role['name']}\", statuses: add every DokuLab status: check every transition between the "
                 f"{len(names)} DokuLab statuses (tab Default) and none on the other tabs; Save.")
        elif rule:
            item(f"Role \"{role['name']}\": check only these transitions; Save:")
            for t in rule:
                tab = "User is assignee" if t.get("assignee") else ("User is author" if t.get("author") else "Default")
                lines.append(f"     - {t['from']} → {t['to']} (tab {tab})")
        else:
            item(f"Role \"{role['name']}\": no transition in any workflow (leave every box unchecked).")

    section("G", "Check")
    item("make openproject-admin-plan: nothing to do, no DIFFERENT line (it reads every value above, the regular "
         "expressions and transitions included); make openproject-structure-plan: no BLOCKING line for a status, "
         "type or custom field.")
    item("Role permissions and workflow transitions: after the accounts have tokens, run make "
         "openproject-structure-checks (the lead, worker and reader accounts, none an administrator; the "
         "administrator holds no role) and record the result in the task.")
    section("H", "In each DokuLab project, after make openproject-structure-apply created it (verify live)")
    idents = [oc.project_spec(k, config)["identifier"] for k in oc.project_keys(config)]
    item("Types: in each of the " + str(len(idents)) + " projects (" + ", ".join(idents) + "), enable "
         + ", ".join(f"\"{t}\"" for t in type_names) + " (Types → <type> → Projects → add the projects, or in a "
         "project: Project settings → Work packages → Types → + Type; the "
         f"{len(types['add'])} types of step C are not enabled in a project by themselves; the seeded ones usually "
         "are); Save. The plan's `enable type` lines name each project and type still missing.")
    item("Custom fields: nothing per project. In 18.0.1 a project offers a work package field when a type enabled "
         "there has it in its form configuration (D, H1; Project settings → Work packages → Custom fields only shows "
         "it). The plan then shows no `missing in the work package schema` line.")
    item("Members: in each of the same projects, Project settings → Members lists only the DokuLab accounts and the operator's account. If the "
         "administrator who ran apply is listed (verify live: whether creating a project through the API makes an "
         "administrator its member), remove that membership: the plan blocks every other administrator member.")
    item("make openproject-structure-plan again: no `enable type` manual line, no BLOCKING field or member line.")
    return "\n".join(lines).lstrip("\n") + "\n"
