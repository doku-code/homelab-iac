# terraform/stacks/disposable-vm (contract; code follows in TASK-058 package A)

Code-only OpenTofu root for the disposable VMs of TASK-058. It is planned and applied **only** by
`scripts/disposable-vm.py` (`make disposable-vm-up|down`), one state per lease; there is no `terraform.tfvars`
here and no state in this directory. This placeholder fixes the interface the orchestrator is built against.

## Backend and state

- `backend "local" {}` without a path. The orchestrator runs
  `tofu init -backend-config=path=<repo>/.local/disposable/<name>/terraform.tfstate` with
  `TF_DATA_DIR=<repo>/.local/disposable/<name>/tf-data`: one state and one provider cache per lease, no workspaces.
- Provider `bpg/proxmox` through the module of TASK-057 (`modules/headless-vm-disposable`, without
  `prevent_destroy`). Endpoint and token from the environment (`PROXMOX_VE_ENDPOINT`, `PROXMOX_VE_API_TOKEN`);
  no provider credential or endpoint variable.

## Inputs (`.local/disposable/<name>/disposable.tfvars.json`, written by the orchestrator)

| Variable | Type | Value |
|---|---|---|
| `name` | string | `lab-disp-01` … `lab-disp-04`, from the lease |
| `vmid` | number | 901 … 904, from the lease |
| `address` | string | the lease's address, `192.168.0.241` … `.244`, with or without `/24` (the root normalises to `/24`) |
| `node` | string | `pve-lab` (validation: only that value) |
| `size` | string | `small` (1 core, 1 GiB, 8 GB) or `medium` (2 cores, 2 GiB, 16 GB) |
| `lease_id` | string | NetBox lease id; written into the VM description |
| `image_id` | string | existing Debian 13 cloud image, `local:import/…debian-13-genericcloud-amd64….qcow2` |
| `ssh_public_key` | string | the operator's public key for user `debian` |

## What the plan must contain

The orchestrator's policy guard (`plan_violations` in `scripts/disposable-vm.py`) accepts a plan only when it holds
exactly one managed resource, a `proxmox_virtual_environment_vm` with action `create` (up) or `delete` (down) and:

- `node_name` = `pve-lab`, `vm_id` = the lease's VMID, `name` = the lease's name;
- `tags` containing `disposable`;
- `description` containing the lease id;
- `initialization[0].ip_config[0].ipv4[0].address` whose host part is the lease's address.

Anything else (an update, a replace, a second VM, a resource of another type, a data source that is not a read)
is refused before apply. Data sources that only read are allowed.

## Outputs

- `ansible_inventory`: `{all: {children: {disposable: {hosts: {<name>: {ansible_host, ansible_user: debian,
  ansible_python_interpreter: /usr/bin/python3, proxmox_node, vm_id}}}}}}`; `ansible_host` is the bare address.
- `vm`: as `terraform/modules/headless-vm` (the `proxmox_virtual_environment_vm` object).
