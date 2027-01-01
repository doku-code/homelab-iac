---
title: Connected provisioning design
description: 'Draft with ADR-035 (#1237): reuse matrix, modes A and B on one backend, protocol, what the machine may ask, threats, failures, what is stored where and what is new'
published: true
tags:
- architecture
- draft
- provisioning
- proxmox
- installation
- authorization
editor: markdown
date: '2027-01-01T00:00:00.000Z'
dateCreated: '2026-12-31T00:00:00.000Z'
---

# Connected provisioning design

> **ID:** ARCH-connected-provisioning-design · **Type:** architecture · **Status:** draft · **Updated:** 2027-01-01 · **Source:** Homelab/homelab-iac · commit [b0b6f5879363](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/b0b6f58793638264b8ab8eb1af6a09b4920bb721/docs/architecture/connected-provisioning-design.md) · `docs/architecture/connected-provisioning-design.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/architecture/connected-provisioning-design.md)
>
> **Related:** [ADR-035 — Connected provisioning: the official installer fetches its answer once from a single-use authorization on the controller](/docs/decisions/adr-035-connected-provisioning-the-official-installer-fetches-its-an) · [Single provisioning stick: feasibility of one USB medium for discovery and the Proxmox VE installation](/docs/investigations/single-provisioning-stick-feasibility-of-one-usb-medium-for) · [Provisioning data contracts](/docs/guides/provisioning-data-contracts) · [Proxmox VE automated installation](/docs/guides/proxmox-ve-automated-installation) · [Proxmox VE 9.3: automated installation (pins and the behaviour the generator relies on)](/docs/reference/external/proxmox-ve-9-3-automated-installation) · [ADR-034 — Field-level ownership of physical infrastructure data](/docs/decisions/adr-034-field-level-ownership-of-physical-infrastructure-data) · [ADR-004: Secrets — Phase at runtime, SOPS + age for bootstrap](/docs/decisions/adr-004-secrets-phase-runtime-sops-bootstrap) · [ADR-016: NetBox is the inventory and IPAM source of truth, populated from Git and read-only discovery](/docs/decisions/adr-016-netbox-is-the-inventory-and-ipam-source-of-truth-populated-f)

> **Not built.** [ADR-036](/docs/decisions/adr-036-bare-metal-provisioning-uses-the-official-proxmox-network-in) took a simpler
> path; what runs is in [network provisioning](/docs/guides/network-provisioning). The official tooling's matrix and the threat
> cases below remain useful.

A draft that goes with [ADR-035](/docs/decisions/adr-035-connected-provisioning-the-official-installer-fetches-its-an)
(proposed): nothing here is built before the operator accepts it.

Sources:

- the operator's instructions: #1099 comments 5133 (sections 5, 8, 9) and 5229;
- the research on #1237 (comments 5239 to 5241). It read Proxmox VE 9.3-1's installer and assistant 9.2.14 in source
  and documentation; nothing was booted;
- the lead's position (comment 5242);
- the authorization envelope (#1235 comment 5166).

"F:" refers to the [feasibility
assessment](../investigations/single-provisioning-stick-feasibility-of-one-usb-medium-for.md) of the single stick.

Labels: **\[source\]** verified in the official source, **\[doc\]** documented, **\[assumption\]** reasoned from those, to
be proven by an experiment.

## Overview

Connected provisioning puts the automation controller, the workstation that already holds NetBox and Phase access,
between a booted machine and the installation.

- **The machine side is the official installer:** generic medium, HTTPS answer retrieval with a pinned certificate,
  answer checks, disk filter, first-boot hook, webhook.
- **The controller adds one thing the installer lacks: state.** Its authorization opens for one machine and one
  plan, answers once, expires, and closes on the webhook or a timeout.
- **Everything else is reused:**
  - the stages of `doku_proxmox_bootstrap` (observation, input check, plan and digest, `answer.render`, first-boot
    script, installation result);
  - doku-netbox for the inventory;
  - doku-secrets for the credentials.
- **The offline single stick of #1236 stays as it is.**

## What the official tooling does, and what we add

| Step | Official mechanism | Missing for us | Verdict |
|---|---|---|---|
| Generic reusable medium | `prepare-iso --fetch-from http --url … --cert-fingerprint …`: no machine data in the ISO **\[source\]** | One prepared ISO has one fetch mode | Reuse |
| Finding the controller | URL in the ISO; else DHCP options 250/251; else DNS TXT records **\[source\]** | DHCP and DNS are unauthenticated | Reuse the embedded URL only |
| Controller proves itself | SHA-256 fingerprint of the leaf certificate **\[source\]** | No key or CA pinning: a new certificate breaks every medium | Reuse |
| Installer proves itself | `--answer-auth-token <name>:<secret>` as a bearer header **\[source\]** | Shared, permanent, readable from the medium | Not used as security (optional filter) |
| Hardware report | JSON POST, schema 1.1 **\[source\]** | Disks, CPU, memory, firmware, Secure Boot, boot mode, link state | Reuse for identity; disks from our discovery |
| Answer generation | Examples; Proxmox Datacenter Manager **\[doc\]** | Approved plan, single use, inventory comparison | Build the decision |
| Answer checks | Typed parser and semantic checks before any write **\[source\]** | — | Reuse |
| Disk and network match | udev property filters **\[source\]** | Protection of disks that are not targets | Reuse the filter; build the check (verified mode) |
| First-boot hook | `from-iso` **\[source\]** | `from-url` sends no authentication | Reuse `from-iso` |
| Success report | `[post-installation-webhook]`, schema 1.3 **\[source\]** | No failure report, one attempt | Reuse; build a timeout |
| Retries | None: each network step is tried once **\[source\]** | A person reboots | Accept |
| Repeated boot | No state on the medium (F:G) | Single use | Build on the controller |

**The request:**

- **It carries** **\[source\]**:
  - the product;
  - the ISO release;
  - DMI system serial, SKU, UUID and name;
  - baseboard and chassis serials and asset tags;
  - every Ethernet interface's name and hardware address.
- **It does not carry:** disks, CPU, memory, manufacturer, firmware version, Secure Boot state, boot mode, PCI
  devices, link state, or any nonce or proof of identity.
- **How to read it:**
  - A DMI key is absent when the firmware lacks it, so every one is optional.
  - Hardware addresses arrive in upper case.
  - Placeholder serials are common on cheap machines **\[assumption\]**, so matching uses several fields.

## Structure

| Part | Where | What it holds or does | New? |
|---|---|---|---|
| Connected medium | USB stick or network boot | The official ISO prepared with `--fetch-from http`, the controller's URL and certificate fingerprint; in the verified mode also our live system. **No secret.** | New release variant |
| Offline stick (#1236) | USB stick | Unchanged: partition mode, one-time flag, the plan's answer | No |
| Controller CLI | Workstation, operator's session | `authorize`, `approve <code>`, `list`, `close`; reads the saved plan and checks its digest as the iso stage does | New code |
| Controller process | Workstation | One HTTPS listener, started by the CLI, running only while an authorization is open | New listener (operator's decision) |
| Controller state | Workstation, under `.local/` | Authorization records, webhook reports, the refusal log | New files |
| Controller key pair | Workstation (copy in Phase) **\[assumption\]** | The TLS certificate whose fingerprint the media carry | New credential (operator's decision) |
| Inventory and credentials | NetBox, Phase | Read and written by the controller only, through doku-netbox and doku-secrets | No |

## Key flows

### The authorization

An authorization is opened from the operator's session for one saved plan whose digest the operator reviewed. It
holds:

- its id;
- the device (NetBox id and asset tag);
- the identifiers to match, taken from the plan's `bound`: system serial, UUID, and the hardware addresses of the
  cards the plan binds;
- the plan digest and the answer's digest;
- the ISO release;
- the mode (direct, verified or interactive);
- an expiry, one hour by default **\[proposal\]**;
- the hash of one random webhook token;
- its state: open, then used, then closed.

Rules:

1. **Matching.** A request is answered only if it matches exactly one open, unexpired authorization, and every
   identifier the authorization names is present and equal (addresses compared without case). The product and ISO
   release must be the plan's. Two authorizations that would match the same request refuse both, and the CLI
   refuses to open the second one.
2. **Used before sent.** The record is written as used and synced to disk **before** the answer is sent. A lost
   response costs a new authorization, never a second installation.
3. **The answer** is the plan's answer, whose digest the plan names. Its webhook section (the controller's URL, the
   fingerprint, the per-authorization token) is part of the plan. How the installer carries the token **\[assumption:
   as Proxmox Datacenter Manager does\]** is proven by the first experiment.
4. **One text for every refusal.** The installer sees one text (and stops in its shell, no disk touched). The real
   reason is written to the refusal log.
5. **Closing.** The webhook, with the valid token, closes the authorization once and is kept as evidence. Without it
   the authorization closes "unreported" after a timeout, 45 minutes after the answer by default **\[proposal\]**.
   `close` closes it at any time.
6. **Verification decides.** After either close, the existing post-installation checks run from the workstation
   over SSH, with the host key compared across two channels: the webhook's host keys or the first-boot console,
   and the network scan. They produce `doku.installation-result/1`, and the reconciliation reads that result. The
   webhook alone never moves a device.

### Mode A, verified (the default)

1. The operator authorizes the plan in verified mode.
2. The medium boots our discovery unattended. The live stage collects the observation and sends it to the
   controller over the pinned connection.
3. The controller compares the identity, every disk (stable ids, sizes, signatures) and every card with what the
   plan bound, and checks that the plan is still valid. On any difference it refuses and says why in its log; the
   machine shows a fixed refusal.
4. On agreement the authorization moves to "answerable". The machine reboots into the official installer in HTTP
   mode, which asks as in rule 1.

### Mode A, direct (only where the deployment profile allows it)

The medium boots the official installer directly, and it asks as in rule 1. One guarantee is lost: nothing checks
the disks before the installer runs (see [Disk safety](#disk-safety)).

### Mode B, connected

1. The live stage sends its observation and gets back a long random device code, kept in memory, and a short user
   code, shown on the machine's own screen. The idea is RFC 8628's. The user code is 8 characters from a 32-symbol
   alphabet and expires after 10 minutes **\[proposal\]**.
2. On the workstation the operator runs `approve <user code>`. The CLI shows the observation's summary, and the
   operator compares it, and the code, with the machine's screen.
3. The device code then lets the live stage, and only it, read its authorization envelope and plan, and send change
   requests and the on-site confirmation. This is the #1235 interface: local changes inside the envelope, controller
   changes as requests that return a new envelope.
4. The on-site confirmation (typing the hostname) binds the exact plan. The controller opens a single-use
   authorization for that digest, and the machine reboots into the official installer in HTTP mode.

### Mode B, offline

Unchanged (#1236): the bundle on the stick, the answer partition, the one-time flag.

### What the booted machine can and cannot ask

| It can | It cannot |
|---|---|
| Send its observation and start one pairing (live stage) | Reach NetBox, Phase or any other service through the controller |
| Poll its pairing; read its own envelope and plan after approval | Read another machine's authorization, plan or answer |
| Send change requests and its confirmation | Open, widen or extend an authorization |
| Fetch the answer once, when its request matches (installer) | Fetch an answer again, or after the expiry |
| Post the webhook once, with the token of its authorization | Change NetBox or a device's state |

## Disk safety

**Refused before any write:**

- An expected disk is absent: the exact filter key matches nothing **\[source\]**.
- A ZFS mirror is short of a disk: the member count **\[source\]**.

**Prevented only by our discovery stage** (verified mode and Mode B):

- An unexpected disk carrying a foreign `rpool` or `pve`: the installer renames it **\[source\]**.
- New data on the approved disk: the installer wipes it **\[source\]**.
- An approved disk moved into another machine: the controller compares the identifiers **\[assumption\]**.

So the direct mode is acceptable only for a machine observed recently and not opened since. The plan's validity (7
days) bounds the first condition; nothing checks the second. The disposable tests of #1099 comment 5229, section 6 (foreign pools,
volume groups, synthetic data, ambiguous identities) apply to both modes.

## Threat cases

| Case | What happens | Why it holds, or what is left |
|---|---|---|
| A machine reports a known serial, UUID or address | It gets the answer only while an authorization for that machine is open, and only if no other request used it first | Identifiers select, never authenticate. During the window an imitator gets the answer: a password hash (the password strong and random, only its hash sent), public keys, addresses. The real machine is then refused ("used"), which shows the misuse. Short windows limit it |
| A replayed request or pairing | Refused: the authorization is used before the answer is sent; the device code is single-use and expires | — |
| A stolen or copied medium | It holds the URL and the fingerprint, no secret: the holder can ask and is refused without an open authorization | The holder can alter the medium and give it back. Secure Boot does not cover the GRUB configuration or the ISO contents in this layout (F:F), so physical custody of the media is a requirement |
| A forged controller (DHCP, DNS, a man in the middle) | The URL is embedded, the certificate pinned: the installer refuses another server **\[source\]** | A lost controller key means new media |
| An attacker's pairing approved by mistake | The user code is compared on the machine's own screen before `approve` | The operator's attention; the code expires |
| A controller unavailable | The installer stops in its shell; nothing is written | A person reboots (no retries) |

## Failures

"Closed" means the controller refuses until a person opens a new authorization.

| Event | Behaviour |
|---|---|
| Interrupted installation | The authorization is used. The next boot stops in the shell with the disk half written. A new authorization is needed |
| Failed installation | No report. The timeout closes it "unreported" and the SSH checks show the state |
| Concurrent installations | One authorization each, matched by their identifiers. Identifiers common to two open authorizations are refused at `authorize` |
| Expired authorization | Refused; shell |
| Network lost after "used" | The answer is lost: a new authorization, never a second installation |
| Success without a report | The timeout, then the SSH checks. Not reinstalled: the authorization is closed |
| Repeated boot from the medium | Refused (direct), or discovery again (verified, Mode B) |

## What is stored where

| Where | What |
|---|---|
| Connected medium | The official ISO prepared for HTTP, the controller's URL and fingerprint; in the verified mode our live system. No secret, no machine data |
| Workstation, `.local/` | The controller's key pair; the authorization records (only the webhook token's hash); the plans and answers (sensitive: the password hash and the webhook token), deleted with the plan as today; webhook reports; the refusal log. No value is printed |
| Phase | The host's root password (as today, by reference in the input), and the controller key's recovery copy **\[proposal\]** |
| NetBox | Nothing new: the reconciliation of the verified installation result, through doku-netbox (ADR-034) |
| Git | Code, schemas, this design. No identifier of a real machine |

## What is new, and therefore the operator's decision

- **A listener on the workstation:**
  - one HTTPS port, only while an authorization is open;
  - the process is started by the CLI and exits when none is open, so no permanent service;
  - which networks may reach it is part of the decision.
- **A persistent controller key pair (a credential):**
  - its fingerprint is in every connected medium, so replacing it means rebuilding them;
  - where it is kept and how it is recovered are part of the decision.
- **A deployment profile's permission for the direct mode**, and the default windows (the authorization's expiry,
  the report timeout, the pairing code's life).
- **Nothing else:** no firewall, VLAN, DHCP or DNS change, no new NetBox or Phase role, no web application.

## Immediate access after installation

As today (the first-boot script, the installation run's checks), for every mode:

- **The root password:**
  - unique per host and stored in Phase;
  - only its hash is in the answer;
  - it is the console's recovery path when post-installation automation fails.
- **Public keys only:** the approved operator and automation keys from the key files the roots read. Root SSH is
  key-only (set by the first-boot script), and no client private key is on any medium.
- **Host keys:**
  - generated by the installation;
  - their fingerprints are recorded from two channels (the webhook's or the console's, and the network scan);
  - the key is pinned only when both agree.
- **Verified SSH authentication** and administrator access, checked by the installation result before any
  reconciliation.

## Constraints

- No credential on universal media; identifiers never authenticate; the installation environment never reaches
  NetBox or Phase (the operator's limits, #1099 comment 5133 section 5).
- The offline path keeps working without a controller.
- One renderer (`answer.render`); no cloud-init on the host; no speculative installer formats (ADR-035 points 8
  and 9).
- No controller code, listener, certificate or credential before the operator accepts ADR-035.

## Experiments (later items, after acceptance)

1. **Pairing, then the official installer in HTTP mode answering once** (added by #1237 comment 5241), on a
   disposable VM:
   - the live stage pairs;
   - the machine reboots into the official installer in HTTP mode;
   - the controller answers once;
   - a second boot is refused.
   It also proves how the webhook carries its token. A throw-away controller process on the workstation for the
   run's duration: no permanent service, no credential kept.
2. The verified and the direct Mode A on a disposable VM, with the non-target storage cases of #1099 comment 5229, section 6.
3. The assessment's experiments (F:4) still stand for the single stick.

## Not verified

- Nothing was booted for this design; the installer's behaviour is read from its code.
- The udev rules inside the ISO were not extracted. The disk filter's property names follow the wiki's example and
  upstream systemd.
- Proxmox Datacenter Manager was read, not installed.
- Whether every machine delivers a usable DMI serial and UUID is unknown until it is observed.
