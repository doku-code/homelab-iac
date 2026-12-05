# Mocked runs only: no credentials, no network to Proxmox. They prove the storage contract (server, export, content,
# all five nodes), one download per image on one node with its checksum, and the refusal to download when `media`
# is not active and shared on the download node (no fallback to node-local storage).
mock_provider "proxmox" {}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  # What a healthy download node reports (a mocked provider cannot fill the data source's list). The module's own
  # tests cover the decision itself (terraform/modules/media-datastore/tests).
  media_observed = [{ id = "media", active = true, shared = true, content_types = ["iso", "vztmpl", "import", "snippets"] }]
  images = {
    debian-13-genericcloud-20261116-2664 = {
      content_type       = "import"
      url                = "https://cloud.debian.org/images/cloud/trixie/20261116-2664/debian-13-genericcloud-amd64-20261116-2664.qcow2"
      checksum           = "37cb32b320820417eb04b335afcf489bfb4cecce4a957190d09cb2bffbe02b56a1cadd62d78c6ead92aa7839d5ea65e4260f994bbb4b54490df59fdf11ee1d97"
      checksum_algorithm = "sha512"
    }
    debian-13-standard-13-6-1 = {
      content_type       = "vztmpl"
      url                = "http://download.proxmox.com/images/system/debian-13-standard_13.6-1_amd64.tar.zst"
      checksum           = "4c0c27ca6ceab5ef0b84db57825a00f26157ef1854bafe97297813e1cbe8ecb8cc9c453cab6b3b0efe1ba193a50c47ece1e41d950e411b8730b835b71e9e754b"
      checksum_algorithm = "sha512"
    }
  }
}

run "storage_contract" {
  command = plan
  assert {
    condition = (
      proxmox_storage_nfs.media.id == "media" &&
      proxmox_storage_nfs.media.server == "192.168.0.13" &&
      proxmox_storage_nfs.media.export == "/mnt/backup-pool/media" &&
      proxmox_storage_nfs.media.options == "vers=4.2" &&
      proxmox_storage_nfs.media.content == toset(["iso", "vztmpl", "import", "snippets"]) &&
      proxmox_storage_nfs.media.nodes == toset(["pve-management", "pve-core", "pve-infra", "pve-lab", "pve-compute"]) &&
      proxmox_storage_nfs.media.disable != true
    )
    error_message = "media is 192.168.0.13:/mnt/backup-pool/media over NFS 4.2 with iso, vztmpl, import and snippets on all five nodes."
  }
}

run "one_download_per_image_into_media" {
  command = plan
  assert {
    condition = alltrue([for k, f in proxmox_download_file.image : (
      f.node_name == "pve-management" && f.datastore_id == "media" && f.overwrite == false && f.overwrite_unmanaged == false &&
      f.checksum_algorithm == "sha512" && length(f.checksum) == 128
    )]) && length(proxmox_download_file.image) == 2
    error_message = "Every image is downloaded once, by pve-management, into media, checksum verified, never overwritten."
  }
  assert {
    condition = (
      output.volumes["debian-13-genericcloud-20261116-2664"] == "media:import/debian-13-genericcloud-amd64-20261116-2664.qcow2" &&
      output.volumes["debian-13-standard-13-6-1"] == "media:vztmpl/debian-13-standard_13.6-1_amd64.tar.zst"
    )
    error_message = "Consumers get the shared volume IDs: media:<content>/<file>."
  }
}

run "refuses_to_download_when_media_is_not_usable" {
  command = plan
  variables {
    media_observed = [{ id = "media", active = false, shared = true, content_types = ["iso", "vztmpl", "import", "snippets"] }]
  }
  expect_failures = [proxmox_download_file.image]
}

run "rejects_guest_disks_and_backups" {
  command = plan
  variables {
    content = ["iso", "import", "images"]
  }
  expect_failures = [var.content]
}

run "rejects_a_subset_of_nodes" {
  command = plan
  variables {
    nodes = ["pve-management", "pve-core"]
  }
  expect_failures = [var.nodes]
}

run "rejects_another_export" {
  command = plan
  variables {
    nfs = { server = "192.168.0.13", export = "/mnt/tank/plex_media", options = "vers=4.2" }
  }
  expect_failures = [var.nfs]
}

run "rejects_a_soft_mount" {
  command = plan
  variables {
    nfs = { server = "192.168.0.13", export = "/mnt/backup-pool/media", options = "vers=4.2,soft" }
  }
  expect_failures = [var.nfs]
}

run "rejects_a_node_local_storage_name" {
  command = plan
  variables {
    media_datastore = "local"
  }
  expect_failures = [var.media_datastore]
}

run "rejects_an_image_without_checksum" {
  command = plan
  variables {
    images = {
      x = { content_type = "iso", url = "https://releases.ubuntu.com/26.04.1/ubuntu-26.04.1-desktop-amd64.iso", checksum = "", checksum_algorithm = "sha256" }
    }
  }
  expect_failures = [var.images]
}

run "rejects_a_moving_url" {
  command = plan
  variables {
    images = {
      x = { content_type = "import", url = "https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2", checksum = "601e30fbf5d97759367c632e2c33630665039b7e2158fd068403da3ccf1bda1f", checksum_algorithm = "sha256" }
    }
  }
  expect_failures = [var.images]
}

run "rejects_two_keys_for_one_file" {
  command = plan
  variables {
    images = {
      a = { content_type = "iso", url = "https://releases.ubuntu.com/26.04.1/ubuntu-26.04.1-desktop-amd64.iso", checksum = "601e30fbf5d97759367c632e2c33630665039b7e2158fd068403da3ccf1bda1f", checksum_algorithm = "sha256" }
      b = { content_type = "iso", url = "https://example.org/mirror/ubuntu-26.04.1-desktop-amd64.iso", checksum = "601e30fbf5d97759367c632e2c33630665039b7e2158fd068403da3ccf1bda1f", checksum_algorithm = "sha256" }
    }
  }
  expect_failures = [var.images]
}

run "rejects_the_old_environment" {
  command = plan
  variables {
    proxmox_endpoint = "https://192.168.0.14:8006/"
  }
  expect_failures = [var.proxmox_endpoint]
}

run "rejects_the_home_assistant_image_name" {
  command = plan
  variables {
    images = {
      x = { content_type = "import", url = "https://example.org/18.4/haos_ova-18.4.qcow2", checksum = "601e30fbf5d97759367c632e2c33630665039b7e2158fd068403da3ccf1bda1f", checksum_algorithm = "sha256" }
    }
  }
  expect_failures = [var.images]
}
