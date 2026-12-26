# Containers built from code. Ones made by hand are not managed here.
locals {
  containers = jsondecode(file("${path.module}/containers.json"))
}

module "container" {
  source   = "./container"
  for_each = local.containers # name => settings

  name     = each.key
  settings = each.value
}
