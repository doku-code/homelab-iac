---
title: Provisioning data contracts
description: 'The provisioning documents (observation, host intent, input, plan, envelope, installation result, first-boot report): ids, producers, consumers, schemas, compatibility policy, how to change one.'
published: true
tags:
- guide
- current
- proxmox
- installation
- netbox
- contracts
editor: markdown
date: '2027-01-02T00:00:00.000Z'
dateCreated: '2026-12-31T00:00:00.000Z'
---

# Provisioning data contracts

> **ID:** GUIDE-provisioning-data-contracts · **Type:** guide · **Status:** current · **Updated:** 2027-01-02 · **Source:** Homelab/homelab-iac · commit [b4c258e71f01](https://git.doku-lab.net/Homelab/homelab-iac/src/commit/b4c258e71f012341baa697a8cc1963813494f9cf/docs/guides/provisioning-data-contracts.md) · `docs/guides/provisioning-data-contracts.md` · [on main](https://git.doku-lab.net/Homelab/homelab-iac/src/branch/main/docs/guides/provisioning-data-contracts.md)
>
> **Related:** [Proxmox VE automated installation](/docs/guides/proxmox-ve-automated-installation)

The documents that pass from one provisioning component to the next, each with one authoritative, versioned JSON Schema
(#1152, the operator's requirement of 2026-12-31 on #1099). A concept that is part of a document (PhysicalHost and
DeploymentIntent in the host intent) is a named definition inside it, not a contract of its own. No schema SDK: the
schema files, their fixtures and the tests below are the contract.

## The contracts

| Contract id | Concept | Producer | Authoritative schema | Fixture | Consumers |
|---|---|---|---|---|---|
| `doku.hardware-observation/1` | HardwareObservation | the collector (`collector.py`) | `tools/doku_proxmox_bootstrap/src/doku_proxmox_bootstrap/schemas/hardware-observation-1.schema.json` | `tools/doku_proxmox_bootstrap/tests/fixtures/hardware-observation.json` (the collector's output for the synthetic machine) | doku-netbox (reconciliation), the input stage |
| `doku.host-intent/1` (today `doku.netbox-host-intent/1`, renamed before doku-netbox 0.5.0 is tagged) | PhysicalHost and DeploymentIntent | doku-netbox | doku-netbox-sdk (#1153) | doku-netbox-sdk's | the input stage |
| `doku.deployment-input/1` | the generator's input: the intent merged with the observation | the input stage (not written yet: the inputs are made by hand or by `validation.vm_input`) | `…/schemas/deployment-input-1.schema.json` | `…/tests/fixtures/deployment-input.json` | the generator (`check-input`, `plan`, `iso`) |
| `doku.deployment-plan/1` (`doku.installation-plan/1` until #1152) | DeploymentPlan: what the operator authorizes, and its digest | the generator (`plan.build`) | `…/schemas/deployment-plan-1.schema.json` | `…/tests/fixtures/deployment-plan.json` (the generator's output for the input fixture) | the iso stage (`plan.verify`), the operator's authorization |
| `doku.authorization-envelope/1` | AuthorizationEnvelope: what the operator's decision for one machine allows to be installed on it, and the choices it leaves to the machine's console | controller-side code only: the `envelope` stage (`envelope.build`), behind the stick stage's gate (the authorized digest of the base input's plan) | `…/schemas/authorization-envelope-1.schema.json` | `…/tests/fixtures/authorization-envelope.json` (the producer's output for the input fixture) | the provisioning terminal interface (`envelope.read`, `envelope.derived_refusals`; #1235) |
| `doku.onsite-authorization/1` | OnsiteAuthorization: the operator's decision that one named host may be installed on the machine a stick starts on, chosen on site; its intent holds no hardware identity (#1236, comment 5546) | controller-side code only: the `onsite-bundle` stage (`envelope.build_onsite`), in two steps (the digest authorized between them) | `…/schemas/onsite-authorization-1.schema.json` | `…/tests/fixtures/onsite-authorization.json` (the producer's output for the input fixture's intent) | the provisioning terminal interface and the stick's boot step (`envelope.read_onsite`, `envelope.derive`, `envelope.onsite_refusals`) |
| `doku.installation-result/1` | InstallationResult: the first-boot report and the post-installation checks, bound to the plan and the device | first boot and the verification (`installation_result.verification`, `installation_result.build`) | `…/schemas/installation-result-1.schema.json` | `…/tests/fixtures/installation-result.json` (the producer's output for the synthetic plan and `installed-system.json`) | doku-netbox (post-installation reconciliation), the installation run's `report.md` (`installation_result.summary`, which reads the written file through `read`) |
| `doku.first-boot-report/1` | FirstBootReport: the installed system's own first-boot report, as first boot wrote it onto the provisioning stick (#1236) | `first-boot.sh`, its step 4 (`results/<host>-<time>.json` on the stick's PROVDATA) | `…/schemas/first-boot-report-1.schema.json` | `…/tests/fixtures/first-boot-report.json` (what the script writes from `installed-system.json`'s report) | the stick's live system (`media.read_results` through `installation_result.read_report_file`, bounded: each report named on the console, never trusted); the single-media VM run (`installation_result.read_report`, compared by `installation_result.claim_check` in the verification as `claimed`). No controller stage reads it yet |

Internal, not contracts: `doku.installation-manifest/1` (the iso stage's record of what it built, read back only by the
same run) and `doku.installation-validation/1` (the validation run's `result.json`, read by a person). Neither crosses
a component boundary; each has one writer and its readers in the same script. Either becomes a contract here, with its
schema and fixture, the day a second component reads it.

Who owns which field: the producer of a document owns every field in it; a consumer never writes a document it
reads. In `doku.installation-result/1`, `device` and `plan_digest` are the plan's (its bound identities, copied),
`installed.release`, `address` and `management_mac` the input's and the plan's (what was installed), the other
`installed` fields and `first_boot` the installed system's own first-boot report (null when it did not give them),
`checks` and `status` the installation's: every check of the run on the installation itself (`install.*`, what the
installer wrote; `installed.*`, the installed system, `installed.identity` among them: the management card's MAC and
the firmware's UUID and serial are the plan's; `excluded.*`, the kept disk at the end), none of the harness's own. Which
NetBox field each one may change is doku-netbox's decision (#1153).

**How a machine is identified** (#1294, the operator's rule of 2027-01-01), one definition in `identity.py`, used by
the observation (`observation.identity`), the contracts, the stick (`media.named_by`, `maybe_named_by`), the console,
the envelope, the answer's salt and `installed.identity`. The four contracts that carry an identity
(`target.identity` of the input, `system_identity` of the plan, the envelope and the result) carry one of two forms:

1. the firmware's usable system serial or UUID, either or both: nothing else is read, also when it would agree;
2. neither usable (placeholders): `wired_macs`, `memory_serials` and `disk_serials`, each sorted.
   - A wired card is one on the PCI bus that is not wireless. A USB card has no PCI slot, and a virtual one has no
     device (the collector leaves it out). Its permanent address counts when it is globally administered and unicast.
   - The memory modules and the fixed disks (not removable, not USB) give their serials, placeholders left out. A
     disk's serial is udev's `ID_SERIAL_SHORT`, else `ID_SERIAL` unless that is only its model (then it has none), as
     doku-netbox reads it (#1293).
   - At least one card address and one component serial: neither alone is enough.

A wired card whose permanent address is unknown (or all zeros), or two components with one serial, refuse. A document never mixes the
two forms and never carries an empty identity: the schemas list both forms' fields, and `contracts.errors` refuses the
mix, which the schemas' subset cannot state. After the installation, `installed.identity` reads the same form: every
wired card's address, and a memory module's serial (a fixed disk's, from the same udev properties, when the plan names
no module). A changed module or
card is another identity, so the plan is refused until a fresh discovery. The target disk stays bound by its own pin. Whether a machine
is *known*, so that the stick offers it no other bundle, does not depend on the form: one value in common counts,
whatever the machine shows now (a card of the input, the serial or UUID, a component serial; `identity.recognizes`), so a
machine installed once stays known after a firmware reset leaves placeholders, or the reverse.
A machine with a usable serial or UUID keeps its identity, its salt and its plan's digest. The output says which form
identified the machine (`identified by …`), in words; the wrapper prints only the ends of the values.
The synthetic tests use the documentation range `00:00:5e:00:53:xx` (RFC 7042), because a locally administered
address does not count.

**`doku.first-boot-report/1` is a claim, not a proof** (the lead's comment 5493): anyone holding the stick can write one, so the controller never marks a host installed or operational from it alone; the verification over SSH with the pinned key stays the proof, and the report's host-key fingerprints are compared with the key SSH presents (`claim_check`), never used to skip a check. The result is built from what SSH read only (`build` refuses the stick's report); with the stick's report, the verification has one more check, `stick.report_agrees`, failed with both values on any difference (#1236, comment 5510). Each entry is at most 65536 characters, the file read at most `REPORT_FILE_MAX` bytes. It holds the six files of the report as text (status, done, cluster, host-keys, hostname, pveversion), each empty when missing, and nothing else: no secret, no serial.

What `doku.authorization-envelope/1` binds and opens (#1235, the lead's comment 5292). It binds one base deployment
input by its SHA-256, the digest of that input's plan the operator authorized (`base_plan`: the console makes that plan
again and refuses when its digest differs, so a changed profile, pin or first-boot script is never accepted under the
same layout name; review 1, finding 4), the device, the candidate disks by the identity the answer file selects them by (the base input's
target first, with every signature it holds approved for destruction), the management cards allowed (the base input's
first), the layouts allowed (today the base input's profile: no profile lists an alternative layout yet), its creation
time, its expiry (never beyond the base input's plan) and the decision's reference. A derived input, the one the console
plans, may differ from the base input only in three places: which candidate is the target (its approvals copied from the
envelope), a candidate kept out, and the management card among those allowed. Any other difference is refused by
`derived_refusals` and named as a change for the controller, which makes a new envelope; the derived input then goes
through `deployment_input.check` and `plan.build` unchanged, so every refusal of those still applies. The producer
refuses a candidate that is removable or of unknown removability, on USB, holds a signature it does not approve, or
that the input's own checks would refuse as the target. **A profile of more than one disk** (a mirror; the lead's
decision, #1236 comment 5526): the envelope authorizes exactly the base plan's target set, checked once as a set, and
the producer refuses any extra candidate; on the console a target may be kept out and the keeping undone, but no
member is exchanged (a mirror's targets are changed on the controller, with a new plan and a new authorization). This
is purely additive: the schema and its version are unchanged, every envelope that could be made before (one-disk
profiles only: a two-disk input was refused, each candidate checked as the one target) is made and read exactly as
before, and an envelope never serves an input or a plan of another profile (it binds both by digest).
**An envelope that opens more than the authorized plan** (a
candidate the plan keeps, a card other than its management card) is made in two steps (review 1, finding 5): the first
prints one `MAY BE ERASED` line per such candidate (size, model, stable identity) and one per extra card, then the
envelope's digest, and writes nothing usable (`envelope-pending.json` is not an envelope); the second writes
`envelope.json` only when given that digest as the operator authorized it (`--authorized-envelope-digest`,
`PROXMOX_ENVELOPE_DIGEST`), after making it again from the same inputs and comparing; one that opens nothing more needs
only the plan's authorized digest. A new plan discards both files. The console reads an envelope and never makes, widens or
extends one; an altered one fails its digest. The on-site confirmation binds the derived plan's digest, not the
envelope. **Its window is read against the reader's clock:** offline that is the machine's own clock, which may be
wrong, so an offline expiry is only as good as that clock; a clock before the creation time is refused as firmly as one
after the expiry, and both times are shown. Connected, the controller's clock decides. An envelope holds serials and
disk identities: it stays private (under `.local/` on the workstation), never committed; the fixture is synthetic.

**`doku.onsite-authorization/1`** (#1236, the lead's decision of 2027-01-01, comment 5546) is the envelope of on-site
selection, beside `doku.authorization-envelope/1`, which cannot carry it: every required field of that one binds the
hardware (the device's identity, a whole base input, a plan bound to its disks and card, the candidates). It holds one
named host's intent, a `doku.deployment-input/1` without its hardware (no `source.observation`, `target.identity`,
`network.interfaces` or `disks`; its other parts' schemas are the input's, a test keeps them equal), `selection:
on-site`, `plan_inputs` (the SHA-256 of the settings and of the first-boot script, in place of a plan digest, which
needs the hardware; with the generator version), its window (at most 72 hours) and the decision. The console derives
the input from the fresh observation and the operator's choices (`envelope.derive`: the one target, each of its
signatures acknowledged, the management card; nothing preselected) and `onsite_refusals` holds every other field to
the intent exactly (a difference is a change for the controller); from there `deployment_input.check`, `plan.build`,
the typed host name bound to the plan's digest and the boot step are the known machine's. A profile of more than one
disk is refused by the producer and by the console. The root password's crypt is salted from the intent
(`answer.onsite_salt`: the asset tag, the NetBox device and the host name), since the serial and UUID are read only on
site. It names the host's addresses and keys, no hardware identity; it stays private like the envelope. Known machines
keep their envelope and its exact-match rule.

**Disks to clear** (#1237, comment 5667): `doku.deployment-input/1` gained the optional `disks[].clear` (true on an
excluded disk the network installation clears) and `doku.deployment-plan/1` the optional `bound.cleared_disks` (pin and
size of each, written only when there is one, so every plan without one keeps its digest). Both keep major 1 under rule 3
below: their only consumers are this package's own stages, which move in the same change. The stick's stages refuse a
plan that lists any (`cli.authorized`); the network authorization carries the list as `clear`
(`doku.network-authorization/1`, the answer service's own record, not a contract here).

What a consumer of `doku.installation-result/1` checks beyond the schema, which cannot state it (`read` does; the
schema's `description` lists the same duties, so a copy of the schema carries them): every required check is listed
(`installation_result.REQUIRED_CHECKS`); `status` is `passed` exactly when every listed check is ok; a passed result has
no null fact (`installed.hostname`, `installed.proxmox_ve`, `installed.cluster`, `first_boot.finished`) and lists a
host key and a first-boot fact. `tests/fixtures/installation-result-contradictory.json` is schema-valid and violates
the second: a consumer that only validates accepts it, `read` refuses it.

## Compatibility policy

1. A producer validates everything it emits against the authoritative schema; a consumer validates what it reads and
   refuses another major (`contracts.check`: the other major is named as such, before any other reason).
2. Schemas are closed: no unknown property anywhere (`additionalProperties: false` on every object, checked by a test).
   A consumer's copy therefore refuses a field it does not know.
3. The one rule for the major: an added optional field keeps the major only when every consumer's copy moves in the same
   change set, before any producer emits the field; everything else is a new major (`doku.<name>/2`): a removed or
   renamed field, a new required one, a narrower or different meaning, or an added field a consumer's copy would not
   get first. The producer may emit both majors for one release; the old one goes when no consumer reads it.
4. Fixtures are synthetic, one valid document per contract and major, kept for as long as the major is read. Where a
   producer exists, the fixture is its output, compared byte for byte by a test.
5. No private identifier in a fixture or a schema: documentation addresses (192.0.2.0/24, 198.51.100.0/24,
   203.0.113.0/24) and loopback, locally administered MACs, reserved domain names (`.test`, `.invalid`, `.example`).
   The test reads every JSON file under the package's `tests/fixtures/` and `schemas/` and checks three shapes only:
   each dotted IPv4 address, each colon-separated MAC and each host name (a check's name excepted). Serials, UUIDs and
   asset tags have no shape to test: they are synthetic by review (`SYN-…`, the `00000000-0000-4000-8000-…` range).

Naming: `doku.<name>/<major>`, lower case, no tool name in it. The schema file is `<name>-<major>.schema.json`, its `$id`
`https://doku.invalid/schemas/doku.<name>/<major>`, its `title` the contract id, and its `schema` property the
constant contract id.

## Where a definition lives

With its producer, once. A consumer in another repository keeps a byte-identical copy of the schema and of the fixture,
with their SHA-256 written beside them; its own CI fails when a copy differs from the recorded digest. homelab-iac,
which holds both sides, fails when a copy differs from the authoritative file (the digest check of the SDK's copies,
with the doku-netbox pin).

## Changing a contract

1. Change the schema file with its producer, in one change set: the producer's code, the schema, the fixture
   (regenerate it with its producer: `DOKU_WRITE_CONTRACT_FIXTURES=1` for the plan, the result and the envelope,
   `DOKU_WRITE_OBSERVATION_FIXTURE=1` for the observation, then review the difference) and the tests.
2. Decide the major by policy 3: only an added optional field whose consumers' copies all move in this same change
   set, before any producer emits it, keeps it. Anything else is a new contract id, a new schema file and a new
   fixture beside the old ones.
3. Move the copies the other repositories keep, with their digests, in the same change set as the pin that brings the
   new release; the chain test runs the real code of both sides.

## Tests

- `tools/doku_proxmox_bootstrap/tests/test_contracts.py`: each schema closed and named as above, each registered
  contract with its fixture, every schema node walked for a keyword the validator does not support, each fixture valid
  and synthetic, another major refused (also by `observation.check` and `deployment_input.check`); the plan's producer (its fixture byte for byte, a value outside the schema never
  emitted) and its consumer (`plan.verify`: another major, a plan outside the schema even with a matching digest); the
  installation result's producer (its fixture byte for byte, its refusals, another machine's identity, a first boot
  older than the plan, report facts that disagree with the live system, null facts, a failed check, details made one
  short printable line) and its consumer (`read`, the contradictory fixture, `summary`). The observation's producer and
  fixture: `test_collector.py`; the input's consumer: `test_generator.py`.
- `tools/doku_proxmox_bootstrap/tests/test_envelope.py`: the envelope's producer (its fixture byte for byte, what it
  binds, each refusal, a candidate the input's checks would refuse), its stage (behind the gate, written at mode 0600),
  its reader (an altered or widened envelope, another input or device, the clock before the creation and after the
  expiry, another major) and the derived-input check (the three opened choices accepted and still checked; each other
  difference named as a change for the controller; approvals only from the envelope); the mirror (the target set,
  an extra candidate refused, the set checked once, a one-disk envelope and a two-disk plan or input never mixed, in
  both directions). `test_tui_model.py`'s Mirror: no member exchanged on the console, keep-out and undo.
- `tests/proxmox-install-validate.py`: the installation run writes its `doku.installation-result/1` after its last
  check, from the producer, with every installation check: `passed`, or `failed` with the failing check (the installer
  writing the kept or the Debian disk, the kept disk changed at the end, another machine's UUID, a report naming another
  host), and its `report.md` reads it back through `summary`.
- `tests/provisioning-chain.py` (in `make proxmox-install-check`, run by `validate.yml`): the real code with the site's
  settings, offline: the collector's fixture → the deployment input made from it → its check → the answer and the plan
  → the iso stage's reading → the installed system's verification → the installation result, each edge checked
  against its contract, and each real consumer (`observation.check`, `deployment_input.check`, `plan.verify`,
  `installation_result.read`) refusing another major and another link's document. The input stage's stand-in is
  `validation.vm_input`, which checks what it emits against `doku.deployment-input/1` like a producer.

Not yet: the links through doku-netbox (the reader and reconciliation of the observation against its fake NetBox, the
host intent, the post-installation reconciliation of the result) and the digest check of the SDK's copies against the
authoritative files. Both need doku-netbox 0.5.0 (#786, #1153) and land with its pin, in the same change.
