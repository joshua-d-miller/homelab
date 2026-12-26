"use strict";
const $ = (id) => document.getElementById(id);
const csrf = document.querySelector('meta[name="csrf"]').content;
const dialog = $("dialog");
let state = null, watching = 0;

// Builds elements from text, so nothing a device is named can become code.
function el(tag, props, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  for (const c of children.flat()) if (c !== null && c !== undefined && c !== "") node.append(c);
  return node;
}

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), use = document.createElementNS(svg.namespaceURI, "use");
  svg.setAttribute("class", "icon"); svg.setAttribute("aria-hidden", "true"); use.setAttribute("href", "/static/icons.svg#" + name);
  svg.append(use);
  return svg;
}

async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json", "X-Csrf": csrf}, body: JSON.stringify(body)});
  if (r.status === 401) { location.reload(); throw new Error("Sign in again"); }
  const out = await r.json();
  if (!r.ok) throw new Error(out.error || "That did not work");
  return out;
}

const pause = (ms) => new Promise((ok) => setTimeout(ok, ms));
const time = (t) => t ? new Date(t * 1000).toLocaleString([], {day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"}) : "never";
const LOOK = {pass: ["ok", "pass"], fail: ["bad", "fail"], unknown: ["warn", "not checked"], done: ["ok", "done"], failed: ["bad", "failed"], running: ["warn", "running"],
  waiting: ["dim", "waiting"], undone: ["dim", "undone"], undoing: ["warn", "undoing"], "undo failed": ["bad", "undo failed"], interrupted: ["bad", "interrupted"], "dealt with": ["dim", "dealt with"]};
const pill = (s) => el("span", {className: "pill " + (LOOK[s] || ["dim"])[0]}, (LOOK[s] || [0, s])[1]);
const checkRow = (r) => el("li", {}, pill(r.outcome), el("span", {}, el("b", {}, r.name), r.detail));

// The page has four tabs. A link to any section opens the tab that holds it.
function showView() {
  const target = $(location.hash.slice(1)), view = ["network", "guides"].find((v) => location.hash === "#" + v) || (target && target.closest("[data-view]") || {dataset: {}}).dataset.view || "home";
  document.body.dataset.view = view;
  for (const x of document.querySelectorAll("main > [data-view], .index [data-view]")) x.hidden = x.dataset.view !== view;
  for (const a of document.querySelectorAll(".tabs a")) a.toggleAttribute("aria-current", a.hash === "#" + view);
  if (target && target.dataset.view !== "home" && target.id !== view) target.scrollIntoView(); else scrollTo(0, 0);
}

const FIX = {code: "match-code", certificates: "use-wildcard"};  // checks that one job can put right
function problem(r) {
  const job = r.outcome === "fail" && state.jobs.find((j) => j.id === FIX[r.id] && !j.unavailable && (r.id !== "certificates" || r.detail.startsWith("not on the wildcard")));
  return el("li", {}, pill(r.outcome), el("span", {}, el("b", {}, r.name), r.detail.replaceAll("." + state.domain, "")),
    job ? el("button", {type: "button", className: "quiet", onclick: () => openJob(job)}, job.title) : null);
}

function showStatus() {
  const s = state.status, bad = s.results.filter((r) => r.outcome === "fail"), unsure = s.results.filter((r) => r.outcome === "unknown"), good = s.results.filter((r) => r.outcome === "pass");
  const stale = state.now - s.at > 26 * 3600, out = [];
  $("checked").textContent = state.checking ? "Checking now…" : s.at ? `${good.length} of ${s.results.length} checks pass. Last checked ${time(s.at)}.` : "";
  $("check").disabled = state.checking;
  const count = (n, one, many) => n === 1 ? one : `${n} ${many}`;
  $("verdict").textContent = !s.results.length ? "The checks have not run yet" : stale ? "The checks have not run for more than a day"
    : bad.length ? count(bad.length, "One thing to fix", "things to fix") : unsure.length ? count(unsure.length, "One check could not run", "checks could not run") : "Everything is as it should be";
  $("verdict").className = stale || bad.length || unsure.length ? "look" : "";
  if (bad.length + unsure.length) out.push(el("ul", {className: "checks"}, [...bad, ...unsure].map(problem)));
  if (good.length) out.push(el("details", {className: "notes"}, el("summary", {}, `What was checked`), el("ul", {className: "checks"}, good.map(checkRow))));
  $("results").replaceChildren(...out);

  const open = state.runs.find((r) => ["failed", "undo failed", "interrupted", "running", "undoing"].includes(r.state));
  $("open-run").replaceChildren(...(open ? [el("div", {className: "callout " + (["running", "undoing"].includes(open.state) ? "warn" : "bad")},
    el("b", {}, ["running", "undoing"].includes(open.state) ? `${open.title}: ${open.state} now` : `${open.title} did not finish`), el("span", {}, open.error),
    el("div", {className: "row"}, el("button", {type: "button", className: "quiet", onclick: () => watch(open.id)}, "Show it")))] : []));
}

const COMMON = ["unblock", "add-device", "create-container", "update-container", "update-ha"];
const JOB_ICONS = {"update-ha": "refresh-cw", "restore-tested": "clipboard-check", "fix-no-response": "wrench", "fix-tv": "tv", "publish-dashboard": "upload", "add-device": "plus", "add-meross": "plus",
  "pin-meross": "pin", "rename-device": "tag", "publish-site": "globe", "remove-site": "trash-2", "use-wildcard": "badge-check", unblock: "lock-open", "block-again": "shield", "remove-list": "list-x",
  "match-code": "git-compare", describe: "network", "update-container": "refresh-cw", "create-container": "box", "delete-container": "trash-2"};
const jobText = (title, about) => el("span", {}, title, el("small", {}, about));
const jobButton = (j) => el("button", {type: "button", className: "job", disabled: !!j.unavailable, onclick: () => openJob(j)}, icon(JOB_ICONS[j.id] || "wrench"), jobText(j.title, j.unavailable || j.about));
const shells = () => el("a", {className: "job", href: "#proxmox"}, icon("square-terminal"), jobText("Open a shell", "Pick a container. Opens in Proxmox."));
const approve = () => state.minecraft && el("a", {className: "job", href: state.minecraft}, icon("user-check"), jobText("Approve a player", "Opens the Minecraft approval page."));

function showJobs() {
  const areas = new Map();
  for (const j of state.jobs) areas.set(j.area, [...(areas.get(j.area) || []), j]);
  const groups = [...areas].map(([area, list]) => el("div", {}, el("h3", {}, area), list.map(jobButton)));
  if (state.minecraft) groups.push(el("div", {}, el("h3", {}, "Minecraft"), approve()));
  $("common").replaceChildren(...COMMON.map((id) => state.jobs.find((j) => j.id === id)).filter(Boolean).map(jobButton), shells(), approve(), el("a", {className: "more", href: "#jobs"}, "All jobs"));
  $("job-list").replaceChildren(...groups);
  $("runs").replaceChildren(...(state.runs.length ? [el("ul", {className: "checks"}, state.runs.map((r) =>
    el("li", {}, pill(r.state), el("span", {}, el("b", {}, r.title), `${time(r.at)}. ${r.lines[0] || ""}`))))] : [el("p", {className: "lead"}, "No jobs have run yet.")]));
}

async function refresh() {
  try { state = await api("/api/state"); } catch (x) { $("checked").textContent = "This page could not be reached."; return; }
  showStatus();
  showJobs();
}

const size = (b) => b >= 2 ** 40 ? (b / 2 ** 40).toFixed(1) + " TB" : Math.round(b / 2 ** 30) + " GB";
const many = (n, one, more = one + "s") => `${n} ${n === 1 ? one : more}`;
const row = (name, value, look = "", picture = "gauge") => el("li", {}, el("span", {}, icon(picture), name), el("b", {className: look}, value));
const down = (p, who) => el("p", {className: "down"}, p.error.startsWith(who) ? p.error : `${who}: ${p.error}`);

function meter(name, used, of, note, picture) {
  const share = Math.round(100 * used / of), bar = el("span", {className: "meter" + (share >= 90 ? " bad" : share >= 75 ? " warn" : "")}, el("i"));
  bar.firstChild.style.width = Math.min(share, 100) + "%";
  return el("li", {}, el("span", {}, icon(picture), name), el("b", {}, share + "%"), bar, el("small", {}, note));
}

function trend(points) {
  if (points.length < 2) return null;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"), line = document.createElementNS(svg.namespaceURI, "polyline"), top = Math.max(25, ...points);
  svg.setAttribute("viewBox", "0 0 300 48"); svg.setAttribute("preserveAspectRatio", "none"); svg.setAttribute("aria-hidden", "true");
  line.setAttribute("points", points.map((v, i) => `${(300 * i / (points.length - 1)).toFixed(1)},${(46 - 44 * v / top).toFixed(1)}`).join(" "));
  svg.append(line);
  return el("figure", {}, svg, el("figcaption", {}, `Processor over the last day. Highest ${Math.round(Math.max(...points))}%.`));
}

// Lists that were opened stay open when the numbers refresh.
const opened = new Set();

// The network in the order traffic takes, so the first red stop is where to look.
function showPath(p) {
  const w = p.wifi.data, off = w ? w.devices.filter((d) => !d.up) : [], h = p.house.data;
  const stops = [
    ["Internet", "#topology", p.internet, (d) => ["Online", `answers in ${d.ms} ms`]],
    ["Firewall", "#firewall", p.firewall, (d) => ["Up", many(d.leases, "address", "addresses") + " given out"]],
    ["Wi-Fi", "#wifi", off.length ? {error: `${off.map((d) => d.name).join(", ")} offline`} : p.wifi, (d) => [many(d.wireless, "device"), `${d.wired} wired, ${d.six} on 6 GHz`]],
    ["Server", "#proxmox", p.server, (d) => [`${d.running} of ${d.guests} running`, d.stopped.length ? `off: ${d.stopped.join(", ")}` : `up ${many(d.days, "day")}`]],
    ["House", "#smarthome", p.house, () => [h.lights.length ? many(h.lights.length, "light") + " on" : "Lights off", h.updates ? many(h.updates, "update") + " waiting" : "up to date"]]];
  const pictures = ["globe", "shield", "wifi", "server", "house"];
  $("path").replaceChildren(...stops.map(([name, href, part, say], i) => {
    const [main, note] = part.error ? ["Problem", part.error] : say(part.data);
    return el("li", {className: part.error ? "broken" : "ok"}, el("a", {href}, el("i", {className: "stop"}, icon(pictures[i])), el("span", {}, name), el("b", {}, main), el("small", {}, note)));
  }));
}

function showApps(p) {
  if (p.apps.error) return $("apps").replaceChildren(down(p.apps, "Apps"));
  $("apps").replaceChildren(...p.apps.data.map((a) => el("a", {href: a.url, className: a.up ? "app" : "app off", target: "_blank", rel: "noopener"},
    icon(a.icon), el("b", {}, a.title), el("small", {}, a.up ? a.about : "Not answering"))));
}

const said = (s) => s.charAt(0).toUpperCase() + s.slice(1).replaceAll("_", " ");
const since = (t) => {
  const minutes = Math.max(0, Math.round((Date.now() - new Date(t)) / 60000));
  return minutes < 60 ? `${minutes} min` : minutes < 2880 ? many(Math.round(minutes / 60), "hour") : many(Math.round(minutes / 1440), "day");
};
const fold = (id, title, look, ...inside) => el("details", {className: "fold " + look, open: opened.has(id), ontoggle: (e) => opened[e.target.open ? "add" : "delete"](id)}, el("summary", {}, title), ...inside);

function offButton(list, text, label) {
  return el("button", {type: "button", className: "quiet turn-off", ariaLabel: label, onclick: async (event) => {
    const b = event.currentTarget;
    b.disabled = true;
    b.textContent = "Turning off…";
    try { await api("/api/lights/off", {lights: list.map((l) => l.id)}); await pause(1500); await showLive(); }
    catch (x) { b.textContent = text; b.disabled = false; b.after(el("span", {className: "error", role: "alert"}, x.message)); }
  }}, text);
}

function lightsOn(all) {
  const line = (l, note) => el("li", {}, el("span", {}, l.name, el("small", {}, note)), offButton([l], "Turn off", `Turn off ${l.name}${l.room ? " in " + l.room : ""}`));
  const rooms = new Map();
  for (const l of all) rooms.set(l.room || "No room", [...(rooms.get(l.room || "No room") || []), l]);
  const out = [el("ul", {className: "facts"}, row("Lights on", all.length ? String(all.length) : "None", "", "lightbulb"))];
  if (all.length) out.push(el("ul", {className: "lights"}, all.slice(0, 5).map((l) => line(l, [l.room, `on for ${since(l.since)}`].filter(Boolean).join(", ")))));
  if (all.length > 5) out.push(fold("lights", `All ${all.length} lights, by room`, "", [...rooms].sort(([a], [b]) => a.localeCompare(b)).map(([name, list]) => el("div", {className: "room"},
    el("h4", {}, name, list.length > 1 ? offButton(list, `Turn off all ${list.length}`, `Turn off all ${list.length} in ${name}`) : null),
    el("ul", {className: "lights"}, list.map((l) => line(l, `on for ${since(l.since)}`)))))));
  return out;
}

function notAnswering(all) {
  const line = (d) => el("li", {}, el("a", {href: d.url, target: "_blank", rel: "noopener"}, d.name), el("small", {}, [d.room, d.from.replaceAll("_", " ")].filter(Boolean).join(", ")));
  const gone = all.filter((d) => d.left_over), quiet = all.filter((d) => !d.left_over);
  return [quiet.length ? fold("silent", `${quiet.length} not responding`, "look", el("p", {}, "Off, out of battery, or out of Wi-Fi."), el("ul", {className: "plain"}, quiet.map(line))) : null,
    gone.length ? fold("gone", `${gone.length} left over in Home Assistant`, "", el("p", {}, "Whatever made these was removed or didn't load. If you don't need one, open it there and delete it."), el("ul", {className: "plain"}, gone.map(line))) : null].filter(Boolean);
}

function showHouse(p) {
  const out = [], h = p.house.data;
  if (!h) out.push(down(p.house, "Home Assistant"));
  else out.push(el("ul", {className: "facts"},
    h.doors.map((d) => row(d.name, d.state === "unavailable" ? "No answer" : said(d.state), d.state === "closed" ? "" : "look", "warehouse")),
    h.climate.map((c) => row(c.name, (c.now == null ? "" : `${c.now}°`) + (c.mode === "off" ? " off" : c.target == null ? "" : `, set to ${c.target}°`) || said(c.mode), "", "thermometer")),
    h.show.map((x) => row(x.name, said(x.value))),
    row("TVs on", h.tvs.length ? h.tvs.join(", ") : "None", "", "tv")));
  if (h) out.push(...lightsOn(h.lights), ...notAnswering(h.silent));
  if (p.minecraft.data) out.push(el("ul", {className: "facts"}, p.minecraft.data.map((m) => row(`Minecraft ${m.name}`, m.up ? "Running" : "Not answering", m.up ? "" : "look", "blocks"))));
  $("house").replaceChildren(...out);
}

function showServer(p) {
  const s = p.server.data;
  $("server").replaceChildren(...(!s ? [down(p.server, "Proxmox")] : [el("ul", {className: "facts"},
    meter("Processor", s.cpu, 100, "right now", "cpu"), meter("Memory", s.memory.used, s.memory.of, `${size(s.memory.used)} of ${size(s.memory.of)}`, "memory-stick"),
    s.disks.map((d) => meter(d.name === "local" ? "Disk for backups" : d.name === "local-lvm" ? "Disk for guests" : d.name, d.used, d.of, `${size(d.used)} of ${size(d.of)}`, "hard-drive"))), trend(s.trend)].filter(Boolean)));
}

const NODE_ICONS = {internet: "globe", modem: "router", router: "shield", switch: "ethernet-port", ap: "wifi", server: "server"};
function mapNode(n, nets) {
  const groups = nets.map((net, i) => [i, n.clients.filter((c) => c.net === i).length]).filter(([, count]) => count);
  const list = n.clients.length ? el("details", {open: opened.has(n.name), ontoggle: (e) => opened[e.target.open ? "add" : "delete"](n.name)},
    el("summary", {}, many(n.clients.length, n.kind === "server" ? "guest" : "device"), groups.map(([i, count]) => el("span", {className: `count n${i % 4}`, title: nets[i].name}, String(count)))),
    el("ul", {}, n.clients.map((c) => el("li", {className: c.net === null ? "" : `n${c.net % 4}`}, c.name, c.ip ? el("small", {}, " " + c.ip) : null)))) : null;
  return el("li", {}, el("div", {className: `node ${n.kind}${n.up ? "" : " off"}`}, el("b", {}, icon(NODE_ICONS[n.kind] || "box"), n.name), el("small", {}, n.up ? n.note : "Offline"), list),
    n.children.length ? el("ul", {}, n.children.map((c) => mapNode(c, nets))) : null);
}

function showMap(p) {
  if (p.map.error) return $("map").replaceChildren(down(p.map, "Map"));
  const {root, networks, described} = p.map.data, job = state && state.jobs.find((j) => j.id === "describe");
  $("map").replaceChildren(...[p.wifi.error ? down(p.wifi, "Omada") : null, p.server.error ? down(p.server, "Proxmox") : null,
    el("div", {className: "tree", tabIndex: 0, role: "group", ariaLabel: "What is connected to what"}, el("ul", {}, mapNode(root, networks))),
    job ? el("p", {className: "lead"}, described ? "Drawn from what is connected right now. " : "Nothing can report what is in front of your firewall, so tell the page. ",
      el("button", {type: "button", className: "plain", onclick: () => openJob(job)}, job.title)) : null,
    el("ul", {className: "nets"}, networks.map((n, i) => el("li", {className: `n${i % 4}`}, el("b", {}, n.name), el("span", {}, n.vlan ? `VLAN ${n.vlan}` : "Main network"), el("span", {}, n.subnet),
      el("span", {}, n.wifi.length ? "Wi-Fi: " + n.wifi.join(", ") : "No Wi-Fi of its own"), el("span", {}, p.wifi.error ? "" : many(n.devices, "device") + " now"))))].filter(Boolean));
}

async function showLive() {
  if (document.hidden || !["home", "network"].includes(document.body.dataset.view)) return;
  let p;
  try { p = await api("/api/live"); }
  catch (x) {
    // Old numbers would look current, so take them away.
    $("path").replaceChildren(el("li", {className: "broken"}, el("a", {href: "#home"}, el("i", {className: "stop"}, icon("triangle-alert")), el("span", {}, "This page"), el("b", {}, "No answer"), el("small", {}, x.message))));
    for (const id of ["apps", "house", "server", "map"]) $(id).replaceChildren(el("p", {className: "down"}, "No live numbers right now."));
    return;
  }
  for (const f of [showPath, showApps, showHouse, showServer, showMap]) f(p);
}

function show(title, ...parts) {
  $("dialog-body").replaceChildren(el("h2", {id: "dialog-title"}, title), ...parts.flat().filter(Boolean));
  if (!dialog.open) dialog.showModal();
}
const closer = (text = "Close") => el("button", {type: "button", className: "quiet", onclick: () => dialog.close()}, text);

function openJob(job, values = {}, error = "") {
  const mine = ++watching;
  const fields = job.fields.map((f) => {
    const id = "field-" + f.name;
    const input = f.kind === "select"
      ? el("select", {id, name: f.name}, f.choices.map(([v, t]) => el("option", {value: v, selected: v === (values[f.name] || f.default)}, t)))
      : el("input", {id, name: f.name, type: f.kind, value: (f.kind === "password" ? "" : values[f.name]) || f.default, required: !f.optional, autocomplete: "off", spellcheck: false});
    if (f.kind !== "select") input.setAttribute("autocapitalize", "off");
    if (f.hint) input.setAttribute("aria-describedby", id + "-hint");
    return el("div", {}, el("label", {htmlFor: id}, f.label + (f.optional ? " (optional)" : "")), input, f.hint ? el("span", {className: "hint", id: id + "-hint"}, f.hint) : null);
  });
  const go = el("button", {type: "submit"}, "Preview");
  const form = el("form", {className: "fields"}, fields, error ? el("p", {className: "error", role: "alert"}, error) : null, el("div", {className: "row"}, go, closer("Cancel")));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const filled = Object.fromEntries(new FormData(form));
    go.disabled = true;
    go.textContent = "Working it out…";
    try {
      const {preview} = await api("/api/jobs/" + job.id, filled);
      let p;
      do { await pause(700); if (mine !== watching) return; p = await api("/api/previews/" + preview); } while (p.state === "working");
      if (p.state === "error") throw new Error(p.error);
      showPreview(job, p, filled);
    } catch (x) { if (mine === watching) openJob(job, filled, x.message); }
  });
  show(job.title, el("p", {className: "lead"}, job.about), form);
}

function showPreview(job, p, values) {
  const apply = el("button", {type: "button"}, "Apply");
  const problem = el("p", {className: "error", role: "alert"});
  apply.onclick = async () => {
    apply.disabled = true;
    try { watch((await api("/api/apply", {key: p.key})).run); } catch (x) { problem.textContent = x.message; }
  };
  show(job.title, el("p", {}, el("b", {}, "This will:")), el("ul", {className: "plain"}, p.lines.map((l) => el("li", {}, l))),
    p.warning ? el("div", {className: "callout warn"}, p.warning) : null,
    el("p", {className: "hint"}, "Steps: " + p.steps.map((s) => s.label).join(" → ") + ". " +
      (p.steps.some((s) => s.undo) ? "If one fails, it stops there and offers to undo." : "If one fails, it stops there. There is no automatic undo.")),
    p.detail ? el("details", {className: "notes"}, el("summary", {}, "Full details"), el("pre", {className: "plan", tabIndex: 0}, p.detail)) : null,
    problem, el("div", {className: "row"}, apply, el("button", {type: "button", className: "quiet", onclick: () => openJob(job, values)}, "Back"), closer("Cancel")));
}

async function watch(id) {
  const mine = ++watching;
  let misses = 0;
  while (mine === watching) {
    let r = null;
    try { r = await api("/api/runs/" + id); misses = 0; } catch { misses += 1; }
    if (mine !== watching) return;
    if (r) showRun(r);
    if (r && !["running", "undoing"].includes(r.state)) break;
    if (misses > 30) { show("Lost contact", el("p", {}, "The job may still be running. Reload the page to see it."), closer()); break; }
    await pause(1500);
  }
  refresh();
}

function showRun(r) {
  const busy = ["running", "undoing"].includes(r.state);
  const act = (what) => async (event) => {
    event.target.disabled = true;
    try { await api(`/api/runs/${r.id}/${what}`, {}); if (what === "undo") watch(r.id); else { dialog.close(); refresh(); } }
    catch (x) { event.target.after(el("p", {className: "error", role: "alert"}, x.message)); }
  };
  const stuck = ["failed", "undo failed", "interrupted"].includes(r.state);
  const checking = r.steps.every((s) => s.state === "done") ? "Done. Running the checks…" : r.steps.some((s) => s.state === "failed") ? "It stopped. Running the checks…" : "Working…";
  const words = {done: "Done.", undone: "Undone. Everything is back as it was.", undoing: "Undoing…", running: checking, failed: "It stopped partway.",
    "undo failed": "Some of it could not be undone.", interrupted: "It was interrupted.", "dealt with": "Marked as dealt with."};
  show(r.title, el("p", {role: "status"}, el("b", {}, words[r.state] || r.state)), r.error ? el("p", {className: "error"}, r.error) : null,
    el("ul", {className: "steps-now"}, r.steps.map((s) => el("li", {}, pill(s.state), el("span", {}, s.label, s.note ? el("span", {className: "hint"}, " · " + s.note) : null)))),
    !busy && !stuck && r.state === "done" && r.after ? el("div", {className: "callout"}, el("b", {className: "k"}, "Now you"), r.after) : null,
    el("div", {className: "row"}, stuck && r.can_undo ? el("button", {type: "button", onclick: act("undo")}, "Undo what it did") : null,
      stuck ? el("button", {type: "button", className: "quiet", onclick: act("dismiss")}, "I'll deal with it") : null, closer(busy ? "Close (it keeps going)" : "Close")));
}

dialog.addEventListener("close", () => { watching += 1; });
$("check").onclick = async () => {
  try { await api("/api/check", {}); } catch (x) { $("checked").textContent = x.message; return; }
  do { await refresh(); await pause(2500); } while (state && state.checking);
  location.reload();
};
$("theme").value = document.documentElement.dataset.theme || "";
$("theme").onchange = () => {
  try { localStorage.setItem("theme", $("theme").value); } catch { /* private window: it lasts until the page is reloaded */ }
  if ($("theme").value) document.documentElement.dataset.theme = $("theme").value; else delete document.documentElement.dataset.theme;
};
$("logout").onclick = async () => { await api("/api/logout", {}); location.reload(); };
addEventListener("hashchange", () => { showView(); showLive(); });
showView();
refresh().then(showLive);
setInterval(showLive, 30000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) { showLive(); if (!dialog.open) refresh(); } });
