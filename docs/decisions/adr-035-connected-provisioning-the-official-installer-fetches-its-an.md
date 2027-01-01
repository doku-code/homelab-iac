---
title: 'ADR-035 — Connected provisioning: the official installer fetches its answer once from a single-use authorization on the controller'
description: 'Proposed (#1237): the official installer fetches its answer once from a CLI-opened, expiring authorization per machine and plan; no secret on the medium; offline path unchanged'
published: true
tags:
- decision
- proposed
- provisioning
- proxmox
- installation
- authorization
- netbox
- phase
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2026-12-31T00:00:00.000Z'
---

# ADR-035 — Connected provisioning: the official installer fetches its answer once from a single-use authorization on the controller

> **ID:** ADR-035 · **Type:** decision · **Status:** proposed · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [b0b6f5879363](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/b0b6f58793638264b8ab8eb1af6a09b4920bb721/docs/decisions/ADR-035-connected-provisioning-the-official-installer-fetches-its-an.md) · `docs/decisions/ADR-035-connected-provisioning-the-official-installer-fetches-its-an.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/decisions/ADR-035-connected-provisioning-the-official-installer-fetches-its-an.md)
>
> **Related:** [ADR-036 — Bare-metal provisioning uses the official Proxmox network installer](/docs/decisions/adr-036-bare-metal-provisioning-uses-the-official-proxmox-network-in) · [Connected provisioning design](/docs/architecture/connected-provisioning-design) · [Single provisioning stick: feasibility of one USB medium for discovery and the Proxmox VE installation](/docs/investigations/single-provisioning-stick-feasibility-of-one-usb-medium-for) · [Provisioning data contracts](/docs/guides/provisioning-data-contracts) · [Proxmox VE automated installation](/docs/guides/proxmox-ve-automated-installation) · [Proxmox VE 9.3: automated installation (pins and the behaviour the generator relies on)](/docs/reference/external/proxmox-ve-9-3-automated-installation) · [ADR-034 — Field-level ownership of physical infrastructure data](/docs/decisions/adr-034-field-level-ownership-of-physical-infrastructure-data) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f)

> **Not to be accepted.** The simpler [ADR-036](/docs/decisions/adr-036-bare-metal-provisioning-uses-the-official-proxmox-network-in)
> (2027-01-01) replaces this proposal. It keeps the single-use approval and drops the process on the workstation, the
> pairing codes and the two modes. Kept as the record of the analysis.

Proposed (#1237). The operator's instructions of 2026-12-31 are the specification: #1099 comment 5133 (sections 5, 8
and 9) and comment 5229. The reuse matrix is on #1237 (comments 5239 to 5241), and the lead's position, which this
record turns into a decision, is comment 5242. Acceptance is the operator's. The protocol, the matrix, the threat and
failure cases, and what is stored where are in the [design](/docs/architecture/connected-provisioning-design).
Nothing here creates a listener, a certificate, a credential or a service: each of those waits for this decision
(Consequences).

## Context

A machine is provisioned today in two ways. Both are offline, and both prove the plan before anything is written
([guide](/docs/guides/proxmox-ve-automated-installation)):

- a machine-specific installer ISO with the answer embedded;
- the single stick of #1236: discovery, then the official installer reading the answer from the stick's partition
  behind a one-time flag.

Both take a deployment input and a plan (with its digest) through the stages of `doku_proxmox_bootstrap`, and both end
in the `doku.installation-result/1` contract ([contracts](/docs/guides/provisioning-data-contracts)).

The operator wants connected provisioning as the normal workflow, in two modes on one backend:

- **Mode A, zero-touch:** for a known machine with an approved exact plan. "Unknown or conflicting hardware must cause
  refusal."
- **Mode B, interactive:** #1235 and #1236 as they stand.

The instruction adds limits, among them:

- "Do not embed reusable Phase, NetBox, Forgejo or administrative credentials into universal USB media."
- "Do not automatically trust serial numbers, MAC addresses or UUIDs as authentication credentials."
- "Prefer the simplest maintainable mechanism. A CLI-based approval mechanism is sufficient."
- "Do not replace working native installation mechanisms."

What the official tooling of Proxmox VE 9.3-1 already does was read in its source and documentation; nothing was
booted for it (the design's matrix):

- **The medium:** a prepared ISO can fetch its answer over HTTPS from an embedded URL. The installer pins the
  server's leaf certificate by its SHA-256 fingerprint.
- **The request:** it POSTs a hardware report with the DMI identifiers and the network cards' addresses, and no
  disks.
- **Before writing:** it checks the answer before any disk write, and stops when a disk filter matches nothing.
- **After installing:** it runs a first-boot hook from the ISO and reports success once through a webhook.
- **What it lacks:** it has no state. It retries nothing, reports no failure, and answers the same request again.
  The machine itself is not authenticated.

Proxmox Datacenter Manager is the official answer server. It has no single-use answer, no approval step and no
comparison with an inventory, and it would be new permanent infrastructure.

## Decision

1. **The machine side is official and stays official.** The generic medium, the HTTP answer retrieval with the
   pinned certificate, the answer checks, the disk filter, the first-boot hook from the ISO and the
   post-installation webhook are used as they are. We build no transport and no installer stage of our own for the
   installation itself.
2. **What we build is the decision, and it stays small.** On the automation controller it:
   - matches the installer's request to exactly one open authorization;
   - compares the request with the approved plan;
   - answers once, marking the authorization used before the answer is sent;
   - expires the authorization;
   - closes it on the webhook or on a timeout.
   The states "used" and "closed" live on the controller, never in the plan or on the medium. The answer is the
   plan's answer, generated by the one renderer (`answer.render`) and bound by the plan's digest.
3. **Proxmox Datacenter Manager is not adopted.** Its ideas are: expiring authorization, hashed storage, one webhook
   token per installation, one text for every refusal.
4. **Authentication is the simplest mechanism that holds.** The medium carries the controller's URL and certificate
   fingerprint and **no secret**. The controller is authenticated by the pin. The machine is not authenticated, so
   what protects an installation is the authorization itself:
   - it is single-use and time-limited;
   - it is opened from a trusted session on the workstation, by a CLI command, for one machine and one plan digest.
   Identifiers (serial numbers, UUID, hardware addresses) select the authorization and are never treated as
   credentials. A permanent token rotated after each installation is rejected: the medium would be rewritten each
   time, and it protects less.
5. **Mode A comes in two strengths.** Verified is the default; direct is allowed only by a deployment profile that
   says so.
   - *Verified:* the same medium boots our discovery unattended and sends the observation. The controller opens the
     authorization only when every disk and card is what the plan bound. This loses no guarantee; it is Mode B
     without the questions.
   - *Direct:* the official installer asks the controller, with no stage of ours. It loses one guarantee: nothing
     sees an unexpected disk, or new content on the approved disk, before the installer runs. The request carries no
     disks, and a foreign `rpool` or `pve` on another disk is renamed. It is acceptable only for a machine observed
     recently and not opened since.
6. **Mode B (interactive) stays as #1235 and #1236 build it.**
   - Connected, the live stage pairs with the controller: a short code shown on the machine's own screen is
     approved by a CLI command on the workstation (the idea of RFC 8628, not an OAuth server).
   - Offline, it keeps the answer partition and the one-time flag. **The offline path is not replaced:** it keeps
     working without a controller, and its stick and tests stay as they are.
7. **One backend for both modes.** Both use the same chain: observation, resolution against NetBox (doku-netbox),
   input check, plan and digest, the authorization envelope and the on-site confirmation (#1235 comment 5166),
   answer generator, official installer, installation result, reconciliation. The modes differ only in who supplies
   the observation and who gives the confirmation.
8. **Cloud-init stays where it is:** guests only, through the provider's `initialization` block in the OpenTofu
   roots. Proxmox documents cloud-init for guests and warns against installing it on the host. The answer file and
   the first-boot hook are the host's native equivalent.
9. **Intent and format stay as they are.** The deployment input is mostly independent of Proxmox; the plan's
   artifact digests and the profiles are not. `answer.render` is the one seam. No second renderer is built or
   designed; a second operating system would be a new major version of the contracts.
10. **A host is operational only after its verification.** The webhook is evidence; it comes before the first boot.
    The installation result from the existing SSH checks is what the reconciliation reads. The move to `active`
    remains the operator's state change.

## Alternatives considered

- **Proxmox Datacenter Manager as the answer server.** No single-use answer: a stick left in a machine reinstalls it
  while its token is valid. It has no approval and no inventory comparison, and it is new permanent infrastructure.
  Rejected; its ideas are taken (point 3).
- **A permanent token on the medium, rotated after each installation.** The medium must be rewritten each time. A
  token that is not rotated (a failed installation, a lost report) installs again, and it is readable by whoever
  holds the medium. Rejected.
- **A static low-privilege bearer token on the medium**, as the official `--answer-auth-token` allows. It stops
  scanners without the medium and nobody who has it. Optional as a noise filter, never counted as security.
- **A per-installation token in a DHCP option.** DHCP is unauthenticated clear text, and each installation would
  need a DHCP change, which is a network change here. Rejected.
- **The live stage writes the answer to the stick's partition after pairing** (no network needed afterwards). It is a
  second payload besides the HTTP mode, the password hash stays on the stick until it is deleted, and repeat
  protection rests on the boot flag, not the server. Kept as the offline path, not as the connected hand-over.
- **Cloud-init on the host.** No supported way, and the native answer file and first-boot hook already cover it.
  Rejected.
- **Only the direct Mode A.** Loses the guarantee that every attached disk and its content is what was approved
  (point 5). Rejected as the default.

## Consequences

**The operator decides, besides this record:**

- **A listener on the workstation.** The controller process listens on one HTTPS port only while an authorization is
  open, and exits when none is open. Which networks may reach it is part of the decision; no firewall, VLAN or DHCP
  change is assumed.
- **A persistent controller key pair.** Its certificate's fingerprint goes into the media. It is a new credential:
  where it is kept (Phase, with a copy for recovery) and what replacing it means (every medium rebuilt) are part of
  the decision.
- **Whether a deployment profile may allow direct Mode A**, and the default authorization window.
- **The design's experiments before any use on hardware:**
  - the added one: the live stage pairs, the machine reboots into the official installer in HTTP mode, the
    controller answers once, and a second boot is refused;
  - the direct and verified modes on a disposable VM.

**Follow-up after acceptance, each its own work package:**

- the controller CLI and process: authorize, approve, list, close;
- the HTTP release variant (`prepare-iso --fetch-from http`);
- the live stage's pairing;
- the envelope's contract, if it needs a new field or major version ("say so before changing the schema",
  #1235 comment 5166).

**Unchanged:**

- the offline single stick and its validation run;
- the two-stick path;
- the stages, contracts and renderer;
- the secret store (ADR-004);
- NetBox's ownership rules (ADR-034).

**Limits that stay:** no credential on universal media; no direct access to NetBox or Phase from the installation
environment (the controller alone calls them, through doku-netbox and doku-secrets); identifiers never
authenticate.
