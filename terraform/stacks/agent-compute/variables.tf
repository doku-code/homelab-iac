variable "proxmox_endpoint" {
  description = "doku-lab cluster API endpoint (pve-management .10 or pve-core .11). TLS is always verified."
  type        = string
  validation {
    condition     = can(regex("^https://192\\.168\\.0\\.(10|11):8006/$", var.proxmox_endpoint)) || can(regex("\\.invalid:8006/$", var.proxmox_endpoint))
    error_message = "Use https://192.168.0.10:8006/ or https://192.168.0.11:8006/ (new cluster, by IP); never the old environment."
  }
}

# The operator's requirement (#595, 2026-12-14): on pve-compute, the restartable compute node of the placement
# (docs/investigations/infrastructure-capacity-workload-placement-and-agent-compute.md, section 14).
variable "node" {
  description = "Proxmox node of the VM: pve-compute (operator's requirement on #595)."
  type        = string
  default     = "pve-compute"
  validation {
    condition     = var.node == "pve-compute"
    error_message = "agent-compute-01 runs on pve-compute (operator's requirement on #595); another node is a new decision."
  }
}

# PROPOSAL for the lead (#595), to confirm against NetBox before the first plan (the plan target's allocation check
# reads it): VM 300 at 192.168.0.30, the management block's slot whose VMID and address are both free. In that block
# VMID 30x pairs with .3x (deploy-runner 302/.32, ci-runner 303/.33, ci-runner-pool 304/.34, validation 305/.35,
# Phase 308/.38); 306/307 are the Tailscale routers (at .251/.252), 309 is Vaultwarden at .31, so .36, .37 have no
# free VMID beside them. 300/.30 was the tfstate container (legacy root pve-core-tfstate), removed before 2026-11-24
# (services/os-patching/inventory.yaml, ansible/inventories/runner.yml); that legacy root still names both and is held by
# the Make guards (RETIRED_ROOT). mgmt-control-01 (VM 100, .39) was deleted on 2026-12-29: neither is reused.
variable "vm_id" {
  type    = number
  default = 300
  validation {
    condition     = var.vm_id == 300
    error_message = "agent-compute-01 is VM 300 (the lead's allocation on #595; NetBox's reservation must say the same)."
  }
}

variable "ipv4" {
  type    = string
  default = "192.168.0.30/24"
  validation {
    condition     = var.ipv4 == "192.168.0.30/24"
    error_message = "agent-compute-01 is 192.168.0.30/24, the address that belongs to VM 300 in the management block."
  }
}

variable "name" {
  type    = string
  default = "agent-compute-01"
  validation {
    condition     = var.name == "agent-compute-01"
    error_message = "The VM is named agent-compute-01 (the inventory group agent_compute, NetBox, the scrape target)."
  }
}

# Size (operator, #595, 2026-12-14/15): 16 vCPU, CPU overcommit accepted on pve-compute (32 threads, p95 busy between
# 3 % and 23 %); 8 GiB to start, raised later to 12 or 16 GiB (#583 section 10: 12 GiB is the target once the desktop
# VM is gone); 96 GiB thin, expandable.
variable "cores" {
  description = "vCPUs: 16 (operator, #595). At most 16, half of pve-compute's 32 threads."
  type        = number
  default     = 16
  validation {
    condition     = floor(var.cores) == var.cores && var.cores >= 8 && var.cores <= 16
    error_message = "Whole cores from 8 to 16 (half of pve-compute's 32 threads at most)."
  }
}

variable "memory_mib" {
  description = "Dedicated memory in MiB, no ballooning: 8192 to start (operator, #595); 12288 or 16384 later, a new plan."
  type        = number
  default     = 8192
  validation {
    condition     = contains([8192, 12288, 16384], var.memory_mib)
    error_message = "8192, 12288 or 16384 MiB: the sizes of #583 section 10 the operator chose from."
  }
  # The guard against overcommitting the host at plan time, as validation-guest: no default for available_mib, so no
  # plan without a fresh read. The plan target also runs the memory preflight on the saved plan. Only what the plan
  # adds counts: when the VM already runs, MemAvailable no longer includes its memory (running_memory_mib).
  validation {
    condition     = var.memory_mib - var.running_memory_mib + var.host_reserve_mib <= var.available_mib
    error_message = "memory_mib minus running_memory_mib plus host_reserve_mib is more than available_mib, the memory pve-compute has available now: the VM would overcommit the host. Free memory first (#583 section 14, step 7) or read it again."
  }
}

variable "running_memory_mib" {
  description = "Memory the VM has now, while it runs (0 for the first creation, or when it is stopped): a raise counts only the increase against available_mib. Leaving it at 0 for a running VM only makes the check stricter."
  type        = number
  default     = 0
  validation {
    condition     = contains([0, 8192, 12288, 16384], var.running_memory_mib)
    error_message = "running_memory_mib is 0 or the VM's current size (8192, 12288 or 16384)."
  }
}

variable "available_mib" {
  description = "MemAvailable of pve-compute in MiB, read by the lead just before the plan (docs/guides/agent-compute.md). No default on purpose."
  type        = number
  validation {
    condition     = floor(var.available_mib) == var.available_mib && var.available_mib > 0 && var.available_mib <= 32768
    error_message = "available_mib is a whole number of MiB from a fresh read of pve-compute (at most its 32 GiB)."
  }
}

variable "host_reserve_mib" {
  description = "Memory left to pve-compute after the VM starts: the 3 GiB host reserve of #583."
  type        = number
  default     = 3072
  validation {
    condition     = floor(var.host_reserve_mib) == var.host_reserve_mib && var.host_reserve_mib >= 3072
    error_message = "Keep at least 3072 MiB of pve-compute's available memory free (#583's host reserve)."
  }
}

variable "disk_gb" {
  description = "Thin disk in GB: 96 (operator, #595; #583 section 10). Grows only: a smaller value would be refused by Proxmox."
  type        = number
  default     = 96
  validation {
    condition     = floor(var.disk_gb) == var.disk_gb && var.disk_gb >= 96
    error_message = "At least 96 GB; the disk is expanded, never shrunk."
  }
}

variable "image" {
  description = "Dated Ubuntu Server 26.04 LTS cloud image (cloud-images.ubuntu.com, release-YYYYMMDD) and its SHA256 from that release's SHA256SUMS."
  type = object({
    url    = string
    sha256 = string
  })
  validation {
    condition = (
      can(regex("^https://cloud-images\\.ubuntu\\.com/releases/(resolute|26\\.04)/release-[0-9]{8}/ubuntu-26\\.04-server-cloudimg-amd64\\.img$", var.image.url)) &&
      can(regex("^[0-9a-f]{64}$", var.image.sha256))
    )
    error_message = "Use a dated cloud-images.ubuntu.com 26.04 (resolute) release-YYYYMMDD server-cloudimg-amd64.img and its 64-hex SHA256."
  }
}

variable "image_datastore" {
  type    = string
  default = "local"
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
  description = "LAN resolver (AdGuard Home's shared address), as mgmt-control-01: the VM resolves git.doku-lab.net and the other LAN names."
  type        = list(string)
  default     = ["192.168.0.20"]
}

# The lead's account (#595: `ubuntu` for the lead, `claude-worker` for the workers), as on mgmt-control-01. The
# configure playbook reaches the VM as this user.
variable "admin_username" {
  type    = string
  default = "ubuntu"
  validation {
    condition     = var.admin_username == "ubuntu"
    error_message = "The lead's account is ubuntu (#595); the worker account is created by the role, never by cloud-init."
  }
}

variable "ssh_public_key" {
  description = "Ed25519 public key cloud-init authorizes for the admin user; null uses keys/mgmt-control-01.pub (the workstation that plans and configures). The role adds the operator's key."
  type        = string
  default     = null
}
