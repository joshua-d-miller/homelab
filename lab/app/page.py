# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   page.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-27
#
#   Purpose:   Builds the one page: the written as-built, with tables
#              generated from the facts on top of each section.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import datetime, html, ipaddress, json, re, urllib.parse

import containers, modules
from logos import logo

e = lambda v: html.escape(str(v if v not in (None, "") else "—"))
yes = (
    lambda v, good="on", bad="off": '<span class="pill '
    f'{"ok" if v else "dim"}">{good if v else bad}</span>'
)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | title | ###
### --------- ###
# The name of the page.
def title(settings):
    return settings.get("title") or "Homelab"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | short | ###
### --------- ###
# The name under the icon. Phones cut off longer ones.
def short(settings):
    name = title(settings)
    return name if len(name) <= 12 else "Homelab"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | phone | ###
### --------- ###
# The icon and name for a phone's Home Screen.
def phone(settings):
    return PHONE.replace("SHORT", e(short(settings)))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | manifest | ###
### ------------ ###
# What a phone needs to know to run the page as an app.
def manifest(settings):
    return json.dumps(
        {
            "name": title(settings),
            "short_name": short(settings),
            "start_url": "/",
            "display": "standalone",
            "icons": [{"src": "/icon.png", "sizes": "180x180", "type": "image/png"}],
        }
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | login | ###
### --------- ###
# The sign-in page. It asks for a name once someone has a login of their own.
def login(settings, people=()):
    return (
        LOGIN.replace("WHO", NAME if people else NO_NAME)
        .replace("PHONE", phone(settings))
        .replace("TITLE", e(title(settings)))
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | when | ###
### -------- ###
# A time as text.
def when(t):
    return datetime.datetime.fromtimestamp(t).strftime("%-d %b, %H:%M") if t else "never"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | table | ###
### --------- ###
# A table. The cells are HTML already, so whoever makes them escapes them.
def table(head, rows):
    if not rows:
        return '<p class="lead">None.</p>'
    return (
        '<div class="tbl"><table><thead><tr>'
        + "".join(f"<th>{h}</th>" for h in head)
        + "</tr></thead><tbody>"
        + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
        + "</tbody></table></div>"
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | picture | ###
### ----------- ###
# One icon or logo, from the page's own pictures or from yours.
def picture(name):
    folder, name = ("local", name[6:]) if name.startswith("local/") else ("static", name)
    return (
        f'<svg class="icon" aria-hidden="true"><use href="/{folder}/icons.svg#{e(name)}">'
        "</use></svg>"
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | mono | ###
### -------- ###
# Text in a monospaced font.
def mono(v):
    return f'<span class="mono">{e(v)}</span>'

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | shell | ###
### --------- ###
# Opens Proxmox's own console, which asks for a Proxmox login. This page
# never holds a shell itself.
def shell(g, s):
    kind = (
        {"console": "lxc", "xtermjs": 1} if g["kind"] == "LXC" else {"console": "kvm", "novnc": 1}
    )
    link = f"{s['urls']['proxmox']}/?" + urllib.parse.urlencode(
        {**kind, "vmid": g["id"], "vmname": g["name"] or "", "node": g["node"], "cmd": ""}
    )
    return (
        f'<a href="{e(link)}" target="_blank" rel="noopener" aria-label="Open '
        f'{e(g["name"])}">{"Shell" if g["kind"] == "LXC" else "Screen"}</a>'
        if g["running"]
        else "—"
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | guests | ###
### ---------- ###
# The containers and VMs.
def guests(f, s):
    return '<p>Shell and Screen open in Proxmox. Sign in there first, in this browser.</p>' + table(
        ("Open", "ID", "Name", "Type", "State", "Cores", "Memory", "Disk"),
        [
            (
                shell(g, s),
                mono(g["id"]),
                picture(logo(g["name"], g["id"])) + e(g["name"]),
                e(g["kind"]),
                yes(g["running"], "running", "stopped"),
                e(g["cores"]),
                f"{g['memory_mb']:,} MB",
                f"{g['disk_gb']} GB",
            )
            for g in f["guests"]
        ],
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | backups | ###
### ----------- ###
# The backup jobs, and what is in none of them.
def backups(f, s):
    left = [g for g in f["guests"] if g["id"] in f["not_backed_up"]]
    return (
        table(
            ("Job", "Schedule", "Storage", "State"),
            [
                (mono(j["id"]), e(j["schedule"]), e(j["storage"]), yes(j["enabled"]))
                for j in f["jobs"]
            ],
        )
        + "<p>"
        + (
            "Not in any job: " + e(", ".join(f"{g['id']} {g['name']}" for g in left))
            if left
            else "Every guest is in a job."
        )
        + "</p>"
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | unfolds | ###
### ----------- ###
# Names in a cell. More than three open with a press.
def unfolds(names):
    if len(names) < 4:
        return mono(", ".join(names)) if names else ""
    return (
        f"<details><summary>{len(names)} names</summary>"
        + "<br>".join(mono(n) for n in sorted(names))
        + "</details>"
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | reservations | ###
### ---------------- ###
# Who has which address, and what makes sure of it. Takes all facts.
def reservations(facts, s):
    net, rows = facts["opnsense"], []
    kept, named = {r["mac"]: r for r in net["reservations"]}, {}
    for h in net["dns_names"]:
        named.setdefault(h["address"], []).append(h["name"])
    behind = containers.through(facts)
    for g in (facts.get("proxmox") or {}).get("guests", []):
        now, mac = g.get("address"), g.get("mac")
        r = next((r for m, r in kept.items() if m == mac or (now and r["address"] == now)), None)
        if r:
            del kept[r["mac"]]
        ip = now if g.get("fixed") else r["address"] if r else now
        if not ip:
            continue
        how = "Set in Proxmox" if g["fixed"] else "Reserved" if r else "Can change"
        if r and g["fixed"]:
            how += ", and reserved"
        elif r and now and now != ip:
            how += f". Now {now}, until it restarts"
        nameless = not (named.get(ip) or behind.get(ip) or behind.get(now))
        if g["kind"] == "LXC" and (nameless or not r):
            does = "Add a DNS name" if r else "Reserve"
            how += (
                f' <button type="button" class="quiet" data-keep="{g["id"]}" '
                f'aria-label="{does}: {e(g["name"])}">{does}</button>'
            )
        rows.append((ip, e(g["name"]), how, mac))
    rows += [(r["address"], e(r["name"]), "Reserved", r["mac"]) for r in kept.values()]
    rows.sort(key=lambda r: ipaddress.ip_address(r[0]))
    return table(
        ("Address", "Device", "How", "DNS name", "MAC"),
        [
            (
                mono(ip),
                name,
                how,
                "<br>".join(
                    before + unfolds(there[ip])
                    for before, there in (("", named), ("Through NPM: ", behind))
                    if ip in there
                )
                or "—",
                mono(mac),
            )
            for ip, name, how, mac in rows
        ],
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | radius | ###
### ---------- ###
# RADIUS, and the VLAN each device gets.
def radius(f, s):
    r = f["radius"]
    return (
        f'<p>RADIUS {yes(r["enabled"])} · VLAN assignment {yes(r["assign_vlan"])} · fallback '
        f'{yes(r["fallback"])} to {e(r["fallback_vlan"] or "no VLAN")}</p>'
        + table(
            ("Device", "MAC", "VLAN", "State"),
            [
                (e(u["name"]), mono(u["mac"]), vlan(u["vlan"]), yes(u["enabled"]))
                for u in r["users"]
            ],
        )
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | vlan | ###
### -------- ###
# A VLAN as a colored label.
def vlan(v):
    if v in (None, "", 0, "0"):
        return "Default"
    return (
        f'<span class="vl v{int(v)}">{int(v)}</span>'
        if str(v) in ("10", "20", "30", "40")
        else e(v)
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | names | ###
### --------- ###
# The internal names and the blocklists.
def names(f, s):
    return (
        "<h3>Internal names</h3>"
        + table(
            ("Name", "Goes to", "State"),
            [(mono(h["name"]), mono(h["address"]), yes(h["enabled"])) for h in f["dns_names"]],
        )
        + "<h3>Blocklists</h3>"
        + table(
            ("Policy", "Lists", "Blocked by you", "Allowed", "State"),
            [
                (
                    e(b["name"]),
                    e(", ".join(b["types"] + b["urls"])),
                    e(len(b["blocked"])),
                    e(", ".join(b["allowed"])),
                    yes(b["enabled"]),
                )
                for b in f["blocklists"]
            ],
        )
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | sites | ###
### --------- ###
# The websites and their certificates.
def sites(f, s):
    return (
        "<h3>Websites</h3>"
        + table(
            ("Site", "Goes to", "Who can open it", "Certificate", "State"),
            [
                (
                    (
                        f'<a href="https://{e(x["names"][0])}">{e(x["names"][0])}</a>'
                        if "*" not in x["names"][0]
                        else e(x["names"][0])
                    ),
                    mono(x["target"]),
                    e(x["access_list"] or "Anyone who can reach NPM"),
                    e(x["certificate"] or "none"),
                    yes(x["enabled"]),
                )
                for x in f["sites"]
            ],
        )
        + "<h3>Certificates</h3>"
        + table(
            ("Certificate", "Covers", "Expires"),
            [
                (e(c["name"]), e(", ".join(c["domains"])), e(c["expires"]))
                for c in f["certificates"].values()
            ],
        )
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | smart | ###
### --------- ###
# Home Assistant: its version, bridges and updates.
def smart(f, s):
    return (
        f'<p>Home Assistant {mono(f["version"])}</p>'
        + table(
            ("HomeKit entry", "State"),
            [
                (
                    e(b["title"]),
                    '<span class="pill '
                    f'{"ok" if b["state"] == "loaded" else "bad"}">{e(b["state"])}</span>',
                )
                for b in f["bridges"]
            ],
        )
        + "<h3>Updates waiting</h3>"
        + table(
            ("Update", "Installed", "Latest"),
            [(e(u["name"]), mono(u["installed"]), mono(u["latest"])) for u in f["updates"]],
        )
    )

# section of the written page -> (where the facts come from, how to show them)
GENERATED = {
    "proxmox": ("proxmox", guests),
    "backups": ("proxmox", backups),
    "addressing": ("opnsense", reservations),
    "radius": ("opnsense", radius),
    "firewall": ("opnsense", lambda f, s: '<div id="rules"></div>'),
    "dns": ("opnsense", names),
    "wifi": ("omada", lambda f, s: '<div id="airwaves"></div>'),
    "services": ("npm", sites),
    "smarthome": ("home_assistant", smart),
}
SOURCES = {
    "opnsense": "OPNsense",
    "omada": "Omada",
    "proxmox": "Proxmox",
    "npm": "Nginx Proxy Manager",
    "home_assistant": "Home Assistant",
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | history | ###
### ----------- ###
# The latest changes.
def history(rows):
    out = ""
    for r in rows:
        shown = "".join(f"<li>{e(l)}</li>" for l in r["lines"][:12]) + (
            f"<li>and {len(r['lines']) - 12} more</li>" if len(r["lines"]) > 12 else ""
        )
        out += (
            f'<div><span class="d">{when(r["at"])}</span><span><b>{e(r["title"])}'
            f'</b>{"<ul class=plain>" + shown + "</ul>" if shown else ""}</span></div>'
        )
    return (
        f'<div class="changes">{out}</div>' if out else '<p class="lead">Nothing recorded yet.</p>'
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | build | ###
### --------- ###
# Fills the as-built page with the tables, and with what the scripts need.
def build(template, lab, csrf, name=""):
    facts, status, page = lab.facts(), lab.status(), template
    gone = modules.off(lab.settings, "show")
    for section, (source, show) in GENERATED.items():
        if section in gone:
            continue
        info = status["sources"].get(source, {"at": 0, "error": "not read yet"})
        body = (
            f'<p class="lead">Read from {SOURCES[source]}: {when(info["at"])}. <a '
            f'href="{e(lab.settings["urls"][source])}">Open {SOURCES[source]}</a></p>'
        )
        if info["error"]:
            body = (
                '<div class="callout warn"><b class="k">Could not be read</b>'
                f'<span>{e(SOURCES[source])}: {e(info["error"])}. Last read: '
                f'{when(info["at"])}.</span></div>'
            )
        if facts[source]:
            try:
                body += show(facts if section == "addressing" else facts[source], lab.settings)
            except (KeyError, TypeError, ValueError) as x:
                body += (
                    '<div class="callout warn">These facts could not be shown '
                    f'({e(type(x).__name__)}). Run the checks again.</div>'
                )
        page = put(page, section, body)
    page = put(page, "changes", history(lab.history()))
    page = put(page, "tailscale", '<div id="access"></div>')
    page = put(page, "topology", '<div id="map"><p class="lead">Drawing the map…</p></div>')
    page = page.replace("<h2>Topology</h2>", "<h2>Network map</h2>").replace(
        '<a href="#topology">Topology</a>', '<a href="#topology">Network map</a>'
    )
    # What changed goes after the network itself, in the page and in the list beside it.
    for item in (r'<section id="changes">.*?</section>\s*', r'  <a href="#changes">.*?</a>\n'):
        moved = re.search(item, page, re.S)[0]
        page = page.replace(moved, "", 1)
        after = re.search(
            (
                r'<section id="backups">.*?</section>\s*'
                if "section" in item
                else r'  <a href="#backups">.*?</a>\n'
            ),
            page,
            re.S,
        )
        page = page[: after.end()] + moved + page[after.end() :]
    for section in re.findall(r'<section id="(\w+)">', page):
        page = page.replace(
            f'<section id="{section}">', f'<section id="{section}" data-view="network">'
        )
    page = page.replace("</style>", '</style>\n<link rel="stylesheet" href="/static/lab.css">', 1)
    page = re.sub(
        r"<title>.*?</title>", lambda m: f"<title>{e(title(lab.settings))}</title>", page, count=1
    ).replace("<small>since v5.8</small>", "")
    page = re.sub(
        r'<header class="masthead">.*?</header>', lambda m: HOME, page, count=1, flags=re.S
    )
    page = page.replace(
        '<div class="shell">',
        BAR.replace("TITLE", e(title(lab.settings))) + '<div class="shell">',
        1,
    )
    page = page.replace("</main>", (FOOT if name else FOOT.replace(OWN, "")) + "</main>")
    for x in gone:  # its section, its link beside the page, its tab and its part of Home
        page = re.sub(
            rf'<section id="{x}".*?</section>\s*|  <a href="#{x}">.*?</a>\n|<a href="#{x}"><svg.*?'
            rf'</a>| *<div class="part[^\n]*<div id="{x}"[^\n]*\n',
            "",
            page,
            flags=re.S,
        )
    return (
        f"{head(lab.settings, csrf)}"
        '<script src="/static/lab.js" defer></script>\n'
        '<script src="/static/suggest.js" defer></script>\n<script src="/static/more.js" defer>'
        '</script>\n' + page + "\n</html>\n"
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | head | ###
### -------- ###
# The start of every page after signing in.
def head(settings, csrf):
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta '
        'name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
        f"{phone(settings)}"
        f'<meta name="csrf" content="{e(csrf)}">\n<script src="/static/theme.js"></script>\n'
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | family | ###
### ---------- ###
# The page of a family login. It has nothing of the network in it, and
# people.only_family picks the numbers.
def family(lab, csrf, name):
    settings, gone = lab.settings, modules.off(lab.settings, "show")
    style = re.search(
        r"<style>.*?</style>", (lab.root / "app/template/as-built.html").read_text(), re.S
    )[0]
    parts = "".join(
        f'<div class="part {place}"><h2>{label}</h2><div id="{x}"{extra}></div></div>'
        for x, label, place, extra in (
            ("worlds", "Minecraft", "first", ' class="worlds"'),
            ("house", "Lights", "second", ""),
            ("printer", "Printer", "last", ""),
            ("common", "Do something", "last", ""),
        )
        if x not in gone
    )
    bar = re.sub(r"  <nav.*?</nav>", f'<span class="hint">{e(name)}</span>', BAR, flags=re.S)
    return (
        f"{head(settings, csrf)}"
        '<meta name="kind" content="family">\n<script src="/static/lab.js" defer></script>\n'
        f"<title>{e(title(settings))}</title>\n{style}\n"
        '<link rel="stylesheet" href="/static/lab.css">\n</head>\n<body data-view="home">\n'
        f'{bar.replace("TITLE", e(title(settings)))}<div class="shell"><main>'
        '<div id="open-run"></div>\n<section id="home" data-view="home">'
        '<div class="verdict"><h1 id="verdict">Checking…</h1><p id="checked"></p></div>'
        '<ol id="path" class="path" aria-label="From the internet to the house"></ol>'
        f'<div class="cols board">{parts}</div></section>'
        '<dialog id="dialog" aria-labelledby="dialog-title"><div id="dialog-body"></div></dialog>'
        f"{FOOT.replace(SETUP, '')}</main></div>\n</body>\n</html>\n"
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | put | ###
### ------- ###
# Put generated content under a section's heading. The written text stays
# below it, folded away.
def put(page, section, body, notes=True):
    m = re.search(rf'(<section id="{section}">\s*<h2>.*?</h2>)(.*?)(</section>)', page, re.S)
    if not m:
        raise ValueError(f"the template has no section {section}")
    rest = (
        f'<details class="notes"><summary>Written notes</summary><div>{m[2]}</div></details>'
        if notes and m[2].strip()
        else m[2]
    )
    return page[: m.start()] + m[1] + body + rest + m[3] + page[m.end() :]

TABS = (
    ("home", "house", "Home"),
    ("jobs", "wrench", "Jobs"),
    ("network", "network", "Network"),
    ("dashboards", "layout-dashboard", "Dashboards"),
    ("roadmap", "map", "Roadmap"),
    ("guides", "book-open", "Guides"),
    ("code", "file-text", "Code"),
)
BAR = (
    """
<header class="bar"><a class="brand" href="#home">TITLE</a>
  <nav class="tabs" aria-label="Pages">"""
    + "".join(f'<a href="#{i}">{picture(pic)}{name}</a>' for i, pic, name in TABS)
    + """</nav></header>
<noscript><p>This page needs JavaScript to show live numbers and run jobs.</p></noscript>
"""
)

HOME = """
<div id="open-run"></div>
<section id="home" data-view="home">
  <div class="verdict"><h1 id="verdict">Checking…</h1><p><span id="checked"></span> <button id="check" type="button" class="plain">Check again</button></p></div>
  <div id="this-page" aria-live="polite"></div>
  <div id="results" aria-live="polite"></div>
  <ol id="path" class="path" aria-label="From the internet to the house"></ol>
  <div class="cols">
    <div class="stack">
      <div class="part first" id="needs" hidden><h2>Needs you</h2><div id="todo"></div></div>
      <div class="part first"><h2>Minecraft</h2><div id="worlds" class="worlds"></div></div>
    </div>
    <div class="stack">
      <div class="part second"><h2>House</h2><div id="house"></div></div>
      <div class="part last"><h2>Everything else</h2>
        <div class="part line"><details><summary>Versions and updates<b id="updates-line"></b></summary><div id="updates"></div></details></div>
        <div class="part line"><details><summary>Backups<b id="saved-line"></b></summary><div id="saved"></div></details></div>
        <div class="part line"><details><summary>Server<b id="server-line"></b></summary><div id="server"></div></details></div>
        <div class="part line"><details><summary>Wi-Fi load<b id="load-line"></b></summary><div id="load"></div></details></div>
        <div class="part line"><details><summary>Internet speed<b id="speed-line"></b></summary><div id="speed"></div></details></div>
        <div class="part line"><details><summary>Printer<b id="printer-line"></b></summary><div id="printer"></div></details></div>
      </div>
    </div>
    <div class="part wide"><h2>Do something</h2><div id="common"></div></div>
    <div class="part wide"><h2>Apps</h2><div id="apps" class="apps"></div></div>
  </div>
</section>
<section id="jobs" data-view="jobs"><h2>Jobs</h2><p class="lead">Every job shows what it will do before it changes anything.</p>
  <input id="job-search" type="search" placeholder="Search, like Wi-Fi or update" aria-label="Search the jobs">
  <div id="job-list"></div>
  <h3>Recent jobs</h3><div id="runs"></div>
  <div id="alerts" class="part" aria-live="polite"></div>
</section>
<section id="dashboards" data-view="dashboards"></section>
<section id="roadmap" data-view="roadmap"></section>
<section id="guides" data-view="guides"></section>
<section id="code" data-view="code"></section>
<dialog id="dialog" aria-labelledby="dialog-title"><div id="dialog-body"></div></dialog>
"""

SETUP = '<button id="setup" type="button" class="plain">Settings</button>'
OWN = '<button id="own-password" type="button" class="plain">Change password</button>'
FOOT = """<div class="foot"><select id="theme" aria-label="Colors"><option value="">Match my device</option><option value="light">Light</option><option value="dark">Dark</option></select><button id="setup" type="button" class="plain">Settings</button><button id="own-password" type="button" class="plain">Change password</button><button id="logout" type="button" class="plain">Sign out</button></div>
"""

# For a phone's Home Screen.
PHONE = (
    '<link rel="icon" href="/icon.png">'
    '<link rel="apple-touch-icon" href="/icon.png">'
    '<link rel="manifest" href="/app.json">'
    '<meta name="apple-mobile-web-app-title" content="SHORT">'
    '<meta name="apple-mobile-web-app-capable" content="yes">\n'
)
NO_NAME = '<input id="name" type="text" name="username" autocomplete="username" value="lab" hidden>'
NAME = (
    '<label for="name">Name</label><input id="name" type="text" name="username" '
    'autocomplete="username" autocapitalize="off" aria-describedby="name-hint">'
    '<p class="hint" id="name-hint">Empty for the main password</p>'
)
LOGIN = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
PHONE<title>TITLE</title><script src="/static/theme.js"></script><link rel="stylesheet" href="/static/lab.css"><script src="/static/login.js" defer></script></head>
<body class="login"><form id="login"><h1>TITLE</h1>
WHO
<label for="password">Password</label><input id="password" name="password" type="password" autocomplete="current-password" required>
<button type="submit">Sign in</button><p id="message" role="alert"></p></form></body></html>
"""
