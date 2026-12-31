# homelab

Small tools from a home network built around Proxmox, OPNsense, Omada and Home Assistant. Each folder is self-contained, with its own README.

| Folder | What it does |
|---|---|
| [`dns/`](dns/) | Keeps DNS (BIND), DHCP leases (Kea) and Omada client names in step, from one list of names. |
| [`homekit/`](homekit/) | `hk-provision`: brings a factory-reset Meross HomeKit device back onto Wi-Fi, re-pairs it to Home Assistant and restores its name, area and entity IDs. With its small Home Assistant helper (`homekit/ha/`), the HA HomeKit Bridge keeps the same accessory, so Apple Home keeps the name, room and automations. Can also add each device to Meross LAN so firmware updates show up in Home Assistant. |
| [`lab/`](lab/) | One page to see and run the homelab: live status, a network map, nightly checks, and jobs with a preview and undo. DNS names, blocklists, firewall rules and containers are kept as OpenTofu code, with exercises for learning infrastructure as code. |
| [`archive/homepage/`](archive/homepage/) | The Homepage dashboard that `lab/` replaced, kept as it was. Not maintained. |

More will be added as they're cleaned up for sharing.

`dns/` and `homekit/` install the same way: a sparse clone of just their folder, then that folder's `update.sh`, which also does later updates (it shows the new commits, asks, applies, and rolls back if the self-test fails). The names `dns/` produces are what `homekit/` can use to find each device, so they work well together, but neither needs the other.

Nothing secret lives here. Every config file is an example with placeholders, and the `.gitignore` skips the real ones.

## Licence

AGPL-3.0-or-later. See [`LICENSE`](LICENSE).
