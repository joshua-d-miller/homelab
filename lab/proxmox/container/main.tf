# One Debian container, the same way every time.
terraform {
  required_providers {
    proxmox = {
      source = "bpg/proxmox"
    }
  }
}

variable "name" {
  type = string
}

variable "settings" {
  type = object({
    id        = number
    node      = string
    address   = string # 10.0.10.50/24
    gateway   = string
    cores     = number
    memory_mb = number
    disk_gb   = number
    template  = string
    storage   = string
    bridge    = string
    pool      = string
    ssh_key   = string                  # "" for none
    console   = optional(string, "tty") # "shell" opens in Proxmox without a second login
  })
}

resource "proxmox_virtual_environment_container" "this" {
  node_name    = var.settings.node
  vm_id        = var.settings.id
  pool_id      = var.settings.pool # the token can only touch this pool
  description  = "Built by the lab page. Change it there, not here."
  unprivileged = true

  start_on_boot = true

  timeout_delete = 600 # seconds. A big program can take minutes to stop

  cpu {
    cores = var.settings.cores
  }

  memory {
    dedicated = var.settings.memory_mb
    swap      = var.settings.memory_mb
  }

  disk {
    datastore_id = var.settings.storage
    size         = var.settings.disk_gb
  }

  network_interface {
    name   = "eth0"
    bridge = var.settings.bridge
  }

  operating_system {
    template_file_id = var.settings.template
    type             = "debian"
  }

  initialization {
    hostname = var.name

    ip_config {
      ipv4 {
        address = var.settings.address
        gateway = var.settings.gateway
      }
    }

    user_account {
      keys = compact([var.settings.ssh_key])
    }
  }

  console {
    type = var.settings.console
  }

  features {
    nesting = true
  }

  lifecycle {
    # Proxmox adds a line ending to the description, which would look like a change every time. A
    # container that is there already keeps its old time limit. The script that hands over a radio
    # can only be set or removed by root, so rebuilding does that.
    ignore_changes = [description, timeout_delete, hook_script_file_id]
  }
}
