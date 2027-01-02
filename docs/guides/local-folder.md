---
title: The private working folder (.local/)
description: 'The fixed layout of .local/ on the workstation: a place for each kind of file, naming, how long logs stay, what is never deleted, and the check that lists what is out of place.'
published: true
tags:
- guide
- current
- workstation
- files
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2027-01-01T00:00:00.000Z'
---

# The private working folder (.local/)

> **ID:** GUIDE-local-folder · **Type:** guide · **Status:** current · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [5c329bfe1e3c](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/5c329bfe1e3c8ffe0bccbbdf2552404cf4feb861/docs/guides/local-folder.md) · `docs/guides/local-folder.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/local-folder.md)
>
> **Related:** [Engineering orchestration](/docs/guides/engineering-orchestration)

`.local/` holds what the checkout needs or produces and Git must not have. It is not a place to drop files: every entry at its
top is in the table below. `make local-layout` lists what is not, and the logs past their limit; it reads this table and
changes nothing.

## Rules

- **A file nobody will open again is not kept.** Temporary files go to the session's scratchpad.
- **A log is kept** for a change to production or a failure still being worked on, as `logs/<year-month>/<date>-<what>.log`.
  It is deleted after **60 days**; what must last longer is written on the work package.
- **Files of one task** go in `work/<work package>-<topic>/`. When the work package is done, what matters is on it and the folder goes.
- **A script worth keeping** belongs in `scripts/`, not here.
- **A new entry at the top** needs a row here, in the same change as the code that writes it.
- **Recovery rows are never cleaned**, moved or pruned without the operator's word for the named file.

## Layout

| Entry | Holds | Kept |
|---|---|---|
| `secret-store` | which secret store is in use | always |
| `ci-collector.env` | the CI collector's private settings | always |
| `provisioning-sandbox.yml` | the address of the machine used for installation tests | until its tests end |
| `inventory/` | Ansible inventories the Make targets write, `<service>-inventory.json` | rewritten at each run |
| `logs/` | logs by month | 60 days |
| `work/` | files of one task | until its work package is done |
| `operator/` | the operator's decisions and mandates, by date | always |
| `reviews/` | briefs and review reports | always |
| `investigations/` | private results of a study | until superseded |
| `archive/` | what belonged to a retired service or a finished migration | until the operator agrees to delete it |
| `recovery/` | **recovery:** encrypted recovery bundles and state copies | never cleaned |
| `state-backups/` | **recovery:** OpenTofu states before a change | never cleaned |
| `legacy/` | **recovery:** the retired environment's states and files | never cleaned |
| `lead-recovery/` | **recovery:** checkpoints of the lead's work | never cleaned |
| `postgresql-backups/` | **recovery:** database dumps before a change | never cleaned |
| `media-backups/` | **recovery:** media applications' settings before a change | never cleaned |
| `plane-backup/` | **recovery:** Plane's last backups | never cleaned |
| `plane-backups/` | **recovery:** Plane's restore test | never cleaned |
| `plane-export/` | **recovery:** Plane's exports | never cleaned |
| `plane-final-20261209/` | **recovery:** Plane's final archive | never cleaned |
| `plane-sync/` | **recovery:** Plane's last synchronization records | never cleaned |
| `pfsense/` | **recovery:** pfSense settings before a change | never cleaned |
| `state-before-retirement-20261230/` | **recovery:** the retired workstation's OpenTofu state | never cleaned |
| `legacy-state-archive-2026-11-16.tar` | **recovery:** the legacy roots' states | never cleaned |
| `mgmt-tfstate-before-gpu-2026-11-20` | **recovery:** a state before a change | never cleaned |
| `validation-guest-tfstate-before-import-20261209.json` | **recovery:** a state before a change | never cleaned |
| `ci-runner-restore-20261209.json` | **recovery:** the CI runner's settings before a change | never cleaned |
| `audit/` | written by the audit targets | by its tool |
| `authentik/` | written by the Authentik targets | by its tool |
| `ci-collector/` | the CI collector's state | by its tool |
| `collections/` | Ansible collections under test | by its tool |
| `deploy/` | the deployment check's records | by its tool |
| `disposable/` | records of the throwaway guests | by its tool |
| `forgejo-restore/` | Forgejo restore tests | by its tool |
| `garage-restore/` | Garage restore tests | by its tool |
| `homepage/` | Homepage's rendered configuration | by its tool |
| `integrate/` | integration worktrees | `make lead-cleanup` |
| `merge-gate/` | the merge checks' reports | `make lead-cleanup` |
| `netbox/` | NetBox plans and exports | by its tool |
| `openproject/` | OpenProject plans and state | by its tool |
| `openproject-export/` | the readable copy of the work packages | by its tool |
| `os-patching/` | the patching report | by its tool |
| `pbs/` | Proxmox Backup Server plans | by its tool |
| `penpot-compat/` | Penpot compatibility tests | by its tool |
| `penpot-persistence/` | Penpot persistence tests | by its tool |
| `penpot-restore/` | Penpot restore tests | by its tool |
| `proxmox-install/` | installation plans, one folder per machine, and the images | images until the machines are installed |
| `rehearsal/` | rehearsals of a migration | by its tool |
| `tmp/` | a target's short-lived files | emptied by its target |
| `tofu-check/` | OpenTofu validation cache | by its tool |
| `validation-guest/` | the validation guest's records | by its tool |
| `wiki-browser/` | the portal's browser checks | by its tool |
| `wiki-export/` | the portal's rendered pages | by its tool |
| `wiki-verify.json` | the portal's last verification | rewritten at each run |

Records from before 2027 name logs at the top of `.local/`: look for the same file name under `logs/`.
