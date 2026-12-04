# terraform/stacks/disposable-vm

Code-only OpenTofu root for the disposable VMs of TASK-058. It is planned and applied **only** by
`scripts/disposable-vm.py` (`make disposable-vm-up|down`), one state per lease; there is no `terraform.tfvars`
here and no state in this directory. This README is the interface the orchestrator is built against; the root
implements it, with one known gap (below).

| File | Content |
|---|---|
| `versions.tf` | OpenTofu `>= 1.13.0`, `backend "local" {}`, `bpg/proxmox` `0.112.0` (the module's exact pin) |
| `.terraform.lock.hcl` | provider hashes for `linux_amd64` (`tofu providers lock -platform=linux_amd64`); the orchestrator inits with `-lockfile=readonly` |
| `variables.tf` | the inputs below and their validations |
| `main.tf` | provider from the environment, the module call |
| `outputs.tf` | `ansible_inventory`, `vm` |
| `tests/disposable.tftest.hcl` | mocked plans: the guarded shape, both sizes, the inventory, every refused input |

## Backend and state

- `backend "local" {}` without a path. The orchestrator runs
  `tofu init -backend-config=path=<repo>/.local/disposable/<name>/terraform.tfstate` with
  `TF_DATA_DIR=<repo>/.local/disposable/<name>/tf-data`: one state and one provider cache per lease, no workspaces.
- Provider `bpg/proxmox` through `modules/headless-vm-disposable` of doku-tofu-modules **v1.0.0** (TASK-057,
  without `prevent_destroy`), sourced as
  `git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm-disposable?ref=v1.0.0`.
  Endpoint and token from the environment (`PROXMOX_VE_ENDPOINT`, `PROXMOX_VE_API_TOKEN`); no provider credential
  or endpoint variable.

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

The validations repeat the orchestrator's slot table, so the root refuses anything else on its own: `vmid` and
`address` must also belong to `name` (`lab-disp-0N` is VMID `90N` at `192.168.0.24N`), `lease_id` uses the
orchestrator's pattern (8–64 letters, digits or dashes), `ssh_public_key` must be one `ssh-ed25519` public key line
(the module accepts only Ed25519).

Fixed in the root: datastore `local-lvm`, bridge `vmbr0`, gateway `192.168.0.1`, resolvers `192.168.0.70`,
`192.168.0.71`, `9.9.9.9`, user `debian`, `started = true`, `on_boot = false`, tags `terraform` (added by the
module) and `disposable`.

## What the plan must contain

The orchestrator's policy guard (`plan_violations` in `scripts/disposable-vm.py`) accepts a plan only when it holds
exactly one managed resource, a `proxmox_virtual_environment_vm` with action `create` (up) or `delete` (down) and:

- `node_name` = `pve-lab`, `vm_id` = the lease's VMID, `name` = the lease's name;
- `tags` containing `disposable`;
- `description` containing the lease id;
- `initialization[0].ip_config[0].ipv4[0].address` whose host part is the lease's address.

Anything else (an update, a replace, a second VM, a resource of another type, a data source that is not a read)
is refused before apply. Data sources that only read are allowed. The root plans exactly one resource,
`module.vm.proxmox_virtual_environment_vm.this`, and no data source.

### Known gap: the description (module v1.0.0)

`modules/headless-vm-disposable` v1.0.0 has no `description` input, so the planned VM carries no description and
the guard refuses the root's plan with `lease id not in the description`; the down guard would equally miss the
lease id on a live VM. The root already builds the text (`local.description`, `Disposable VM, lease <id>. …`). It
is closed by a doku-tofu-modules release that adds an optional `description` variable (default `null`, so existing
consumers plan unchanged) to both modules, then here: bump `ref`, pass `description = local.description`, replace
the `module_v1_0_0_sets_no_description` run with an assertion that the description contains the lease id,
regenerate `tests/fixtures/disposable-vm/root-plan-create.json` and expect no violation in `test_root_plan`.
Until then `make disposable-vm-up` stops at the guard (exit 2) before anything is applied.

## Outputs

- `ansible_inventory`: `{all: {children: {disposable: {hosts: {<name>: {ansible_host, ansible_user: debian,
  ansible_python_interpreter: /usr/bin/python3, proxmox_node, vm_id}}}}}}`; `ansible_host` is the bare address.
- `vm`: as `terraform/modules/headless-vm` (the `proxmox_virtual_environment_vm` object). Marked `sensitive`:
  the object includes the provider's sensitive cloud-init attributes, which a root output must declare;
  `tofu output -json vm` still prints it.

## Tests

Offline, no credentials. In CI (`.forgejo/workflows/validate.yml`, step "Validate OpenTofu root
terraform/stacks/disposable-vm offline"), which fetches the module tag anonymously:

```sh
tofu fmt -check -recursive terraform/stacks/disposable-vm
TF_DATA_DIR="$(mktemp -d)" sh -c 'tofu -chdir=terraform/stacks/disposable-vm init -backend=false -input=false -lockfile=readonly &&
  tofu -chdir=terraform/stacks/disposable-vm validate && tofu -chdir=terraform/stacks/disposable-vm test'
```

Without access to the module repository, run the same in a temporary copy whose module source is rewritten to a
local mirror (`git::file:///path/to/doku-tofu-modules.git//modules/headless-vm-disposable?ref=v1.0.0`); never commit
that rewrite.

`tests/fixtures/disposable-vm/root-plan-create.json` is `tofu show -json` of a create plan of this root for the
fixture lease, produced by `tests/fixtures/disposable-vm/make-root-plan.sh` (real provider, `-refresh=false`,
endpoint `https://proxmox.invalid:8006/`; `MODULES_MIRROR=` for the rewrite in its temporary copy). Proxmox is
never contacted: the `.invalid` name does not resolve, though the lookup may reach the local resolver. `init`
does reach the provider registry and the module source (or the mirror). No state is written. `test_root_plan` in `tests/disposable-vm.py` feeds it through the guard. A destroy plan needs a
state, which only an apply produces; the guard judges a destroy by `before`, which has the same shape as `after`.
