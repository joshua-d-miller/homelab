terraform {
  required_version = "~> 1.13.0"

  required_providers {
    tailscale = {
      source  = "tailscale/tailscale"
      version = "0.30.0"
    }
  }

  backend "local" {
    path = "/var/lib/lab/state/tailscale.tfstate"
  }

  encryption {
    key_provider "pbkdf2" "main" {
      passphrase = var.state_passphrase
    }
    method "aes_gcm" "main" {
      keys = key_provider.pbkdf2.main
    }
    state {
      method   = method.aes_gcm.main
      enforced = true
    }
    plan {
      method   = method.aes_gcm.main
      enforced = true
    }
  }
}

variable "state_passphrase" {
  description = "Encrypts the state file. Kept in your password manager and /etc/lab/secrets.json."
  type        = string
  sensitive   = true
}

# The OAuth client comes from /etc/lab/secrets.json, through bin/lab.
provider "tailscale" {}
