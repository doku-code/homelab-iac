# Code-only OpenTofu root planned and applied ONLY by scripts/disposable-vm.py (make disposable-vm-up|down):
# one local state per lease, path passed at init (-backend-config=path=.local/disposable/<name>/terraform.tfstate).
terraform {
  required_version = ">= 1.13.0"
  backend "local" {}
  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "0.112.0" # the exact pin of the doku-tofu-modules release on main.tf's source line
    }
  }
}
