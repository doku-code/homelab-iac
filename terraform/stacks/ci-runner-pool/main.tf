# General-purpose CI runner pool (TASK-078, ADR-025): validation runners that run code from any branch and from
# fork pull requests of public repositories. They hold no infrastructure, deployment or publication credential
# (ADR-008, ADR-014) and never get the Podman socket; ci-runner-01 (terraform/stacks/ci-runner) is the trusted
# runner and keeps the only publication label. The module is pinned by its tag, like every root on doku-tofu-modules:
# the tag must be protected on Forgejo (the lead checks, docs/guides/ci-runners.md), or the pin becomes a commit.
# Each VM is rebuildable: configuration in Git, registrations in the secret store,
# caches are caches.
provider "proxmox" {
  endpoint = var.proxmox_endpoint
  insecure = false
}

locals {
  description    = "Forgejo Actions validation runner of the general-purpose pool (homelab-iac terraform/stacks/ci-runner-pool, TASK-078, ADR-025). Holds no infrastructure or publication credential. Rebuildable from Git."
  ssh_public_key = trimspace(coalesce(var.ssh_public_key, file("${path.module}/../../../keys/mgmt-control-01.pub")))
}

# One VM per entry of var.runners, through the released module. The module sets prevent_destroy: removing an
# entry fails the plan; retiring a runner is the procedure of docs/guides/ci-runners.md, never a side effect.
# doku-tofu-modules since v1.3.0, pinned by commit because a tag can move (audit A1-06).
module "runner" {
  source   = "git::https://git.doku-lab.net/doku-automation/doku-tofu-modules.git//modules/headless-vm?ref=6951f412beafdf0c1349eb0ced53c280383284d4" # v1.6.0
  for_each = var.runners

  profile = {
    node           = each.value.node
    vm_id          = each.value.vm_id
    name           = each.key
    disk_datastore = var.disk_datastore
    bridge         = var.bridge
    ipv4           = each.value.ipv4
    gateway        = var.gateway
    dns_servers    = var.dns_servers
    cores          = each.value.cores
    memory         = each.value.memory
    disk_gb        = each.value.disk_gb
  }
  image_id       = var.image_id
  ssh_public_key = local.ssh_public_key
  tags           = ["ci-runner"]
  description    = local.description
  started        = true
  on_boot        = true
  # Job images and volumes come and go: TRIM gives the space back to the thin pool.
  disk_discard = "on"
  disk_ssd     = true
  # The Debian cloud image starts a getty on ttyS0: without the device it restarts every 10 seconds (#368).
  serial_device = true
}
