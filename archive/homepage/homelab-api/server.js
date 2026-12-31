const express = require('express');
const https = require('https');
const app = express();

// ---------------------------------------------------------------------------
// Secrets come from /opt/homelab-api/secrets.env, loaded by systemd
// (EnvironmentFile=). Nothing sensitive lives in this file.
// ---------------------------------------------------------------------------
const REQUIRED = ['OPN_AUTH', 'CRAFTY_TOKEN', 'OMADA_ID', 'OMADA_CLIENT_ID', 'OMADA_CLIENT_SECRET'];
const missing = REQUIRED.filter(k => !process.env[k]);
if (missing.length) console.error('Missing in secrets.env: ' + missing.join(', '));

// ---------------------------------------------------------------------------
// OPNsense
// ---------------------------------------------------------------------------
const OPN_URL = 'https://firewall.example.net';
const OPN_AUTH = process.env.OPN_AUTH;
const agent = new https.Agent({ rejectUnauthorized: false });

async function opnGet(path) {
  const response = await fetch(`${OPN_URL}${path}`, {
    headers: { Authorization: OPN_AUTH },
    agent: agent
  });
  if (!response.ok) throw new Error(`OPNsense ${path} returned ${response.status}`);
  return response.json();
}

// Firewall states per interface, looked up by NAME.
// OPNsense returns this list sorted by count, so array positions are not stable.
app.get('/firewall/states', async (req, res) => {
  try {
    const data = await opnGet('/api/diagnostics/firewall/stats');
    const byName = {};
    for (const item of data) {
      byName[String(item.label).toLowerCase()] = item.value;
    }
    res.json({
      wan: byName['wan'] ?? 0,
      lan: byName['lan'] ?? 0,
      iot: byName['iot'] ?? 0,
      guest: byName['guest'] ?? 0
    });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

app.get('/dhcp/summary', async (req, res) => {
  try {
    const data = await opnGet('/api/kea/leases4/search');
    const leases = data.rows || [];

    res.json({
      total: leases.length,
      lan: leases.filter(l => l.if_name === 'lan').length,
      iot: leases.filter(l => l.if_descr === 'IoT').length,
      guest: leases.filter(l => l.if_descr === 'Guest').length,
      kids: leases.filter(l => l.if_descr === 'Kids').length
    });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// Cached Unbound reporting totals (refreshed at most every 5 minutes).
let totalsCache = null;
let totalsCacheTime = 0;
const TOTALS_TTL_MS = 5 * 60 * 1000;

async function cachedTotals() {
  if (totalsCache && Date.now() - totalsCacheTime < TOTALS_TTL_MS) return totalsCache;
  totalsCache = await opnGet('/api/unbound/overview/totals/500');
  totalsCacheTime = Date.now();
  return totalsCache;
}

// Unbound: cache stats from unbound-control, blocked counts from the
// reporting database. If the blocked lookup fails, cache stats still return.
app.get('/unbound/summary', async (req, res) => {
  try {
    const stats = await opnGet('/api/unbound/diagnostics/stats');
    // Use the all-threads total when present; fall back to thread0.
    const src = (stats.data && (stats.data.total || stats.data.thread0)) || {};
    const queries = parseInt(src.num?.queries) || 0;
    const cachehits = parseInt(src.num?.cachehits) || 0;
    const cachemiss = parseInt(src.num?.cachemiss) || 0;

    const summary = {
      queries,
      cachehits,
      cachemiss,
      hit_ratio: queries ? Math.round((cachehits / queries) * 100) : 0,
      blocked: null,
      blocked_pct: null,
      reported_total: null
    };

    try {
      // Ask for the top 500 blocked domains so threat-list blocks can be summed.
      // This query is heavy on OPNsense (it scans the whole reporting
      // database), so the result is cached for 5 minutes.
      const totals = await cachedTotals();
      const blocked = typeof totals.blocked === 'object'
        ? parseInt(totals.blocked?.total)
        : parseInt(totals.blocked);
      const total = parseInt(totals.total);
      if (!isNaN(blocked)) summary.blocked = blocked;
      if (!isNaN(total)) summary.reported_total = total;
      if (!isNaN(blocked) && total) {
        summary.blocked_pct = Math.round((blocked / total) * 1000) / 10;
      }

      // Threat Intelligence blocks: sum blocked domains whose list name or
      // category mentions "threat". Covers the top 500 blocked domains,
      // which is nearly all of them since threat hits are rare.
      let threatBlocks = 0;
      let threatDomains = 0;
      for (const entry of Object.values(totals.top_blocked || {})) {
        const label = `${entry.blocklist || ''} ${entry.category || ''}`;
        if (/threat/i.test(label)) {
          threatBlocks += parseInt(entry.total) || 0;
          threatDomains++;
        }
      }
      summary.threat_blocks = threatBlocks;
      summary.threat_domains = threatDomains;
    } catch (e) {
      summary.blocked_error = e.message;
    }

    res.json(summary);
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// Raw output of the Unbound reporting totals, for checking field names.
app.get('/debug/unbound-totals', async (req, res) => {
  try {
    res.json(await opnGet('/api/unbound/overview/totals/10'));
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// Blocked lookups grouped by the list that blocked them (top 500 domains).
app.get('/debug/unbound-lists', async (req, res) => {
  try {
    const totals = await cachedTotals();
    const byList = {};
    for (const entry of Object.values(totals.top_blocked || {})) {
      const name = entry.blocklist || 'unknown';
      byList[name] = (byList[name] || 0) + (parseInt(entry.total) || 0);
    }
    res.json(byList);
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// ---------------------------------------------------------------------------
// Crafty / Minecraft
// ---------------------------------------------------------------------------
const CRAFTY_URL = 'https://crafty.example.net';
const CRAFTY_TOKEN = process.env.CRAFTY_TOKEN;
const CREATIVE_UUID = "00000000-0000-0000-0000-000000000001";
const SURVIVAL_UUID = '00000000-0000-0000-0000-000000000002';

function countPlayers(lines) {
  const online = new Set();
  for (const line of Array.isArray(lines) ? lines : []) {
    const text = String(line);
    if (text.includes("Starting Server")) { online.clear(); continue; }
    const on = text.match(/Player connected: (.+?), xuid/);
    if (on) { online.add(on[1]); continue; }
    const off = text.match(/Player disconnected: (.+?), xuid/);
    if (off) online.delete(off[1]);
  }
  return online.size;
}

async function craftyServer(uuid, res) {
  try {
    const response = await fetch(`${CRAFTY_URL}/api/v2/servers/${uuid}/stats`, {
      headers: { Authorization: `Bearer ${CRAFTY_TOKEN}` },
      agent: agent
    });
    const data = await response.json();
    const d = data.data;
    let players = 0;
    if (d.running) {
      const logsResponse = await fetch(`${CRAFTY_URL}/api/v2/servers/${uuid}/logs`, {
        headers: { Authorization: `Bearer ${CRAFTY_TOKEN}` },
        agent: agent
      });
      const logs = await logsResponse.json();
      players = countPlayers(logs.data);
    }
    res.json({
      name: d.server_id.server_name,
      status: d.running ? 'Online' : 'Offline',
      players,
      max_players: d.max,
      version: d.version,
      // "Paper 26.2" -> "26.2", so the value fits on one line
      version_short: String(d.version || '').replace(/^\s*\S+\s+(?=\d)/, ''),
      mem_percent: d.mem_percent,
      crashed: d.crashed
    });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
}

app.get('/minecraft/creative', (req, res) => craftyServer(CREATIVE_UUID, res));
app.get('/minecraft/survival', (req, res) => craftyServer(SURVIVAL_UUID, res));

// ---------------------------------------------------------------------------
// Omada (Open API, client-credentials mode, viewer role)
// ---------------------------------------------------------------------------
const OMADA_URL = 'https://omada.example.net';
const OMADA_ID = process.env.OMADA_ID;
const OMADA_CLIENT_ID = process.env.OMADA_CLIENT_ID;
const OMADA_CLIENT_SECRET = process.env.OMADA_CLIENT_SECRET;
const OMADA_SITE_NAME = 'Example Network';

let omadaToken = null;
let omadaTokenExpires = 0;
let omadaSiteId = null;

async function omadaAuth(force = false) {
  if (!force && omadaToken && Date.now() < omadaTokenExpires) return omadaToken;
  const r = await fetch(`${OMADA_URL}/openapi/authorize/token?grant_type=client_credentials`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      omadacId: OMADA_ID,
      client_id: OMADA_CLIENT_ID,
      client_secret: OMADA_CLIENT_SECRET
    })
  });
  const j = await r.json();
  if (j.errorCode !== 0) throw new Error(`Omada auth failed: ${j.msg} (${j.errorCode})`);
  omadaToken = j.result.accessToken;
  // Refresh 5 minutes before the token actually expires.
  omadaTokenExpires = Date.now() + ((j.result.expiresIn || 7200) - 300) * 1000;
  return omadaToken;
}

async function omadaGet(path, retried = false) {
  const token = await omadaAuth();
  const r = await fetch(`${OMADA_URL}/openapi/v1/${OMADA_ID}${path}`, {
    headers: { Authorization: `AccessToken=${token}` }
  });
  const j = await r.json();
  if (j.errorCode !== 0) {
    // Token may have expired early; re-authenticate once and retry.
    if (!retried) {
      await omadaAuth(true);
      return omadaGet(path, true);
    }
    throw new Error(`Omada ${path}: ${j.msg} (${j.errorCode})`);
  }
  return j.result;
}

async function omadaSite() {
  if (omadaSiteId) return omadaSiteId;
  const res = await omadaGet('/sites?page=1&pageSize=100');
  const sites = res.data || [];
  const site = sites.find(s => s.name === OMADA_SITE_NAME) || sites[0];
  if (!site) throw new Error('No Omada sites visible to this API app');
  omadaSiteId = site.siteId;
  return omadaSiteId;
}

// radioId: 0 = 2.4 GHz, 1 = 5 GHz, 2 = 5 GHz (second radio), 3 = 6 GHz
function omadaBand(c) {
  const map = { 0: '2g', 1: '5g', 2: '5g', 3: '6g' };
  if (typeof c.radioId === 'number' && map[c.radioId]) return map[c.radioId];
  return 'unknown';
}

// Clients per band, plus channel utilization per band.
// Utilization = tx + rx + interference (% of airtime busy) on each radio.
// With two APs, each band reports the BUSIEST AP, since that's where
// congestion would show up first.
app.get('/omada/radios', async (req, res) => {
  try {
    const site = await omadaSite();

    // Clients per band
    const clientsRes = await omadaGet(`/sites/${site}/clients?page=1&pageSize=1000`);
    const clients = clientsRes.data || [];
    const wireless = clients.filter(c => c.wireless);
    const counts = { '2g': 0, '5g': 0, '6g': 0, unknown: 0 };
    for (const c of wireless) counts[omadaBand(c)]++;

    // Channel utilization per band (busiest AP)
    const devRes = await omadaGet(`/sites/${site}/devices?page=1&pageSize=100`);
    const aps = (devRes.data || []).filter(d => d.type === 'ap' && d.status === 1);
    const util = { '2g': null, '5g': null, '6g': null };

    for (const ap of aps) {
      try {
        const r = await omadaGet(`/sites/${site}/aps/${ap.mac}/radios`);
        for (const band of ['2g', '5g', '6g']) {
          const w = r[`wp${band}`];
          if (!w) continue;
          const busy = (w.txUtil || 0) + (w.rxUtil || 0) + (w.interUtil || 0);
          if (util[band] === null || busy > util[band]) util[band] = busy;
        }
      } catch (e) {
        // Skip an AP that fails; the others still report.
      }
    }

    res.json({
      clients_2g: counts['2g'],
      clients_5g: counts['5g'],
      clients_6g: counts['6g'],
      clients_unknown: counts.unknown,
      wireless: wireless.length,
      wired: clients.length - wireless.length,
      aps_online: aps.length,
      util_2g: util['2g'],
      util_5g: util['5g'],
      util_6g: util['6g']
    });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// Discovery: shows what this controller version actually returns,
// so the radio card can be built on real field names.
app.get('/debug/omada', async (req, res) => {
  const out = {};
  try {
    const site = await omadaSite();
    out.siteId = site;

    const devRes = await omadaGet(`/sites/${site}/devices?page=1&pageSize=100`);
    const devices = devRes.data || devRes || [];
    out.devices = devices.map(d => ({ name: d.name, type: d.type, mac: d.mac, status: d.status }));
    out.firstDeviceRaw = devices[0] || null;

    const ap = devices.find(d => d.type === 'ap');
    if (ap) {
      try {
        out.firstApRadios = await omadaGet(`/sites/${site}/aps/${ap.mac}/radios`);
      } catch (e) {
        out.firstApRadiosError = e.message;
      }
    }

    try {
      const clientsRes = await omadaGet(`/sites/${site}/clients?page=1&pageSize=1000`);
      const clients = clientsRes.data || [];
      out.clientCount = clients.length;
      out.sampleWirelessClient = clients.find(c => c.wireless) || null;
    } catch (e) {
      out.clientsError = e.message;
    }

    res.json(out);
  } catch (err) {
    out.error = err.message;
    res.status(500).json(out);
  }
});

// ---------------------------------------------------------------------------
// Speedtest (results written by /opt/homelab-api/speedtest.sh via cron)
// ---------------------------------------------------------------------------
const fs = require('fs');
const SPEEDTEST_FILE = '/opt/homelab-api/speedtest.json';

app.get('/speedtest', (req, res) => {
  try {
    const raw = JSON.parse(fs.readFileSync(SPEEDTEST_FILE, 'utf8'));
    const toMbps = bw => Math.round((bw * 8) / 1e6);
    const ageMin = Math.round((Date.now() - new Date(raw.timestamp).getTime()) / 60000);
    res.json({
      download: toMbps(raw.download.bandwidth),
      upload: toMbps(raw.upload.bandwidth),
      ping: Math.round(raw.ping.latency * 10) / 10,
      server: raw.server?.name || null,
      age: ageMin < 60 ? `${ageMin}m ago` : `${Math.round(ageMin / 60)}h ago`
    });
  } catch (err) {
    res.status(500).json({ error: 'No speedtest result yet: ' + err.message });
  }
});

// ---------------------------------------------------------------------------
// Household: weather forecast (Open-Meteo, no account/key) and trash day
// ---------------------------------------------------------------------------
const LAT = 0;
const LON = 0;
const TZ = 'Etc/UTC';

function weatherEmoji(code) {
  if (code === 0) return '☀️';
  if (code <= 2) return '🌤️';
  if (code === 3) return '☁️';
  if (code === 45 || code === 48) return '🌫️';
  if (code >= 51 && code <= 57) return '🌦️';
  if (code >= 61 && code <= 67) return '🌧️';
  if (code >= 71 && code <= 77) return '❄️';
  if (code >= 80 && code <= 82) return '🌧️';
  if (code >= 85 && code <= 86) return '🌨️';
  if (code >= 95) return '⛈️';
  return '🌡️';
}

let forecastCache = null;
let forecastCacheTime = 0;

app.get('/household/forecast', async (req, res) => {
  try {
    if (!forecastCache || Date.now() - forecastCacheTime > 30 * 60 * 1000) {
      const url = 'https://api.open-meteo.com/v1/forecast'
        + `?latitude=${LAT}&longitude=${LON}`
        + '&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max'
        + `&temperature_unit=fahrenheit&timezone=${encodeURIComponent(TZ)}&forecast_days=2`;
      const r = await fetch(url);
      forecastCache = await r.json();
      forecastCacheTime = Date.now();
    }
    const d = forecastCache.daily;
    const day = i =>
      `${weatherEmoji(d.weather_code[i])} ${Math.round(d.temperature_2m_max[i])}° / ${Math.round(d.temperature_2m_min[i])}°`;
    res.json({
      today: day(0),
      tomorrow: day(1),
      rain_today: d.precipitation_probability_max[0],
      rain_tomorrow: d.precipitation_probability_max[1]
    });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// Trash and recycling: set your own day.
const TRASH_DAY = 0; // 0 = Sunday ... 6 = Saturday

app.get('/household/trash', (req, res) => {
  const now = new Date(new Date().toLocaleString('en-US', { timeZone: TZ }));
  const daysUntil = (TRASH_DAY - now.getDay() + 7) % 7;
  let when;
  if (daysUntil === 0) when = 'Today';
  else if (daysUntil === 1) when = 'Tomorrow';
  else when = `In ${daysUntil} days`;
  res.json({
    when,
    days_until: daysUntil,
    reminder: daysUntil === 1 ? 'Put cans out tonight' : (daysUntil === 0 ? 'Pickup today' : 'Nothing yet')
  });
});
// ---------------------------------------------------------------------------
// Tailscale (OAuth client, read-only scopes: devices:core:read,
// devices:routes:read). OAuth clients never expire; the short-lived access
// token they hand out is refreshed automatically below.
// Secrets: TS_CLIENT_ID and TS_CLIENT_SECRET in secrets.env.
// ---------------------------------------------------------------------------
const TS_API = 'https://api.tailscale.com/api/v2';
const TS_CLIENT_ID = process.env.TS_CLIENT_ID;
const TS_CLIENT_SECRET = process.env.TS_CLIENT_SECRET;
const TS_ROUTER = 'tailscale';            // hostname of the Tailscale container
const TS_SUBNET = '10.0.10.0/24';       // route the router should carry
const TS_CACHE_MS = 2 * 60 * 1000;        // the card doesn't need to be faster

if (!TS_CLIENT_ID || !TS_CLIENT_SECRET) {
  console.error('Tailscale card disabled: TS_CLIENT_ID / TS_CLIENT_SECRET missing in secrets.env');
}

let tsToken = null;
let tsTokenExpires = 0;

// Swap the OAuth client for a short-lived API token (valid ~1 hour).
async function tsAuth() {
  if (tsToken && Date.now() < tsTokenExpires) return tsToken;
  const r = await fetch(`${TS_API}/oauth/token`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({
      client_id: TS_CLIENT_ID,
      client_secret: TS_CLIENT_SECRET,
      grant_type: 'client_credentials'
    })
  });
  if (!r.ok) throw new Error(`Tailscale auth returned ${r.status}`);
  const j = await r.json();
  tsToken = j.access_token;
  // Refresh 5 minutes before the token actually expires.
  tsTokenExpires = Date.now() + ((j.expires_in || 3600) - 300) * 1000;
  return tsToken;
}

async function tsDevices() {
  const token = await tsAuth();
  const r = await fetch(`${TS_API}/tailnet/-/devices?fields=all`, {
    headers: { Authorization: `Bearer ${token}` }
  });
  if (!r.ok) throw new Error(`Tailscale devices returned ${r.status}`);
  return (await r.json()).devices || [];
}

// Online = connected to Tailscale's control server right now. Older API
// responses lack connectedToControl, so fall back to "seen in last 5 min".
function tsOnline(d) {
  if (typeof d.connectedToControl === 'boolean') return d.connectedToControl;
  return Date.now() - Date.parse(d.lastSeen) < 5 * 60 * 1000;
}

function tsAge(lastSeen) {
  const min = Math.round((Date.now() - Date.parse(lastSeen)) / 60000);
  if (isNaN(min)) return 'unknown';
  if (min < 1) return 'now';
  if (min < 60) return `${min}m ago`;
  if (min < 1440) return `${Math.round(min / 60)}h ago`;
  return `${Math.round(min / 1440)}d ago`;
}

let tsCache = null;
let tsCacheTime = 0;

// Router health, approved routes, and device counts for the Homepage card.
app.get('/tailscale/summary', async (req, res) => {
  try {
    if (!tsCache || Date.now() - tsCacheTime > TS_CACHE_MS) {
      const devices = await tsDevices();
      const router = devices.find(d => d.hostname === TS_ROUTER);
      const routes = router?.enabledRoutes || [];
      const subnetOk = routes.includes(TS_SUBNET);
      const exitOk = routes.includes('0.0.0.0/0');
      const routerOnline = router ? tsOnline(router) : false;

      tsCache = {
        router: !router ? 'Missing' : (routerOnline ? 'Online' : 'Offline'),
        router_seen: router ? (routerOnline ? 'now' : tsAge(router.lastSeen)) : null,
        subnet: subnetOk ? 'Approved' : 'Not approved',
        exit_node: exitOk ? 'Approved' : 'Not approved',
        // "OK" when both are approved; otherwise name what's still working
        routes: subnetOk && exitOk ? 'OK' : (subnetOk ? 'Subnet' : (exitOk ? 'Exit' : 'None')),
        devices_online: devices.filter(tsOnline).length,
        devices_total: devices.length,
        devices: `${devices.filter(tsOnline).length} / ${devices.length}`,
        // Devices or users waiting on you in the admin console
        pending: devices.filter(d => d.authorized === false).length,
        router_update: router?.updateAvailable ? 'Available' : 'Current',
        router_version: router?.clientVersion?.split('-')[0] || null
      };
      tsCacheTime = Date.now();
    }
    res.json(tsCache);
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

try { require('./status-routes')(app); } catch (e) { console.error('status-routes not loaded:', e.message); }
app.listen(3001, '127.0.0.1', () => {
  console.log('Homelab API running on port 3001');
});

// Family chalkboard (port 3002, proxied by NPM)
