# homekit

Brings a Meross HomeKit device back after a factory reset, with no manual steps.

A reset Meross device loses its Wi-Fi and its HomeKit pairing, and its pairing ID
changes, so Home Assistant sees a brand-new device. `hk-provision` watches for a
reset device's setup hotspot (`Meross_SW_xxxx`), gives it your IoT Wi-Fi, removes
the dead Home Assistant entry, pairs the device again with its setup code, and puts
the old entity IDs, name and area back. The HA HomeKit Bridge and Apple Home never
notice.

It also names a **new** device. Give it a label of the form `Area | Device` and it
sets the Home Assistant device name to `Device`, puts it in the HA area `Area`
(creating the area if it is missing), and gives its main entity the ID
`<type>.<area>_<device>`.

## What you need

- A host with a Wi-Fi radio that can hear the devices' setup hotspots. A container
  works if the radio is handed to it. The host must not be using the radio.
- A Home Assistant with the HomeKit Device integration, and a long-lived access token.
- Each device's HomeKit setup code (the 8 digits under the device's QR sticker).
- `python3`, `python3-aiohttp`, `iw`, `iproute2`, `git`.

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
  30 seconds each.
- **Pause it:** `touch /etc/homekit-provisioner/PAUSE`; remove the file to resume.

Only devices in the vault are touched, and a hotspot only counts if its MAC prefix is
Meross's and its last four digits match its name.
The prefixes it accepts are `prefixes` in the vault (see `vault.json.example`); leave it
out and the two Meross prefixes known today are used. Add one there if Meross ships
devices with a new prefix. Likewise `hotspots` lists the setup
hotspot names to look for (the name plus the last four hex digits of the MAC, default
`Meross_SW_`), so a model that names its hotspot differently can be added with a
config edit. The four digits must still match the hotspot's MAC, so a stranger's
hotspot is never touched. Other models may also use a different setup address or
Wi-Fi request than the `Meross_SW_` switches, so test one before trusting it.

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
- Other device families. Only `Meross_SW_xxxx` hotspots are recognised.

## License

AGPL-3.0-or-later, see the `LICENSE` file at the top of the repository.
