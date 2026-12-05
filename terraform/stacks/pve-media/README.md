# terraform/stacks/pve-media

OpenTofu root (TASK-067): the one copy of every image the other roots install from, on the shared storage `media`.
The storage itself is defined in [`../pve-media-storage`](../pve-media-storage/README.md). Guide, privileges, audit,
retirement and the lead's checklist: [docs/guides/proxmox-installation-media.md](../../../docs/guides/proxmox-installation-media.md).

- `proxmox_download_file.image[<key>]`: each entry of `images` downloaded once by `download_node` (default
  `pve-management`) into `media`, checksum required, never overwritten, `prevent_destroy`; refused (precondition)
  when `media` is not active and shared with the needed content on that node (`terraform/modules/media-datastore`).
- Output `volumes`: the volume IDs consumers use (`media:<content>/<file>`).
- `retired-images.yaml`: images taken out of this root (`tofu state rm`), with the command and date.

The steady token holds `Datastore.Audit` and `Datastore.AllocateTemplate` on `/storage/media`, `Sys.AccessNetwork` on the
download node. `make pve-media-plan` and `make pve-media-apply` refuse a plan that deletes or replaces a download
(`scripts/tofu-plan-policy.py`). Local state on the operator workstation only (ADR-008). `media_observed` is a test
seam: leave it unset.
