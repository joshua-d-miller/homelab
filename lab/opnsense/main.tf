# What OPNsense should look like. The lists live in the .json files beside this one,
# so the page's jobs and a text editor can both change them.
locals {
  settings     = jsondecode(file("${path.module}/../config/settings.json"))
  sites        = jsondecode(file("${path.module}/sites.json"))
  reservations = jsondecode(file("${path.module}/reservations.json"))
  policies     = jsondecode(file("${path.module}/blocklists.json"))
  allowed      = jsondecode(file("${path.module}/allowed.json"))
  rules        = jsondecode(file("${path.module}/rules.json"))
  adopt        = jsondecode(file("${path.module}/adopt.json"))
}

# Internal names. Each points at Nginx Proxy Manager, never at the service itself.
resource "opnsense_unbound_host_override" "site" {
  for_each = local.sites

  hostname    = each.key
  domain      = local.settings.domain
  server      = local.settings.npm.address
  description = each.value.description
}

resource "opnsense_kea_dhcpv4_reservation" "device" {
  for_each = local.reservations # MAC address => device

  mac_address = each.key
  ip_address  = each.value.address
  subnet_id   = each.value.subnet
  description = each.value.name
}

# The policies already in OPNsense, taken over by "lab import-blocklists".
import {
  for_each = local.policies
  to       = opnsense_unbound_dnsbl.policy[each.key]
  id       = each.key
}

resource "opnsense_unbound_dnsbl" "policy" {
  for_each = local.policies # OPNsense's own ID => policy

  description = each.value.description
  enabled     = each.value.enabled
  type        = each.value.type
  lists       = each.value.lists
  blocklists  = each.value.blocklists
  allowlists  = setunion(each.value.allowlists, keys(local.allowed))
  wildcards   = each.value.wildcards
  source_nets = each.value.source_nets
  address     = each.value.address
  nxdomain    = each.value.nxdomain
  cache_ttl   = each.value.cache_ttl

  lifecycle {
    prevent_destroy = true
  }
}

# Firewall rules. "Copy the firewall rules into the code" fills rules.json from OPNsense, and
# adopt.json for the moment it takes OpenTofu to take over the rules that were already there.
import {
  for_each = local.adopt # our key => OPNsense's own ID
  to       = opnsense_firewall_filter.rule[each.key]
  id       = each.value
}

resource "opnsense_firewall_filter" "rule" {
  for_each = local.rules

  enabled           = try(each.value.enabled, null)
  sequence          = try(each.value.sequence, null)
  description       = try(each.value.description, null)
  categories        = try(each.value.categories, null)
  no_xmlrpc_sync    = try(each.value.no_xmlrpc_sync, null)
  interface         = try(each.value.interface, {})
  filter            = each.value.filter
  stateful_firewall = try(each.value.stateful_firewall, null)
  traffic_shaping   = try(each.value.traffic_shaping, null)
  source_routing    = try(each.value.source_routing, null)
  priority          = try(each.value.priority, null)
  internal_tagging  = try(each.value.internal_tagging, null)
}
