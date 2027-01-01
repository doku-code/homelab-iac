# Windmill scripts

Scripts and flows of the Windmill workspace `homelab`, kept in Git and published with `make windmill-push`
(ADR-005). The path of a file is its path in Windmill: `f/netbox/next_free.py` is the script `f/netbox/next_free`.
The forms for the repository's routine operations (catalog, layout, field conventions, boundaries) are designed in
[Windmill forms for homelab-iac](../docs/architecture/windmill-forms-for-homelab-iac.md) (WP #359, a draft until the
operator accepts it).

- Scripts read infrastructure data from NetBox (ADR-016) with the workspace variable `f/netbox/read_token`, a
  read-only token written by `make windmill-bootstrap`. No token or password belongs in a script.
- A script proposes; provisioning itself stays in the OpenTofu roots and the approval-gated Make targets.
- `f/netbox/*` read NetBox through the hash-pinned `doku-netbox` (TASK-109), which each run installs from the DokuLab
  release file on `git.doku-lab.net` (the pin in the script equals `requirements-doku.txt`, `tests/windmill-netbox.py`).
  They need Forgejo's release download (not its package registry, since 0.5.0) before they read NetBox and fail with a
  message naming the release page when it is unreachable.
  Windmill is never a recovery path (ADR-005): nothing that repairs the platform depends on these scripts.
- Schedules live beside their script as `<name>.schedule.yaml` and are published by `make windmill-push` with the
  `enabled` their file states. `make windmill-push` never deletes: a script or schedule removed here stays in Windmill
  until it is deleted there by hand (Plane's `f/plane/*` was deleted there on 2026-12-09: docs/guides/plane-decommissioning.md).
