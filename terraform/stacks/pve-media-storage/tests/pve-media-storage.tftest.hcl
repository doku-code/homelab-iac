# Mocked plan only: no credentials, no network. Proves that the resource carries exactly media-storage.json (the file
# tests/pve-media.py checks against the operator's decisions and the printed pvesm command).
mock_provider "proxmox" {}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
}

run "definition_is_media_storage_json" {
  command = plan
  assert {
    condition = (
      proxmox_storage_nfs.media.id == "media" &&
      proxmox_storage_nfs.media.server == "192.168.0.13" &&
      proxmox_storage_nfs.media.export == "/mnt/backup-pool/media" &&
      proxmox_storage_nfs.media.options == "vers=4.2,hard,timeo=600,retrans=2" &&
      proxmox_storage_nfs.media.content == toset(["iso", "vztmpl", "import"]) &&
      proxmox_storage_nfs.media.nodes == toset(["pve-management", "pve-core", "pve-infra", "pve-lab", "pve-compute"])
    )
    error_message = "media: 192.168.0.13:/mnt/backup-pool/media, NFS 4.2 hard, iso/vztmpl/import, all five nodes."
  }
}

run "rejects_the_old_environment" {
  command = plan
  variables {
    proxmox_endpoint = "https://192.168.0.14:8006/"
  }
  expect_failures = [var.proxmox_endpoint]
}
