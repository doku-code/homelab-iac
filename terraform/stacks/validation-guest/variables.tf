variable "proxmox_endpoint" {
  description = "doku-lab cluster API endpoint (pve-management .10 or pve-core .11). TLS is always verified."
  type        = string
  validation {
    condition     = can(regex("^https://192\\.168\\.0\\.(10|11):8006/$", var.proxmox_endpoint)) || can(regex("\\.invalid:8006/$", var.proxmox_endpoint))
    error_message = "Use https://192.168.0.10:8006/ or https://192.168.0.11:8006/ (new cluster, by IP); never the old environment."
  }
}

# The operator authorized validation capacity on pve-compute (2026-12-08); the guest's storage is that node's lab-vms.
variable "node" {
  description = "Proxmox node of the guest: pve-compute (operator's decision, 2026-12-08)."
  type        = string
  default     = "pve-compute"
  validation {
    condition     = var.node == "pve-compute"
    error_message = "The validation guest runs on pve-compute (operator's decision of 2026-12-08); another node is a new decision."
  }
}

# The last slot of the CI runner block (services/netbox/inventory.yaml `ranges`, terraform/stacks/ci-runner/variables.tf:
# VMIDs 303-305, 192.168.0.33-35): 303/.33 is ci-runner-01, 304/.34 is ci-runner-02 (ci-runner-pool, planned). The
# pool root no longer admits 305/.35 (ci-runner-03), so one slot cannot be planned by two roots.
variable "vm_id" {
  type    = number
  default = 305
  validation {
    condition     = var.vm_id == 305
    error_message = "The validation guest is VM 305, the CI block's slot no other root admits."
  }
}

variable "ipv4" {
  type    = string
  default = "192.168.0.35/24"
  validation {
    condition     = var.ipv4 == "192.168.0.35/24"
    error_message = "The validation guest is 192.168.0.35/24, the CI block's address that belongs to VM 305."
  }
}

variable "name" {
  type    = string
  default = "validation-01"
  validation {
    condition     = var.name == "validation-01"
    error_message = "The validation guest is named validation-01 (the inventory group validation_guest, NetBox, the scrape target)."
  }
}

# Size (TASK-118, the lead's decision 528 on #311): CPU is not the constraint on pve-compute (32 threads at load 0.1),
# memory is: the node's configured guests already take most of it, so the guest's memory is the lead's choice from
# actual capacity (default 3500 MiB, at least 2560), and the plan target always enforces the memory preflight. The
# steps unit peaked at about 2.3 GiB; on this guest the runner limits it with memory_max=2900M and memory_high=2500M
# (per host, #312; docs/guides/validation-guest.md).
variable "cores" {
  description = "vCPUs: 12 gives the gate 4 concurrent steps with TEST_JOBS 3 (merge-gate.sh derives both from the CPUs)."
  type        = number
  default     = 12
  validation {
    condition     = floor(var.cores) == var.cores && var.cores >= 2 && var.cores <= 16
    error_message = "Whole cores from 2 to 16 (half of pve-compute's 32 threads at most)."
  }
}

variable "memory_mib" {
  description = "Dedicated memory in MiB, no ballooning: the lead passes it (make validation-guest-plan VALIDATION_GUEST_MEMORY_MIB). Must fit available_mib less host_reserve_mib."
  type        = number
  default     = 3500
  validation {
    condition     = floor(var.memory_mib) == var.memory_mib && var.memory_mib >= 2560
    error_message = "At least 2560 MiB in whole MiB (the steps unit peaks at about 2.3 GiB; the guest's own services need the rest)."
  }
  # The guard against overcommitting the host at plan time: no default for available_mib, so no plan without a fresh
  # read. The commitments are the memory preflight's (make validation-guest-plan), which is always enforced.
  validation {
    condition     = var.memory_mib + var.host_reserve_mib <= var.available_mib
    error_message = "memory_mib plus host_reserve_mib is more than available_mib, the memory pve-compute has available now: the guest would overcommit the host. Read it again (docs/guides/validation-guest.md) or plan a smaller guest."
  }
}

variable "available_mib" {
  description = "MemAvailable of pve-compute in MiB, read by the lead just before the plan (docs/guides/validation-guest.md). No default on purpose."
  type        = number
  validation {
    condition     = floor(var.available_mib) == var.available_mib && var.available_mib > 0 && var.available_mib <= 32768
    error_message = "available_mib is a whole number of MiB from a fresh read of pve-compute (at most its 32 GiB)."
  }
}

variable "host_reserve_mib" {
  description = "Memory left to pve-compute after the guest starts: page cache, QEMU overhead, the other guests' growth."
  type        = number
  default     = 1024
  validation {
    condition     = floor(var.host_reserve_mib) == var.host_reserve_mib && var.host_reserve_mib >= 1024
    error_message = "Keep at least 1024 MiB of pve-compute's available memory free."
  }
}

variable "disk_gb" {
  description = "Disk in GB: the tools (about 1 GB), the provider mirror, and per run the candidate, the controller environment and provider unpacks."
  type        = number
  default     = 32
  validation {
    condition     = floor(var.disk_gb) == var.disk_gb && var.disk_gb >= 32
    error_message = "At least 32 GB."
  }
}

variable "image_id" {
  description = "Existing Debian 13 cloud image on pve-compute: local:import/…debian-13-genericcloud-amd64….qcow2 (deploy-runner's download is there)."
  type        = string
  validation {
    condition     = can(regex("^local:import/[A-Za-z0-9._-]*debian-13-genericcloud-amd64[A-Za-z0-9._-]*\\.qcow2$", var.image_id))
    error_message = "image_id must be an existing Debian 13 generic cloud image in local:import (…debian-13-genericcloud-amd64….qcow2)."
  }
}

variable "disk_datastore" {
  description = "Storage of the disk and the cloud-init drive: pve-compute's guest storage lab-vms (since 2026-12-06)."
  type        = string
  default     = "lab-vms"
  validation {
    condition     = var.disk_datastore == "lab-vms"
    error_message = "pve-compute keeps its guests on lab-vms."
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
  description = "LAN resolver: the guest resolves git.doku-lab.net, a name only the LAN DNS answers (the guest's packet filter admits it)."
  type        = list(string)
  default     = ["192.168.0.20"]
}

variable "ssh_public_key" {
  description = "Ed25519 public key for the administrative user debian (Ansible); null uses keys/mgmt-control-01.pub. The gate's driving account gets its own key from the role, never this one."
  type        = string
  default     = null
}
