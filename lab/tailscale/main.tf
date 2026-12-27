# Who may reach what over Tailscale. The whole policy is one file, policy.hujson: JSON that allows comments.
# Tailscale checks the file while OpenTofu plans, including the policy's own "tests".
locals {
  policy = file("${path.module}/policy.hujson")
  adopt  = jsondecode(file("${path.module}/adopt.json"))
}

# Filled only for the moment "Copy Tailscale's rules into the code" takes over the policy that is already there.
import {
  for_each = local.adopt
  to       = tailscale_acl.policy[each.key]
  id       = each.value
}

resource "tailscale_acl" "policy" {
  for_each = trimspace(local.policy) == "" ? toset([]) : toset(["policy"])

  acl = local.policy
}
