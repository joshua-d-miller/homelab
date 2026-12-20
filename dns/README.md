# dns-sync

Keeps three things using the same device names: your DNS, your Omada client list and your DHCP leases.

One small Python script (standard library only) does two jobs:

- **DNS.** Reads the DHCP leases from OPNsense (Kea) and publishes an A record in BIND for each device, using `nsupdate` with a TSIG key. A device that gets a new IP gets its record updated. A device that leaves gets its record removed.
- **Omada.** Copies the same names into the Omada controller as client names, so the list you look at when something has a weak signal shows the same names you use everywhere else.

## Where names come from

In this order, first match wins:

1. **`names.ini`**, a plain text file you edit. One device per line:
   ```
   02:00:00:00:00:01 = Basement | Office Lights
   ```
   Omada shows the text as typed. DNS gets `officelights.basement.<your zone>`, worked out from it (device first, then area, letters and digits only). Add `; some.dns.name` to a line to choose the DNS name yourself.
2. **The FreeRADIUS user list**, if you use the OPNsense FreeRADIUS plugin. The username is the MAC and the description is the name.
3. **The device's own hostname**, only in zones with `auto_names = yes`. Generic hostnames (see `[names] generic`) get the last four digits of the MAC added.

If two devices end up with the same name, the script skips both and says so. It never guesses.

## What you need

- OPNsense with Kea DHCPv4 and an API user that can read leases (and the FreeRADIUS user list, if you use it).
- BIND on the machine running the script, with a TSIG key allowed to update your zones, and `nsupdate` installed (`bind9-dnsutils` on Debian).
- Python 3.9 or newer.
- Optional, for Omada: a controller with the Open API enabled and an app in Client Credentials mode.

## Install

```
install -m 755 dns/dns-sync.py /usr/local/bin/dns-sync.py
install -d -m 700 /etc/dns-sync
install -m 600 dns/config.ini.example /etc/dns-sync/config.ini
install -m 644 dns/names.ini.example /etc/dns-sync/names.ini
cp dns/systemd/dns-sync.service dns/systemd/dns-sync.timer /etc/systemd/system/
```

Edit `/etc/dns-sync/config.ini` and `/etc/dns-sync/names.ini`, then:

```
dns-sync.py --selftest      # checks the name parsing, needs no config
dns-sync.py --dry-run       # shows what would change, touches nothing
systemctl daemon-reload
systemctl enable --now dns-sync.timer
```

### Omada (optional)

In the controller, create an Open API app in **Client Credentials** mode, put its values in the `[omada]` section, and run:

```
dns-sync.py --omada --dry-run
cp dns/systemd/omada-names.service dns/systemd/omada-names.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now omada-names.timer
```

Omada may forget a client's name when the client disconnects, so the script checks every run and puts back any name that is missing or different. It only renames clients the controller lists at that moment. It never clears a name.

## Options

| Flag | Does |
|---|---|
| `--dry-run` | Print what would change, change nothing. |
| `--full` | Re-push every DNS record. Use after restoring your BIND zones. |
| `--omada` | Sync client names to Omada instead of DNS. |
| `--selftest` | Check the name parsing. |

## Security

- `config.ini` holds API keys. Keep it `chmod 600` and out of git (the repo's `.gitignore` already skips it).
- Give the OPNsense API user the least access that works.
- The Omada Open API app needs a role that can edit clients. An Administrator role can also change other settings, so treat its secret like a password.
- `verify_tls = no` accepts a self-signed controller certificate without checking it. Set it to `yes` once the controller has a real certificate.

## Limits

- IPv4 only, and A records only (no PTR records).
- The script talks to BIND at `127.0.0.1`, so it has to run on the BIND host.
- Used with OPNsense 26.x, BIND 9 on Debian and Omada Controller 6.4. Other versions may differ.
- The Omada calls follow the Open API as documented on the controller itself.

## Licence

AGPL-3.0-or-later. See the `LICENSE` file at the top of this repository.
