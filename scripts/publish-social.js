#!/usr/bin/env node
// Publishes due rows from the Google Sheet queue to Instagram and the Facebook Page.
// No dependencies. Configured by environment variables (see .github/workflows/publish-social.yml).

const SHEET_CSV_URL = process.env.SHEET_CSV_URL || '';
const PAGE_TOKEN = process.env.META_PAGE_TOKEN || '';
const PAGE_ID = process.env.META_PAGE_ID || '';
const IG_ID = process.env.META_IG_USER_ID || '';
const GRAPH = process.env.GRAPH_VERSION || 'v25.0';
const DRY = (process.env.DRY_RUN || '').toLowerCase() === 'true' || process.env.DRY_RUN === '1';
const AUTO_COMMIT = process.env.AUTO_COMMIT === '1';
const STATE_PATH = process.env.STATE_PATH || 'state/published.json';
const TZ = 'Africa/Cairo';

const fs = require('fs');
const { execSync } = require('child_process');

function log(...a) { console.log(new Date().toISOString(), ...a); }

function parseCsv(text) {
  const rows = [];
  let row = [], field = '', inQ = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (inQ) {
      if (c === '"') {
        if (text[i + 1] === '"') { field += '"'; i++; } else { inQ = false; }
      } else field += c;
    } else if (c === '"') inQ = true;
    else if (c === ',') { row.push(field); field = ''; }
    else if (c === '\n') { row.push(field); rows.push(row); row = []; field = ''; }
    else if (c === '\r') { /* skip */ }
    else field += c;
  }
  if (field.length || row.length) { row.push(field); rows.push(row); }
  return rows.filter(r => r.some(v => String(v).trim() !== ''));
}

function tzOffsetMs(date) {
  const dtf = new Intl.DateTimeFormat('en-US', {
    timeZone: TZ, hour12: false,
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit',
  });
  const p = Object.fromEntries(dtf.formatToParts(date).map(x => [x.type, x.value]));
  const asUtc = Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour % 24, +p.minute, +p.second);
  return asUtc - date.getTime();
}

function cairoToUtc(dateStr, timeStr) {
  const dm = String(dateStr).trim().match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!dm) return null;
  const tm = String(timeStr).trim().match(/^(\d{1,2}):(\d{2})/);
  if (!tm) return null;
  const guess = Date.UTC(+dm[1], +dm[2] - 1, +dm[3], +tm[1], +tm[2], 0);
  let ts = guess - tzOffsetMs(new Date(guess));
  ts = guess - tzOffsetMs(new Date(ts));
  return new Date(ts);
}

function isVideo(row) {
  if (/reel|video/i.test(row.format)) return true;
  return /\.(mp4|mov|m4v)(\?|$)/i.test(row.mediaUrl);
}

async function graphPost(path, params) {
  const url = `https://graph.facebook.com/${GRAPH}/${path}`;
  const body = new URLSearchParams({ ...params, access_token: PAGE_TOKEN });
  const res = await fetch(url, { method: 'POST', body });
  const json = await res.json().catch(() => ({}));
  if (!res.ok || json.error) {
    const e = json.error || {};
    throw new Error(`Graph ${path} failed: ${e.message || res.status} (code ${e.code || '?'}${e.error_subcode ? '/' + e.error_subcode : ''})`);
  }
  return json;
}

async function graphGet(path, params) {
  const qs = new URLSearchParams({ ...params, access_token: PAGE_TOKEN });
  const res = await fetch(`https://graph.facebook.com/${GRAPH}/${path}?${qs}`);
  const json = await res.json().catch(() => ({}));
  if (!res.ok || json.error) {
    const e = json.error || {};
    throw new Error(`Graph GET ${path} failed: ${e.message || res.status} (code ${e.code || '?'})`);
  }
  return json;
}

const sleep = ms => new Promise(r => setTimeout(r, ms));

async function waitForContainer(id, tries = 60, everyMs = 10000) {
  for (let i = 0; i < tries; i++) {
    const st = await graphGet(id, { fields: 'status_code,status' });
    if (st.status_code === 'FINISHED') return;
    if (st.status_code === 'ERROR' || st.status_code === 'EXPIRED') {
      throw new Error(`Instagram container ${st.status_code}: ${st.status || ''}`);
    }
    await sleep(everyMs);
  }
  throw new Error('Instagram container did not finish in time');
}

async function publishInstagram(row) {
  if (!IG_ID) throw new Error('META_IG_USER_ID is not set');
  const params = { caption: row.caption };
  if (isVideo(row)) {
    params.media_type = 'REELS';
    params.video_url = row.mediaUrl;
    params.share_to_feed = 'true';
  } else {
    params.image_url = row.mediaUrl;
  }
  if (DRY) return `dry-run: would create Instagram ${isVideo(row) ? 'Reel' : 'image'} container`;
  const container = await graphPost(`${IG_ID}/media`, params);
  if (isVideo(row)) await waitForContainer(container.id);
  const published = await graphPost(`${IG_ID}/media_publish`, { creation_id: container.id });
  return published.id;
}

async function publishFacebook(row) {
  if (!PAGE_ID) throw new Error('META_PAGE_ID is not set');
  if (DRY) return `dry-run: would post ${isVideo(row) ? 'video' : 'photo'} to the Page`;
  const out = isVideo(row)
    ? await graphPost(`${PAGE_ID}/videos`, { file_url: row.mediaUrl, description: row.caption })
    : await graphPost(`${PAGE_ID}/photos`, { url: row.mediaUrl, message: row.caption });
  return out.id || out.post_id || 'ok';
}

function loadState() {
  try { return JSON.parse(fs.readFileSync(STATE_PATH, 'utf8')); } catch { return {}; }
}

function saveState(state) {
  fs.mkdirSync(require('path').dirname(STATE_PATH), { recursive: true });
  fs.writeFileSync(STATE_PATH, JSON.stringify(state, null, 2) + '\n');
}

function commitState(message) {
  if (!AUTO_COMMIT) return;
  try {
    execSync(`git add ${STATE_PATH} && (git diff --quiet --cached || git commit -m ${JSON.stringify(message)}) && git push`, { stdio: 'inherit' });
  } catch (e) {
    log('state commit failed:', e.message);
  }
}

async function main() {
  if (!SHEET_CSV_URL) throw new Error('SHEET_CSV_URL is not set');
  const res = await fetch(SHEET_CSV_URL, { redirect: 'follow' });
  if (!res.ok) throw new Error(`Sheet fetch failed: HTTP ${res.status}`);
  const rows = parseCsv(await res.text());
  if (!rows.length) { log('sheet is empty'); return; }

  const header = rows[0].map(h => String(h).trim());
  const idx = name => header.indexOf(name);
  const col = { id: idx('م'), date: idx('التاريخ'), time: idx('الوقت'), platforms: idx('المنصات'), format: idx('النوع'), media: idx('لينك الميديا'), caption: idx('الكابشن'), status: idx('الحالة') };
  const missing = Object.entries(col).filter(([, v]) => v < 0).map(([k]) => k);
  if (missing.length) throw new Error('Missing sheet columns: ' + missing.join(', '));

  const state = loadState();
  const now = Date.now();
  let published = 0;

  for (const r of rows.slice(1)) {
    const row = {
      id: String(r[col.id] || '').trim(),
      date: String(r[col.date] || '').trim(),
      time: String(r[col.time] || '').trim(),
      platforms: String(r[col.platforms] || '').trim(),
      format: String(r[col.format] || '').trim(),
      mediaUrl: String(r[col.media] || '').trim(),
      caption: String(r[col.caption] || ''),
      status: String(r[col.status] || '').trim(),
    };
    if (!row.id) continue;
    if (row.status.toLowerCase() !== 'queued') continue;
    if (state[row.id] && state[row.id].done) continue;

    const due = cairoToUtc(row.date, row.time);
    if (!due) { log(`${row.id}: bad date/time (${row.date} ${row.time}), skipped`); continue; }
    if (due.getTime() > now) { log(`${row.id}: due ${due.toISOString()}, waiting`); continue; }
    if (!row.mediaUrl.startsWith('https://')) { log(`${row.id}: media link must be https, skipped`); continue; }

    log(`${row.id}: publishing to ${row.platforms}`);
    state[row.id] = { startedAt: new Date().toISOString(), dueAt: due.toISOString(), results: {} };
    saveState(state);
    commitState(`${row.id}: publishing`);

    const targets = row.platforms.split(',').map(s => s.trim().toLowerCase()).filter(Boolean);
    const failures = [];
    for (const t of targets) {
      try {
        if (t === 'instagram' || t === 'ig') state[row.id].results.instagram = await publishInstagram(row);
        else if (t === 'facebook' || t === 'fb' || t === 'page') state[row.id].results.facebook = await publishFacebook(row);
        else failures.push(`${t}: unknown platform`);
      } catch (e) {
        failures.push(`${t}: ${e.message}`);
        state[row.id].results[t] = 'ERROR: ' + e.message;
      }
    }
    state[row.id].done = failures.length === 0;
    state[row.id].finishedAt = new Date().toISOString();
    if (failures.length) state[row.id].errors = failures;
    saveState(state);
    commitState(`${row.id}: ${failures.length ? 'failed' : 'published'}`);
    if (!failures.length) published++;
    log(`${row.id}: ${failures.length ? 'FAILED ' + failures.join(' | ') : 'published ' + JSON.stringify(state[row.id].results)}`);
  }
  log(`done. published ${published} row(s).`);
}

main().catch(e => { console.error('FATAL:', e.message); process.exit(1); });
