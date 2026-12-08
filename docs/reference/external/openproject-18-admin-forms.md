---
title: OpenProject 18.0.1 administration pages and forms
description: The 18.0.1 routes, form fields, data attributes and API v3 calls scripts/openproject-admin.py relies on, file by file, and what the source did not settle.
published: true
tags:
- api-reference
- current
- reference
- external
- openproject
- administration
editor: markdown
date: '2026-12-08T00:00:00.000Z'
dateCreated: '2026-12-07T00:00:00.000Z'
---

# OpenProject 18.0.1 administration pages and forms

> **ID:** REF-openproject-18-admin-forms · **Type:** api-reference · **Status:** current · **Updated:** 2026-12-08 · **Source:** Homelab/homelab-iac · commit [98bbe9aea58a](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/98bbe9aea58a6ae5c75567420c09af3abbace499/docs/reference/external/openproject-18-admin-forms.md) · `docs/reference/external/openproject-18-admin-forms.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/reference/external/openproject-18-admin-forms.md)
>
> **Related:** [OpenProject structure as code](/docs/guides/openproject-structure) · [OpenProject 18.0.1 API v3 and administration for the structure and the migration](/docs/reference/external/openproject-18-0-1-api-v3-and-administration)

`scripts/openproject-admin.py` ([guide](/docs/guides/openproject-structure#administration)) submits the
administration forms of OpenProject 18.0.1 as a browser does. Everything below was read in the source at tag
`v18.0.1` of `opf/openproject` (paths relative to it). Three live runs on the deployed 18.0.1 instance (2026-12-07)
have since confirmed or corrected parts of it: the sign-in, the status, type, role and custom field forms (created and
read back), the default status's disabled box (run 2), the form configuration editor's row keys and the workflow
matrix's names and axes (run 3), and the structure of the pages met next (token dialog and list, a type's projects
tab, the user forms, the board form; run 3, read only). Each settled point says so below. The fake
(`tests/fixtures/openproject/fake_openproject_web.py`) is built from these names and renders what was seen live.

## Session, sign-in, version

| File | Relied on |
|---|---|
| `config/routes.rb` | `match "/login"` (GET, POST), `get "/logout"`, `/account/consent`, `post "/account/confirm_consent"` |
| `app/views/account/_login.html.erb`, `app/forms/login_form.rb` | the form posts to `/login` with `username`, `password`, optional hidden `back_url`, the `autologin` check box only when that setting is on, submit `login` |
| `app/controllers/account_controller.rb`, `app/controllers/concerns/accounts/authentication_stages.rb` | a failed sign-in renders the login page with 422. A forced or expired password renders a password-change page instead of signing in. Success redirects (first login: `Setting.after_first_login_redirect_url` or the home page). An authentication stage (consent, a second factor) redirects to its own path. |
| `app/controllers/concerns/accounts/user_consent.rb`, `app/views/account/_user_consent_check.html.erb` | consent is asked only when `consent_required` is set (default `false`, `config/constants/settings/definition.rb`); the form posts `consent_check` |
| `lib_static/open_project/authentication/strategies/warden/session.rb` | API v3 accepts the session cookie for a GET. For other methods it needs `Sec-Fetch-Site: same-origin`; without https, `X-Requested-With: XMLHttpRequest` is accepted instead. The tool sends both. |
| `docs/api/apiv3/tags/root.yml` | `GET /api/v3` shows `coreVersion` to an administrator: the version guard |
| `config/constants/settings/definition.rb` | `password_active_rules` default lowercase, uppercase, numeric, special; `password_min_length` 10; `api_tokens_enabled` true; `consent_required` false |

## Statuses (checklist B)

| File | Relied on |
|---|---|
| `config/routes.rb`, `app/controllers/statuses_controller.rb` | `GET /statuses/new`; `POST /statuses` redirects to the index; `GET /statuses/:id/edit`; `PATCH /statuses/:id` (form `_method`), 303. Administrators only. |
| `app/forms/statuses/form.rb`, `app/models/permitted_params.rb` (`status`) | `status[name]` (required), `status[default_done_ratio]` (required), `status[category]` (radio), `status[is_default]`, `status[is_readonly]`, `status[excluded_from_totals]` (check boxes with a hidden `0`), `status[color_id]`. `is_default` is rendered disabled (box and hidden `0`) on the status that is the default (form.rb:74, `already_default_status?` 126-128): a default is unmarked only by marking another status. `is_readonly` is disabled without the Enterprise feature or on the default status (85, 130-135). The tool reads both as shown and sends neither when disabled (a browser sends nothing; `update` takes `permitted_params.status`, which needs neither, controller line 67). Confirmed live 2026-12-07. |
| `app/models/status.rb` | `enum :category, { to_do, in_progress, closed }`. `after_save :unmark_old_default_value`: a new default unmarks the old one. |

## Types (checklist C)

| File | Relied on |
|---|---|
| `config/routes.rb` | `resources :types` (index, destroy); `GET /types/creation_wizard/new`, `POST /types/creation_wizard`; per type the `type_variant_configuration` concern: `/types/:id/form_configuration/edit`, `/types/:id/workflow/edit`, `/types/:id/workflow/matrix`, `/types/:id/projects/edit`, `POST /types/:id/projects/link` |
| `app/controllers/work_package_types/creation_wizard_controller.rb`, `app/components/work_package_types/wizard/steps.rb` | steps `start details defaults form_configuration workflows project_attributes projects pdf`; `GET /types/creation_wizard/new` without `step` renders `start`, which has no form (seen live: links to `/types` and `?step=details`); the form is `GET /types/creation_wizard/new?step=details` (`FIRST_EDITABLE`): `type[name]`, `type[description]` (textarea), `type[color_id]`, `type[is_milestone]`, `type[is_in_roadmap]`, `type[allow_project_variants]` (each a hidden 0 and a check box). The tool submits `allow_project_variants=0`. The type exists after this POST (`create_type`), which answers 303 to the next step (`/types/:id/creation_wizard?step=defaults`); the later steps are optional. The new type reuses a workflow already in use (the first in display order) and the first form configuration, and discards its own. |
| `app/models/type.rb`, `app/models/type_variant.rb` | each type has a default variant; a variant names a `Workflow` and a `FormConfiguration` |

## Custom fields and form configurations (checklist D)

| File | Relied on |
|---|---|
| `config/routes.rb` (`resources :work_package_custom_fields`) | `/admin/settings/work_package_custom_fields` (index), `/new`, `POST` (create), `/:id/edit`, `PATCH /:id` |
| `app/controllers/admin/settings/custom_fields_base_controller.rb`, `app/controllers/concerns/custom_fields/shared_actions.rb` | the new page takes `field_format`. The create action needs a top-level `type` (`permitted_params.custom_field_type`) and redirects to the edit page. |
| `app/forms/custom_fields/details_form.rb` | on the new page only: the top-level hidden `type` and the hidden `custom_field[field_format]` (so an edit page does not show the format; the structure plan checks it in the work package schema); then `custom_field[name]` (required), `min_length`, `max_length`, `regexp`, `default_value`, `is_required`, `is_filter`, `searchable`, `admin_only`, each when the format offers it |
| `app/models/projects/scopes/available_custom_fields.rb` | a work package field is offered in a project when a variant enabled there has it in its form configuration. There is no "For all projects" for work package fields. |
| `app/components/work_package_types/form_configuration/read_only_banner_component.html.erb` | the type's form configuration tab links `/forms/:id/edit` (for an administrator, in administration) |
| `config/routes.rb` (`resources :form_configurations, path: "forms"`), `app/controllers/form_configurations/attributes_controller.rb`, `app/services/work_package_types/form_configuration_rows/move_service.rb` | `GET /forms/:id/edit` (reconciles the editor's records). `PUT /forms/:form_id/attributes/:id/move` with `list_type=attribute`, `list_id=<group id>`, `prev_id` (the item to follow; empty for first); `list_type=inactive_attribute` deactivates. |
| `group_component.rb`, `inactive_attributes_list_component.rb`, `attribute_item_data.rb`, `sortable_types.rb` (`work_package_types/form_configuration`) | groups carry `data-group-key` (`details` for Details, `app/models/type/attribute_groups.rb`) and a list with `data-sortable-lists--list-type-value="attribute"` and `data-sortable-lists--list-id-value=<group id>`; the inactive list has `…list-type-value="inactive_attribute"`; each row has `data-attr-key="custom_field_<N>"` (`CustomField#attribute_name`; the tool looked up `custom_field<N>` until live run 3 showed the underscore) and `data-sortable-lists--item-id-value=<record id>` |

## Roles (checklist E)

| File | Relied on |
|---|---|
| `config/routes.rb`, `app/controllers/roles_controller.rb` | `GET /admin/roles/new`, `POST /admin/roles`, `GET /admin/roles/:id/edit`, `PATCH /admin/roles/:id` (sets the permissions exactly) |
| `app/views/roles/_form.html.erb`, `_permissions.html.erb`, `app/models/permitted_params.rb` (`role`) | `role[name]`, `role[permissions][]` (one check box per permission, value = permission name, and a hidden empty value), `global_role`, `copy_workflow_from` |
| `app/helpers/roles_helper.rb#setable_permissions`, `app/contracts/roles/base_contract.rb#assignable_permissions` | the form's check boxes are the assignable permissions without the public and the hidden ones (<code>reject &#123; &#40;&#33;keep&#95;public &#38;&#38; permission&#46;public&#63;&#41; &#124;&#124; permission&#46;hidden&#63; &#125;</code>), grouped by enabled module |
| `app/services/roles/set_attributes_service.rb` | every save of a project role adds all public permissions (`model.permissions += OpenProject::AccessControl.public_permissions`); the edit form does not show them |
| `app/contracts/roles/base_contract.rb#check_permission_prerequisites` | a permission's `dependencies` are validated (an unmet one refuses the save), never added; hidden permissions are exempt |
| `app/controllers/roles_controller.rb#new` | the new form pre-checks the permissions of the built-in role *Non member*; the tool submits only its own values |

Public project permissions at v18.0.1 (`public: true`), recorded with their line in
`services/openproject/permissions-18.0.1.yaml` (`tests/fixtures/openproject/reduce-permissions.py`):

| Permission | Declared at |
|---|---|
| `view_project` | `config/initializers/permissions.rb:120` |
| `search_project` | `config/initializers/permissions.rb:128` |
| `view_news` | `config/initializers/permissions.rb:563` |
| `view_messages` | `config/initializers/permissions.rb:613` |
| `view_project_activity` | `config/initializers/permissions.rb:645` |

No project permission of the two files is hidden. `structure.yaml` keeps the public ones it names (`view_project` in
every role, `search_project` and `view_project_activity` in the lead's) as the statement of what a role can do; the
tool neither looks for their check boxes nor compares them. A save adds no dependency, so the read back expects
exactly the file's other permissions; `scripts/openproject_config.py` refuses a role without a non-public
dependency of one of its permissions.

## Workflows (checklist F)

| File | Relied on |
|---|---|
| `config/routes.rb` (`resources :workflows`) | `/workflows/:id/edit`, `GET`/`PATCH /workflows/:workflow_id/matrix` |
| `app/controllers/workflows/matrix_controller.rb` | `show` needs a Turbo Frame request: live (run 3) a GET without the `Turbo-Frame` header answers 500, as does an unknown workflow id; `update` answers turbo streams |
| `app/models/workflows/matrix_context.rb` | `tab` ∈ always, author, assignee; an update needs an explicit selection (`role_ids[]` naming exactly the roles shown). Without `status_ids[]` the axes are the selected role's saved statuses on that tab (`workflow.statuses(role:, tab:)`). `status_ids[]` adds statuses: `added_status_ids = requested - saved`, and every pair touching an added status is rendered checked (`newly_added?`), so it never shows the saved state of a role with nothing saved. The tool reads without it: a pair not shown is not saved. A variant's matrix under a type is read-only, the standalone one is not |
| `app/services/workflows/matrix_update_service.rb#matrix`, `bulk_update_service.rb#build_workflows` | only the keys of `status[…]` count (`each_key`): `status[<old>][<new>][]` as the browser sends it, the form the tool sends; the update replaces that role's transitions on that tab in that workflow |
| `app/components/workflows/matrix_table_component.html.erb:170-176` | `Primer::Alpha::CheckBox.new(scheme: :array, name: "status[<old>][<new>]", value: tab)`: rendered `name="status[<old>][<new>][]" value="<tab>"`, `checked` when the transition exists (or the pair is newly added); self pairs are shown too. Live run 3, without `status_ids[]`: 144 boxes, 132 checked for the saved Lead set; 0 boxes for a role with nothing saved; no `indeterminate_status` field with one role |
| `app/components/workflows/matrix_editor_component.html.erb` | the type's matrix frame (`/types/:id/workflow/matrix?role_ids[]=…`) shows the read-only box with the link `/workflows/:id/edit` |

## Projects: types, members, demonstration projects (checklist H, the OpenProject guide's step 6)

| File | Relied on |
|---|---|
| `app/controllers/work_package_types/projects_tab_controller.rb`, `app/components/work_package_types/projects_tab/add_form_component.rb` | `POST /types/:id/projects/link` with `project_ids[]` = `{"nodeId":"<project id>"}` adds the type's variant to those projects (a switch from another variant of the type asks first: the tool links only projects without the type) |
| `app/controllers/projects/settings/work_packages/types_controller.rb` | the per-project way (`variant_id` from an autocompleter): not used |
| `docs/api/apiv3/paths/project.yml` | `DELETE /api/v3/projects/:id`: 204, deleted by a background job; no status endpoint |
| API v3 (`REF-openproject-api-v3`) | memberships filtered by `project` and `principal`; `DELETE /api/v3/memberships/:id` |

### Archiving a project (`scratch-archive-plan|apply`, TASK-097)

Read 2026-12-08 from the tag's source and the user guide; not yet seen live.

| Source | Relied on |
|---|---|
| `app/models/projects/scopes/allowed_to.rb` | every permission path joins `projects.active = true`: members (`allowed_to_member_in_active_project_join`), non-members and anonymous (`…_in_active_project_condition`), enabled modules, administrators. `app/models/work_packages/scopes/allowed_to.rb` builds a non-administrator's visible work packages from that member union: an archived project's work packages are in no query, global ones included, of a non-administrator account (the lead). One more path: a work package shared with a user individually (`work_package_ids`), which the scratch hierarchy has none of |
| `app/services/projects/archive_service.rb` | archiving sets `active` false (`update_attribute`, no validation) on the project and on its `active_subprojects`, sends `PROJECT_ARCHIVED`; it deletes and changes nothing else (memberships, work packages, versions, queries stay) |
| `docs/api/apiv3` projects endpoint | `active` is a writable property ("whether the project is currently active or already archived"); `GET /api/v3/projects` with the filter `active` lists either |
| User guide, project information | archiving is open to instance and project administrators (or a role with *Archive project*); an archived project leaves the project list and is unarchived from the Project lists dashboard (filter Active off, the row's menu) |

Not settled: whether `PATCH /api/v3/projects/:id` with `active: false` runs the archive service (subprojects with it)
or only the update service: the tool archives subprojects first and reads every project back, so either way leaves the
same result; whether unarchiving a parent unarchives its subprojects (unarchive each, the parent first).

## Accounts and API tokens (the live checklist's account step)

| File | Relied on |
|---|---|
| `config/routes.rb` | `get "/users/:id/edit(/:tab)"`, `PUT /users/:id`, `POST /users/:id/change_status` |
| `app/views/users/_general.html.erb`, `app/components/users/form_component.rb`, `app/forms/users/form/authentication_form.rb` | the general tab's form (`method: :put`) has `user[password]`, `user[password_confirmation]`, `user[force_password_change]` (hidden `0` and box), the model-scoped `user[assign_random_password]` and the unscoped `send_information` (`scope_name_to_model: false`). Live run 3 (`/users/<id>/edit`): before it a second form, `PATCH /users/<id>/avatar/update_settings`; the account form also has `user[language]`, `user[department_id]`, `user[ldap_auth_source_id]` (selects) and `pref[…]` fields; on one's own account `user[login]` and `user[admin]` (box and hidden) are disabled. The tool never sends `user[assign_random_password]` or `send_information` (both mail a password). `/users/new` (`POST /users`, no login or password field) is not used by this tool |
| `app/controllers/users_controller.rb#update`, `app/models/permitted_params.rb#user_create_as_admin` | an administrator sets another user's password without confirming its own (`Users::BaseContract#password_writable?`). A password for an *invited* user activates the account, sets `force_password_change` and mails the password; for an active user the form's `force_password_change` applies. |
| `app/controllers/my/access_tokens_controller.rb`, `config/routes.rb` (`namespace :my`) | `GET /my/access_tokens/dialog?token_type=api`; `POST /my/access_tokens/generate_api_key` with `token_api[token_name]`, `token_api[expiry]` (`never` = no expiry); `DELETE /my/access_tokens/:id/revoke_api_key` (the owner revokes their own; it answers `redirect_to action: :index, status: :see_other`, line 132). The tool takes a tokens-page read or a revocation as valid only when it ends on `/my/access_tokens` and lists every token known to exist: an expired session's login page answers 200 too |
| `app/components/my/access_token/new_access_token_form.rb`, `access_token_created_dialog_component.html.erb`, `api/row_component.rb` | the created dialog shows the token once in an input named `openproject_api_access_token`; each row of the list shows the token's name and its revoke path |
| `app/contracts/api_tokens/create_contract.rb` (lines 36, 44-46), `app/models/token/named.rb` | a user's API token names are unique (`token_name_is_unique`: `errors.add(:token_name, :in_use)`); API tokens are not single-valued, so older ones stay until revoked. The tool revokes the older `homelab-iac` tokens before it mints |
| `app/components/my/access_token/api/table_component.rb`, `app/components/op_primer/border_box_row_component.html.erb` | `token_name` is the main column: rendered first in its row as the cell with `role="rowheader"`; the revoke link sits in the row's action cell after it. The tool reads the name from that cell and compares it exactly |

## Boards

| File | Relied on |
|---|---|
| `modules/boards/config/routes.rb`, `modules/boards/app/controllers/boards/boards_controller.rb`, `modules/boards/app/views/boards/boards/_form.html.erb` | `GET /projects/:id/boards/new`; `POST /projects/:id/boards` with `boards_grid[name]`, `boards_grid[attribute]`: six radios (`boards_helper.rb#board_types`: basic, status, assignee, version, subproject, subtasks; six seen live, run 3), the tool sends `status` |
| `modules/boards/app/services/boards/status_board_create_service.rb`, `base_create_service.rb` | an action board with one widget, `work_package_query`, whose options are `queryId` and the filter of the default status; its query is public, sorted manual then id |
| `docs/api/apiv3/paths/grids.yml`, `grid.yml`, `components/schemas/grid_write_model.yml`, `grid_widget_model.yml` | `GET /api/v3/grids`, `GET`/`PATCH /api/v3/grids/:id` with `rowCount`, `columnCount`, `widgets` (`id` null for a new one) |

## Disabled controls that carry state

A browser sends nothing for a disabled control, and `Form.value`/`Form.checked` skip it as a browser does; state is
read with `Form.shown`/`Form.shown_all` (what the page shows). Every control the tool reads state from, against the
18.0.1 source (read 2026-12-07):

| Reader | Source | Rendered disabled? | Tool |
|---|---|---|---|
| status `is_default` | `app/forms/statuses/form.rb:74`, `already_default_status?` 126-128 | yes, on the default status (box and hidden `0`) | read as shown, never sent when disabled; a default the file does not want is said in the plan (marking the wanted one unmarks it) |
| status `is_readonly` | same file :85, `readonly_disabled?` 130-135 | yes, without the Enterprise feature or on the default | read as shown, never sent when disabled; a read-only status whose box is disabled is a PROBLEM |
| status name, category, excluded from totals | same file :41, :61, :97 | no | an unexpected disabled one is a form PROBLEM |
| role `role[permissions][]` | `app/views/roles/_permissions.html.erb:66` (`styled_check_box_tag`, no `disabled`) | no (public and hidden permissions get no box) | form PROBLEM if disabled |
| custom field `max_length`, `regexp`, `searchable`, `is_required` | `app/forms/custom_fields/details_form.rb:74`, :106, :172, :196 | no (only the Enterprise radios of `project_specific_value_restriction`, :217 and :225, which the tool neither reads nor sends) | form PROBLEM if disabled |
| custom field `field_format` | same file :36-44 (a hidden field, new record only) | no | read when present |
| account `user[admin]` | `app/forms/users/form/attributes_form.rb:70-73` | yes, on the signed-in administrator's own account only | the tool reads it on DokuLab accounts only: form PROBLEM if disabled |
| account `user[force_password_change]` | `app/forms/users/form/authentication_form.rb:173-180` | no | form PROBLEM if disabled |
| workflow matrix `status[old][new]` | `app/components/workflows/matrix_table_component.html.erb:176`, `matrix_context.rb:73` | only when the whole matrix is read-only (a variant's tab, the wizard), never on the standalone `/workflows/:id/matrix` the tool reads | form PROBLEM if disabled |
| type wizard | `app/forms/work_package_types/details_form.rb:58-75` | colour, milestone, roadmap only on a type variant (`inherited?`, :81) | not read for state; the tool never sends a field the form disables |
| types, project types, projects, memberships, boards | API v3 | — | no control read |
| form configuration | data attributes of `/forms/:id/edit` | — | no control read |
| token list, token dialog | rows' `rowheader` cells; `new_access_token_form.rb:50-68` (expiry select, not disabled) | no | not read for state |

## What the source did not settle

In the order the lead meets them. First administration plan and apply (live checklist steps 2 and 3):

1. **Login page.** The administrator's login is `admin` (`OPENPROJECT_ADMIN_LOGIN` otherwise). The sign-in answers
   with a redirect away from `/login` on success.
2. **Form markup.** The Primer forms render a `required` attribute on required inputs, and Rails check boxes render
   a hidden `0` before the box. The form check depends on both.
   - Settled live (run 2, 2026-12-07): the default status's `status[is_default]` is disabled, box and hidden `0`;
     see Statuses.
3. **Custom field list.** `/admin/settings/work_package_custom_fields` links each field's edit page with the field
   name as the link text.
4. **Type wizard.** A type created by the wizard's first step alone (no further wizard step) is complete and
   usable.
5. **Form configuration editor.**
   - Settled live (run 3, 2026-12-07): the editor lists a new custom field as a movable inactive row
     (`data-attr-key="custom_field_<id>"`, numeric item id); groups and their rows appear in document order (list,
     then its rows; groups carry `data-group-key`); the move templates are `/forms/<id>/groups/{id}/move` and
     `/forms/<id>/attributes/{id}/move`.
   - Not yet seen: the Details group under the key `details` (run 3 did not print it; the tool keeps its PROBLEM line
     when it is missing), and the field placed after the last row of Details.
6. **Workflow ids.** The type's matrix frame (`/types/:id/workflow/matrix` with a `Turbo-Frame` header) carries
   the `/workflows/:id/edit` link even when no role has a transition yet.
   - Before the DokuLab roles exist (the plan), the frame is asked for the first role of `/api/v3/roles`, which
     may be a built-in role (Non member, Anonymous). The frame is assumed to link the workflow for that role too;
     if not, the plan shows a PROBLEM `… links no workflow` for each type (exit 1) until the roles exist.
7. **Workflow matrix.** Settled live (run 3, 2026-12-07), and corrected:
   - `status_ids[]` does not show the saved state: it pre-checks every pair touching a status the role has nothing
     saved for (676 of 676 for a fresh role with 26 ids). Read without it: the axes are the saved statuses.
   - The `PATCH` needs no further parameter (`displayed_status_ids`, `indeterminate_status`) for a single role: the
     132 transitions sent for Lead/always were stored.
   - The boxes are `status[<old>][<new>][]` with the tab as value; before run 3 the tool read none of them.
8. **Token dialog.**
   - Settled live (run 3, read only): the dialog answers a GET with the form inside a turbo stream (200), one form
     `POST /my/access_tokens/generate_api_key` with `token_api[token_name]` (text) and `token_api[expiry]` (select);
     with no token the list has no `rowheader` cell and no revoke path.
   - The created-token input's `value` attribute is the plain token.
   - Every row of the token list shows its name in the `rowheader` cell before its revoke path.
9. **Secret store** (first met when the administrator's token is stored).
   - Settled in review 1 from the code: `scripts/secrets.py set <path>` reads the path, writes only the given keys
     and deletes nothing, so `OPENPROJECT_ADMIN_PASSWORD` at `/openproject` stays, and the worker's and the
     reader's tokens can share `/openproject-checks`.
   - `secrets.py run` exits 2 alike for a path with no secrets yet (doku_secrets `EmptyPathError`, and the
     Infisical branch: "<store>: no secrets at <path>") and for a store it cannot read (`StoreCommandError`). The
     tool reads the run's standard error (names only, never values): "no secrets at <path>" means absent. For other
     wording it runs `/openproject` (the path it was started under) as a control: that succeeds, so the path is
     absent and a token is minted; that fails too, so the store is unreadable, a PROBLEM, and nothing is minted or
     reset.
   - After `set` succeeded (it reads the value back and compares it), a confirming read that answers absent or
     unreadable stops apply without revoking: the token is stored and verified ("run plan again"). Only a stored
     token that answers as another account, or not at all, is revoked.

Second administration apply (live checklist step 6) and the demonstration projects (step 8):

10. **Projects tab.** `POST /types/:id/projects/link` accepts the JSON node values without the tree's other
    fields, and answers 200.
11. **Session API writes.** The reverse proxy in front of OpenProject passes `Sec-Fetch-Site` through unchanged.
    If it does not, the first API write (removing the administrator's membership, or a board query) fails with 401.
12. **Accounts.**
    - The first password of an invited account is mailed to the `.invalid` address. The tool throws it away: a
      second submit, on the now active account and without `send_information`, sets a fresh password with no
      forced change, and only that one signs in. The mailed one never authenticates anything.
    - The instance's password rules are no stricter than 40 random characters of every class.
    - A second factor is not enforced. If it is, the account's sign-in stops with an error.
13. **Boards.**
    - The grid's scope is `/projects/<identifier>/boards` (or the project id).
    - The default status at board creation is Backlog (step B makes it so).
    - A column query created through API v3 with `hidden: true`, sorted manually then by id, behaves as one the
      interface creates.
    - Copying the first widget's options with another status id makes a valid column.
14. **Demonstration projects.** `DELETE /api/v3/projects/:id` with the session (the documentation names an
    administrator, not the authentication).
    - `/api/v3/projects` with the filter `active` = `f` lists the archived projects to an administrator. The tool
      reads `t` and `f` separately and merges them, so an archived subproject keeps its demonstration parent. If
      archived projects are not listed, an archived child goes unseen and is deleted with its parent: look under
      Administration → Projects for archived children of the two before `demo-apply`.
