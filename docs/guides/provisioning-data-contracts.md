---
id: GUIDE-provisioning-data-contracts
title: Provisioning data contracts
summary: "The provisioning documents (observation, host intent, input, plan, installation result): ids, producers, consumers, schemas, compatibility policy, how to change one."
type: guide
status: current
importance: 3
created: 2026-12-31
updated: 2026-12-31
tags: [guide, proxmox, installation, netbox, contracts]
related: [GUIDE-proxmox-ve-automated-installation]
---

# Provisioning data contracts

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
| `doku.installation-result/1` | InstallationResult: the first-boot report and the post-installation checks, bound to the plan and the device | first boot and the verification (`installation_result.verification`, `installation_result.build`) | `…/schemas/installation-result-1.schema.json` | `…/tests/fixtures/installation-result.json` (the producer's output for the synthetic plan and `installed-system.json`) | doku-netbox (post-installation reconciliation), the run's report (`installation_result.summary`) |

Who owns which field: the producer of a document owns every field in it; a consumer never writes a document it
reads. In `doku.installation-result/1`, `device` and `plan_digest` are the plan's (its bound identities, copied),
`installed.release`, `address` and `management_mac` the input's and the plan's (what was installed), the other
`installed` fields and `first_boot` the installed system's own first-boot report (null when it did not give them),
`checks` and `status` the verification's. Which NetBox field each one may change is doku-netbox's decision (#1153).

## Compatibility policy

1. A producer validates everything it emits against the authoritative schema; a consumer validates what it reads and
   refuses another major (`contracts.check`: the other major is named as such, before any other reason).
2. Schemas are closed: no unknown property anywhere (`additionalProperties: false` on every object, checked by a test).
   Any change to a schema file, even an added optional field, moves the copies and their digests in the same change set;
   the chain test is what proves both sides agree.
3. A change that an existing consumer cannot read is a new major (`doku.<name>/2`). The producer may emit both for one
   release; the old one goes when no consumer reads it.
4. Fixtures are synthetic, one valid document per contract and major, kept for as long as the major is read. Where a
   producer exists, the fixture is its output, compared byte for byte by a test.
5. No private identifier in a fixture or a schema: documentation addresses (192.0.2.0/24, 198.51.100.0/24,
   203.0.113.0/24) and loopback, locally administered MACs, reserved domain names (`.test`, `.invalid`, `.example`);
   checked by a test.

Naming: `doku.<name>/<major>`, lower case, no tool name in it. The schema file is `<name>-<major>.schema.json`, its `$id`
`https://doku-lab.invalid/schemas/doku.<name>/<major>`, its `title` the contract id, and its `schema` property the
constant contract id.

## Where a definition lives

With its producer, once. A consumer in another repository keeps a byte-identical copy of the schema and of the fixture,
with their SHA-256 written beside them; its own CI fails when a copy differs from the recorded digest. homelab-iac,
which holds both sides, fails when a copy differs from the authoritative file (the digest check of the SDK's copies,
with the doku-netbox pin).

## Changing a contract

1. Change the schema file with its producer, in one change set: the producer's code, the schema, the fixture
   (regenerate it with its producer: `DOKU_WRITE_CONTRACT_FIXTURES=1` for the plan and the result,
   `DOKU_WRITE_OBSERVATION_FIXTURE=1` for the observation, then review the difference) and the tests.
2. Decide the major: can every existing consumer still read the new document? If not, it is a new contract id, a new
   schema file and a new fixture beside the old ones (policy 3).
3. Move the copies the other repositories keep, with their digests, in the same change set as the pin that brings the
   new release; the chain test runs the real code of both sides.

## Tests

- `tools/doku_proxmox_bootstrap/tests/test_contracts.py`: each schema closed and named as above, each fixture valid and
  synthetic, another major refused; the plan's producer (its fixture byte for byte, a value outside the schema never
  emitted) and its consumer (`plan.verify`: another major, a plan outside the schema even with a matching digest); the
  installation result's producer (its fixture byte for byte, its refusals, null facts, a failed check) and its consumer
  (`read`, `summary`). The observation's producer and fixture: `test_collector.py`; the input's consumer:
  `test_generator.py`.
- `tests/proxmox-install-validate.py`: the installation run emits its `doku.installation-result/1` from the producer,
  `passed`, or `failed` with the failing check.
- `tests/provisioning-chain.py` (in `make proxmox-install-check`, run by `validate.yml`): the real code with the site's
  settings, offline: the collector's fixture → the deployment input made from it → its check → the answer and the plan
  → the iso stage's reading → the installed system's verification → the installation result, each edge checked
  against its contract, and each consumer refusing another major. The input stage's stand-in is `validation.vm_input`.

Not yet: the links through doku-netbox (the reader and reconciliation of the observation against its fake NetBox, the
host intent, the post-installation reconciliation of the result) and the digest check of the SDK's copies against the
authoritative files. Both need doku-netbox 0.5.0 (#786, #1153) and land with its pin, in the same change.
