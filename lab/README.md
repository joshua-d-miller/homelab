# lab

One page to see and run a homelab, with the settings behind it kept as code.

- **Home** follows your network from the internet to the house, so the first red stop is where to look. It links to every app and shows whether each one answers. Under **Needs you** are the updates, low ink, silent devices and your next step, each with its button. What is fine takes one line that opens.
- **Jobs** make the common changes: publish a website, add an IoT device, unblock a site, update a container. Each shows what it will do, waits for you, checks the result, and stops at the first problem. Most can undo what they did.
- **Containers** are built from code in one job, with Debian updated and Docker set up. A link opens any container's shell in Proxmox.
- **Network** draws a map of what is plugged into what, and shows your DNS names and Wi-Fi as they are now. It lists the firewall rules in plain words, and can add, change, move and delete them. The same goes for Tailscale's access rules.
- **Dashboards** edits Home Assistant dashboards card by card or as YAML, suggests what is missing, and publishes when you are ready.
- **Roadmap** holds your plans, and **Guides** your own how-to steps. A step ticks itself when the page sees it is done, if it is written like `Delete VM 203`, `Remove OISD Big`, `Move the remaining sites`, `Delete the old certificates` or `Set "homepage" to false`.
- **Every night** it checks that nothing important changed, such as "Guest is isolated" or "Nothing is open to the internet", and can alert your phone.
- **Every ten minutes** it looks for old backups, full or failing disks, stopped servers, websites that don't answer and access points that are down. A problem that is still there the next time goes to your phone too. Turn that on at the end of **Jobs**, on each device that should hear about it. On an iPhone or iPad, first add the page to the Home Screen and open it from there. Alerts travel through Apple, Google, Mozilla or Microsoft, encrypted, so they arrive anywhere. Nothing can arrive while your internet or the page itself is down.

It is also a small, real example of infrastructure as code. See [Learn from it](#learn-from-it).

## Is it for you?

It was built for one house and cleaned up for sharing. It fits best if you run the same things:

| Needed | Used for |
|---|---|
| Proxmox VE | Runs the page in its own small container, and builds containers from code |
| OPNsense with Unbound, Kea DHCP and FreeRADIUS | DNS names, blocklists, reservations, VLAN assignment, firewall checks |
| Omada controller 6.4 | Wi-Fi networks, access points, switches and the network map |
| Nginx Proxy Manager, installed in a container | Websites and certificates |
| Home Assistant | House status and updates |

Proxmox and OPNsense are required. The rest are [modules](#modules): turn off what you don't have, and its sections, jobs and checks disappear. Three parts are more specific:

- Device names go through [`dns/`](../dns/), and the Meross jobs through [`homekit/`](../homekit/), both in this repo.
- Published sites also get a tile in [Homepage](https://gethomepage.dev), if you turn that module on.
- The container numbers for those are at the top of `remote/lab-remote`, and the backup's are in `bootstrap/infra-backup.sh`. Change them to yours.

## Keep your copy private

This folder has no secrets and only made-up addresses. **Your copy will have real ones.** Once installed, the page keeps its own private git repo at `/opt/homelab-private` inside its container, with your addresses, firewall rules and device names. Don't push that one to a public place.

Logins are never in git. They are typed into hidden prompts and saved in a file that only root and the page can read.

## Install

Snapshot OPNsense first, and your Homepage container if you use that module.

### 1. Make the logins

Save each in your password manager. Press Enter at a prompt to skip one for now.

| Login | Where | What it needs |
|---|---|---|
| OPNsense, view | System → Access → Users: `lab-view` | Only *Diagnostics: Configuration History* and *Deny config write*. Create an API key |
| OPNsense, jobs | The same: `lab-jobs` | Only *Services: Unbound*, *Services: FreeRADIUS*, *Services: DHCP: Kea(v4)*, *Firewall: Rules [new]* (just *Firewall: Rules* from 26.7 on), *Firewall: Alias: Edit*, *Firewall: NAT: Destination NAT*, *Firewall: NAT: Source NAT*, *Interfaces: VLAN*, *Diagnostics: PF Table IP addresses* and *System: Firmware* (only for updating OPNsense from the page; OPNsense counts it as close to full control, so leave it out if you would rather not). Create an API key |
| Omada | Global view → Settings → Platform Integration → Open API | A new app in client mode with the **Viewer** role |
| Omada, jobs, optional | The same place | A second app in client mode with the **Admin** role, for this site only. Without it the page can look but not change |
| Nginx Proxy Manager | Users → Add User: `lab` | Not an administrator. Item visibility *All*, Proxy Hosts *Manage*, Access Lists *View*, SSL Certificates *View*, the rest *Hidden* |
| Home Assistant | Your profile → Security | A long-lived access token. Jobs like restart need an administrator |
| Kellex, optional | Kellex → Settings → Sign-in → Keys for other programs | One that can **Manage**. Shows Minecraft worlds and players, starts and stops worlds, and lets players in |
| Crafty, module `crafty` | Crafty → your user → API Keys | Shows Minecraft versions and players, as long as there is no Kellex key |
| Tailscale, optional | Settings → OAuth clients | A new client with only *Policy File: Write* |
| State passphrase | You make it up | 16 characters or more. **Without it a backup can't be restored** |
| The page | You make it up | 12 characters or more |

The two Proxmox logins are made for you.

The view logins can still read sensitive things: the OPNsense config holds password hashes, and Omada's Viewer role can read Wi-Fi passwords. The page reads those in memory, keeps only the fields listed in `app/collect.py`, and never saves the rest.

### 2. Put in your settings

On the Proxmox host, as root:

```sh
git clone --depth 1 --filter=blob:none --sparse https://github.com/joshua-d-miller/homelab.git
cd homelab && git sparse-checkout set lab && cd lab
cp config/settings.example.json config/settings.json
nano config/settings.json
```

Change every address and name to yours. The ones that matter most:

| Setting | What it is |
|---|---|
| `title`, `modules` | What the page is called, and which parts you use. See [Modules](#modules) |
| `domain`, `urls` | Your domain, and where each system opens |
| `page.host`, `page.allow_from` | The page's own name, and the address of Nginx Proxy Manager. Nothing else may connect |
| `npm` | Its address, and the access list that new sites get |
| `vlans`, `wifi`, `aliases` | Your VLAN numbers, Wi-Fi names and OPNsense alias names. The checks use them |
| `health` | Container number → address and port that should answer after an update |
| `skip_checks` | Checks that don't fit your network, such as `["minecraft", "tvs"]`. The names are in `RULES` in `app/rules.py`, and at the end of `app/watch.py` |

### 3. Run the installer

```sh
ADDRESS=10.0.10.21/24 GATEWAY=10.0.10.1 bootstrap/install.sh
```

It creates a Debian 13 container, installs everything, makes the Proxmox logins, adds one locked-down SSH key to the host, sets up a nightly backup and asks for your logins. If container 106 is taken, add `CTID=` with a free number and change `own_id` in the settings to match. After that, the page updates itself: see [Updates](#updates).

### 4. First run

```sh
pct enter 106
lab check                  # only reads. Look at anything that isn't PASS
lab import-blocklists      # brings your blocklists into the code; changes nothing in OPNsense
```

Create a wildcard certificate for your domain once in Nginx Proxy Manager, through DNS. Then publish the page. This is the first thing that changes anything, and it can be undone:

```sh
lab job publish-site name=lab title=Lab scheme=http host=10.0.10.21 port=8080
```

Open it, sign in, and run **Jobs → Set up this page** to name it and turn on the [modules](#modules) you use. **Describe your network** adds your provider and modem to the map.

Then, if you want to change firewall rules and lists (aliases) from the page, run **Jobs → Copy the firewall into the code** once. It changes nothing in OPNsense.

Firewall and Tailscale changes have extra protection. They are refused when they would break one of the checks or let the internet in. After applying, the page asks if everything still works. Without a yes within two minutes the change goes back by itself. That only works while the container keeps running, so keep a second way into your firewall.

## Learn from it

Terraform and OpenTofu work the same way at home as they do at work, whether the thing being managed is a cloud, a firewall or an MDM. These exercises are safe on a real network, in this order.

| Idea | Try it |
|---|---|
| **Desired state.** The code says how things should be, not the steps to get there | Read `opnsense/main.tf` beside `opnsense/sites.json`. One block covers every site in the list |
| **Plan, then apply.** See the change before it happens | `lab opnsense plan`. It should say "No changes" |
| **Import.** Take over something that already exists | Read the `import` block in `opnsense/main.tf`, then run `lab import-blocklists` and plan again. Your settings came in, and nothing changed |
| **Generated code.** OpenTofu can write the code for what exists | Run **Copy settings into the code** and read `opnsense/settings.tf`. Press **Edit** on it under Code, change a description and read the preview |
| **State.** What the tool believes it made | `lab opnsense state list`. The file is encrypted, and never in git |
| **Drift.** Someone changed it by hand | Edit the description of a published site's DNS override in OPNsense. Run `lab check` and see it fail, then `lab job match-all` to put it back |
| **Guard rails.** Some things should never be deleted by accident | Find `prevent_destroy`. Remove a policy from `blocklists.json`, plan, read the refusal, then put it back |
| **Modules.** One recipe, many copies | Read `proxmox/container/`, then build a container with **Create a container**. It picks a free address, installs updates and, if you like, Docker |
| **Least access.** A login that can't do more than its job | The build login can only touch the Proxmox pool `terraform`. See `bootstrap/install.sh` |

Not everything belongs in Terraform. Restarting Home Assistant is an action, not a state, so it's a job in `app/jobs.py`. Which cable or VLAN each network of OPNsense uses stays in its console, because one mistake there can lock you out of the page that would fix it.

## Modules

OPNsense and Proxmox are always on. Turn on the rest as you need it, with **Settings** at the end of the page, which opens the job **Set up this page**, or under `"modules"` in the settings. The same job changes the page's name.

| Module | What it needs | What it adds |
|---|---|---|
| `omada` | TP-Link Omada | Wi-Fi section, load, network map, Wi-Fi and switch jobs and checks |
| `npm` | Nginx Proxy Manager | Apps on Home, website jobs, the certificate check |
| `home_assistant` | Home Assistant | House, printer, the Dashboards tab, its jobs and checks, alerts through its app |
| `devices` | [dns-sync](../dns) on a DNS container | Adding, naming and renaming devices |
| `tailscale` | Tailscale | The access rules, their jobs and check |
| `minecraft` | Your own Minecraft servers | Worlds on Home, the check that keeps them behind the proxy |
| `kellex` | [Kellex Server Manager](https://github.com/Kellex01/kellex-minecraft-manager) and `minecraft` | Start and stop worlds, let players in, update Kellex. Pick it under Minecraft in Settings |
| `crafty` | [Crafty](https://craftycontrol.com) and `minecraft` | Versions and players of your worlds. Instead of Kellex |
| `homepage` | [Homepage](https://gethomepage.dev) in a container | A tile there for each website you publish |
| `speed` | Nothing | An internet speed test every night |

A module that is off is never contacted, and `lab setup` doesn't ask for its login. After you turn one on, run `lab setup` in the container.

## Who may sign in

The password from `lab setup` always works and may do everything. Under **Settings → People**, at the end of the page, you give others a login of their own:

| | Manager | Family |
|---|---|---|
| Sees | Everything | Whether the internet, Wi-Fi and websites work, the lights that are on, the printer's ink and Minecraft |
| Does | Every job | Turns lights off, starts and stops a Minecraft world, unblocks a website for an hour |

The server decides this, not the page: a family login gets a smaller page, and everything that is not in the list in `app/people.py` is refused. **Recent jobs** says who ran what. When you change someone's password or remove them, they are signed out at once. They can also change it themselves, with **Change password** at the end of the page. Five wrong passwords for one name stop that name for five minutes.

Only a hash of each password is kept, in `people.json` next to the state of OpenTofu, outside git. The nightly backup has it, encrypted with the state passphrase.

## Make it yours

These go in `config/settings.json` inside the container:

| Setting | What it does |
|---|---|
| `"apps": {"photos": ["Photos", "Family pictures"]}` | Names and describes a website on Home. A third value picks its icon from `app/static/icons.svg`, such as `"image"` |
| `"dashboard": {"show": ["sensor.x"], "hide": ["cover.y"]}` | Adds a Home Assistant entity to House, or leaves one out. Entities hidden in Home Assistant are left out already |
| `"dashboard": {"hide_integrations": ["meross_lan"]}` | Leaves out everything from a Home Assistant integration. Meross LAN is left out unless you set this to `[]`, because it repeats what HomeKit provides |
| `"network": {"extra": [{"name": "Garage switch", "under": "Main switch", "note": "unmanaged"}]}` | Adds something to the map that no system reports |
| `"backup_folders": {"HomeAssistant": "Home Assistant copy"}` | Folders under `/srv/syncthing` in the Syncthing container to show under Backups |
| `"hidden_apps": ["old-site"]` | Leaves a website off Home. It keeps working |
| `"crafty": "https://crafty.example.net"` | Where Crafty is, if you use it for Minecraft |
| `"kellex": {"url": "https://mc.example.net"}` | Where Kellex is, if not at `kellex.` in your domain |
| `notify`, inside `home_assistant`: `"mobile_app_my_phone"` | Sends alerts through Home Assistant's app too. The job **Alerts through Home Assistant** sets it |

- **Your notes** go in `guides.json` and `app/template/as-built.html`. Updates leave both alone.
- **Something only you need**, such as jobs for a program of your own, goes in a folder `local/`. `app/addons.py` says what a file there can add. Its own pictures go in `local/icons.svg`. `ICONS` there picks the picture of a container, by number or name; without it, the name decides (`app/logos.py`). Updates never touch it.
- **A new check** is a short function in `app/rules.py`.
- **A new job** is a function in `app/jobs.py` that returns what it will do, its steps, and how to undo each one.

## How your files are stored

The page runs from a git repository on your own server, in `/opt/homelab-private` in its container. It was never on GitHub, and nothing in the page sends it there. The nightly backup keeps it with its whole history. It holds two kinds of files:

| | Public | Local |
|---|---|---|
| What | The code: `app/`, `bootstrap/`, `remote/`, `rebuild/`, `tests/`, and every `.tf` file except `settings.tf` | What describes your home, and your own additions |
| Which files | Everything that isn't local | The folder `local/`, and what `bootstrap/local.txt` lists: your settings, the `.json` lists OpenTofu reads, `settings.tf`, the Tailscale policy, dashboards, what Home Assistant has, the roadmap, guides and recorded facts |
| Comes from | This repository on GitHub | You, and the jobs on the page |
| An update | Replaces it | Never touches it |

Logins are in neither. They are in `/etc/lab/secrets.json`, outside git and outside the backup. The state of OpenTofu is encrypted and outside git too.

The **Code** tab shows the OpenTofu files, each marked Public or Local. **Edit** on a local one makes it ready to type in, and checks the text while you type: JSON, YAML and OpenTofu. It also fills in what it knows, such as your networks, lists and Home Assistant devices: arrows pick, Enter or Tab fills in, Ctrl+Space opens the list. **Add an entry** puts in a whole new one. The preview shows what it does to the real system, and nothing is saved before you press Apply. `settings.tf` may only hold plain settings, so nobody can use it to read a login or run a program.

If you change a public file by hand, the next update shows your change and replaces it. To keep something of your own, put it in `local/`.

## Where things are

| Folder | Holds |
|---|---|
| `opnsense/`, `proxmox/`, `tailscale/` | OpenTofu code, and the `.json` lists it reads |
| `rebuild/` | Recipes to make a container again from nothing. `dns.sh` is the example. `opnsense.py` rebuilds the firewall VM; put your own VM's number, address, bridges and MAC addresses in `opnsense.json`. `homeassistant.py` rebuilds the Home Assistant VM; the page writes its `homeassistant.json` |
| `app/` | The page (Python standard library and PyYAML, no framework), the jobs and the checks |
| `config/` | Your settings |
| `homeassistant/` | Automations, scripts, scenes, HomeKit bridges and Meross names, once you copy them. `config/` has the files you wrote yourself: `configuration.yaml`, `packages/` and Python scripts |
| `dashboards/`, `roadmap.json`, `guides.json` | What the tabs with those names show |
| `remote/lab-remote` | The only commands the page may run on the Proxmox host |
| `bootstrap/` | Installer, updater and backup. `local.txt` lists the files an update leaves alone |
| `local/` | Your own additions. Not in the public code |
| `tests/` | `python3 -m unittest discover tests` needs only Python and PyYAML |

## Backup and restore

Every night at 1:30, or with the job **Back up now**, the Proxmox host copies the private repo, its history and the encrypted state to a folder in your Syncthing container, set in `bootstrap/infra-backup.sh`. The page's logins are in it too, encrypted with the state passphrase, so choose a long one.

**A second copy, somewhere else.** That folder is on the same server, so it is no backup by itself. Install [Backrest](https://github.com/garethgeorge/backrest) in the same container and let it back up `/srv/syncthing` every night after 1:30. It uses Restic, which encrypts everything before it leaves, and can write to OneDrive, Google Drive, Dropbox and dozens of others through rclone, to S3, Backblaze B2 or SFTP, or to a USB disk or NAS at home. Add as many places as you like: one offsite and one at home is a good start.

The page asks each of those places for its newest backup every six hours, shows them under **Backups**, and alerts you when one has nothing new for two days. It also looks whether its own code is in there. It only reads, and has no login for Backrest, because that could delete your backups. Without Backrest, put `"offsite": false` in the settings.

Keep three things outside your home, in a password manager for example: Restic's password, the login of your cloud, and the state passphrase. Without the first, nobody can open the backup, including you.

The same script keeps the data of each container that has a recipe in `rebuild/`, encrypted with the state passphrase. **Rebuild from git** follows the recipe and puts the data back. While the real container exists it works on a copy, checks it, lists what the copy lacks, and deletes it. When the real one is gone, it builds that. There are recipes for [dns-sync](../dns) with BIND, Nginx Proxy Manager, Omada, Tailscale, Syncthing with Backrest and Samba, [hk-provision](../homekit), [Family Chalk Planner](https://github.com/joshua-d-miller/family-chalk-planner), the wall calendar, and [Kellex Server Manager](https://github.com/Kellex01/kellex-minecraft-manager) for Minecraft. The proxy and Omada use the installers of community-scripts.org, the calendar and Kellex their own. Kellex has no need for a backup: without one, **Rebuild from git** makes a new, empty one at the number and address in `rebuild/recipes.json`.

`rebuild/recipes.json` holds the number, address and size of your own containers. The nightly backup fills it by itself: it adds every container that has a recipe and the same name, and never changes one that is in there. The names are `dns`, `nginxproxymanager`, `omada`, `chalkboard`, `homekit-provisioner`, `kellex`, `syncthing` and `tailscale`. A container that gets its address from the router needs a reservation in OPNsense, or it is left out: **Keep a container's address** makes one outside the DHCP range, with a DNS name. One that you made by hand stays, and gets the name. **Copy settings into the code** takes the ones made by hand into the code. The list under **Network → Addressing** shows every address, who has it, and whether Proxmox sets it, the router reserves it or it can change. A rebuilt one has that address as its own.

**Home Assistant is a VM, and is built from its own image.** Give the page the key from Home Assistant's backup emergency kit with `lab setup`, and copy the containers into the code. From then on every nightly backup also takes the newest file from Syncthing's `HomeAssistant` folder, and the settings of its network cards, which Home Assistant leaves out of its backups. **Rebuild from git** makes an empty copy, gives it the backup and checks that your key opens it. It never loads the backup there, because two of them would switch the same lights. When the real VM is gone, it builds that one, loads the backup, and puts the network settings back. Whole copies of it that are older than two weeks are deleted then.

**The HomeKit helper gets the server's Wi-Fi radio back.** Proxmox hands it over each time the container starts, with a script that a new server gets too. Without a radio the container still comes back, and says so.

**Omada comes back as the same controller.** Its live database is saved every night from a snapshot. A rebuilt one has the same identity and the same address, and never runs without its data. The test copy gets no network, so your switches never see two.

**The wall calendar comes back in the version it ran**, with its people and paired screens. Its test copy gets no network either, so it can't write in the family's calendar. Code you changed and did not push to GitHub is not in the backup.

**Tailscale comes back as the same device**, with its routes, so nobody has to sign in or approve anything. If its key ran out in the meantime, the job says so.

**Syncthing comes back as the same device** too, with the settings, schedules and logins of Backrest, Restic and Samba. Its folders are too big for this backup, so they come from the offsite one. A full restore does that by itself. After **Rebuild from git** the page shows the command.

**What else is in it.** The whole settings of OPNsense, the network, storage, backup jobs and guests of each Proxmox host, Tailscale, and Syncthing with Backrest. A container you don't have is left out. If a part fails, Home shows it under **Backups** and you get an alert. So does **Data for rebuilds** there: it watches the saved data of every container that has a recipe, and names the ones that are older than two days.

To open one of them, unpack `infra-backup.tgz` and use the state passphrase:

```sh
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -in data/tailscale.tgz.enc | tar -xz -C somewhere-empty
```

Put back from the hosts' part only what you need: names, disks and network cards differ on a new machine.

The proxy's recipe runs the installer from community-scripts.org, so it needs the internet and takes the newest version. Its logs are not backed up. The copy has the real sites and certificates, but no certbot, so it can't renew or revoke anything.

**Whole containers and VMs.** Once a week the same script also copies everything that runs and has no recipe, complete, to `images/` in that folder, so Restic takes it offsite too. That includes the Home Assistant VM. The copies are not encrypted there, so the script tells Syncthing never to share that folder. Each needs as much room in the Syncthing container as it uses.

### Rebuild everything on a new server

The server is dead, so there is no network and no internet. You need the new server with two network ports, a monitor, a keyboard, your USB stick and the state passphrase.

**Before that day, make the stick.** Use one of 32 GB or more; its content is erased. Plug it into the Proxmox host and run the job **Build the emergency stick**, or `infra-stick make /dev/sdX` in Proxmox's shell. It gets Proxmox's newest installer and, next to it, the whole backup folder, encrypted with the state passphrase. A stick that stays plugged in is refreshed every night.

Set the server's own disk as the first one to start from in its firmware. If it starts from the stick after a power cut instead, it waits in a menu and erases nothing, but your house has no network until you take the stick out.

With two Proxmox hosts and one of them still working, the same stick and the same steps bring back only the other one. See [below](#when-one-of-the-two-dies).

**On that day:**

1. Leave only the disk in the new server that Proxmox may erase. Plug in the switch, and not the modem yet.
2. Start it from the stick and press Enter at **Install Proxmox VE (Automated)**. It installs by itself and restarts. For a disk that is not NVMe or SATA, pick **Graphical** and answer the questions.
3. Log in on the server itself as `root` with the password `restore-me`, and type:

   ```sh
   restore
   ```

It asks for the state passphrase. Then it asks for the switch's cable alone, looks whether any of your Proxmox hosts still answers, and asks for the modem's cable. It notices the cables by itself, and so knows which port is which. It also puts back root's own password, the host's address and its networks, and the rest goes by itself. If a part fails, it says why. Fix that and type `restore` again. After a graphical install, type `mount LABEL=LAB /mnt && /mnt/go` instead.

Without the stick, get `InfraBackup` out of the offsite backup, make both networks in Proxmox by hand, and run this in that folder:

```sh
tar -xzf infra-backup.tgz
rebuild/everything.sh
```

Without the stick it also asks for your logins where it can't read them, and before it repairs anything.

Both ways bring back, in this order:

1. OPNsense from its last settings, with the image in the same folder, because without it there is no internet.
2. The containers and VMs that were copied whole.
3. The page, at the address it had, with its logins.
4. Syncthing, and then everything else in the code, with `lab job match-all`: it builds the containers with a recipe, puts last night's data back and repairs what differs. It runs twice, because only then does the proxy work again and can it reach every system.
5. Syncthing's own folders, straight from the offsite backup.

If something fails, fix that and run it again: what is there already is left alone. It ends with `lab check`, or with a list of what did not come back. What was copied whole is up to a week old.

The page has no name until Nginx Proxy Manager is back, so use `pct exec <infra ID> -- lab job match-all` until then. `infra` needs neither: while Proxmox doesn't answer by its name, `infra` goes straight to `proxmox_host` in `config/settings.json`, port 8006, and checks its certificate. The installer picks the address that certificate is good for: the IP, or another name in it, tied to the IP in infra's `/etc/hosts`. After you change Proxmox's certificate, run the installer again. Once the name works again, it uses that. The new host can have any name: the containers built from code follow it. If the new host has another IP, change `proxmox_host` and the name first.

## Settings as code

The code holds what you want, the backups hold what can't be written down. These jobs keep them together:

- **Changed by hand.** The nightly check names everything in OPNsense and Proxmox that is not as the code says, and what is new there. **Keep it** copies that one change into the code. **Put it back** undoes it in the real system. The Wi-Fi, Firewall and Tailscale pages ask the same for theirs.
- **Copy settings into the code** lets OpenTofu write `settings.tf` from what a system has now. From OPNsense: VLANs, DHCP ranges, DNS settings, names and forwards, outbound NAT and port forwards. From Proxmox: backup jobs and storage. It only goes in if OpenTofu then sees nothing to change. From Home Assistant it copies the automations, scripts and scenes made in its editor, what each HomeKit bridge shows in Apple Home, and the names of the Meross devices, into `homeassistant/`. It also takes `configuration.yaml`, your packages and Python scripts as they are, but never `secrets.yaml`, nor a file with a login written in it. Putting files back restarts Home Assistant, and if it does not accept them, the old ones return at once. What it can't write down exactly is left out, and the job says why.
- **Copy settings into the code** with **Containers** writes down the number, address and size of each container that a recipe can build. The nightly backup does this by itself too.
- **Copy Omada into the code** does the same for the Wi-Fi networks, the access points and switches, and what each switch port does. It also writes down everything else Omada shows about access points and switches: which networks ask RADIUS and which server, radios, port profiles, networks, rules, filters and schedules. Passwords and the RADIUS secret are left out. The check says when one of those is different, but only Omada itself can change them. To get all of it back at once, passwords included, **Rebuild from git** puts Omada's nightly backup back.
- **Check everything against the code** finds what is missing or different in OPNsense, Proxmox, Tailscale, Home Assistant and Omada, shows it, and puts it back. Run it after a restore, or when the nightly check says something differs.

To change one of these settings, change it in its own console and copy again, or edit `settings.tf` and run the check. The page never deletes anything that is in `settings.tf`. Delete it in its console, then copy again. Whatever is only in Home Assistant or Omada is left alone too. How many backups a backup job keeps can only be changed in Proxmox, because that right would also let the page delete backups.

Three things can't be code: HomeKit setup codes and pairings, Wi-Fi passwords, and add-ons and integrations of Home Assistant. Those come back from the backups.

## A second Proxmox host

The page can show and run several hosts, if they are one Proxmox **cluster**. The one at `proxmox_host` is the main one. With a second host, Home shows both, **Create a container** asks which one or takes the one with the most free memory, and updates, alerts, backups and rebuilds reach containers on either. A container you move in Proxmox stays known to the code.

**What goes where.** Keep on the main host what the house needs to work, and what tells you when the other host is down:

| Host | Guests |
|---|---|
| Main | OPNsense (the modem's cable is there), Home Assistant, this page, Tailscale |
| Second | Everything else |

To send new containers to the second host, put its name in `config/settings.json` as `"proxmox": {"node": "its-name"}`. The form still lets you pick another.

**Before you join them:**

- The new host must have no guests yet, and its name and address must be final. Install the same version as the main one.
- Give it a `vmbr0` with the port to the house switch and **VLAN aware** ticked, and the storages `local` and `local-lvm`.
- Create the cluster on the main host (**Datacenter → Cluster → Create Cluster**), then use **Join Cluster** on the new one.
- Download the Debian 13 template on the new host too.

**So the main host never waits for the other.** A cluster only starts guests while more than half of the votes are there. With one vote each, the main host would not start OPNsense after a power cut while the other is off. So give the main one two votes, in its shell:

```sh
cp /etc/pve/corosync.conf /root/corosync.conf.old
cp /etc/pve/corosync.conf /etc/pve/corosync.conf.new
nano /etc/pve/corosync.conf.new   # the main host: quorum_votes: 2. Also raise config_version by 1
mv /etc/pve/corosync.conf.new /etc/pve/corosync.conf
pvecm status                      # Total votes: 3, Quorum: 2
```

While the main host is off, guests on the other keep running, but it can't start any. If the main one is gone for good, run `pvecm expected 1` there first.

Nothing moves by itself, as long as you add no guests to Proxmox's own **HA**. Move them with **Migrate**. A container with snapshots on `local-lvm` has to lose those first.

After joining, run `infra-update` on the main host, then press **Check again** on Home.

### When one of the two dies

Do the same as for [one server](#rebuild-everything-on-a-new-server): start the new one from the stick and type `restore`. It finds the host that still works by itself. Then it:

1. asks for root's password on that host, and logs in there,
2. names what was on the dead one and what still works, and waits for a typed `yes`,
3. takes the dead one out of the cluster, and joins with its name, address and votes. What Proxmox knew about its containers and VMs is kept on the other host as `/root/<name>-settings.tgz`,
4. takes a newer backup from the Syncthing container, if that one still runs,
5. builds again what was on the dead one, OPNsense first. What still works is not built again. The page does compare all settings with the code at the end, and puts back what differs.

**If the dead one was only switched off, don't type `yes`. Switch it on instead.** Once it is replaced, it may never come back on your network, because there would be two with the same name and address. Erase its disk first.

If more than one is gone, each needs a server of its own. If both are gone, one server gets everything.

## Updates

**Home → Versions and updates** shows what everything runs and what is waiting, as of last night or when you press "Look now".

| What | How it is updated |
|---|---|
| This page | From this repository, see below |
| OPNsense | Through its own API, with a snapshot of the VM. If the update fails or the internet doesn't come back, it goes back to the snapshot by itself. New major versions are left to you |
| Home Assistant | Through its own API, with its own backup and a snapshot of the VM. If it doesn't come back with its HomeKit bridges, **Undo** goes back to the snapshot |
| Containers | Debian's packages, plus the app when it came from community-scripts.org (Omada, NPM, Homepage), with a snapshot |
| Proxmox | Its own packages, without a restart. There is no undo |

**The page itself** gets its code from the branch `main` of this repository. The top of **Home** says when a new version is out. **Update this page** shows what is new and every changed line, starts a copy of the new version to see that it works, and only then switches. **Go back to the version before** undoes it. Your settings, lists, guides and `local/` stay, and every version is kept in the page's own git history.

The page can't change what runs as root: the helper on the Proxmox host, the backup, and the container's setup. When a version changes those, the same button asks the host to run `infra-update`. The host always installs the newest version of this repository, whatever the page says, and there is no undo. You can also run it yourself in the Proxmox shell.

That means whoever can write to the branch `main` can run code on your Proxmox host once you press the button. Protect that GitHub account with two-factor sign-in.

To follow your own fork, add `"code": {"repo": "https://github.com/you/homelab"}` to the settings. The page then refuses to start that kind of update. Run `CODE=you/homelab infra-update` on the host yourself.

An app in another container updates in its own way. To add one that brought an `update` command, add its container name to `APPS` in `app/updates.py`.

## If something goes wrong

- **The page doesn't load:** `pct enter 106`, then `journalctl -u lab -n 50`. It only answers through Nginx Proxy Manager.
- **A job stopped partway:** the page shows it until you undo it or mark it as dealt with. Nothing else runs until then.
- **A new site has the wrong certificate, or none:** Nginx Proxy Manager may have been updated without a restart, so its web server can't load new settings. `systemctl restart openresty` in its container fixes it. The certificate check looks for this.
- **The container is gone:** nothing else depends on it. Every system keeps working and has its own console.
- **Remove it all:** delete the container, the `lab-remote` line in `/root/.ssh/authorized_keys`, `/usr/local/sbin/lab-remote`, `/usr/local/sbin/infra-backup`, `/usr/local/sbin/infra-stick` and `/etc/cron.d/infra-backup`. Then delete the logins from step 1, the Proxmox users `labview` and `labbuild`, and the pool `terraform`.

## Licence

AGPL-3.0-or-later, like the rest of this repo. See [`LICENSE`](../LICENSE). The line icons are from [Lucide](https://lucide.dev) (ISC, `app/static/icons-LICENSE.txt`) and the logos from [Simple Icons](https://simpleicons.org) (CC0). Each logo is a trademark of its owner. Kellex's icon is from Kellex Server Manager (GPL-3.0).
