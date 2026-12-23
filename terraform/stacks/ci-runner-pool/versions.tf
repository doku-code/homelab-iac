# OpenTofu root (ADR-003, ADR-025): the general-purpose CI runners beside ci-runner-01, through the ci-runner-pool-*
# Make targets. Local state on the operator workstation only (ADR-008), like ci-runner and deploy-runner.
terraform {
  required_version = ">= 1.13.0"
  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "0.112.0" # the exact pin of the doku-tofu-modules release in main.tf
    }
  }
}
