#!/usr/bin/env node
// Publishes due rows from the Google Sheet queue to Instagram and the Facebook Page.
// No npm dependencies.
//
// Auth: GitHub Actions issues an OIDC token (permissions: id-token: write). The script
// exchanges it through Workload Identity Federation for the coach-gado-publisher
// service account and uses that to read the queue and the private config sheet.
// There are no long-lived keys and no repository secrets.

const PROJECT_NUMBER = '1082764623671';
const POOL_ID = 'github';
const PROVIDER_ID = 'github-actions';
const SERVICE_ACCOUNT = 'coach-gado-publisher@operating-day-516700-c3.iam.gserviceaccount.com';

const QUEUE_SHEET_ID = process.env.QUEUE_SHEET_ID || '1l4RxkQPSRamDytnBuTC24LEsXfTsc8gYtQcjkVyN7L0';
const QUEUE_TAB = 'Queue';
const CONFIG_SHEET_ID = process.env.CONFIG_SHEET_ID || '16wFh1ZEt2YtBzKs8L8kIiTq6t5J4L6dN7e69XqLwpfg';
const CONFIG_TAB = 'Config';

const GRAPH_VERSION = process.env.GRAPH_VERSION || 'v25.0';
const TZ = 'Africa/Cairo';
const DRY = /^(1|true|yes)$/i.test(process.env.DRY_RUN || '');

// Sheet columns A..J, in order.
const HEADER = ['م', 'التاريخ', 'الوقت', 'المنصات', 'النوع', 'لينك الميديا', 'الكابشن', 'الحالة', 'النتيجة', 'ملاحظات'];
const COL = { id: 0, date: 1, time: 2, platforms: 3, format: 4, media: 5, caption: 6, status: 7, result: 8, notes: 9 };

// A row is published when الحالة holds one of these.
const READY = ['queued', 'pending', 'scheduled', 'مجدول', 'جاهز', 'بانتظار النشر'];
// Written back by this script.
const STATUS_WORKING = 'جارٍ النشر';
const STATUS_DONE = 'تم النشر';
const STATUS_FAILED = 'فشل';

function log(...a) { console.log(new Date().toISOString(), ...a); }
const sleep = ms => new Promise(r => setTimeout(r, ms));

/* ---------- Google auth: OIDC -> Workload Identity Federation ---------- */

async function googleToken() {
  if (process.env.GOOGLE_ACCESS_TOKEN) return process.env.GOOGLE_ACCESS_TOKEN;

  const idUrl = process.env.ACTIONS_ID_TOKEN_REQUEST_URL;
  const idReqToken = process.env.ACTIONS_ID_TOKEN_REQUEST_TOKEN;
  if (!idUrl || !idReqToken) {
    throw new Error('No Google credentials. Run inside GitHub Actions with "permissions: id-token: write", or set GOOGLE_ACCESS_TOKEN for a local test.');
  }

  const audience = `//iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${POOL_ID}/providers/${PROVIDER_ID}`;
  const sep = idUrl.includes('?') ? '&' : '?';
  const idRes = await fetch(`${idUrl}${sep}audience=${encodeURIComponent(audience)}`, {
    headers: { Authorization: `bearer ${idReqToken}` },
  });
  const idJson = await idRes.json().catch(() => ({}));
  if (!idJson.value) throw new Error('Could not get the GitHub OIDC token: ' + JSON.stringify(idJson));

  const stsRes = await fetch('https://sts.googleapis.com/v1/token', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      audience,
      grantType: 'urn:ietf:params:oauth:grant-type:token-exchange',
      requestedTokenType: 'urn:ietf:params:oauth:token-type:access_token',
      scope: 'https://www.googleapis.com/auth/cloud-platform',
      subjectTokenType: 'urn:ietf:params:oauth:token-type:jwt',
      subjectToken: idJson.value,
    }),
  });
  const sts = await stsRes.json().catch(() => ({}));
  if (!sts.access_token) throw new Error('Workload Identity Federation exchange failed: ' + JSON.stringify(sts));

  const iamRes = await fetch(
    `https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/${SERVICE_ACCOUNT}:generateAccessToken`,
    {
      method: 'POST',
      headers: { Authorization: `Bearer ${sts.access_token}`, 'Content-Type': 'application/json' },
      body: JSON.stringify({ scope: ['https://www.googleapis.com/auth/spreadsheets'] }),
    }
  );
  const iam = await iamRes.json().catch(() => ({}));
  if (!iam.accessToken) throw new Error('Service account token request failed: ' + JSON.stringify(iam));
  return iam.accessToken;
}

/* ---------- Sheets ---------- */

async function sheetGet(token, sheetId, range) {
  const url = `https://sheets.googleapis.com/v4/spreadsheets/${sheetId}/values/${encodeURIComponent(range)}?valueRenderOption=FORMATTED_VALUE`;
  const res = await fetch(url, { headers: { Authorization: `Bearer ${token}` } });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(`Reading ${range} failed: ${(json.error && json.error.message) || res.status}`);
  return json.values || [];
}

async function sheetWrite(token, sheetId, data) {
  const res = await fetch(`https://sheets.googleapis.com/v4/spreadsheets/${sheetId}/values:batchUpdate`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({ valueInputOption: 'RAW', data }),
  });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(`Writing results failed: ${(json.error && json.error.message) || res.status}`);
  return json;
}

async function loadConfig(token) {
  const rows = await sheetGet(token, CONFIG_SHEET_ID, `${CONFIG_TAB}!A1:B30`);
  const cfg = {};
  for (const r of rows) {
    const k = String((r && r[0]) || '').trim();
    if (k) cfg[k] = String((r && r[1]) || '').trim();
  }
  return cfg;
}

/* ---------- Date and time ---------- */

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

// Cairo wall-clock date + time to a real instant.
function cairoToUtc(dateStr, timeStr) {
  const d = String(dateStr || '').trim();
  const t = String(timeStr || '').trim();
  let dm = d.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
  let y, mo, day;
  if (dm) { y = +dm[1]; mo = +dm[2]; day = +dm[3]; }
  else {
    dm = d.match(/^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})$/); // day/month/year
    if (!dm) return null;
    day = +dm[1]; mo = +dm[2]; y = +dm[3];
  }
  const tm = t.match(/^(\d{1,2}):(\d{2})(?::\d{2})?\s*([AaPp][Mm])?$/);
  if (!tm) return null;
  let h = +tm[1];
  const mi = +tm[2];
  if (tm[3]) {
    if (h === 12) h = 0;
    if (/[Pp]/.test(tm[3])) h += 12;
  }
  if (mo < 1 || mo > 12 || day < 1 || day > 31 || h > 23 || mi > 59) return null;
  const guess = Date.UTC(y, mo - 1, day, h, mi, 0);
  let ts = guess - tzOffsetMs(new Date(guess));
  ts = guess - tzOffsetMs(new Date(ts));
  return new Date(ts);
}

/* ---------- Meta Graph API ---------- */

function isVideo(row) {
  if (/reel|فيديو|ريل/i.test(row.format)) return true;
  return /\.(mp4|mov|m4v)(\?|$)/i.test(row.mediaUrl);
}

async function graphPost(token, path, params) {
  const body = new URLSearchParams({ ...params, access_token: token });
  const res = await fetch(`https://graph.facebook.com/${GRAPH_VERSION}/${path}`, { method: 'POST', body });
  const json = await res.json().catch(() => ({}));
  if (!res.ok || json.error) {
    const e = json.error || {};
    throw new Error(`Graph ${path}: ${e.message || res.status} (code ${e.code || '?'}${e.error_subcode ? '/' + e.error_subcode : ''})`);
  }
  return json;
}

async function graphGet(token, path, params) {
  const qs = new URLSearchParams({ ...params, access_token: token });
  const res = await fetch(`https://graph.facebook.com/${GRAPH_VERSION}/${path}?${qs}`);
  const json = await res.json().catch(() => ({}));
  if (!res.ok || json.error) {
    const e = json.error || {};
    throw new Error(`Graph GET ${path}: ${e.message || res.status} (code ${e.code || '?'})`);
  }
  return json;
}

async function waitForContainer(token, id, tries = 60, everyMs = 10000) {
  for (let i = 0; i < tries; i++) {
    const st = await graphGet(token, id, { fields: 'status_code,status' });
    if (st.status_code === 'FINISHED') return;
    if (st.status_code === 'ERROR' || st.status_code === 'EXPIRED') {
      throw new Error(`Instagram container ${st.status_code}: ${st.status || ''}`);
    }
    await sleep(everyMs);
  }
  throw new Error('Instagram container did not finish in time');
}

async function publishInstagram(cfg, row) {
  const igId = cfg.META_IG_USER_ID;
  const token = cfg.META_PAGE_TOKEN;
  if (!igId) throw new Error('META_IG_USER_ID is missing from the config sheet');
  const params = { caption: row.caption };
  if (isVideo(row)) {
    params.media_type = 'REELS';
    params.video_url = row.mediaUrl;
    params.share_to_feed = 'true';
  } else {
    params.image_url = row.mediaUrl;
  }
  if (DRY) return 'dry-run: would create an Instagram ' + (isVideo(row) ? 'Reel' : 'image') + ' container';
  const container = await graphPost(token, `${igId}/media`, params);
  if (isVideo(row)) await waitForContainer(token, container.id);
  const published = await graphPost(token, `${igId}/media_publish`, { creation_id: container.id });
  return published.id;
}

async function publishFacebook(cfg, row) {
  const pageId = cfg.META_PAGE_ID;
  const token = cfg.META_PAGE_TOKEN;
  if (!pageId) throw new Error('META_PAGE_ID is missing from the config sheet');
  if (DRY) return 'dry-run: would post a ' + (isVideo(row) ? 'video' : 'photo') + ' to the Page';
  const out = isVideo(row)
    ? await graphPost(token, `${pageId}/videos`, { file_url: row.mediaUrl, description: row.caption })
    : await graphPost(token, `${pageId}/photos`, { url: row.mediaUrl, message: row.caption });
  return out.id || out.post_id || 'ok';
}

/* ---------- Main ---------- */

async function main() {
  const google = await googleToken();
  const cfg = await loadConfig(google);

  if (!cfg.META_PAGE_TOKEN && !DRY) throw new Error('META_PAGE_TOKEN is missing from the config sheet. Add the Page access token there and rerun.');

  const rows = await sheetGet(google, QUEUE_SHEET_ID, `${QUEUE_TAB}!A1:J300`);
  if (rows.length < 1) { log('the queue is empty'); return; }

  const header = rows[0].map(h => String(h || '').trim());
  const bad = HEADER.filter((name, i) => header[i] !== name);
  if (bad.length) {
    throw new Error('The Queue header changed. Expected ' + JSON.stringify(HEADER) + ' but found ' + JSON.stringify(header));
  }

  const now = Date.now();
  let published = 0;

  for (let i = 1; i < rows.length; i++) {
    const r = rows[i] || [];
    const cell = k => String(r[COL[k]] === undefined ? '' : r[COL[k]]).trim();
    const row = {
      id: cell('id'),
      date: cell('date'),
      time: cell('time'),
      platforms: cell('platforms'),
      format: cell('format'),
      mediaUrl: cell('media'),
      caption: String(r[COL.caption] === undefined ? '' : r[COL.caption]),
      status: cell('status'),
      rowNumber: i + 1,
    };
    if (!row.id) continue;
    if (!READY.includes(row.status.toLowerCase())) continue;

    const due = cairoToUtc(row.date, row.time);
    if (!due) {
      log(`${row.id}: cannot read the date or time (${row.date} ${row.time}); skipped`);
      if (!DRY) await sheetWrite(google, QUEUE_SHEET_ID, [{
        range: `${QUEUE_TAB}!J${row.rowNumber}`,
        values: [[`تعذر قراءة التاريخ أو الوقت. اكتب التاريخ 2026-12-11 والوقت 21:00`]],
      }]);
      continue;
    }
    if (due.getTime() > now) { log(`${row.id}: due ${due.toISOString()}, waiting`); continue; }
    if (!/^https:\/\//i.test(row.mediaUrl)) {
      log(`${row.id}: the media link must start with https; skipped`);
      if (!DRY) await sheetWrite(google, QUEUE_SHEET_ID, [{
        range: `${QUEUE_TAB}!J${row.rowNumber}`,
        values: [[`لينك الميديا لازم يكون رابط https عام`]],
      }]);
      continue;
    }

    const targets = row.platforms.split(/[,،]/).map(s => s.trim().toLowerCase()).filter(Boolean);
    if (!targets.length) {
      log(`${row.id}: no platform named; skipped`);
      if (!DRY) await sheetWrite(google, QUEUE_SHEET_ID, [{
        range: `${QUEUE_TAB}!J${row.rowNumber}`,
        values: [['اكتب المنصة: instagram أو facebook']],
      }]);
      continue;
    }

    log(`${row.id}: publishing to ${targets.join(', ')}`);

    // Claim the row before publishing so a crash cannot publish it twice.
    if (!DRY) await sheetWrite(google, QUEUE_SHEET_ID, [{
      range: `${QUEUE_TAB}!H${row.rowNumber}:J${row.rowNumber}`,
      values: [[STATUS_WORKING, '', `بدأ النشر ${new Date().toISOString()}`]],
    }]);

    const results = {};
    const failures = [];
    for (const t of targets) {
      try {
        if (t === 'instagram' || t === 'ig' || t === 'انستجرام' || t === 'إنستجرام') {
          results.instagram = await publishInstagram(cfg, row);
        } else if (t === 'facebook' || t === 'fb' || t === 'page' || t === 'فيسبوك') {
          results.facebook = await publishFacebook(cfg, row);
        } else {
          failures.push(`${t}: unknown platform`);
        }
      } catch (e) {
        failures.push(`${t}: ${e.message}`);
        results[t] = 'ERROR: ' + e.message;
      }
    }

    const resultText = Object.entries(results).map(([k, v]) => `${k}: ${v}`).join(' | ');
    if (!DRY) await sheetWrite(google, QUEUE_SHEET_ID, [{
      range: `${QUEUE_TAB}!H${row.rowNumber}:J${row.rowNumber}`,
      values: [[
        failures.length ? STATUS_FAILED : STATUS_DONE,
        resultText,
        failures.length ? failures.join(' | ') : `نُشر ${new Date().toISOString()}`,
      ]],
    }]);

    if (failures.length) log(`${row.id}: FAILED ${failures.join(' | ')}`);
    else { published++; log(`${row.id}: published ${resultText}`); }
  }

  log(`done. published ${published} row(s).`);
}

main().catch(e => { console.error('FATAL:', e.message); process.exit(1); });
