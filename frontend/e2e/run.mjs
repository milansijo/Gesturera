// End-to-end tests: real build + real backend + real Chrome. Run with `npm run test:e2e`.
// Uses a throwaway SQLite database and only local servers; the production host is blocked.
import { chromium } from 'playwright';
import { build, createServer, preview } from 'vite';
import { AsyncLocalStorage } from 'node:async_hooks';
import { spawn, spawnSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND = path.dirname(HERE);
const REPO = path.dirname(FRONTEND);
const SHOTS = path.join(HERE, 'screenshots');
const WINDOWS = process.platform === 'win32';
const PYTHON = path.join(REPO, '.venv', ...(WINDOWS ? ['Scripts', 'python.exe'] : ['bin', 'python']));
const API = 'http://127.0.0.1:8765';
const APP = 'http://localhost:5173'; // production build
const DEV = 'http://localhost:5174'; // dev server: React StrictMode runs every effect twice
const PROD = /chickenkiller/;
const PASSWORD = 'Passw0rd!x';
const SAMPLES = JSON.parse(fs.readFileSync(path.join(HERE, 'samples.json')));
const id = Date.now();
const ADMIN = `e2e_boss_${id}@example.com`;

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'gesturera-e2e-'));
const dbFile = path.join(tmp, 'e2e.db');
const backendLog = path.join(tmp, 'backend.log');
const env = {
  ...process.env,
  DATABASE_URL: `sqlite:///${dbFile.replaceAll('\\', '/')}`,
  SECRET_KEY: randomBytes(32).toString('hex'),
  PYTHONUNBUFFERED: '1',
};
// Real environment variables win over frontend/.env, which points at production
process.env.VITE_API_URL = API;
process.env.VITE_WS_URL = API.replace('http', 'ws');

const sleep = ms => new Promise(r => setTimeout(r, ms));

// ── Servers ──────────────────────────────────────────────
let backend = null;
function stopBackend() {
  if (!backend) return;
  if (WINDOWS) spawnSync('taskkill', ['/PID', String(backend.pid), '/T', '/F']);
  else backend.kill('SIGKILL');
  backend = null;
}
async function startBackend() {
  const log = fs.openSync(backendLog, 'a');
  const child = spawn(PYTHON, ['-m', 'uvicorn', 'backend.main:app', '--host', '127.0.0.1', '--port', '8765'], { cwd: REPO, env, stdio: ['ignore', log, log] });
  fs.closeSync(log);
  backend = child;
  for (let i = 0; i < 240; i++) {
    if (child.exitCode !== null) break;
    if (await fetch(`${API}/api/users/me`).then(r => r.status === 401, () => false)) return;
    await sleep(250);
  }
  throw new Error('Backend did not start');
}
const portInUse = port => new Promise(resolve => {
  const s = net.connect(port, '127.0.0.1', () => { s.destroy(); resolve(true); });
  s.on('error', () => resolve(false));
});

process.on('exit', () => {
  stopBackend();
  try { fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 }); } catch { console.log(`Could not delete ${tmp}`); }
});
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => process.exit(130));
setTimeout(() => { console.log('FAIL suite timed out'); process.exit(1); }, 300000).unref();

// ── Test helpers ─────────────────────────────────────────
let browser;
const scenarioContexts = new AsyncLocalStorage(); // the browser contexts of the running scenario
let prodHits = 0;
const results = [];
const ok = (name, pass, detail = '') => { results.push(Boolean(pass)); console.log(`${pass ? 'PASS' : 'FAIL'} ${name} ${detail}`); };

// Records the app's own sockets, camera streams and animation frames, and can fake camera problems
function instrument() {
  window.__ws = [];
  const NativeWS = window.WebSocket;
  window.WebSocket = class extends NativeWS {
    constructor(...args) {
      super(...args);
      this.sent = [];
      if (this.url.endsWith('/ws/predict')) window.__ws.push(this); // not the dev server's own socket
      this.addEventListener('message', e => { if (e.data.includes('"ready"')) this.isReady = true; });
    }
    send(data) { this.sent.push(JSON.parse(data)); super.send(data); }
  };
  window.__frames = 0;
  const raf = window.requestAnimationFrame.bind(window);
  window.requestAnimationFrame = cb => { window.__frames++; return raf(cb); };
  window.__streams = [];
  const media = navigator.mediaDevices;
  if (!media) return;
  const getUserMedia = media.getUserMedia.bind(media);
  media.getUserMedia = async constraints => {
    if (window.__cameraError) throw new DOMException('fake', window.__cameraError);
    if (window.__cameraDelay) await new Promise(r => setTimeout(r, window.__cameraDelay));
    const stream = window.__drawHand ? window.__drawHand() : await getUserMedia(constraints);
    window.__streams.push(stream);
    return stream;
  };
}

async function newPage(options = {}) {
  const context = await browser.newContext({ permissions: ['camera', 'clipboard-write'], ...options });
  scenarioContexts.getStore().push(context);
  await context.route(PROD, r => { prodHits++; return r.abort(); });
  await context.routeWebSocket(PROD, ws => { prodHits++; ws.close(); });
  await context.addInitScript(instrument);
  const p = await context.newPage();
  p.errs = [];
  // MediaPipe's WASM writes its info/warning log lines to console.error
  const wasmLog = /^([IW]\d{4} |INFO: )/;
  p.on('console', m => m.type() === 'error' && !wasmLog.test(m.text()) && p.errs.push(`${m.text()} ${m.location().url}`.slice(0, 250)));
  p.on('pageerror', e => p.errs.push(`PAGEERR ${e.message.slice(0, 200)}`));
  p.setDefaultTimeout(15000);
  return p;
}
const shot = (p, name) => p.screenshot({ path: path.join(SHOTS, `${name}.png`), fullPage: true, animations: 'disabled' });
const shotBothSizes = async (p, name) => {
  await shot(p, `${name}-desktop`);
  const size = p.viewportSize();
  await p.setViewportSize({ width: 375, height: 812 });
  ok(`mobile no overflow: ${name}`, await p.evaluate(() => document.documentElement.scrollWidth) <= 376);
  await shot(p, `${name}-375`);
  await p.setViewportSize(size);
};
async function signup(p, email, password, base = APP) {
  await p.goto(`${base}/signup`);
  await p.fill('#signup-email', email);
  await p.fill('#signup-password', password);
  await p.click('#signup-submit');
}
async function login(p, email, password, base = APP) {
  if (!p.url().endsWith('/login')) await p.goto(`${base}/login`);
  await p.fill('#login-email', email);
  await p.fill('#login-password', password);
  await p.click('#login-submit');
}
async function newUser(p, name, base = APP) {
  const email = `e2e_${name}_${id}@example.com`;
  await signup(p, email, PASSWORD, base);
  await p.waitForURL('**/login');
  await login(p, email, PASSWORD, base);
  await p.waitForURL('**/workspace');
  return email;
}
const hasToken = p => p.evaluate(() => Boolean(localStorage.getItem('token')));
const ready = p => p.waitForFunction(() => window.__ws.some(w => w.readyState === 1 && w.isReady), null, { timeout: 25000 });
const trackerRunning = p => p.waitForFunction(() => {
  const canvas = document.querySelector('canvas');
  const video = document.querySelector('video');
  return canvas && video.videoWidth > 0 && canvas.width === video.videoWidth && canvas.width !== 300;
}, null, { timeout: 40000 }).then(() => true, () => false);
// Sends recorded landmarks through the app's own socket, like a hand held in front of the camera and then removed
const hold = (p, sign, frames = 22) => p.evaluate(async ([landmarks, n]) => {
  const ws = window.__ws.findLast(w => w.readyState === 1 && w.isReady);
  for (let i = 0; i < n; i++) {
    ws.send(JSON.stringify({ landmarks }));
    await new Promise(r => setTimeout(r, 33));
  }
  ws.send(JSON.stringify({ landmarks: null }));
  await new Promise(r => setTimeout(r, 250));
}, [SAMPLES[sign] ?? sign, frames]);
const text = p => p.inputValue('.ws-sentence');
// The signs the server stored for a user, written the way the workspace shows them
const savedText = email => {
  const db = new DatabaseSync(dbFile, { readOnly: true });
  const rows = db.prepare('SELECT predicted_sign AS sign FROM predictions JOIN users ON users.id = user_id WHERE email = ? ORDER BY predictions.id').all(email);
  db.close();
  return rows.map(r => (r.sign === 'SPACE' ? ' ' : r.sign)).join('');
};
// Replaces the prediction server: `onAuth` gets the socket after the app's auth message, `onFrame` after each later one
const mockSocket = (p, onAuth, onFrame = () => {}) => p.routeWebSocket(/\/ws\/predict$/, ws => ws.onMessage(raw => {
  const message = JSON.parse(raw);
  if (message.type === 'auth') onAuth(ws);
  else onFrame(ws, message);
}));
const statusText = p => p.innerText('[role=status]');
const camerasStopped = p => p.evaluate(() => window.__streams.length > 0 && window.__streams.every(s => s.getTracks().every(t => t.readyState === 'ended')));
const loopStopped = async p => {
  const before = await p.evaluate(() => window.__frames);
  await sleep(400);
  return await p.evaluate(() => window.__frames) === before;
};

// ── Scenarios (run in parallel) ──────────────────────────
const scenarios = {
  async auth() {
    const p = await newPage();
    await p.goto(APP);
    ok('landing renders', (await p.innerText('body')).length > 200);
    await p.fill('#speller-input', 'w3 abc');
    ok('homepage speller draws one hand per letter', await p.inputValue('#speller-input') === 'WABC' && await p.locator('.speller-word .hand').count() === 4);
    await p.fill('#speller-input', '');
    ok('homepage speller copes with no word', await p.locator('.speller-word .hand').count() === 0 && await p.isVisible('.intro h1'));
    const email = await newUser(p, 'auth');
    ok('workflow: signup -> login -> workspace', true);
    await ready(p);
    ok('token is not in the WebSocket URL', await p.evaluate(() => window.__ws.every(w => !w.url.includes('?') && !w.url.includes(localStorage.getItem('token')))));
    await p.waitForFunction(() => window.__streams.length > 0);
    await p.click('text=Logout');
    await p.waitForURL('**/login');
    ok('logout clears token', !await hasToken(p));
    await sleep(500);
    ok('camera stopped after logout', await camerasStopped(p));
    ok('WebSocket closed after logout', await p.evaluate(() => window.__ws.every(w => w.readyState >= 2)));
    ok('no console/page errors in signup, login, workspace, logout', !p.errs.length, p.errs.join(' | '));

    await login(p, email, 'wrong-password');
    ok('wrong password shows error', /incorrect email or password/i.test(await p.innerText('.auth-error')));
    await signup(p, email, PASSWORD);
    ok('duplicate signup shows error', /already registered/i.test(await p.innerText('.auth-error')));
    await signup(p, `e2e_long_${id}@example.com`, 'x'.repeat(80));
    const invalid = await p.innerText('.auth-error');
    ok('422 details are readable', /password/i.test(invalid) && /72/.test(invalid) && !invalid.includes('[object'), JSON.stringify(invalid));
    await shotBothSizes(p, 'signup-422');
    await p.fill('#signup-password', '');
    await p.locator('#signup-password').pressSequentially('short');
    await p.click('#signup-submit');
    ok('short password is stopped with the 8-character rule shown', p.url().endsWith('/signup')
      && await p.$eval('#signup-password', el => el.validity.tooShort) && await p.isVisible('text=At least 8 characters'));
    ok('signup labels are linked to inputs', await p.getByLabel('Email').count() === 1 && await p.getByLabel('Password').count() === 1);

    await p.goto(`${APP}/workspace`);
    await p.waitForURL('**/login');
    ok('workspace redirects without token', true);
    ok('login labels are linked to inputs', await p.getByLabel('Email').count() === 1 && await p.getByLabel('Password').count() === 1);
    await p.goto(`${APP}/admin`);
    await p.waitForURL('**/login');
    ok('admin redirects without token', true);
    for (const route of ['workspace', 'admin']) {
      await p.evaluate(() => localStorage.setItem('token', 'garbage'));
      await p.goto(`${APP}/${route}`);
      await p.waitForURL('**/login').catch(() => {});
      ok(`${route} rejects invalid token`, p.url().endsWith('/login') && !await hasToken(p), p.url());
    }
    await p.goto(`${APP}/nope`);
    ok('unknown route shows a 404 page', /page not found/i.test(await p.innerText('body')));
    await shotBothSizes(p, 'not-found');
  },

  async rateLimit() {
    const p = await newPage();
    const email = `e2e_limited_${id}@example.com`;
    let status = 0;
    for (let i = 0; i < 30 && status !== 429; i++) {
      status = (await fetch(`${API}/api/login`, { method: 'POST', body: new URLSearchParams({ username: email, password: 'wrong-password' }) })).status;
    }
    await login(p, email, 'wrong-password');
    const message = await p.innerText('.auth-error');
    ok('429 shows the rate limit message', status === 429 && /too many/i.test(message), JSON.stringify(message));
  },

  async translate() {
    const p = await newPage();
    const email = await newUser(p, 'translate');
    await ready(p);
    ok('camera + MediaPipe loop runs', await trackerRunning(p), p.errs.slice(0, 2).join(' | '));
    await hold(p, 'A');
    await sleep(500);
    await hold(p, 'I');
    let t = await text(p);
    ok('workflow: sign A,I -> text', t === 'AI', JSON.stringify(t));
    await sleep(500);
    await hold(p, 'SPACE');
    await sleep(500);
    await hold(p, 'L');
    t = await text(p);
    ok('SPACE sign', t === 'AI L', JSON.stringify(t));
    await hold(p, 'L', 50);
    t = await text(p);
    ok('held sign not duplicated', t === 'AI L', JSON.stringify(t));
    await sleep(100);
    await hold(p, 'L');
    t = await text(p);
    ok('brief hand loss does not duplicate the letter', t === 'AI L', JSON.stringify(t));
    await sleep(1000);
    await hold(p, 'L');
    t = await text(p);
    ok('double letter (LL) after the hand was away', t === 'AI LL', JSON.stringify(t));
    await sleep(500);
    await p.evaluate(async landmarks => {
      const ws = window.__ws.findLast(w => w.readyState === 1 && w.isReady);
      for (let i = 0; i < 70; i++) {
        const x = Math.min(1, Math.max(0, (i - 25) / 8));
        ws.send(JSON.stringify({ landmarks: landmarks.map((v, j) => (j % 3 ? v : v + x)) }));
        await new Promise(r => setTimeout(r, 33));
      }
      ws.send(JSON.stringify({ landmarks: null }));
      await new Promise(r => setTimeout(r, 250));
    }, SAMPLES.O);
    t = await text(p);
    ok('sliding the hand doubles the letter (OO)', t === 'AI LLOO', JSON.stringify(t));
    ok('saved predictions match the text', savedText(email) === t, JSON.stringify(savedText(email)));
    ok('no console/page errors while translating', !p.errs.length, [...new Set(p.errs)].join(' | '));
  },

  async shortcutsAndReconnect() {
    const p = await newPage();
    await newUser(p, 'shortcuts');
    await ready(p);
    await trackerRunning(p); // loading it freezes the page for a moment, which would interrupt a held sign
    await hold(p, 'A');
    await sleep(500);
    await hold(p, 'I');
    await p.keyboard.press('Backspace');
    ok('Backspace deletes', await text(p) === 'A', JSON.stringify(await text(p)));
    await p.click('text=Copy text');
    ok('Copy text button', await p.waitForSelector('text=Copied').then(() => true, () => false));
    const before = await text(p);
    await p.click('.ws-sentence');
    await p.keyboard.press('Control+a');
    for (const key of ['Control+c', 'Meta+c', 'Alt+c']) await p.keyboard.press(key);
    await sleep(200);
    ok('Ctrl/Cmd/Alt+C copies without erasing text', await text(p) === before, JSON.stringify(await text(p)));
    await p.evaluate(() => document.body.append(Object.assign(document.createElement('input'), { id: 'other-field' })));
    await p.click('#other-field');
    await p.keyboard.type('cC');
    await p.keyboard.press('Backspace');
    ok('typing in another field keeps the text', await text(p) === before && await p.inputValue('#other-field') === 'c');
    await p.evaluate(() => { document.activeElement.blur(); document.getElementById('other-field').remove(); });

    await p.evaluate(() => { for (const data of ['not json', 'null', '[]', '5']) window.__ws.at(-1).onmessage({ data }); });
    await hold(p, ['not a number'], 1);
    await p.waitForSelector('text=problem reading that sign').catch(() => {});
    ok('{error} reply shows a message', /problem reading that sign/.test(await p.innerText('[role=status]')), await p.innerText('[role=status]'));
    await p.click('text=Delete letter');
    ok('Delete letter button', await text(p) === '' && await p.isDisabled('text=Clear'), JSON.stringify(await text(p)));
    await p.keyboard.press('c');
    await hold(p, 'O');
    let t = await text(p);
    ok('keeps translating after bad server messages', t === 'O' && await p.innerText('[role=status]') === '', JSON.stringify(t));
    await p.keyboard.press('c');
    ok('C clears', t === 'O' && await text(p) === '');

    const count = await p.evaluate(() => { const n = window.__ws.length; window.__ws.at(-1).close(); return n; });
    await p.waitForFunction(n => window.__ws.length > n && window.__ws.at(-1).isReady, count).catch(() => {});
    ok('websocket reconnects after drop', await p.evaluate(n => window.__ws.length > n, count));
    await hold(p, 'B');
    t = await text(p);
    ok('translation works after reconnect', t === 'B', JSON.stringify(t));
    ok('no console/page errors in workspace', !p.errs.length, [...new Set(p.errs)].join(' | '));

    // Token stops being valid while connected: the server closes with 1008
    await p.evaluate(() => { localStorage.setItem('token', 'garbage'); window.__ws.at(-1).close(); });
    await p.waitForURL('**/login').catch(() => {});
    ok('rejected socket (1008) goes to login', p.url().endsWith('/login') && !await hasToken(p));
  },

  async longAbsence() {
    const p = await newPage();
    await newUser(p, 'absent');
    await ready(p);
    await trackerRunning(p);
    await hold(p, 'L');
    await sleep(8000);
    await hold(p, 'L');
    ok('double letter after 8s hand-away', await text(p) === 'LL', JSON.stringify(await text(p)));
  },

  // The whole pipeline: a drawn hand on a slow (10 fps) camera -> MediaPipe -> server -> text
  async drawnHand() {
    const p = await newPage();
    await p.addInitScript(landmarks => {
      window.__drawHand = () => {
        const canvas = Object.assign(document.createElement('canvas'), { width: 640, height: 480 });
        const g = canvas.getContext('2d');
        const points = Array.from({ length: 21 }, (_, i) => [320 - landmarks[3 * i] * 230, 430 + landmarks[3 * i + 1] * 230]);
        const trace = (indices, width, color) => {
          g.strokeStyle = color;
          g.lineWidth = width;
          g.beginPath();
          indices.forEach(i => g.lineTo(...points[i]));
          g.stroke();
        };
        const draw = () => {
          g.fillStyle = '#4a6b7c';
          g.fillRect(0, 0, 640, 480);
          if (!window.__hand) return;
          g.lineCap = g.lineJoin = 'round';
          const palm = [0, 1, 2, 5, 9, 13, 17, 0];
          trace(palm, 34, '#d9a07e');
          g.fillStyle = '#d9a07e';
          g.fill();
          g.lineWidth = 70;
          g.beginPath();
          g.moveTo(...points[0]);
          g.lineTo(points[0][0], 520);
          g.stroke();
          for (const finger of [[17, 18, 19, 20], [13, 14, 15, 16], [9, 10, 11, 12], [5, 6, 7, 8], [1, 2, 3, 4]]) {
            trace(finger, 36, '#b97f5f');
            trace(finger, 30, '#e0aa88');
          }
        };
        draw();
        setInterval(draw, 100);
        return canvas.captureStream(10);
      };
    }, SAMPLES.Y);
    const email = await newUser(p, 'hand');
    await ready(p);
    await trackerRunning(p);
    const hand = visible => p.evaluate(v => { window.__hand = v; }, visible);
    const sent = () => p.evaluate(() => {
      const frames = window.__ws.at(-1).sent.filter(m => 'landmarks' in m);
      return { hands: frames.filter(m => m.landmarks?.length === 63).length, nulls: frames.filter(m => m.landmarks === null).length };
    });
    const textIs = expected => p.waitForFunction(e => document.querySelector('.ws-sentence').value === e, expected).catch(() => {});

    await sleep(500);
    ok('nothing is sent while no hand is visible', (await sent()).hands + (await sent()).nulls === 0);
    await hand(true);
    await textIs('Y');
    ok('camera hand -> MediaPipe -> server -> text', await text(p) === 'Y', JSON.stringify(await text(p)));
    await hand(false);
    await sleep(600);
    const lost = await sent();
    ok('hand loss is sent to the server once', lost.nulls === 1, JSON.stringify(lost));
    ok('live sign clears on hand loss', (await p.innerText('.ws-live-badge strong')) === '—');
    await hand(true);
    await sleep(2500);
    ok('detection flicker does not duplicate a letter', await text(p) === 'Y' && (await sent()).hands > lost.hands + 12, JSON.stringify(await text(p)));
    await hand(false);
    await sleep(2200);
    await hand(true);
    await textIs('YY');
    ok('double letter after 2s without a hand at 10 fps', await text(p) === 'YY', JSON.stringify(await text(p)));
    await sleep(300);
    ok('saved predictions match the text after camera flicker', savedText(email) === 'YY', JSON.stringify(savedText(email)));
  },

  async admin() {
    const p = await newPage();
    await login(p, ADMIN, PASSWORD);
    await p.waitForURL('**/admin');
    await p.waitForSelector('.admin-table');
    await p.waitForSelector('text=Recognised Signs');
    ok('workflow: CLI admin -> dashboard metrics/users/model', (await p.innerText('.admin-table')).includes(ADMIN));
    await p.click('text=Reload Model');
    await p.waitForSelector('.toast-success');
    ok('admin reload model', true, await p.innerText('.toast-success'));
    ok('no console/page errors in admin', !p.errs.length, p.errs.join(' | '));
    await shot(p, 'admin-desktop');

    await p.route('**/api/admin/system', r => r.abort());
    await p.waitForSelector('[role=alert]');
    ok('failed poll keeps the dashboard, without Access Denied', await p.isVisible('.admin-table') && !await p.isVisible('text=Access Denied'), await p.innerText('[role=alert]'));
    await shotBothSizes(p, 'admin-offline');
    await p.unroute('**/api/admin/system');
    await p.waitForSelector('[role=alert]', { state: 'detached' });
    ok('dashboard recovers on the next poll', true);
    await p.evaluate(() => localStorage.setItem('token', 'garbage'));
    await p.waitForURL('**/login');
    ok('expired token during polling goes to login', !await hasToken(p));

    const q = await newPage();
    await signup(q, 'admin@example.com', PASSWORD);
    await q.waitForURL('**/login');
    await login(q, 'admin@example.com', PASSWORD);
    await q.waitForURL('**/workspace');
    ok('signing up as admin@example.com gives a normal user', true);
    await q.goto(`${APP}/admin`);
    await q.waitForSelector('text=Access Denied');
    ok('normal user denied on /admin', !await q.isVisible('.admin-table'));
    await shotBothSizes(q, 'admin-denied');
  },

  async adminModelProblems() {
    // 20:00 UTC on 1 January is already 2 January in India
    const p = await newPage({ timezoneId: 'Asia/Kolkata', locale: 'en-GB' });
    const json = (status, body) => r => r.fulfill({ status, json: body, headers: { 'access-control-allow-origin': '*' } });
    const loaded = { num_classes: 2, input_size: 126, classes: ['A', 'B'], loaded_at: '2026-01-01T20:00:00+00:00', model_file_exists: true, model_file_size_kb: 1, model_file_modified: '2026-01-01T20:00:00+00:00' };
    await p.route('**/api/admin/users', json(200, [{ id: 1, email: 'a@example.com', role: 'user', created_at: '2026-01-01T20:00:00+00:00' }]));
    await p.route('**/api/admin/model-info', json(200, loaded));
    await login(p, ADMIN, PASSWORD);
    await p.waitForSelector('.admin-table');
    await p.waitForSelector('text=Recognised Signs');
    ok('dates use the local day (Asia/Kolkata)', (await p.innerText('.admin-table')).includes('02/01/2026')
      && await p.getByText('02/01/2026, 01:30:00').count() === 2, await p.innerText('.admin-table tbody'));

    await p.route('**/api/admin/reload-model', json(500, { detail: 'Failed to reload model.' }));
    await p.click('text=Reload Model');
    await p.waitForSelector('.toast-error:has-text("Failed to reload model.")');
    ok('failed reload shows the reason and keeps the model info', await p.isVisible('text=Recognised Signs'));

    await p.route('**/api/admin/model-info', json(200, { ...loaded, num_classes: 0, input_size: 63, classes: [], loaded_at: null, model_file_exists: false, model_file_size_kb: 0, model_file_modified: null }));
    await p.reload();
    await p.waitForSelector('text=No sign model is loaded');
    ok('dashboard without a loaded model', !await p.isVisible('text=Recognised Signs') && await p.isVisible('.admin-table'));
    await shotBothSizes(p, 'admin-no-model');

    // The real API must say which timezone its times are in
    const { access_token } = await (await fetch(`${API}/api/login`, { method: 'POST', body: new URLSearchParams({ username: ADMIN, password: PASSWORD }) })).json();
    const get = route => fetch(API + route, { headers: { Authorization: `Bearer ${access_token}` } }).then(r => r.json());
    const [users, info] = [await get('/api/admin/users'), await get('/api/admin/model-info')];
    const times = [users[0].created_at, info.loaded_at, info.model_file_modified];
    ok('API times carry a UTC offset', times.every(t => /(Z|[+-]\d\d:\d\d)$/.test(t)) && Math.abs(new Date(times[0]) - Date.now()) < 300000, times.join(' '));
  },

  async serverMessages() {
    const p = await newPage();
    let reply = { error: 'Too many messages' };
    let socket;
    await mockSocket(p, ws => { socket = ws; ws.send('{"type":"ready"}'); }, ws => ws.send(JSON.stringify(reply)));
    await newUser(p, 'messages');
    await ready(p);
    await hold(p, 'A', 2);
    ok('"Too many messages" is ignored quietly', await statusText(p) === '');
    reply = { error: 'The sign model is not available', code: 'model_unavailable' };
    await hold(p, 'A', 2);
    ok('missing model shows a message', /sign model isn't available/.test(await statusText(p)), await statusText(p));
    await shotBothSizes(p, 'model-unavailable');
    reply = { predicted_sign: 'A', confidence: 1 };
    await hold(p, 'A', 2);
    ok('the message goes away when the model is back', await statusText(p) === '');
    reply = { predicted_sign: null, confidence: 0.4, unsure: true };
    await p.evaluate(() => {
      window.__labels = [];
      new MutationObserver(() => window.__labels.push(document.querySelector('.ws-live-badge').innerText))
        .observe(document.querySelector('.live'), { subtree: true, childList: true, characterData: true });
    });
    await hold(p, 'A', 60);
    const labels = await p.evaluate(() => window.__labels);
    ok('unclear sign says so and adds nothing', labels.some(l => l.includes('Not sure yet')) && await text(p) === '', JSON.stringify(labels.slice(0, 4)));
    await socket.close({ code: 1008 });
    await p.waitForURL('**/login').catch(() => {});
    ok('mid-session 1008 goes to login', p.url().endsWith('/login') && !await hasToken(p));
    await sleep(1500);
    ok('no reconnect after 1008', await p.evaluate(() => window.__ws.length) === 1);
  },

  async reconnectStorm() {
    const p = await newPage();
    let attempts = 0;
    await mockSocket(p, ws => { attempts++; ws.send('{"type":"ready"}'); ws.close({ code: 1011 }); });
    await newUser(p, 'storm');
    await sleep(9000);
    // Delays of 0.5-1, 1-2, 2-4, 4-8 s; without backoff there would be at least 9
    ok('ready-then-close backs off instead of storming', attempts >= 3 && attempts <= 5, `${attempts} attempts in 9 s`);
  },

  async tooManyTabs() {
    const p = await newPage();
    let attempts = 0;
    await mockSocket(p, ws => {
      attempts++;
      ws.send('{"type":"ready"}');
      if (attempts === 1) ws.close({ code: 1013 });
    });
    await p.clock.install();
    await newUser(p, 'tabs');
    await p.waitForSelector('text=open in too many tabs');
    ok('1013 shows the too many tabs message', true);
    await shotBothSizes(p, 'too-many-tabs');
    await p.clock.runFor(14000);
    await sleep(300);
    const early = attempts;
    await p.clock.runFor(17000);
    await p.waitForFunction(() => !document.querySelector('[role=status]').textContent).catch(() => {});
    ok('1013 retries slowly and recovers', early === 1 && attempts === 2 && await statusText(p) === '', `${early} -> ${attempts}`);

    // The real limit: five other connections of the same user
    const q = await newPage();
    const email = await newUser(q, 'tabs_real');
    const token = await q.evaluate(() => localStorage.getItem('token'));
    await q.goto(APP);
    const others = await Promise.all(Array.from({ length: 5 }, () => new Promise(resolve => {
      const ws = new WebSocket(`${API.replace('http', 'ws')}/ws/predict`);
      ws.onopen = () => ws.send(JSON.stringify({ type: 'auth', token }));
      ws.onmessage = ws.onclose = () => resolve(ws);
    })));
    await q.goto(`${APP}/workspace`);
    await q.waitForSelector('text=open in too many tabs').catch(() => {});
    ok('the real server limits connections per user', /too many tabs/.test(await statusText(q)), email);
    others.forEach(ws => ws.close());
  },

  async cameraProblems() {
    const p = await newPage();
    await p.addInitScript(() => { window.__cameraError = 'NotAllowedError'; });
    await newUser(p, 'denied');
    const alert = await p.innerText('[role=alert]');
    ok('camera denied shows a message', /camera access is blocked/i.test(alert), JSON.stringify(alert));
    await shotBothSizes(p, 'camera-denied');
    await p.evaluate(() => { window.__cameraError = 'NotFoundError'; });
    await p.click('text=Try again');
    await p.waitForSelector('text=No camera was found');
    ok('missing camera shows a message', true);
    await p.evaluate(() => { window.__cameraError = null; });
    await p.click('text=Try again');
    await p.waitForFunction(() => document.querySelector('video').videoWidth > 0);
    ok('camera retry works', await p.locator('[role=alert]').count() === 0);
  },

  async unsupportedAndTracker() {
    const p = await newPage();
    await p.addInitScript(() => Object.defineProperty(navigator, 'mediaDevices', { value: undefined }));
    await p.route('https://cdn.jsdelivr.net/**', r => r.abort());
    await newUser(p, 'unsupported');
    await p.waitForSelector("text=This browser can't use the camera");
    await p.waitForSelector("text=Hand tracking couldn't be loaded");
    ok('unsupported camera and MediaPipe failure show messages', await p.locator('[role=alert]').count() === 2);
    await shotBothSizes(p, 'tracker-failed');
  },

  async apiFailure() {
    const p = await newPage();
    await newUser(p, 'apifail');
    await p.route('**/api/users/me', r => r.abort());
    await p.reload();
    await ready(p);
    ok('API failure does not log the user out', p.url().endsWith('/workspace') && await hasToken(p));

    const q = await newPage();
    await q.route('**/api/**', r => r.abort());
    await login(q, 'a@example.com', PASSWORD);
    ok('API down shows a friendly error', /can't reach the server/i.test(await q.innerText('.auth-error')), await q.innerText('.auth-error'));
    await q.unroute('**/api/**');
    await q.route('**/api/signup', r => r.fulfill({ status: 502, body: '<html>Bad gateway</html>', headers: { 'access-control-allow-origin': '*' } }));
    await signup(q, 'a@example.com', PASSWORD);
    const message = await q.innerText('.auth-error');
    ok('non-JSON error response is readable', /502/.test(message) && !/JSON|token/i.test(message), JSON.stringify(message));
  },

  // Dev server + StrictMode: effects run twice, and slow initialisation finishes after leaving the page
  async strictModeCleanup() {
    const p = await newPage();
    p.setDefaultTimeout(30000);
    const email = await newUser(p, 'strict', DEV);
    await ready(p);
    await p.waitForFunction(() => window.__streams.length === 2);
    await sleep(300);
    const live = await p.evaluate(() => ({ cameras: window.__streams.map(s => s.active), sockets: window.__ws.map(w => w.readyState) }));
    ok('StrictMode: one live camera and one open socket', live.cameras.filter(Boolean).length === 1
      && live.sockets.length === 2 && live.sockets.filter(state => state < 2).length === 1, JSON.stringify(live));
    await trackerRunning(p);
    await p.click('text=Logout');
    await p.waitForURL('**/login');
    await sleep(300);
    ok('StrictMode: camera and frame loop stop on logout', await camerasStopped(p) && await loopStopped(p));

    await p.evaluate(async () => {
      const url = performance.getEntriesByType('resource').find(e => /tasks-vision\.js/.test(e.name)).name;
      const { HandLandmarker } = await import(/* @vite-ignore */ url);
      window.__trackers = { created: 0, closed: 0 };
      const create = HandLandmarker.createFromOptions;
      HandLandmarker.createFromOptions = async (...args) => {
        const tracker = await create.apply(HandLandmarker, args);
        const close = tracker.close;
        tracker.close = () => { window.__trackers.closed++; close.call(tracker); };
        await new Promise(r => setTimeout(r, 1000));
        window.__trackers.created++;
        return tracker;
      };
      window.__cameraDelay = 1000;
      window.__streams = [];
    });
    await login(p, email, PASSWORD, DEV);
    await p.waitForURL('**/workspace');
    await p.click('text=Logout');
    await p.waitForURL('**/login');
    await p.waitForFunction(() => window.__streams.length === 2 && window.__trackers.created === 2);
    await sleep(200);
    const trackers = await p.evaluate(() => window.__trackers);
    ok('late camera is stopped after unmount', await camerasStopped(p));
    ok('late hand tracker is closed after unmount', trackers.closed === 2 && await loopStopped(p), JSON.stringify(trackers));

    await login(p, email, PASSWORD, DEV);
    await p.waitForURL('**/workspace');
    await p.waitForFunction(() => window.__trackers.created === 4 && window.__trackers.closed === 3);
    await trackerRunning(p);
    await p.click('text=Logout');
    await p.waitForURL('**/login');
    await p.waitForFunction(() => window.__trackers.closed === 4, null, { timeout: 3000 }).catch(() => {});
    ok('running hand tracker is closed on unmount', await p.evaluate(() => window.__trackers.closed === 4), JSON.stringify(await p.evaluate(() => window.__trackers)));
    ok('no page errors during cleanup', !p.errs.some(e => e.startsWith('PAGEERR')), p.errs.join(' | '));
  },

  async mobile() {
    const p = await newPage({ viewport: { width: 375, height: 812 } });
    const width = () => p.evaluate(() => document.documentElement.scrollWidth);
    for (const route of ['/', '/login', '/signup']) {
      await p.goto(APP + route);
      ok(`mobile no overflow ${route}`, await width() <= 376, `${await width()}px`);
    }
    await newUser(p, 'mobile');
    await sleep(500);
    ok('mobile no overflow /workspace', await width() <= 376, `${await width()}px`);
  },
};

// Runs alone, because it takes the backend down
async function serverRestart() {
  const p = await newPage();
  await newUser(p, 'restart');
  await ready(p);
  await hold(p, 'A');
  stopBackend();
  await p.waitForSelector("text=Can't reach the translation server");
  ok('server down shows a banner and keeps the text', await p.locator("[role=status]", { hasText: 'Reconnecting' }).count() === 1 && await text(p) === 'A');
  await shotBothSizes(p, 'server-down');
  const q = await p.context().newPage();
  await q.goto(`${APP}/workspace`);
  await q.waitForSelector("text=Can't reach the translation server");
  ok('opening the workspace while the server is down keeps the login', q.url().endsWith('/workspace') && await hasToken(q));
  await q.close();
  await startBackend();
  await p.waitForFunction(() => window.__ws.at(-1).isReady && !document.querySelector('[role=status]').textContent, null, { timeout: 25000 });
  await hold(p, 'B');
  ok('reconnects and translates after a server restart', await text(p) === 'AB', JSON.stringify(await text(p)));
}

// ── Run ──────────────────────────────────────────────────
const run = async (name, fn) => {
  const start = Date.now();
  const contexts = [];
  await scenarioContexts.run(contexts, fn).catch(e => ok(`scenario ${name} aborted`, false, `${e.message.slice(0, 500)}\n${e.stack.split('\n').filter(l => l.includes('run.mjs')).join('\n')}`));
  // Close them now: their hand tracking would slow down the scenarios still running
  await Promise.all(contexts.map(c => c.close().catch(() => {})));
  console.log(`     ${name}: ${((Date.now() - start) / 1000).toFixed(1)} s`);
};
try {
  if (await portInUse(8765)) throw new Error('Port 8765 is already in use');
  fs.rmSync(SHOTS, { recursive: true, force: true });
  const starting = startBackend();
  starting.catch(() => {}); // reported by the await below

  await build({ root: FRONTEND, logLevel: 'warn', build: { outDir: 'dist-e2e', emptyOutDir: true } });
  const assets = path.join(FRONTEND, 'dist-e2e', 'assets');
  if (fs.readdirSync(assets).some(f => PROD.test(fs.readFileSync(path.join(assets, f), 'utf8')))) throw new Error('The test build points at production');
  await preview({ root: FRONTEND, logLevel: 'warn', build: { outDir: 'dist-e2e' }, preview: { host: 'localhost', port: 5173, strictPort: true } });
  delete process.env.NODE_ENV; // set to production by build()
  const dev = await createServer({ root: FRONTEND, logLevel: 'error', cacheDir: 'node_modules/.vite-e2e', server: { host: 'localhost', port: 5174, strictPort: true, hmr: false } });
  await dev.listen();

  await starting;
  const cli = spawnSync(PYTHON, ['-m', 'backend.create_admin', ADMIN], { cwd: REPO, env: { ...env, ADMIN_PASSWORD: PASSWORD }, encoding: 'utf8' });
  if (cli.status !== 0) throw new Error(`create_admin failed: ${cli.stderr}${cli.stdout}`);

  browser = await chromium.launch({
    channel: 'chrome',
    args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream', '--host-resolver-rules=MAP *.chickenkiller.com ~NOTFOUND'],
  });
  const only = process.argv.slice(2); // optional scenario names
  await Promise.all(Object.entries(scenarios).filter(([name]) => !only.length || only.includes(name)).map(([name, fn]) => run(name, fn)));
  if (!only.length || only.includes('serverRestart')) await run('serverRestart', serverRestart);
  ok('production was never contacted', prodHits === 0);
} catch (e) {
  ok('suite setup', false, e.stack);
} finally {
  await browser?.close().catch(() => {});
}
const failed = results.filter(r => !r).length;
if (failed && fs.existsSync(backendLog)) console.log(`--- backend log (end) ---\n${fs.readFileSync(backendLog, 'utf8').slice(-3000)}`);
console.log(`TOTAL ${results.length - failed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
