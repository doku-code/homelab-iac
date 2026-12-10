---
title: Windmill forms for homelab-iac
description: 'Design of the Windmill forms over the repository''s versioned entry points: catalog, layout, fields, result page, boundaries, mocks, open questions (WP #359).'
published: true
tags:
- architecture
- draft
- windmill
- forms
- design
editor: markdown
date: '2026-12-10T00:00:00.000Z'
dateCreated: '2026-12-10T00:00:00.000Z'
---

# Windmill forms for homelab-iac

> **ID:** ARCH-windmill-forms-for-homelab-iac · **Type:** architecture · **Status:** draft · **Updated:** 2026-12-10 · **Source:** Homelab/homelab-iac · commit [504201bc78de](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/504201bc78de0631edb96c8f9317fee91192982a/docs/architecture/windmill-forms-for-homelab-iac.md) · `docs/architecture/windmill-forms-for-homelab-iac.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/architecture/windmill-forms-for-homelab-iac.md)
>
> **Related:** [ADR-005: Windmill over a versioned service catalog](/docs/decisions/adr-005-windmill-service-catalog) · [ADR-008: Workstation bootstrap, validation-only CI](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only) · [ADR-014: Dedicated Forgejo deployment runner](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner) · [ADR-021: autonomous engineering program, standing authorization and repository organizations](/docs/decisions/adr-021-autonomous-engineering-program-standing-authorization-approv) · [Disposable VM](/docs/guides/disposable-vm) · [Target homelab platform architecture](/docs/architecture/platform)

## Overview

Status: **draft for the operator's review** (WP #359, step 1). Nothing here is built. The operator judges the
mocks of the three forms in [Mocks](#mocks) and answers the [open questions](#open-questions); the forms follow
in step 2, only after that.

The operator's request (2026-12-10): forms in Windmill for this repository that are "modulable" and keep "a sense
of aesthetic and logical" for the Windmill integration. The frame is [ADR-005](/docs/decisions/adr-005-windmill-service-catalog):
Windmill holds forms and schedules that call the repository's versioned entry points; it is never an engine of its
own and never needed for recovery.

### Where a form can run today

This decides more than the look, so it comes first. Every form calls the entry point a person calls at the
terminal, but where that entry point can run is fixed by what holds the state and the credentials:

| Lane | Runs where | Holds | Reaches today |
|---|---|---|---|
| **Read** | the Windmill worker in k3s | the NetBox read token `f/netbox/read_token` (the only workspace variable, `VARIABLES` in `scripts/windmill-admin.py`); public Git | NetBox, VictoriaMetrics, the repository at main |
| **Propose** | the Windmill worker | a Forgejo token that can push a branch and open a pull request (does not exist yet: question Q3) | a pull request, never a merge |
| **Dispatch** | the deploy runner ([ADR-014](/docs/decisions/adr-014-dedicated-forgejo-deployment-runner)), started through the Forgejo workflow `Deploy` | the runner's scoped Proxmox token `deploy-runner@pve`, in a root-owned file no job reads | `plan` and `plan-destroy` of the roots on the runner allowlist: only `ci-disposable` today |
| **Workstation** | the operator workstation ([ADR-008](/docs/decisions/adr-008-workstation-bootstrap-ct301-validation-only)) | every other root's state and private tfvars, the secret store | everything else; Windmill cannot reach it and must not |

Consequences, stated plainly:

- A form never applies. `apply` on the runner needs a plan hash approved over SSH (`make deploy-runner-approve`),
  and every workstation root needs its `*_APPLY_APPROVED` and `*_PLAN_SHA256` at the terminal. A form shows the
  plan and the exact approval commands; the approval stays where it is.
- A plan of a live root (dns, k3s, postgresql and the others) cannot run from Windmill: its state exists only on
  the workstation. Until a shared state backend exists (TASK-010, an operator decision), the plan form covers the
  runner's roots and answers the others with the terminal command (question Q4).
- The disposable VM (WP #260) runs at the workstation in v1 ("running it from `deploy-runner-01` is an operator
  decision for later", [disposable VM guide](/docs/guides/disposable-vm)). Its create and remove forms need that
  decision (question Q2); its list form does not.

## Structure

### Catalog

What people actually do, one form each. "Lane" refers to the table above.

| Form | What the person wants | Entry point (the same at the terminal) | Lane | The result shows |
|---|---|---|---|---|
| `f/guests/disposable_vm_create` | a throwaway Debian VM for a day or a week | `make disposable-vm-up` (`scripts/disposable-vm.py up`) | Dispatch (Q2) | slot, address, SSH line, expiry, the checks passed, plan SHA256 |
| `f/guests/disposable_vm_remove` | give a slot back | `make disposable-vm-down` | Dispatch (Q2) | verified removal, lease released, archive directory |
| `f/guests/disposable_vm_list` | who holds which slot, until when | `make disposable-vm-list` (its NetBox part) | Read | the four slots with owner and expiry |
| `f/roots/plan` | what would this root change, with nothing applied | Deploy workflow `plan` / `plan-destroy` (`homelab-deploy <root> plan`); for a workstation root: `make <root>-plan` at the terminal | Dispatch | plan counts, PLAN_SHA256, commit, the review and approval commands |
| `f/guests/new_vm` | a new VM as a pull request, reviewed before anything exists | new in step 2: `make guest-root-new` (`scripts/guest-root-new.py`) | Propose (Q3) | the pull request, the files, the allocation used, the gate's state, what remains |
| `f/guests/new_container` | the same for an LXC container | the same script, `--module lxc-container` | Propose (Q3) | as above |
| `f/netbox/next_free` (exists) | where a new machine of a role can go | `doku-netbox next_free` (`make netbox-*`) | Read | the proposal |
| `f/netbox/inventory_summary`, `f/netbox/list_roles` (exist) | what is there | `doku-netbox` reads | Read | as today |
| `f/services/state` | is a service up, and what is behind its name | the access declarations of `ansible/vars/dns.yml` (the ones `tests/access.py` checks) and the probe series in VictoriaMetrics | Read | per name: front door, backend, last probe results, NetBox record |

Left out, and why:

- **Apply or destroy of a root**: the approval of the exact plan stays at the terminal or over SSH (see
  [Boundaries](#boundaries)). A form that applies would move the approval into a web page.
- **Configure targets** (`*-configure`, Ansible): they need secrets from Phase and pinned host keys on the
  workstation.
- **Secret operations, backup and restore, k3s rebuild**: these are recovery paths, and Windmill is never needed for
  recovery (ADR-005, ADR-008 point 5).
- **`make media-mounts`**: needs root on the node.
- **OpenProject and lead tooling** (`openproject-*`, `lead-*`): the lead's tools, not the operator's daily work.
- **Wiki freshness**: already a schedule (`f/wiki/freshness`), not a form.

### Layout and naming

```text
f/guests/      disposable_vm_create, disposable_vm_remove, disposable_vm_list, new_vm, new_container
f/roots/       plan
f/services/    state
f/netbox/      next_free, inventory_summary, list_roles      (exist; kept, question Q5)
f/wiki/        freshness and its schedule                     (exists)
f/lib/         forms   (shared code: result page, dispatch, links; not a form)
```

- **Folders are what the person acts on** (guests, roots, services), not the tool underneath.
- **Script names are `<object>_<verb>`**, so that one object's forms sort together: `disposable_vm_create`,
  `disposable_vm_remove`, `disposable_vm_list`. A form that only shows has no verb (`plan`, `state`).
- **Summary**: `<Folder>: <what you get, in the person's words>`, in the style of the existing scripts
  ("NetBox: next free address and VMID for a role"). Examples: "Guests: a disposable VM for a day",
  "Roots: what would change (plan only)".
- **Description**: three sentences, always in this order. What it does; which entry point it calls and at which
  commit ("Calls make disposable-vm-up at main's commit on the deploy runner"); what it never does ("It never
  applies a root; removal is Guests: give a disposable VM back").
- Files stay where `make windmill-push` reads them: `windmill/f/<folder>/<name>.py` with its `<name>.script.yaml`.
  `push` never deletes, so a renamed form leaves its old path in Windmill until someone deletes it there by hand.

### Field conventions

- **Name** = the entry point's argument, lower case, without the target's prefix: `DISPOSABLE_SIZE` and `--size`
  become `size`. A module input keeps its module name (`cores`, `memory`, `disk_gb`).
- **Label**: sentence case, what the person decides ("How long"), not the variable ("ttl").
- **Help**: one sentence, then the allowed values, then where the default comes from
  ("Hours or days, at most 7d. Default 24h, as make disposable-vm-up").
- **Order**, the same in every form:
  1. what (size, root, module);
  2. where (role, node; proposed from NetBox);
  3. how much (cores, memory, disk);
  4. for whom and how long (owner, TTL);
  5. the work package;
  6. the approval, last, and only where question Q2 allows one.
- **Defaults** come from the source (the Make target's `?=`, the script's argument, the module's `default`),
  never invented in the form. The owner defaults to the signed-in user.
- **Every form has `work_package`** (an OpenProject number): optional for read forms, required for `new_vm` and
  `new_container`. The result links it.
- **No value reaches a shell as text.** A form passes its values as the dispatch's inputs or as environment
  variables. The entry point checks each one before use, as the Make targets already do (`DISPOSABLE_OWNER_RE`,
  the TTL and slot patterns).

#### Fields come from the source: a test that compares

The mechanism is **a test** (`tests/windmill-forms.py`, step 2), not generation. Each form's `.script.yaml` carries
its fields with a label, a help text and a `from` pointer to the one place the field is defined. `make
windmill-push` puts the label, help, allowed values and default into the schema it sends; today
`signature_schema` sends only the argument names and defaults, with an empty description. The test fails when:

- an argument of the source has no field and is not listed under `not_in_form` with a reason;
- a field has no source, or its type, default or allowed values differ from the source's;
- a field's name differs from the argument of `main()`.

Why a test: the labels, help texts and order are what the operator reviews, so they are written in Git and reviewed
as text; a generator would make them an output and add a tool. The repository already keeps copies equal this way:
`tests/disposable-vm.py` holds one slot table across the NetBox configuration, the script and the root, and
`tests/windmill-netbox.py` keeps the pinned doku-netbox lines of the scripts equal to `requirements-doku.txt`.

The test reads the module's `variables.tf` at the pinned commit from the module tree that `tofu init` fetches, as
the validation workflow already does anonymously for `disposable-vm`. The test contacts nothing else.

The form `f/guests/new_vm`, with the real input names of doku-tofu-modules `headless-vm` v1.3.0:

```yaml
# windmill/f/guests/new_vm.script.yaml (step 2; shown for the review)
summary: "Guests: a new VM, as a pull request"
kind: script
module: headless-vm                    # the source of every `module:` pointer below, at the root's pin
fields:
  - name: role
    label: Role
    help: The NetBox role; it decides the node, the address range and the VMID range.
    from: netbox:role                  # choices = NetBox roles with a vmid_range (f/netbox/list_roles)
  - name: name
    label: Name
    help: The guest's name, also its hostname and its root directory under terraform/stacks.
    from: module:profile.name
  - name: protection
    label: Keeps data?
    help: Yes = headless-vm (prevent_destroy). No = headless-vm-disposable (rebuildable).
    from: module-variant               # choices = the two module names, checked to exist at the pin
  - {name: cores,   label: Cores,            help: Virtual CPUs.,                from: module:profile.cores,   default: 2}
  - {name: memory,  label: Memory (MiB),     help: Dedicated memory.,            from: module:profile.memory,  default: 2048}
  - {name: disk_gb, label: System disk (GB), help: The OS disk on scsi0.,        from: module:profile.disk_gb, default: 16}
  - {name: started, label: Start it now,     help: "Default as the module: no.", from: module:started}
  - {name: on_boot, label: Start at boot,    help: "Default as the module: no.", from: module:on_boot}
  - {name: description,  label: Notes,        help: Shown in Proxmox; at most 8192 bytes.,             from: module:description}
  - {name: work_package, label: Work package, help: The OpenProject number this guest is for (required)., from: form}
not_in_form:
  profile.node: from the NetBox proposal for the role
  profile.vm_id: from the NetBox proposal
  profile.ipv4: from the NetBox proposal
  profile.gateway: from the NetBox proposal
  profile.dns_servers: from the NetBox proposal
  profile.bridge: one bridge, vmbr0, as in every root
  profile.disk_datastore: the node's VM datastore, from the root convention
  image_id: the newest Debian 13 cloud image on the media storage
  ssh_public_key: keys/mgmt-control-01.pub, as in every root
  username, tags, cpu_type, agent_timeout, disk_discard, disk_ssd, disk_iothread: module defaults; change them in the pull request
  network_firewall, network_queues, data_disks: module defaults; change them in the pull request
```

Where the module has a default (`started` and `on_boot`: false), the test checks the field against it. `cores`,
`memory` and `disk_gb` have no module default, so those form defaults are written once in the form, and the test
checks only their type.

### The result page

Every form returns the same shape. `f/lib/forms` builds it and returns it as a page: Windmill shows a returned
`markdown` result as formatted text, and the raw JSON stays available beside it.

```text
<OUTCOME>  <one line in the person's words>

What ran      <entry point>  at commit <short sha>  (link to the commit)
Where         <lane>: <Windmill job> / <Forgejo Actions run> (links)
Plan          <N> to add, <N> to change, <N> to destroy      PLAN_SHA256 <sha256>
Evidence      <the lines the terminal prints, copied, not recomputed>
Work package  #<n> (link)
Next          <the exact command(s) a person runs next, or "nothing">
```

- OUTCOME is one of DONE, PLANNED, PROPOSED, REFUSED, FAILED. REFUSED names the guard that refused (the entry
  point's message, unchanged) and its exit code; FAILED keeps the JSON the entry point printed.
- The plan line is the line `tofu plan` prints, and the SHA256 is the one `homelab-deploy` or the Make target
  prints: the same evidence as at the terminal. The full plan is not on the page: the Deploy job's log is public, so
  the plan is reviewed on the runner (`make deploy-runner-review`), as today.
- Links point at Forgejo (commit, pull request, Actions run) and OpenProject (the work package). Nothing private
  is printed: no token, no plan body, no tfvars.

## Constraints

### Boundaries

| A form never … | Enforced today by | Step 2 adds |
|---|---|---|
| applies or destroys without the approval the entry point requires | the Make targets refuse without `*_APPROVED` and the plan SHA256; on the runner, `homelab-deploy` applies only a SHA256 found in a root-owned approval file written over SSH (`make deploy-runner-approve`); `Deploy` runs only from main with `DEPLOY_RUNNER_APPROVED` | `tests/windmill-forms.py` refuses a form that sends `operation: apply` or sets an `*_APPLY_APPROVED` |
| holds a Proxmox credential | ADR-008 and ADR-014: Proxmox tokens live in the workstation's store and in the runner's root-owned credentials file (`deploy-runner@pve` only); `make windmill-bootstrap` writes only the variables in `VARIABLES` of `scripts/windmill-admin.py` (one NetBox read token) | a test pins `VARIABLES` to an allowlist with no Proxmox or PVE name |
| becomes needed for recovery | ADR-005 and ADR-008 point 5: each entry point is a Make target or script that runs at the terminal without Windmill; `windmill/README.md` states it | the test requires each form to name its terminal entry point, and that target to exist in the Makefile |
| runs unreviewed code against infrastructure | `Deploy` has `workflow_dispatch` only and checks main; the wrapper clones main itself; no `pull_request` trigger on the `homelab-iac` runner (AGENTS.md); `make windmill-push` publishes from a reviewed checkout | none |
| merges its own pull request | branch protection on main and the merge gate (`scripts/lead-integrate.sh`) | the Forgejo token has no merge right (Q3) |
| puts typed text into a shell | the Make targets check each value against a pattern before use | forms pass values as inputs, never interpolated |

## Key flows

### Mocks

What the person sees, field by field. Brackets are inputs; the line under a field is its help text.

#### 1. A disposable VM

Shown as it would be with question Q2 answered "the deploy runner runs it".

```text
Guests › A disposable VM for a day                                   f/guests/disposable_vm_create
Creates one Debian 13 VM on pve-lab in a free slot (lab-disp-01 … 04), configured, monitored and verified.
Calls make disposable-vm-up at main's commit on the deploy runner. Removal: Guests › Give a disposable VM back.

Size              [ small            v ]
                  small: 1 core, 1 GiB, 8 GB · medium: 2 cores, 2 GiB, 16 GB. Default small.
For whom          [ <signed-in user>   ]
                  Recorded on the lease in NetBox. Letters, digits, . _ @ - ; at most 64.
How long          [ 24h                ]
                  Hours or days, at most 7d (the lease pool's maximum). Default 24h.
Keep on failure   [ ]
                  Keep the VM and its lease for inspection when a check fails. Default no.
Work package      [                    ]
                  Optional: the OpenProject number this VM is for.
I approve         [ ]
                  Creating this VM. Stands for DISPOSABLE_VM_APPROVED=yes; without it nothing runs.

                                                                                   [ Run ]
```

```text
DONE  lab-disp-02 is yours until 2026-12-11 09:14 UTC

What ran      make disposable-vm-up  at commit 7eec7df  (commit)
Where         dispatch: Windmill job 0194… / Forgejo Actions run 812 (links)
VM            lab-disp-02 · VMID 902 · pve-lab · 192.168.0.242 · small
Connect       ssh debian@192.168.0.242
Plan          1 to add, 0 to change, 0 to destroy      PLAN_SHA256 3f9c…a1
Checks        running, guest agent address, SSH with pinned key, cloud-init done,
              qemu-guest-agent, timesyncd, alloy, ssh active, metrics within 3 min, lease active
Lease         owner <signed-in user> · id 5b1e… · expires 2026-12-11 09:14 UTC
Work package  #412 (link)
Next          Give it back: Guests › Give a disposable VM back, slot lab-disp-02
              (terminal: make disposable-vm-down DISPOSABLE_VM_APPROVED=yes DISPOSABLE_NAME=lab-disp-02)
```

A refusal reads, for example, `REFUSED  no free slot after three attempts (exit 3)`, followed by the slots and their
owners from the list form.

#### 2. A read-only plan of a root

```text
Roots › What would change (plan only)                                         f/roots/plan
Plans one OpenTofu root at main's commit; nothing is applied.
Calls the Deploy workflow (homelab-deploy <root> plan) on the deploy runner. Approval and apply stay with you.

Root              [ ci-disposable    v ]
                  The roots the deploy runner may plan (its allowlist). The other roots are planned at
                  the workstation; choosing one shows the command (question Q4).
Operation         [ plan             v ]
                  plan, or plan-destroy (what a removal would delete). Default plan.
Work package      [                    ]
                  Optional: the OpenProject number this plan is for.

                                                                                   [ Run ]
```

```text
PLANNED  ci-disposable: 1 to add, 0 to change, 0 to destroy (not approved, nothing applied)

What ran      homelab-deploy ci-disposable plan  at commit 7eec7df  (commit)
Where         dispatch: Windmill job 0194… / Forgejo Actions run 813 (links)
Plan          1 to add, 0 to change, 0 to destroy      PLAN_SHA256 9a0d…4e
Created       2026-12-10 08:02 UTC (expires after the runner's maximum plan age)
Work package  none given
Next          Review the full plan on the runner:  make deploy-runner-review DEPLOY_ROOT=ci-disposable
              Approve exactly this plan:           make deploy-runner-approve DEPLOY_RUNNER_APPROVE=yes DEPLOY_ROOT=ci-disposable DEPLOY_PLAN_SHA256=9a0d…4e
              Then apply:                          Forgejo › Actions › Deploy › apply with that SHA256
```

For a workstation root:

```text
REFUSED  dns is planned at the workstation only: its state and private variables live there (ADR-008)

Next          At the workstation: make dns-plan DNS_ALLOCATION_REVIEWED=yes
```

#### 3. A new guest from a module, as a pull request

```text
Guests › A new VM, as a pull request                                          f/guests/new_vm
Writes a new OpenTofu root on doku-tofu-modules headless-vm v1.3.0 and opens a pull request. Nothing is
created in Proxmox: the pull request is reviewed, merged by the lead and planned like every root.

Role              [ k3s-server       v ]
                  The NetBox role; it decides the node, the address range and the VMID range.
                  Proposal now: pve-infra · 192.168.0.64/24 · VMID 214 (f/netbox/next_free; nothing reserved)
Name              [                    ]
                  The guest's name, also its hostname and its directory under terraform/stacks.
Keeps data?       ( ) Yes: headless-vm, protected by prevent_destroy
                  (•) No: headless-vm-disposable, rebuildable
Cores             [ 2    ]    Virtual CPUs.
Memory (MiB)      [ 2048 ]    Dedicated memory.
System disk (GB)  [ 16   ]    The OS disk on scsi0.
Start it now      [ ]         Default as the module: no.
Start at boot     [ ]         Default as the module: no.
Notes             [                                        ]
                  Shown in Proxmox; at most 8192 bytes.
Work package      [      ]    The OpenProject number this guest is for (required).

                                                                                   [ Run ]
```

```text
PROPOSED  pull request #418: a new VM build-01 on headless-vm-disposable v1.3.0

What ran      scripts/guest-root-new.py (make guest-root-new)  at commit 7eec7df  (commit)
Where         propose: Windmill job 0194… → branch guest/build-01 (link)
Pull request  #418 (link) · gate: pending
Allocation    pve-infra · 192.168.0.64/24 · VMID 214, proposed by NetBox at 08:05 UTC, not reserved;
              the root's validation and make <root>-plan check it again
Files         terraform/stacks/build-01/ main.tf, variables.tf, versions.tf, outputs.tf,
              terraform.tfvars.example, tests/build-01.tftest.hcl
              renovate.json, services/renovate/coverage.yaml (the module's consumers)
Remains       Make targets, the configuration role and the service integration contract
              (docs/guides/adding-a-service.md): listed as a checklist in the pull request
Work package  #420 (link)
Next          Review the pull request. Nothing exists until it is merged, planned and applied at the
              workstation.
```

All names, numbers and hashes in the mocks are examples.

## To verify against Windmill 1.876 in step 2

Not checked in this step, because no Windmill was reached:

- that a returned `markdown` result renders as formatted text;
- that a schema's `order` and `enum` render as the field order and a dropdown;
- that a script can import a shared script (`f/lib/forms`);
- that the signed-in user's address is available to a script, for the owner's default.

Where one of these does not hold, the design keeps the same page and fields by the nearest means: a self-contained
block kept equal across scripts by the test, or the raw JSON result.

## Open questions

The lead turns these into a decision work package for the operator. The first option of each is the
recommendation.

- **Q1. Where do forms that touch infrastructure run?**
  - A (recommended): they dispatch the existing `Deploy` workflow on the deploy runner, plan only; approval and
    apply stay over SSH and at the terminal.
  - B: nowhere; forms only read and propose pull requests, and show the terminal command for everything else.
  - C: the Windmill worker holds a Proxmox token. Against ADR-008 and ADR-014; not recommended.
- **Q2. The disposable VM from a form.**
  - A (recommended): the deploy runner gets a `disposable-vm` operation (a token limited to `pve-lab` and the
    NetBox lease token), in its own work package. The form's approval box stands for `DISPOSABLE_VM_APPROVED=yes`,
    which ADR-021 already treats as routine for the workflow's own sandbox VM.
  - B: as A, but each create also needs an approval over SSH, as roots do.
  - C: it stays at the workstation; the form only lists the slots and shows the command.
- **Q3. The credential that lets Windmill dispatch and open pull requests.**
  - A (recommended): one Forgejo account for the forms, its token limited to the homelab-iac repository (push a
    branch, open a pull request, dispatch `Deploy`), with no merge right, stored as a Windmill variable by `make
    windmill-bootstrap`.
  - B: two tokens, one to dispatch and one to propose.
  - C: none; only the read forms are built.
- **Q4. The plan form and the roots whose state is on the workstation** (every live root except `ci-disposable`).
  - A (recommended): the form lists them and answers with the exact terminal command, until a shared state backend
    is decided (TASK-010).
  - B: decide the shared state backend first and move the roots' state to the runner.
  - C: list only the runner's roots.
- **Q5. The existing `f/netbox/*` scripts.**
  - A (recommended): keep their paths; the new folders sit beside them.
  - B: move them to `f/inventory/` and delete the old paths in Windmill by hand.
- **Q6. Who may run the forms.**
  - A (recommended): the Windmill administrators of today (`WINDMILL_SSO_ADMINS`).
  - B: a new Authentik group for operators, with the forms that change things restricted to it.
- **Q7. New guests: one form per module family, or one form.**
  - A (recommended): `new_vm` and `new_container`, because their fields differ (swap, nesting, template).
  - B: one form with a module choice, leaving the fields that do not apply empty.
