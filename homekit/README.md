# homekit

Brings a Meross HomeKit device back after a factory reset, with no manual steps.

A reset Meross device loses its Wi-Fi and its HomeKit pairing, and its pairing ID
changes, so Home Assistant sees a brand-new device. `hk-provision` watches for a
reset device's setup hotspot (`Meross_SW_xxxx` and the like), gives it your IoT Wi-Fi, removes
the dead Home Assistant entry, pairs the device again with its setup code, and puts
the old entity IDs, name and area back. With [pin](#keep-apple-home-the-same-after-a-reset-pin)
set up, the HA HomeKit Bridge and Apple Home never notice: names, rooms and
automations stay.

It also names a **new** device. Give it a label of the form `Area | Device` and it
sets the Home Assistant device name to `Device`, puts it in the HA area `Area`
(creating the area if it is missing), and gives its main entity the ID
`<type>.<area>_<device>`, with an HA icon picked from the device name (fan, lamp,
light, plug, printer, garage opener and so on). The icon is for Home Assistant only:
Apple Home picks its own from the accessory type.

## What you need

- A host with a Wi-Fi radio that can hear the devices' setup hotspots. A container
  works if the radio is handed to it. The host must not be using the radio.
- A Home Assistant with the HomeKit Device integration, and a long-lived access token.
- Each device's HomeKit setup code (the 8 digits under the device's QR sticker).
- `python3`, `python3-aiohttp`, `iw`, `iproute2`, `git`, and `openssl` for newer firmware
  (see [Newer firmware](#newer-firmware)).
- **If you want firmware updates for Meross devices:** the
  [Meross LAN](https://github.com/krahabb/meross_lan) integration, version 6.0 or newer,
  installed in Home Assistant through HACS. Without it, recovery and naming still work,
  but nothing can update a device's firmware (see [Firmware updates](#firmware-updates)).
  It is optional and off until you set `"meross_lan": true` in the vault. No Meross
  account or cloud login is needed.
- Optional, for Meross LAN addresses: a DNS name for each device (the `dns/` tool here
  publishes them), or a fixed IP set per device.

## Install

```
git clone --filter=blob:none --no-checkout https://github.com/joshua-d-miller/homelab /opt/homelab
git -C /opt/homelab sparse-checkout set homekit
git -C /opt/homelab checkout main
/opt/homelab/homekit/update.sh
```

The first run makes `/etc/homekit-provisioner` and tells you what to do next. Run
`update.sh` again once the vault exists and it links the script, installs the
service and starts it.

```
hk-provision set-wifi        # IoT Wi-Fi name and password (password typed hidden)
hk-provision set-token       # Home Assistant token (typed hidden)
hk-provision add 00aa        # once per device; 00aa = last 4 hex digits of its MAC
```

`add` asks for the setup code (hidden) and a label such as `Basement | Office Lights`.
Edit `ha_url` in `/etc/homekit-provisioner/vault.json` to point at your Home Assistant
(see `vault.json.example`). Secrets stay in files that only root can read, and the
script refuses to start if they are not `chmod 600`.

## Use

- **A device is working and named the way you want:** `hk-provision learn` saves how it
  looks in HA. After a reset, that is exactly what comes back.
- **A new device, never saved:** pair it once, then `hk-provision name 00aa "Basement | Office Lights"`.
  After a later reset it is restored from what was saved.
- **A device you reset:** nothing to do. Watch it with
  `journalctl -u homekit-provisioner -f`. Devices are handled one at a time, about
  30 seconds each. Nothing else is needed: no reload or restart in Home Assistant.
- **You renamed an entity in HA:** run `hk-provision learn` again, or the next reset puts
  the old entity ID back.
- **Pause it:** `touch /etc/homekit-provisioner/PAUSE`; remove the file to resume.
- **See what a reset device says about itself:** pause the service, then
  `hk-provision hotspot-probe Meross_SW_00AA`. It joins the hotspot, prints the model,
  firmware and what the device supports, and changes nothing on it.

Only devices in the vault are touched, and a hotspot only counts if its MAC prefix is
Meross's and its last four digits match its name.
The prefixes it accepts are `prefixes` in the vault (see `vault.json.example`); leave it
out and the two Meross prefixes known today are used. Add one there if Meross ships
devices with a new prefix. Likewise `hotspots` lists the setup
hotspot names to look for (the name plus the last four hex digits of the MAC). The
defaults are `Meross_SW_` (switches and plugs), `Meross_SL_` (lights, such as LED strips)
and `Meross_MG_` (the MSG200 garage opener). Setting `hotspots` replaces the defaults, so
list all the ones you want. A model that names its hotspot differently can be added with
a config edit. The name your phone shows can differ from what the device broadcasts in
setup mode (the MSG200 shows as `MSG200-xxxx` on a phone), so check with
`iw dev <radio> scan | grep -i "SSID: Meross"`. The four digits must still match the hotspot's MAC, so a stranger's
hotspot is never touched. Other models may also use a different setup address or
Wi-Fi request than the `Meross_SW_` switches, so test one before trusting it.

## Newer firmware

Older Meross firmware (4.x) takes the Wi-Fi settings in one plain request. Newer firmware
(7.x, for example the MSS110 plug on 7.3.46) closes that connection. For those,
`hk-provision` sets up the encrypted setup channel the device asks for (an
`Appliance.Encrypt.ECDHE` key exchange) and sends the settings over it with an
encrypted password, as the open-source [Meross](https://github.com/bytespider/Meross)
tool does. It tries the plain request first, so nothing changes for older devices.
`openssl` does the key exchange.

## Keep Apple Home the same after a reset (pin)

If you show these devices in Apple Home through the HA **HomeKit Bridge**, set this up,
or a reset device comes back in Apple Home as a new accessory, with its name, room and
automations lost.

Why: the bridge gives each accessory an ID and stores it under the entity's unique ID.
A reset changes the unique ID (it includes the device's pairing ID), so the bridge would
hand out a new ID. When the unique ID is not found, the bridge looks the ID up by
**entity ID**, which `hk-provision` restores, and leaves it there. `hk-provision pin`
moves each device's stored ID to its entity ID. The ID itself does not change, so Apple
Home sees nothing different.

The bridge's storage file is inside Home Assistant, so HA edits it with a small script
that `hk-provision` calls through HA's API. Set that up once:

1. Copy `ha/hk_pin.py` to `/config/hk_pin.py` in Home Assistant, and `ha/hk_pin.yaml`
   to `/config/packages/hk_pin.yaml` (packages must be turned on, see
   [Packages](https://www.home-assistant.io/docs/configuration/packages/)). The File
   editor add-on is enough for this.
2. Restart Home Assistant.
3. `hk-provision pin` shows what it would change, and changes nothing.
4. `hk-provision pin --apply` makes the change. Each bridge that needs it is stopped for a
   few seconds (Apple Home shows "No Response"), and its file is copied to
   `<file>.bak-hkpin` first.

`sync` runs `pin` at the end, so a device you add to the bridge later is pinned the next
time you run `sync`. Do that before the device's first reset. A device with several
accessories (a garage opener with one per door, a two-outlet plug) puts them on separate
HA devices; they are all found by the device's pairing ID and pinned together.

Avoid **Reload** on the HomeKit Bridge. In testing, a reload once left every accessory in
it "No Response" until Home Assistant was restarted. A reset never needs one.

## Firmware updates

`hk-provision` gives a device your Wi-Fi directly and pairs it to Home Assistant over
HomeKit. The device is never added to the Meross cloud or app, so nothing updates its
firmware by itself. Two ways to deal with that:

### Meross LAN (recommended): see and install updates from Home Assistant

The [Meross LAN](https://github.com/krahabb/meross_lan) integration (HACS) talks to the
device over your network. Adding a HomeKit switch by address, with no Meross account and
no cloud binding, works for control. Its firmware feature is a different matter: Meross
LAN's own notes say an **update entity** needs a device that is still bound to the Meross
cloud and a Meross cloud profile in the integration. A device paired only through
HomeKit is not bound, so it gets an **Update button** instead of an update entity, and
what that button does is not yet confirmed (see below). The provisioner can add each
device to Meross LAN and hide the duplicate entities, so HomeKit stays the main path and
Meross LAN is only there for firmware.

1. Install Meross LAN through HACS (version 6.0 or newer; older versions have no update
   entity). This is required for this section.
2. Tell it where to find each device. By default the address is the DNS name your network
   publishes for the device, worked out from its label the same way the `dns-sync` tool
   does it (`Basement | Office Lights` becomes `officelights.basement`): put your zone in
   `vault.json` as `"dns_zone": "iot.example.net"`. A name keeps working when the device's
   IP changes. To pin a device to a fixed IP or a custom name instead:
   `hk-provision host 00aa 10.0.20.5` (and `hk-provision host 00aa auto` to go back).
   `hk-provision host 00aa` shows the address in use and whether it resolves.
3. The first time, look at what Meross LAN's setup asks for. This adds nothing:
   `hk-provision meross-probe`
4. Add one device and tidy it as described below (the firmware entity stays visible):
   `hk-provision meross-link 00aa`
5. To do every device in the vault in one go: `hk-provision sync`. It names a paired
   device that has nothing saved from its label, then adds it to Meross LAN (or tidies it if
   it is already there) and prints one line per device. A device that fails, for example
   with no address, is reported and the rest carry on. `hk-provision sync --check` only
   reports what it would do.
6. Once that works, set `"meross_lan": true` in `vault.json` and recovered devices are
   linked automatically. Add `"meross_visible": true` to a device that should keep its
   Meross LAN entities shown, for example one a family member controls from HA.
   Only Meross devices are linked: they are detected from the maker Home Assistant
   records or a Meross MAC prefix, and other devices are skipped. To override that for one
   device, set `"meross_lan": true` (force) or `false` (skip) on it in the vault.

Linking tidies the device so it is easy to tell from the HomeKit one:

- Its name is the label's device part plus "(Meross LAN)", it goes in the label's area
  (the area is created if missing), and its entry is titled `Meross LAN: <device>`.
- Its entities are renamed `meross_<device>...` (for example
  `switch.meross_office_lights`), so they cannot clash with the HomeKit entities or with
  a second device of the same model.
- Every entity gets the Home Assistant label "Meross LAN" (change it with `meross_label`
  in `vault.json`, or set it to an empty string for none). Use it to filter the entity
  list, or to build a dashboard card for the devices a family member controls.
- Everything is hidden except the firmware entity (the update entity, or the Update
  button), which is made visible. Hidden entities are not disabled, so a hidden signal-strength sensor still works and can be shown again.

To update a cloud-bound device: when Home Assistant shows an update (Settings, Updates),
install it from there. For a HomeKit-only device, whether the Update button installs
anything is being tested. The **device downloads the file itself**, so it needs outbound access to Meross's
file server for the length of the update. The download is plain HTTP with an MD5
checksum, which is Meross's design, so only allow it in a window you choose. Do not cut
the device's power until it finishes.

Not yet confirmed in the field: an actual install, by button or by update entity. Try
your first update on a device you can afford to reset. If it resets, the provisioner
recovers it like any other reset.

### Apple Home (fallback)

The Meross app finds HomeKit devices through your Apple Home, not by scanning the network.
If you would rather use the app: pause the service (`touch /etc/homekit-provisioner/PAUSE`),
reset the device, add it in Apple Home, update it in the Meross app with your phone on the
same Wi-Fi, remove it from Apple Home, reset it again and remove the pause. The service
then recovers it as usual. It is more steps and Meross LAN avoids all of them.

## Troubleshooting

- **`authentication_error` when pairing:** the setup code in the vault is wrong (a
  mistyped or swapped digit). Run `hk-provision add 00aa` again with the right code and
  the same label; the service retries by itself.
- **A reset device is never noticed:** the hotspot may have a name the service does not
  look for, or be out of the radio's range. Scan for it (see the `hotspots` note above),
  and add its name to `hotspots` if needed. Some devices leave setup mode after a few
  minutes, so reset again just before watching the log.
- **`the device never acknowledged the Wi-Fi settings`:** pause the service and run
  `hotspot-probe` on it; paste what it prints into an issue.
- **A Meross LAN entry made before the reset stops working** (`Invalid key`, MQTT rate
  limit errors): the old entry still signs with the key the device had before it was
  reset. In Home Assistant, open the entry's Configure, clear the device key and set the
  protocol to HTTP. If the key cannot be cleared, delete the entry and run
  `hk-provision sync` to add it again (rename its entities afterwards if they were renamed
  by hand).
- **Meross LAN shows a newer-firmware device as unavailable** while HomeKit control works:
  some 7.x firmware does not answer Meross LAN's local requests. That is a Meross LAN
  limitation; control through HomeKit and Apple Home is not affected.

## Update

```
/opt/homelab/homekit/update.sh --check   # see what is new, change nothing
/opt/homelab/homekit/update.sh           # show it, ask, apply, restart the service
```

It shows the new commits first, applies fast-forward only, runs the self-test, and puts
the old version back if the test fails.

## Not done by this tool

- Adding a new accessory to the HA HomeKit Bridge's entity list, and choosing its
  room in Apple Home. Both are one-time steps per device.
- Other device families. Only the hotspot names in `hotspots` are recognised.

## License

AGPL-3.0-or-later, see the `LICENSE` file at the top of the repository.
