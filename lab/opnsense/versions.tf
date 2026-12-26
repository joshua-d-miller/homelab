terraform {
  required_version = "~> 1.13.0"

  required_providers {
    opnsense = {
      source = "browningluke/opnsense"
      # Pinned exactly: any release before 1.0 can change how settings are written.
      version = "0.28.0"
    }
  }

  backend "local" {
    path = "/var/lib/lab/state/opnsense.tfstate"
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

# Address and API key come from /etc/lab/secrets.json, through bin/lab.
provider "opnsense" {}
