# doku-proxmox-bootstrap

A host-specific, unattended Proxmox VE installer from a validated deployment input. Incubated in homelab-iac (#1107)
until it gets a repository of its own; it imports no site code and names no site value.

Stages, each a separate command (`python -m doku_proxmox_bootstrap <stage> --settings S --input I …`):

- discovery: `collector.py` (one file, standard library only, read-only) prints a `doku.hardware-observation/1` of the
  machine it runs on (schema in `src/doku_proxmox_bootstrap/schemas/`): run it over SSH (`python3 -I -B -` on standard
  input) or from a stock live system. Every disk and partition is read at both ends by a constant reader in a child
  process (bounded like the three tools); what could not be read is `null` or an anomaly, never `false` or absent;
  firmware placeholders are never an identity; `observation.printable` cleans every value from the machine before it is
  shown. `check-observation --observation O` prints what the target is chosen from and
  exits 1 when the observation cannot be planned on (a disk not described or not read, no disk at all);
  `observation.check` accepts any well-formed observation, `observation.usable` only a plannable one, and the
  `observation` module derives the deployment input's identity, disks and cards from it. `tests/fixtures/
  hardware-observation.json` is the collector's output for the synthetic machine, kept current by a test: the contract
  fixture doku-netbox copies.
- `check-input`: the deployment input (`doku.deployment-input/1`, `src/doku_proxmox_bootstrap/schemas/`) is checked
  against the schema, then refused when its identities are ambiguous, its target is live, removable or carries
  signatures not approved for destruction, or NetBox and the observation disagree.
- `plan`: the answer file is rendered (one exact udev identity for the disk, the MAC for the card, the root password's
  SHA-512 crypt with a per-host salt), and `plan.txt` and `plan.json` (`doku.deployment-plan/1`, checked against its
  schema) are written; the plan's digest binds the asset,
  the disk and card identities and every input of the artifact.
- `iso --authorized-digest D`: refused unless D is the saved plan's digest and the one the same inputs give now, and
  the plan is unaltered and still valid (the observation's time plus `plan_validity_days`, inside the digest); the official ISO is
  checked, the pinned `proxmox-auto-install-assistant` validates and embeds the answer and `first-boot.sh` in its
  container, the embedded answer is read back and compared before the ISO gets its name, and a sanitized
  `manifest.json` (no identity, hashed or not) is written.
- `envelope --authorized-digest D --decision REF --valid-hours H`: the controller side's, behind the same gate; writes
  `envelope.json` (`doku.authorization-envelope/1`, `envelope.py`), what the operator's decision allows on the
  machine's console: the input's target and any `--candidate ID=FP,FP` as candidate disks, the input's card and any
  `--card MAC`, valid H hours and never beyond the plan. The console reads it (`envelope.read`) and checks what it
  derives (`envelope.derived_refusals`: only the target among the candidates, a candidate kept out, the card); it never
  makes one. Private: it holds serials and disk identities.
- `onsite-bundle --settings S --intent N --workdir W --decision REF [--valid-hours H] [--authorized-digest D]`: on-site
  selection (#1236, comment 5546), for a machine the controller has not observed. N is one named host's intent (a
  deployment input without its hardware: no serial, UUID, disk or MAC). The first step prints what the
  `doku.onsite-authorization/1` permits (`MAY BE ERASED`: exactly one internal, non-removable disk chosen on the
  console) and its digest, and writes nothing usable; the second, given that digest, makes it again, compares and
  writes `W/bundle/<host>/`: the authorization, the settings and the root password's crypt (salted by
  `answer.onsite_salt`). Valid H hours, default 24, at most 72; a profile of one disk only. On the console
  (`envelope.derive`, `envelope.onsite_refusals`): nothing preselected, the target chosen among the internal,
  non-removable disks with distinct identities, each of its signatures acknowledged (`a`), the card among those with
  a link; every other field is the intent's, exactly. From the plan on, nothing differs from a known machine.
- `tui --settings S --observation O [--input I --envelope E --answer A] [--stick ID] [--collect] --out D`: the
  console on the machine itself (`tui/`, curses, standard library): seven screens (hardware, identity, network, storage,
  credentials, plan, approve), keyboard only, no colour, 80x24 at least. `tui/model.py` holds the rules and is tested
  without a terminal: a local change inside the envelope recomputes the plan and its digest and voids the
  confirmation, the stick is never a target, the typed host name confirms one plan digest, and the handoff reads the
  hardware again and refuses when it differs. `tui/screens.py` draws (pure, as text); `tui/app.py` maps the keys and
  runs the loop. It never shows a secret value (the crypt is read from the answer file A for readiness only), never
  creates or widens an envelope, and writes only the session report and the handoff's files under D (private). A
  change outside the envelope is a request for the controller, written into the report.

- the installation result: `installation_result.verification` makes the post-installation checks from what the
  installed system shows over SSH (`VERIFY_COMMANDS`, the two scans, the pinned host key), `installation_result.build`
  the `doku.installation-result/1` bound to the authorized plan and the device (checked against its schema before it is
  returned); `installation_result.read` is a consumer's entry (another major refused). doku-netbox's post-installation
  reconciliation reads it. `tests/fixtures/installation-result.json` is what the producer makes of the synthetic plan
  and `tests/fixtures/installed-system.json`, kept current by a test.

- the first-boot report from the stick: `first-boot.sh` writes its report onto the one provisioning stick attached as
  `doku.first-boot-report/1` (`results/<host>-<time>.json`); `installation_result.read_report_file` reads it, bounded,
  and `installation_result.verification(..., claimed)` compares it with what it reads over SSH (`stick.report_agrees`,
  `claim_check`): a claim, never a proof; `build` takes what SSH read and refuses the stick's report. `tests/fixtures/first-boot-report.json` is what the script writes from the installed-system fixture.

- `live`: the live-stick discovery route proven on a VM (#1107 step 3): the scripts that prepare an old Proxmox VE
  disk and the collector's stick, the operator's lines at the live console (`OPERATOR`), the serial-console dialogue
  (GRUB's command line, then the shell) over any byte transport, and the verdicts read from its transcript. The site's
  runner drives the VM; `cli.check_live` checks the image pins (`settings.live`, optional for the other stages).

- the single-media run's pieces (#1236): `vt.Screen`, a terminal's screen rebuilt from what a serial console received
  (ncurses for vt220, the launcher's TERM there: the run's screenshots of the console); in `validation`, the controls'
  sticks (`offline_handoff`, a handoff confirmed then altered; `expiring_bundle`, one whose envelope expires before the
  boot; `stick.assemble(..., handoff=)` puts it on PROVDATA, a variant the CLI never builds), the console's change of
  target made again (`changed_target`), the kept disks (`UNCLEAN_EXT4`, `OLD_STICK`), and the first-boot report made
  again from its six files (`first_boot_report_bytes`, byte for byte what the script writes).

Contracts: `contracts.CONTRACTS` lists the documents this package is authoritative for, one closed schema each, with a
fixture each in `tests/fixtures/`; `contracts.check` is what producers and consumers call (another major is refused as
such). The policy and how to change a contract: homelab-iac's `docs/guides/provisioning-data-contracts.md`.

The caller supplies the settings (ISO and assistant pins, profiles, the plan's validity) and the root password in the
environment variable the input's secret reference names. Tests: `python -m unittest discover -s tests` (synthetic data: a
synthetic `/sys` and udev tree, fake tools, a fake container engine).
