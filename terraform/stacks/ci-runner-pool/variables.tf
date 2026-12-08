variable "proxmox_endpoint" {
  description = "doku-lab cluster API endpoint (pve-management .10 or pve-core .11). TLS is always verified."
  type        = string
  validation {
    condition     = can(regex("^https://192\\.168\\.0\\.(10|11):8006/$", var.proxmox_endpoint)) || can(regex("\\.invalid:8006/$", var.proxmox_endpoint))
    error_message = "Use https://192.168.0.10:8006/ or https://192.168.0.11:8006/ (new cluster, by IP); never the old environment."
  }
}

# The CI runner block (terraform/stacks/ci-runner/variables.tf): VMIDs 303-305 and 192.168.0.33-35, one VMID and
# one address per name. 302/.32 is the deployment runner, 303/.33 is ci-runner-01 (its own root), 305/.35 is the merge
# gate's validation guest (terraform/stacks/validation-guest, TASK-118), so the pool has ci-runner-02 (304, .34). A
# second pool runner (ADR-025's ci-runner-03) needs a new block, reserved in NetBox first.
variable "runners" {
  description = "Pool runners by name: placement and size (ADR-025: slots follow from vCPU and memory)."
  type = map(object({
    node    = string
    vm_id   = number
    ipv4    = string
    cores   = number
    memory  = number
    disk_gb = number
  }))
  validation {
    condition     = length(var.runners) > 0 && alltrue([for name, _ in var.runners : can(regex("^ci-runner-02$", name))])
    error_message = "The pool runner is ci-runner-02 (ci-runner-01 has its own root; 305/.35 is the validation guest's)."
  }
  validation {
    condition = alltrue([for name, r in var.runners : !can(regex("^ci-runner-02$", name)) || (
      r.vm_id == 302 + tonumber(substr(name, 11, 1)) && r.ipv4 == "192.168.0.${32 + tonumber(substr(name, 11, 1))}/24"
    )])
    error_message = "ci-runner-02 is VMID 304 at 192.168.0.34/24."
  }
  validation {
    condition     = alltrue([for r in var.runners : contains(["pve-management", "pve-core", "pve-infra", "pve-lab", "pve-compute"], r.node)])
    error_message = "A pool runner runs on a node of the new cluster."
  }
  validation {
    condition     = alltrue([for r in var.runners : floor(r.cores) == r.cores && r.cores >= 2 && r.memory >= 4096 && r.memory % 1024 == 0 && r.disk_gb >= 32])
    error_message = "Need >= 2 whole cores, >= 4096 MiB in whole GiB (the slot formula counts GiB) and a 32 GB disk (job images and caches live on it)."
  }
}

variable "image_id" {
  description = "Existing Debian 13 cloud image on the runners' node: local:import/…debian-13-genericcloud-amd64….qcow2."
  type        = string
  validation {
    condition     = can(regex("^local:import/[A-Za-z0-9._-]*debian-13-genericcloud-amd64[A-Za-z0-9._-]*\\.qcow2$", var.image_id))
    error_message = "image_id must be an existing Debian 13 generic cloud image in local:import (…debian-13-genericcloud-amd64….qcow2)."
  }
}

variable "disk_datastore" {
  description = "Storage of the runners' disks and cloud-init drives: the node's guest storage (since 2026-12-06 core-vms on pve-core, lab-vms on pve-compute, local-lvm elsewhere)."
  type        = string
  default     = "local-lvm"
  validation {
    condition     = alltrue([for r in var.runners : (var.disk_datastore != "lab-vms" || r.node == "pve-compute") && (var.disk_datastore != "core-vms" || r.node == "pve-core")])
    error_message = "lab-vms exists on pve-compute only, core-vms on pve-core only."
  }
}

variable "bridge" {
  type    = string
  default = "vmbr0"
}

variable "gateway" {
  type    = string
  default = "192.168.0.1"
}

variable "dns_servers" {
  description = "LAN resolver: jobs pull images from git.doku-lab.net, a name only the LAN DNS answers."
  type        = list(string)
  default     = ["192.168.0.20"]
}

variable "ssh_public_key" {
  description = "Ed25519 public key for user debian; null uses keys/mgmt-control-01.pub."
  type        = string
  default     = null
}
