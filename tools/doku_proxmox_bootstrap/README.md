# doku-proxmox-bootstrap

A host-specific, unattended Proxmox VE installer from a validated deployment input. Incubated in homelab-iac (#1107)
until it gets a repository of its own; it imports no site code and names no site value.

Stages, each a separate command (`python -m doku_proxmox_bootstrap <stage> --settings S --input I …`):

- `check-input`: the deployment input (`doku.deployment-input/1`, `src/doku_proxmox_bootstrap/schemas/`) is checked
  against the schema, then refused when its identities are ambiguous, its target is live, removable or carries
  signatures not approved for destruction, or NetBox and the observation disagree.
- `plan`: the answer file is rendered (one exact udev identity for the disk, the MAC for the card, the root password's
  SHA-512 crypt with a per-host salt), and `plan.txt` and `plan.json` are written; the plan's digest binds the asset,
  the disk and card identities and every input of the artifact.
- `iso`: refused unless the saved plan is the one the same inputs give now and is still valid; the official ISO is
  checked, the pinned `proxmox-auto-install-assistant` validates and embeds the answer and `first-boot.sh` in its
  container, the embedded answer is read back and compared, and a sanitized `manifest.json` is written.

The caller supplies the settings (ISO and assistant pins, profiles, the plan's validity) and the root password in the
environment variable the input's secret reference names. Tests: `python -m unittest discover -s tests` (synthetic data,
a fake container engine).
