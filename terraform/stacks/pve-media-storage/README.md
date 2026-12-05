# terraform/stacks/pve-media-storage

The definition of the cluster-wide NFS storage `media` (TASK-067), in [`media-storage.json`](media-storage.json):
TrueNAS `192.168.0.13:/mnt/backup-pool/media`, `vers=4.2,hard,timeo=600,retrans=2`, content `import,iso,vztmpl`,
all five nodes.

Root writes it (`pvesm add` once, `pvesm set` for a change; `make pve-media-storage-command` prints the command).
This root imports it (`make pve-media-storage-import`) and then only compares (`make pve-media-storage-plan`, refused
unless it shows no change); it has no apply target. Both need the temporary `Datastore.Allocate` on `/storage/media`
of the [guide](../../../docs/guides/proxmox-installation-media.md), removed right after. In between, `make media-audit`
compares the cluster with `media-storage.json` read-only (`Datastore.Audit`). Local state on the operator
workstation only.
