# terraform/stacks/pve-media

OpenTofu root (TASK-067) for the cluster-wide shared installation media storage `media` and the one copy of every
image the other roots install from. Guide, privileges, audit and the lead's checklist:
[docs/guides/proxmox-installation-media.md](../../../docs/guides/proxmox-installation-media.md).

- `proxmox_storage_nfs.media`: `192.168.0.13:/mnt/backup-pool/media` (TrueNAS `backup-pool/media`), NFS `vers=4.2`,
  content `iso,vztmpl,import,snippets`, nodes `pve-management`, `pve-core`, `pve-infra`, `pve-lab`, `pve-compute`;
  `prevent_destroy`.
- `proxmox_download_file.image[<key>]`: each entry of `images` downloaded once by `download_node` (default
  `pve-management`) into `media`, checksum required, never overwritten; refused (precondition) when `media` is not
  active and shared with the needed content on that node (`terraform/modules/media-datastore`).
- Output `volumes`: the volume IDs consumers use (`media:<content>/<file>`).

Local state on the operator workstation only (ADR-008). Targets: `make pve-media-check` (offline),
`make pve-media-plan`, `make pve-media-apply` (gated), `make media-audit` (read-only). `media_observed` is a test
seam: leave it unset.
