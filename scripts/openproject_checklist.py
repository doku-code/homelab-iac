"""The administration checklist of the DokuLab structure in OpenProject 18.0.1 (TASK-094, review item 1).

Statuses, types, work package custom fields, roles with their permissions and workflows have no write API in
OpenProject 18.0.1. They are entered by a person in the administration interface (the supported mechanism), from
this checklist, generated from services/openproject/structure.yaml; nothing writes them through the database or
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
    lines.append("OpenProject 18.0.1 administration checklist for the DokuLab structure (generated from "
                 "services/openproject/structure.yaml by `make openproject-structure-checklist`; enter exactly these "
                 "values and change nothing else)")

    section("A", "Before you start")
    item("Log in as the instance administrator. Keep everything OpenProject seeded as it is: its statuses, types, "
         "priorities and roles (" + ", ".join(oc.BUILTIN_ROLES) + "). Unmark, rename or delete nothing.")
    item("The seeded roles are given to nobody in DokuLab's projects (openproject-structure apply assigns only the "
         "DokuLab roles). Their workflows do not know the DokuLab statuses: a work package created under a seeded "
         f"role would start in {next(s['name'] for s in statuses if s.get('default'))} with no way out. A person who "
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
        parts += ["Required: unchecked", "For all projects: checked if the form offers it (verify live: otherwise "
                  "enable the field per project, step H2)",
                  f"Searchable: {'checked' if spec.get('searchable') else 'unchecked'}"]
        item("; ".join(parts) + "; Save.")
    for name in type_names:
        item(f"Types → {name} → Form configuration: add " + " and ".join(f"\"{f['name']}\"" for f in fields.values())
             + " to the Details group; Save.")

    section("E", "Roles (Administration → Users and permissions → Roles and permissions → + Role)")
    for key, role in roles.items():
        perms = role["permissions"]
        item(f"Name \"{role['name']}\"; Global role: unchecked; Copy workflow from: none; check exactly these "
             f"{len(perms)} permissions and no other:")
        for perm in perms:
            lines.append(f"     - {catalogue[perm]['label']} ({perm})")
        lines.append("   Create.")

    section("F", "Workflows (Administration → Work packages → Workflows → Edit)")
    names = [s["name"] for s in statuses]
    first = type_names[0]
    for key, role in roles.items():
        rule = config["workflows"].get(key)
        if rule == "all":
            item(f"Role \"{role['name']}\", type \"{first}\", uncheck \"Only display statuses that are used by this "
                 f"type\": check every transition between the {len(names)} DokuLab statuses (tab Default); Save.")
        elif rule:
            item(f"Role \"{role['name']}\", type \"{first}\": check only these transitions; Save:")
            for t in rule:
                tab = "User is assignee" if t.get("assignee") else ("User is author" if t.get("author") else "Default")
                lines.append(f"     - {t['from']} → {t['to']} (tab {tab})")
        else:
            item(f"Role \"{role['name']}\": no transition on any type (leave every box unchecked).")
    others = [t for t in type_names if t != first]
    item(f"Copy workflow: from type \"{first}\" and each role above to the types " + ", ".join(f"\"{t}\"" for t in others)
         + " (same role); Copy.")

    section("G", "Check")
    item("make openproject-structure-plan: no BLOCKING line for a status, type or custom field. The plan cannot read "
         "a custom field's regular expression: open each field once and compare it with step D.")
    item("Role permissions and workflow transitions: after the accounts have tokens, run make "
         "openproject-structure-checks (the lead, worker and reader accounts, none an administrator; the "
         "administrator holds no role) and record the result in the task.")
    section("H", "In each DokuLab project, after make openproject-structure-apply created it (verify live)")
    idents = [oc.project_spec(k, config)["identifier"] for k in oc.project_keys(config)]
    item("Types: in each of the " + str(len(idents)) + " projects (" + ", ".join(idents) + "), Project settings → "
         "Work packages → Types: check " + ", ".join(f"\"{t}\"" for t in type_names) + " (the "
         f"{len(types['add'])} types of step C are not enabled in a project by themselves; the seeded ones usually "
         "are); Save. The plan's `enable type` lines name each project and type still missing.")
    item("Custom fields, one of two (verify live which the 18.0.1 form offers): (a) step D's \"For all projects\" was "
         "checked: nothing to do here; (b) it was not offered: in each of the same projects, Project settings → "
         "Work packages → Custom fields: check " + " and ".join(f"\"{f['name']}\"" for f in fields.values())
         + "; Save. Either way the plan then shows no `missing in the work package schema` line.")
    item("Members: in each of the same projects, Project settings → Members lists only the DokuLab accounts. If the "
         "administrator who ran apply is listed (verify live: whether creating a project through the API makes an "
         "administrator its member), remove that membership: the plan blocks every administrator member.")
    item("make openproject-structure-plan again: no `enable type` manual line, no BLOCKING field or member line.")
    return "\n".join(lines).lstrip("\n") + "\n"
