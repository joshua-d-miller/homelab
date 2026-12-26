"""Builds the one page: the written as-built, with tables generated from the facts on top of each section."""
import datetime, html, re, urllib.parse

e = lambda v: html.escape(str(v if v not in (None, "") else "—"))
yes = lambda v, good="on", bad="off": f'<span class="pill {"ok" if v else "dim"}">{good if v else bad}</span>'


def title(settings):
    return settings.get("title") or "Homelab"


def login(settings):
    return LOGIN.replace("TITLE", e(title(settings)))


def when(t):
    return datetime.datetime.fromtimestamp(t).strftime("%-d %b, %H:%M") if t else "never"


def table(head, rows):
    if not rows:
        return '<p class="lead">None.</p>'
    return ('<div class="tbl"><table><thead><tr>' + "".join(f"<th>{h}</th>" for h in head) + "</tr></thead><tbody>"
            + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</tbody></table></div>")


def mono(v):
    return f'<span class="mono">{e(v)}</span>'


def shell(g, s):
    """Opens Proxmox's own console, which asks for a Proxmox login. This page never holds a shell itself."""
    kind = {"console": "lxc", "xtermjs": 1} if g["kind"] == "LXC" else {"console": "kvm", "novnc": 1}
    link = f"{s['urls']['proxmox']}/?" + urllib.parse.urlencode({**kind, "vmid": g["id"], "vmname": g["name"] or "", "node": g["node"], "cmd": ""})
    return f'<a href="{e(link)}" target="_blank" rel="noopener" aria-label="Open {e(g["name"])}">{"Shell" if g["kind"] == "LXC" else "Screen"}</a>' if g["running"] else "—"


def guests(f, s):
    return '<p>Shell and Screen open in Proxmox. Sign in there first, in this browser.</p>' + table(("Open", "ID", "Name", "Type", "State", "Cores", "Memory", "Disk"), [
        (shell(g, s), mono(g["id"]), e(g["name"]), e(g["kind"]), yes(g["running"], "running", "stopped"), e(g["cores"]), f"{g['memory_mb']:,} MB", f"{g['disk_gb']} GB") for g in f["guests"]])


def backups(f, s):
    left = [g for g in f["guests"] if g["id"] in f["not_backed_up"]]
    return table(("Job", "Schedule", "Storage", "State"), [(mono(j["id"]), e(j["schedule"]), e(j["storage"]), yes(j["enabled"])) for j in f["jobs"]]) + \
        "<p>" + ("Not in any job: " + e(", ".join(f"{g['id']} {g['name']}" for g in left)) if left else "Every guest is in a job.") + "</p>"


def reservations(f, s):
    return table(("Address", "Device", "MAC"), [(mono(r["address"]), e(r["name"]), mono(r["mac"])) for r in f["reservations"]])


def radius(f, s):
    r = f["radius"]
    return (f'<p>RADIUS {yes(r["enabled"])} · VLAN assignment {yes(r["assign_vlan"])} · fallback {yes(r["fallback"])} to {e(r["fallback_vlan"] or "no VLAN")}</p>'
            + table(("Device", "MAC", "VLAN", "State"), [(e(u["name"]), mono(u["mac"]), vlan(u["vlan"]), yes(u["enabled"])) for u in r["users"]]))


def vlan(v):
    if v in (None, "", 0, "0"):
        return "Default"
    return f'<span class="vl v{int(v)}">{int(v)}</span>' if str(v) in ("10", "20", "30", "40") else e(v)


def rule_list(f, s):
    names = {k: v["name"] for k, v in f["interfaces"].items()}

    def end(net, negated, port):
        base = re.sub(r"ip$", "", net)
        shown = f"{names[net]} net" if net in names else f"{names[base]} address" if net.endswith("ip") and base in names else {"(self)": "This firewall"}.get(net, net)
        return ("not " if negated else "") + e(shown) + (f" · {mono(port)}" if port else "")
    groups = {}
    for r in f["rules"]:
        one = len(r["interfaces"]) == 1 and not r["not_interfaces"]
        key = r["interfaces"][0] if one else ""
        groups.setdefault(key, []).append(r)
    out = ""
    for key in sorted(groups, key=lambda k: (f["interfaces"].get(k, {}).get("vlan", 0), k)):
        out += f"<h3>{e(names.get(key, key) if key else 'Floating (several interfaces)')}</h3>" + table(("Rule", "Action", "From", "To", "Version", "State"), [
            (e(r["description"]), f'<span class="{"pass" if r["action"] == "pass" else "block"}">{e(r["action"])}</span>', end(r["source"], r["source_not"], r["source_port"]),
             end(r["destination"], r["destination_not"], r["destination_port"]), {"inet": "IPv4", "inet6": "IPv6", "inet46": "both"}.get(r["version"], e(r["version"])),
             yes(r["enabled"])) for r in groups[key]])
    return out + "<h3>Aliases</h3>" + table(("Name", "Type", "Contents"), [
        (e(n), e(a["type"]), '<span class="mono wrap">' + e(", ".join(a["content"])) + "</span>") for n, a in sorted(f["aliases"].items())])


def names(f, s):
    return "<h3>Internal names</h3>" + table(("Name", "Goes to", "State"), [(mono(h["name"]), mono(h["address"]), yes(h["enabled"])) for h in f["dns_names"]]) + \
        "<h3>Blocklists</h3>" + table(("Policy", "Lists", "Blocked by you", "Allowed", "State"), [
            (e(b["name"]), e(", ".join(b["types"] + b["urls"])), e(len(b["blocked"])), e(", ".join(b["allowed"])), yes(b["enabled"])) for b in f["blocklists"]])


def wifi(f, s):
    wpa = {2: "WPA2", 4: "WPA2/WPA3"}
    return table(("Network", "Bands", "VLAN", "Security", "PMF", "802.11r", "State"), [
        (e(n["name"]), e(" / ".join(n["bands"])), vlan(n["vlan"]), e(wpa.get(n["wpa"], "Open" if n["security"] == 0 else "Other")),
         e({1: "required", 2: "optional", 3: "off"}.get(n["pmf"])), yes(n["roaming_11r"]), yes(n["enabled"], "hidden" if n["hidden"] else "on")) for n in f["networks"]]) + \
        table(("Device", "Model", "Address", "Uplink", "Firmware", "Load balancing"), [
            (e(d["name"]), e(d["model"]), mono(d["address"]), e(d["uplink"] or ("wired" if d["type"] == "ap" else "")), e(d["firmware"]),
             yes(bool(d["load_balancing"])) if "load_balancing" in d else "—") for d in f["devices"]])


def sites(f, s):
    return "<h3>Websites</h3>" + table(("Site", "Goes to", "Who can open it", "Certificate", "State"), [
        (f'<a href="https://{e(x["names"][0])}">{e(x["names"][0])}</a>' if "*" not in x["names"][0] else e(x["names"][0]), mono(x["target"]),
         e(x["access_list"] or "Anyone who can reach NPM"), e(x["certificate"] or "none"), yes(x["enabled"])) for x in f["sites"]]) + \
        "<h3>Certificates</h3>" + table(("Certificate", "Covers", "Expires"), [(e(c["name"]), e(", ".join(c["domains"])), e(c["expires"])) for c in f["certificates"].values()])


def smart(f, s):
    return f'<p>Home Assistant {mono(f["version"])}</p>' + table(("HomeKit entry", "State"), [
        (e(b["title"]), f'<span class="pill {"ok" if b["state"] == "loaded" else "bad"}">{e(b["state"])}</span>') for b in f["bridges"]]) + \
        "<h3>Updates waiting</h3>" + table(("Update", "Installed", "Latest"), [(e(u["name"]), mono(u["installed"]), mono(u["latest"])) for u in f["updates"]])


# section of the written page -> (where the facts come from, how to show them)
GENERATED = {"proxmox": ("proxmox", guests), "backups": ("proxmox", backups), "addressing": ("opnsense", reservations), "radius": ("opnsense", radius),
             "firewall": ("opnsense", rule_list), "dns": ("opnsense", names), "wifi": ("omada", wifi), "services": ("npm", sites), "smarthome": ("home_assistant", smart)}
SOURCES = {"opnsense": "OPNsense", "omada": "Omada", "proxmox": "Proxmox", "npm": "Nginx Proxy Manager", "home_assistant": "Home Assistant"}


def history(rows):
    out = ""
    for r in rows:
        shown = "".join(f"<li>{e(l)}</li>" for l in r["lines"][:12]) + (f"<li>and {len(r['lines']) - 12} more</li>" if len(r["lines"]) > 12 else "")
        out += f'<div><span class="d">{when(r["at"])}</span><span><b>{e(r["title"])}</b>{"<ul class=plain>" + shown + "</ul>" if shown else ""}</span></div>'
    return f'<div class="changes">{out}</div>' if out else '<p class="lead">Nothing recorded yet.</p>'


def build(template, lab, csrf):
    facts, status, page = lab.facts(), lab.status(), template
    for section, (source, show) in GENERATED.items():
        info = status["sources"].get(source, {"at": 0, "error": "not read yet"})
        body = f'<p class="lead">Read from {SOURCES[source]}: {when(info["at"])}. <a href="{e(lab.settings["urls"][source])}">Open {SOURCES[source]}</a></p>'
        if info["error"]:
            body = f'<div class="callout warn"><b class="k">Could not be read</b><span>{e(SOURCES[source])}: {e(info["error"])}. Last read: {when(info["at"])}.</span></div>'
        if facts[source]:
            try:
                body += show(facts[source], lab.settings)
            except (KeyError, TypeError, ValueError) as x:
                body += f'<div class="callout warn">These facts could not be shown ({e(type(x).__name__)}). Run the checks again.</div>'
        page = put(page, section, body)
    page = put(page, "changes", history(lab.history()))
    page = put(page, "topology", '<div id="map"><p class="lead">Drawing the map…</p></div>')
    page = page.replace("<h2>Topology</h2>", "<h2>Network map</h2>").replace('<a href="#topology">Topology</a>', '<a href="#topology">Network map</a>')
    # What changed goes after the network itself, in the page and in the list beside it.
    for item in (r'<section id="changes">.*?</section>\s*', r'  <a href="#changes">.*?</a>\n'):
        moved = re.search(item, page, re.S)[0]
        page = page.replace(moved, "", 1)
        after = re.search(r'<section id="backups">.*?</section>\s*' if "section" in item else r'  <a href="#backups">.*?</a>\n', page, re.S)
        page = page[:after.end()] + moved + page[after.end():]
    for section in re.findall(r'<section id="(\w+)">', page):
        view = "guides" if section in GUIDES else "network"
        page = page.replace(f'<section id="{section}">', f'<section id="{section}" data-view="{view}">').replace(f'<a href="#{section}">', f'<a href="#{section}" data-view="{view}">', 1)
    page = page.replace("</style>", '</style>\n<link rel="stylesheet" href="/static/lab.css">', 1)
    page = re.sub(r"<title>.*?</title>", lambda m: f"<title>{e(title(lab.settings))}</title>", page, count=1).replace("<small>since v5.8</small>", "")
    page = re.sub(r'<header class="masthead">.*?</header>', lambda m: HOME, page, count=1, flags=re.S)
    page = page.replace('<div class="shell">', BAR.replace("TITLE", e(title(lab.settings))) + '<div class="shell">', 1)
    return ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
            f'<meta name="csrf" content="{e(csrf)}">\n<script src="/static/theme.js"></script>\n<script src="/static/lab.js" defer></script>\n' + page + "\n</html>\n")


def put(page, section, body, notes=True):
    """Put generated content under a section's heading. The written text stays below it, folded away."""
    m = re.search(rf'(<section id="{section}">\s*<h2>.*?</h2>)(.*?)(</section>)', page, re.S)
    if not m:
        raise ValueError(f"the template has no section {section}")
    rest = f'<details class="notes"><summary>Written notes</summary><div>{m[2]}</div></details>' if notes and m[2].strip() else m[2]
    return page[:m.start()] + m[1] + body + rest + m[3] + page[m.end():]


GUIDES = {"meross", "tvs", "fans", "minecraft", "runbooks", "gotchas", "roadmap"}  # how-to pages; every other written section is Network

BAR = """
<header class="bar"><a class="brand" href="#home">TITLE</a>
  <nav class="tabs" aria-label="Pages"><a href="#home"><svg class="icon" aria-hidden="true"><use href="/static/icons.svg#house"></use></svg>Home</a><a href="#jobs"><svg class="icon" aria-hidden="true"><use href="/static/icons.svg#wrench"></use></svg>Jobs</a><a href="#network"><svg class="icon" aria-hidden="true"><use href="/static/icons.svg#network"></use></svg>Network</a><a href="#guides"><svg class="icon" aria-hidden="true"><use href="/static/icons.svg#book-open"></use></svg>Guides</a></nav>
  <select id="theme" aria-label="Colors"><option value="">Match my device</option><option value="light">Light</option><option value="dark">Dark</option></select>
  <button id="logout" type="button" class="plain">Sign out</button></header>
<noscript><p>This page needs JavaScript to show live numbers and run jobs.</p></noscript>
"""

HOME = """
<div id="open-run"></div>
<section id="home" data-view="home">
  <div class="verdict"><h1 id="verdict">Checking…</h1><p><span id="checked"></span> <button id="check" type="button" class="plain">Check again</button></p></div>
  <div id="results" aria-live="polite"></div>
  <ol id="path" class="path" aria-label="From the internet to the house"></ol>
  <div class="cols">
    <div class="part"><h2>Apps</h2><div id="apps" class="apps"></div></div>
    <div class="part"><h2>House</h2><div id="house"></div></div>
    <div class="part"><h2>Do something</h2><div id="common"></div></div>
    <div class="part"><h2>Server</h2><div id="server"></div></div>
  </div>
</section>
<section id="jobs" data-view="jobs"><h2>Jobs</h2><p class="lead">Every job shows what it will do before it changes anything.</p>
  <div id="job-list"></div>
  <h3>Recent jobs</h3><div id="runs"></div>
</section>
<dialog id="dialog" aria-labelledby="dialog-title"><div id="dialog-body"></div></dialog>
"""

LOGIN = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>TITLE</title><script src="/static/theme.js"></script><link rel="stylesheet" href="/static/lab.css"><script src="/static/login.js" defer></script></head>
<body class="login"><form id="login"><h1>TITLE</h1>
<input type="text" name="username" autocomplete="username" value="lab" hidden>
<label for="password">Password</label><input id="password" name="password" type="password" autocomplete="current-password" required autofocus>
<button type="submit">Sign in</button><p id="message" role="alert"></p></form></body></html>
"""
