// status-routes.js: Family Chalkboard and backup status for the Homepage dashboard.
// Loaded from server.js:   require('./status-routes')(app);
//
// Optional settings (secrets.env):
//   SYNCTHING_API_KEY   API key of the Syncthing instance in this container
//   SYNCTHING_URL       default http://127.0.0.1:8384
//   SYNCTHING_FOLDER    default homepage-backup
//   CHALKBOARD_URL      default http://127.0.0.1:3002
//   CHALKBOARD_DIR      default /opt/family-chalk-planner
//   BACKUP_DIR          default /opt/homelab-api/backup
'use strict';

const fs = require('fs');
const path = require('path');
const { execFile } = require('child_process');

const CHALK_URL = process.env.CHALKBOARD_URL || 'http://127.0.0.1:3002';
const CHALK_DIR = process.env.CHALKBOARD_DIR || '/opt/family-chalk-planner';
const CHALK_UNIT = 'family-chalk-planner';
const BACKUP_DIR = process.env.BACKUP_DIR || '/opt/homelab-api/backup';
const CHALK_BACKUP_DIR = process.env.CHALKBOARD_BACKUP_DIR || '/opt/homelab-api/backup';
const ST_URL = process.env.SYNCTHING_URL || 'http://127.0.0.1:8384';
const ST_KEY = process.env.SYNCTHING_API_KEY || '';
const ST_FOLDER = process.env.SYNCTHING_FOLDER || 'homepage-backup';

const STALE_HOURS = 26;      // a nightly job older than this gets a warning
const CACHE_MS = 60 * 1000;  // answer Homepage from a 1-minute cache

function ago(ms) {
  const m = Math.max(0, Math.round(ms / 60000));
  if (m < 60) return `${m}m`;
  const h = Math.round(m / 60);
  if (h < 48) return `${h}h`;
  return `${Math.round(h / 24)}d`;
}

function newest(re, dir = BACKUP_DIR) {
  try {
    let best = null;
    for (const f of fs.readdirSync(dir)) {
      if (!re.test(f)) continue;
      const t = fs.statSync(path.join(dir, f)).mtimeMs;
      if (best === null || t > best) best = t;
    }
    return best;
  } catch {
    return null;
  }
}

function freshness(t) {
  if (!t) return '⚠️ none';
  const age = Date.now() - t;
  return `${age > STALE_HOURS * 3600e3 ? '⚠️' : '✓'} ${ago(age)}`;
}

function serviceInfo(unit) {
  return new Promise(resolve => {
    execFile('systemctl', ['show', unit, '--timestamp=unix', '-p', 'ActiveState', '-p', 'ActiveEnterTimestamp'],
      { timeout: 3000 }, (err, out) => {
        if (err) return resolve(null);
        const kv = Object.fromEntries(out.trim().split('\n').map(l => {
          const i = l.indexOf('=');
          return [l.slice(0, i), l.slice(i + 1)];
        }));
        const secs = Number(String(kv.ActiveEnterTimestamp || '').replace(/^@/, ''));
        resolve({ state: kv.ActiveState, since: secs > 0 ? secs * 1000 : null });
      });
  });
}

function chalkVersion() {
  try {
    return 'v' + JSON.parse(fs.readFileSync(path.join(CHALK_DIR, 'package.json'), 'utf8')).version;
  } catch {
    return '?';
  }
}

async function chalkboardStatus() {
  let up = false;
  try {
    const r = await fetch(`${CHALK_URL}/api/today`, { signal: AbortSignal.timeout(3000) });
    up = r.ok;
  } catch { /* down */ }
  const svc = await serviceInfo(CHALK_UNIT);
  return {
    status: up ? '✓ online' : '⚠️ down',
    version: chalkVersion(),
    uptime: svc && svc.state === 'active' && svc.since ? ago(Date.now() - svc.since) : (svc ? svc.state : '?'),
  };
}

async function syncStatus() {
  if (!ST_KEY) return 'no key';
  const get = p => fetch(`${ST_URL}${p}`, { headers: { 'X-API-Key': ST_KEY }, signal: AbortSignal.timeout(3000) })
    .then(r => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))));
  try {
    const q = `folder=${encodeURIComponent(ST_FOLDER)}`;
    const [st, comp] = await Promise.all([get(`/rest/db/status?${q}`), get(`/rest/db/completion?${q}`)]);
    if (st.state === 'error' || st.errors > 0) return '⚠️ error';
    if (comp.completion >= 100) return '✓ synced';
    return `↻ ${Math.floor(comp.completion)}%`;
  } catch {
    return '⚠️ offline';
  }
}

const STATUS_FILE = process.env.BACKUP_STATUS_FILE || '/opt/homelab-api/backup-status/status.json';

function tile(epochSec) {
  if (!epochSec) return '⚠️ none';
  const age = Date.now() - epochSec * 1000;
  return `${age > STALE_HOURS * 3600e3 ? '⚠️' : '✓'} ${ago(age)}`;
}

async function backupsStatus() {
  let r = null;
  try { r = JSON.parse(fs.readFileSync(STATUS_FILE, 'utf8')); } catch { /* no data yet */ }
  const remote = k => (r ? tile(r[k]) : '⚠️ no data');
  return {
    chalkboard: remote('chalkboard'),
    ha: remote('ha'),
    firewall: remote('firewall'),
    offsite: remote('offsite'),
    // kept for reference
    db: freshness(newest(/^chalkboard-\d{4}-\d{2}-\d{2}\.db$/, CHALK_BACKUP_DIR)),
    configs: freshness(newest(/^config-\d{4}-\d{2}-\d{2}\.tar\.gz$/)),
    sync: await syncStatus(),
  };
}

function cached(fn) {
  let at = 0, value = null, pending = null;
  return async () => {
    if (value && Date.now() - at < CACHE_MS) return value;
    if (!pending) pending = fn().then(v => { value = v; at = Date.now(); return v; }).finally(() => { pending = null; });
    return pending;
  };
}

module.exports = function statusRoutes(app) {
  const chalk = cached(chalkboardStatus);
  const backups = cached(backupsStatus);
  app.get('/chalkboard/status', async (req, res) => res.json(await chalk()));
  app.get('/backups/status', async (req, res) => res.json(await backups()));
};
