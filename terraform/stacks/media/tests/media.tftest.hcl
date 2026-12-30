mock_provider "proxmox" {}

variables {
  proxmox_endpoint = "https://pve-management.invalid:8006/"
  ssh_public_key   = null
  containers = {
    jellyfin = { vm_id = 381, ipv4 = "192.168.0.81/24", cores = 4, memory = 3072, swap = 1024, disk_gb = 32 }
    seerr    = { vm_id = 382, ipv4 = "192.168.0.82/24", cores = 2, memory = 2048, swap = 3072, disk_gb = 12 }
    radarr   = { vm_id = 383, ipv4 = "192.168.0.83/24", cores = 2, memory = 1024, swap = 512, disk_gb = 8 }
    sonarr   = { vm_id = 384, ipv4 = "192.168.0.84/24", cores = 2, memory = 1024, swap = 512, disk_gb = 8 }
    prowlarr = { vm_id = 385, ipv4 = "192.168.0.85/24", cores = 1, memory = 768, swap = 512, disk_gb = 6 }
    # #601: Prowlarr's helper against Cloudflare's check, no data of its own.
    flaresolverr = { vm_id = 386, ipv4 = "192.168.0.86/24", cores = 2, memory = 1024, swap = 1024, disk_gb = 6 }
  }
  template = {
    url    = "http://download.proxmox.com/images/system/debian-13-standard_13.6-1_amd64.tar.zst"
    sha512 = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
}

run "one_container_per_service" {
  command = plan
  assert {
    condition = (
      length(module.service) == 6 &&
      alltrue([for m in module.service : m.container.node_name == "pve-core" && m.container.unprivileged && m.container.features[0].nesting]) &&
      alltrue([for m in module.service : !m.container.start_on_boot && !m.container.started && m.container.disk[0].datastore_id == "core-vms"]) &&
      output.parked &&
      module.service["jellyfin"].container.vm_id == 381 &&
      module.service["prowlarr"].container.initialization[0].ip_config[0].ipv4[0].address == "192.168.0.85/24" &&
      module.service["radarr"].container.initialization[0].hostname == "radarr" &&
      output.ansible_inventory.all.children.media.hosts["sonarr"].ansible_host == "192.168.0.84" &&
      output.ansible_inventory.all.children.media.hosts["sonarr"].media_service == "sonarr" &&
      output.ansible_inventory.all.children.media.hosts["flaresolverr"].ansible_host == "192.168.0.86" &&
      output.ansible_inventory.all.children.media.hosts["flaresolverr"].media_service == "flaresolverr" &&
      length(output.ansible_inventory.all.children.media.hosts) == 6
    )
    error_message = "Six unprivileged containers parked on pve-core (core-vms, not started, not started at boot), one per service, named after it, at .81 to .86."
  }
  assert {
    condition     = length([for r in [for name in keys(var.containers) : name] : r if r == "media-01"]) == 0 && !contains(values(output.addresses), "192.168.0.80")
    error_message = "The retired VM and its address are gone from the root."
  }
}

run "rejects_a_torrent_client_and_the_vm_address" {
  command = plan
  variables {
    containers = {
      qbittorrent = { vm_id = 386, ipv4 = "192.168.0.86/24", cores = 1, memory = 512, swap = 0, disk_gb = 6 }
      radarr      = { vm_id = 380, ipv4 = "192.168.0.80/24", cores = 1, memory = 512, swap = 0, disk_gb = 6 }
    }
  }
  expect_failures = [var.containers]
}

run "rejects_old_environment" {
  command = plan
  variables {
    proxmox_endpoint = "https://192.168.0.14:8006/"
  }
  expect_failures = [var.proxmox_endpoint]
}

run "module_renders_the_former_resource" {
  command = plan
  assert {
    condition = (
      module.service["jellyfin"].container.tags == tolist(["terraform", "media"]) &&
      module.service["jellyfin"].container.description == "jellyfin: media stack (homelab-iac terraform/stacks/media, TASK-036). Rebuildable from Git; its application data is on its own disk." &&
      !module.service["jellyfin"].container.started &&
      module.service["jellyfin"].container.cpu[0].cores == 4 &&
      module.service["jellyfin"].container.memory[0].dedicated == 3072 && module.service["jellyfin"].container.memory[0].swap == 1024 &&
      module.service["jellyfin"].container.disk[0].datastore_id == "core-vms" && module.service["jellyfin"].container.disk[0].size == 32 &&
      module.service["jellyfin"].container.network_interface[0].name == "eth0" && module.service["jellyfin"].container.network_interface[0].firewall &&
      module.service["jellyfin"].container.initialization[0].ip_config[0].ipv4[0].gateway == "192.168.0.1" &&
      startswith(module.service["jellyfin"].container.initialization[0].user_account[0].keys[0], "ssh-ed25519 ") &&
      module.service["jellyfin"].container.operating_system[0].template_file_id == "media:vztmpl/debian-13-standard_13.6-1_amd64.tar.zst" &&
      module.service["jellyfin"].container.operating_system[0].type == "debian" &&
      length(module.service["jellyfin"].container.mount_point) == 0 && length(module.service["jellyfin"].container.device_passthrough) == 0
    )
    error_message = "The module call must render every argument the former inline media container set (no plan change on the move); mounts and devices stay with make media-mounts."
  }
}

# #1101: parked on pve-core; pve-infra left the cluster, un-parking is a change of the root (guides/media-stack.md).
run "rejects_un_parking_by_tfvars_and_the_former_node" {
  command = plan
  variables {
    parked         = false
    node           = "pve-infra"
    disk_datastore = "local-lvm"
  }
  expect_failures = [var.parked, var.node, var.disk_datastore]
}

run "rejects_a_node_local_template_source" {
  command = plan
  variables {
    media_datastore = "local"
  }
  expect_failures = [var.media_datastore]
}

# #1101: only a declared container can be adopted. The import itself cannot run under `tofu test`
# (OpenTofu: "Importing is not supported in testing context"); its form is checked by validate, its result by the plan.
run "rejects_adopting_an_undeclared_container" {
  command = plan
  variables {
    adopt = ["qbittorrent"]
  }
  expect_failures = [var.adopt]
}
