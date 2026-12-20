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
git clone --filter=blob:none --no-checkout https://github.com/joshua-d-miller/homelab /opt/homelab
cd /opt/homelab
git sparse-checkout set dns
git checkout main
dns/update.sh
```

The first run creates `/etc/dns-sync/config.ini` and `names.ini` from the examples and stops. Edit them, then run `dns/update.sh` again. The second run links the script into `/usr/local/bin`, installs the systemd units and starts the timers. Before the second run you can check things:

```
dns/dns-sync.py --selftest      # checks the name parsing, needs no config
dns/dns-sync.py --dry-run       # shows what would change, touches nothing
```

Cloning the repo does not install anything by itself: systemd only reads units from `/etc/systemd/system`, and nothing is on your `PATH` until `update.sh` (or you) puts it there.

## Update

```
/opt/homelab/dns/update.sh
```

It fetches, shows the new commits and the files that changed in `dns/`, and asks before applying them. It then runs the self-test on the new code and puts the old version back if the test fails, so a bad update never stays live. `--check` only shows what is waiting, and `--yes` skips the question. Your `config.ini` and `names.ini` are never touched once they exist.

Updates are manual on purpose: this runs as root and holds your API keys, so you should read a change before it goes live.

### Omada (optional)

In the controller, create an Open API app in **Client Credentials** mode, put its values in the `[omada]` section, and run:

```
dns-sync.py --omada --dry-run
dns/update.sh                   # starts omada-names.timer now that [omada] is filled in
```

Then make the script check the controller's certificate (see Security below), because the client secret is sent to it.

Omada may forget a client's name when the client disconnects, so the script checks every run and puts back any name that is missing or different. It only renames clients the controller lists at that moment. It never clears a name.

## Options

| Flag | Does |
|---|---|
| `--dry-run` | Print what would change, change nothing. |
| `--full` | Re-push every DNS record. Use after restoring your BIND zones. |
| `--omada` | Sync client names to Omada instead of DNS. |
| `--selftest` | Check the name parsing. |

## Security

- `config.ini` holds API keys. The script refuses to run unless it is owned by the user running it and `chmod 600`. Keep it out of git too (the repo's `.gitignore` already skips it).
- Give the OPNsense API user the least access that works.
- The Omada Open API app needs a role that can edit clients. An Administrator role can also change other settings, so treat its secret like a password.
- The Omada client secret is sent to the controller on every run, so check you are talking to the real one. A self-signed controller is best pinned to its own certificate:

  ```
  openssl s_client -connect omada.example.com:8043 </dev/null 2>/dev/null | openssl x509 > /etc/dns-sync/omada-cert.pem
  chmod 600 /etc/dns-sync/omada-cert.pem
  ```

  then set `ca_file = /etc/dns-sync/omada-cert.pem` in `[omada]`. Run that `openssl` command from a machine you trust, on a network you trust. If the controller later makes a new certificate, the script stops with a certificate error until you fetch it again. A controller with a real certificate can use `verify_tls = yes` instead. With neither setting, nothing is checked.
- DNS lease addresses are checked to be plain IPv4 addresses before they go into a BIND update, so a strange lease can't add commands to it.
- The systemd units are sandboxed: read-only system, no new privileges, no home folders, and the Omada job can't write anywhere. After installing, `systemd-analyze security dns-sync.service` shows the result.

## Limits

- IPv4 only, and A records only (no PTR records).
- The script talks to BIND at `127.0.0.1`, so it has to run on the BIND host.
- Used with OPNsense 26.x, BIND 9 on Debian and Omada Controller 6.4. Other versions may differ.
- The Omada calls follow the Open API as documented on the controller itself.

## Licence

AGPL-3.0-or-later. See the `LICENSE` file at the top of this repository.
