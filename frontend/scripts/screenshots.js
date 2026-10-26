// Capture the documentation screenshots from a running app with headless Chrome over the
// DevTools protocol. Use synthetic drawings only (never client sets).
//
//   README set (docs/screenshots/*.png):
//     node scripts/screenshots.js <outDir> <baseUrl> <projectId> <sheetId>
//   User / admin guide and training set (docs/screenshots/guide/*.png):
//     node scripts/screenshots.js --guide <outDir> <baseUrl> <projectId> <sheetId>
//       [--riser-sheet=<P1.1 sheet id>] [--landlord=<set_landlord project id>]
//
// e.g. node scripts/screenshots.js ../docs/screenshots http://localhost:5173 <project> <P1.0A sheet>
//
// --riser-sheet adds riser-piece.png (a riser-diagram piece selected on P1.1 of set_basic);
// --landlord adds sheets-reference.png (the sheet set_landlord leaves out of the takeoff).
//
// The guide set expects a fresh install (no user accounts yet) holding the synthetic demo set
// (backend/tests/fixtures/generated/set_basic.pdf) with an Excel template and a manual takeoff
// uploaded (see docs/USER_GUIDE.md › About the screenshots). It turns on user accounts (first
// admin, an estimator, a viewer; random passwords that are never printed), walks the
// estimator flows signed in as the estimator, approves the takeoff, then takes the admin and
// view-only screens. Run it against a throwaway data directory: it changes the install.
// The committed images (both sets) were then reduced to a 256-color palette to keep the repository
// small, e.g. with Pillow: Image.open(p).convert('RGB').quantize(256, dither=0).save(p, optimize=True).
//
// CHROME (path to Chrome) and CDP_PORT (default 9334) can be set in the environment.
// Needs Node 22+ (global fetch and WebSocket).
import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const guide = process.argv.includes('--guide');
const option = (name) =>
  process.argv.find((a) => a.startsWith(`--${name}=`))?.slice(name.length + 3) ?? null;
const riserSheetId = option('riser-sheet');
const landlordId = option('landlord');
const [outDir, base, projectId, sheetId] = process.argv.slice(2).filter((a) => !a.startsWith('--'));
if (!sheetId) {
  console.error(
    'usage: node scripts/screenshots.js [--guide] <outDir> <baseUrl> <projectId> <sheetId>',
  );
  process.exit(2);
}
mkdirSync(outDir, { recursive: true });
const profile = mkdtempSync(join(tmpdir(), 'estimator-shots-'));
const port = Number(process.env.CDP_PORT ?? 9334);

const chrome = spawn(
  process.env.CHROME ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  [
    '--headless=new',
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${profile}`,
    '--hide-scrollbars',
    '--no-first-run',
    '--no-default-browser-check',
    '--window-size=1440,900',
    'about:blank',
  ],
  { stdio: 'ignore' },
);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let targets;
for (let i = 0; i < 50; i++) {
  try {
    targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    if (targets.some((t) => t.type === 'page')) break;
  } catch {
    // Chrome is still starting.
  }
  await sleep(200);
}
const page = targets.find((t) => t.type === 'page');
const ws = new globalThis.WebSocket(page.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener('open', r, { once: true }));
let id = 0;
const pending = new Map();
ws.addEventListener('message', (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {
    pending.get(msg.id)(msg);
    pending.delete(msg.id);
  }
});
const send = (method, params = {}) =>
  new Promise((resolve, reject) => {
    const n = ++id;
    pending.set(n, (m) =>
      m.error ? reject(new Error(JSON.stringify(m.error))) : resolve(m.result),
    );
    ws.send(JSON.stringify({ id: n, method, params }));
  });
const evaluate = async (expression) =>
  (await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })).result
    .value;

await send('Page.enable');
await send('Runtime.enable');
await send('Emulation.setDeviceMetricsOverride', {
  width: 1440,
  height: 900,
  deviceScaleFactor: 2,
  mobile: false,
});

async function go(path, waitMs = 4000) {
  await send('Page.navigate', { url: base + path });
  await sleep(waitMs);
}
async function shot(name) {
  const { data } = await send('Page.captureScreenshot', { format: 'png' });
  writeFileSync(join(outDir, name), Buffer.from(data, 'base64'));
  console.log('saved', name);
}

// Dismiss first-run hints, so the drawing is unobstructed.
await go('/', 1500);
await evaluate(`localStorage.setItem('estimator.viewer.hints.v1', 'dismissed'); true`);

// ------------------------------------------------------------------ README set

async function readmeShots() {
  await go('/', 3500);
  await shot('projects.png');

  await go(`/projects/${projectId}/sheets`, 5000);
  await shot('sheets.png');

  await go(`/projects/${projectId}/sheets/${sheetId}`, 6000);
  await shot('viewer.png');

  // Step into the review queue: zooms to the first flagged item and opens it in the inspector.
  await evaluate(
    `document.dispatchEvent(new KeyboardEvent('keydown', { key: 'n', bubbles: true })); true`,
  );
  await sleep(2500);
  await shot('viewer-review.png');

  await go(`/projects/${projectId}/takeoff`, 5000);
  await shot('takeoff.png');
}

// ------------------------------------------------------------------ input helpers

/** Bounding box of the first element the JS expression returns, or null. */
async function rectOf(expr) {
  return evaluate(`(() => {
    const el = ${expr};
    if (!el) return null;
    el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    const r = el.getBoundingClientRect();
    return { x: r.x, y: r.y, w: r.width, h: r.height };
  })()`);
}

/** JS expression: the first element matching `selector` whose label or text is `name`. */
const named = (selector, name) =>
  `[...document.querySelectorAll(${JSON.stringify(selector)})].find((e) =>
    [e.getAttribute('aria-label'), e.textContent].some((t) => (t || '').trim() === ${JSON.stringify(name)}))`;

async function mouse(type, x, y, buttons = 0) {
  await send('Input.dispatchMouseEvent', {
    type,
    x,
    y,
    button: type === 'mouseMoved' && !buttons ? 'none' : 'left',
    buttons,
    clickCount: type === 'mouseMoved' ? 0 : 1,
  });
}

async function clickAt(x, y) {
  await mouse('mouseMoved', x, y);
  await mouse('mousePressed', x, y, 1);
  await mouse('mouseReleased', x, y, 0);
  await sleep(300);
}

async function click(expr, what) {
  const r = await rectOf(expr);
  if (!r) throw new Error(`not found: ${what ?? expr}`);
  await clickAt(r.x + r.w / 2, r.y + r.h / 2);
}

const clickButton = (name) => click(named('button,[role=menuitem],a', name), name);

async function drag(x1, y1, x2, y2) {
  await mouse('mouseMoved', x1, y1);
  await mouse('mousePressed', x1, y1, 1);
  for (let i = 1; i <= 8; i++) {
    await mouse('mouseMoved', x1 + ((x2 - x1) * i) / 8, y1 + ((y2 - y1) * i) / 8, 1);
    await sleep(30);
  }
  await mouse('mouseReleased', x2, y2, 0);
  await sleep(500);
}

const KEYS = {
  Escape: { code: 'Escape', keyCode: 27 },
  Enter: { code: 'Enter', keyCode: 13, text: '\r' },
};

async function press(key) {
  const k = KEYS[key] ?? {
    code: `Key${key.toUpperCase()}`,
    keyCode: key.toUpperCase().charCodeAt(0),
    text: key,
  };
  const common = { key, code: k.code, windowsVirtualKeyCode: k.keyCode };
  await send('Input.dispatchKeyEvent', { type: 'keyDown', ...common, text: k.text });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', ...common });
  await sleep(400);
}

const typeText = (text) => send('Input.insertText', { text });

/** Same-origin API call from the page (the session cookie it sets is the browser's). */
const api = (method, path, body) =>
  evaluate(`fetch('/api${path}', {
    method: ${JSON.stringify(method)},
    headers: { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    body: ${body === undefined ? 'undefined' : JSON.stringify(JSON.stringify(body))},
  }).then(async (r) => ({ status: r.status, body: r.status === 204 ? null : await r.json() }))`);

async function scrollToHeading(text) {
  await evaluate(`(() => {
    const h = [...document.querySelectorAll('h2,h3')].find((e) => e.textContent.trim() === ${JSON.stringify(text)});
    if (h) window.scrollBy(0, h.getBoundingClientRect().top - 72);
    return Boolean(h);
  })()`);
  await sleep(400);
}

/** Centre of the drawing canvas (the viewer's main area). */
async function canvasCenter() {
  const r = await rectOf(`document.querySelector('main[aria-label="Drawing"] svg')`);
  return { x: r.x + r.w / 2, y: r.y + r.h / 2 };
}

// ------------------------------------------------------------------ guide set

async function guideShots() {
  const secret = () => randomBytes(12).toString('base64url');
  const dismissToasts = () =>
    evaluate(
      `document.querySelectorAll('[aria-label="Dismiss notification"]').forEach((b) => b.click()); true`,
    );

  // --- Administrator: turn on accounts (first admin), add an estimator. Random passwords,
  // never printed.
  const adminPassword = secret();
  const setup = await api('POST', '/auth/setup', {
    email: 'avery.admin@example.test',
    name: 'Avery Admin',
    password: adminPassword,
  });
  if (setup.status !== 201) throw new Error(`setup failed (${setup.status})`);
  const erin = await api('POST', '/users', {
    email: 'erin@example.test',
    name: 'Erin Estimator',
    role: 'estimator',
  });
  await api('POST', '/auth/logout');
  await go('/', 3000);
  await shot('sign-in.png');

  // --- Estimator: first sign-in with the temporary password, then their own.
  await api('POST', '/auth/login', {
    email: 'erin@example.test',
    password: erin.body.temporary_password,
  });
  await go('/', 3000);
  await shot('choose-password.png');
  await api('POST', '/auth/password', {
    current_password: erin.body.temporary_password,
    new_password: secret(),
  });

  // --- Start a project.
  await go('/', 3500);
  await clickButton('New project');
  await sleep(500);
  await typeText('Westside Elementary renovation');
  await shot('new-project.png');
  await press('Escape');

  const empty = await api('POST', '/projects', {
    name: 'Westside Elementary renovation',
    client: 'Summit Construction',
  });
  await go(`/projects/${empty.body.id}/sheets`, 4000);
  await shot('upload.png');

  // --- A sheet stamped FOR REFERENCE ONLY starts out of the takeoff, with the reason.
  if (landlordId) {
    await go(`/projects/${landlordId}/sheets`, 5000);
    await click(
      `[...document.querySelectorAll('button')].find((b) => {
        if (!/to check/.test(b.textContent)) return false;
        let e = b;
        for (let i = 0; i < 8 && e; i++) {
          e = e.parentElement;
          if (e && e.textContent.includes('MEP1.0') && !e.textContent.includes('P1.0A')) return true;
        }
        return false;
      })`,
      'MEP1.0 to check',
    );
    await sleep(800);
    await shot('sheets-reference.png');
    await press('Escape');
  }

  // --- Review a sheet: the queue, a correction, drawing, calibration, count by example.
  await go(`/projects/${projectId}/sheets/${sheetId}`, 6000);
  await press('n');
  await sleep(1500);
  await click(
    `document.querySelector('aside[aria-label="Selection"] button[role="combobox"]')`,
    'size select',
  );
  await sleep(600);
  await shot('correct-size.png');
  await press('Escape');

  await press('p');
  const c = await canvasCenter();
  await clickAt(c.x - 220, c.y + 140);
  await clickAt(c.x + 60, c.y + 140);
  await mouse('mouseMoved', c.x + 60, c.y + 20);
  await sleep(400);
  await shot('draw-pipe.png');
  await press('Escape');
  await press('Escape');

  // Calibrate along the 30'-0" dimension between grid lines 1 and 2 (in view after the queue
  // zoomed to the first flagged pipe on P1.0A).
  await press('k');
  await clickAt(c.x - 88, c.y - 127);
  await clickAt(c.x + 452, c.y - 127);
  await sleep(600);
  await typeText(`30'`);
  await shot('calibrate.png');
  await press('Escape');
  await press('Escape');

  await press('e');
  const symbol = await rectOf(
    `[...document.querySelectorAll('g[data-layer="fixtures"] > *')]
       .map((e) => [e, e.getBoundingClientRect()])
       .filter(([, r]) => r.width > 12 && r.width < 80 && r.top > 120 && r.bottom < 560 && r.left > 120 && r.right < 1050)
       .map(([e]) => e)[0]`,
  );
  if (symbol) {
    await drag(symbol.x - 6, symbol.y - 6, symbol.x + symbol.w + 6, symbol.y + symbol.h + 6);
    await sleep(800);
    await shot('count-by-example.png');
    await press('Escape');
  } else {
    console.log('no fixture symbol in view: count-by-example.png skipped');
  }
  await press('Escape');

  // --- A riser-diagram piece: what it runs between, and its length.
  if (riserSheetId) {
    const detail = await api('GET', `/sheets/${riserSheetId}`);
    const drop = (detail.body.fittings || []).find(
      (f) => f.riser && f.riser.kind === 'drop' && f.riser.top === 'overhead' && f.system === 'CW',
    );
    if (drop) {
      await go(
        `/projects/${projectId}/sheets/${riserSheetId}?highlight=${drop.id}&from=takeoff`,
        6000,
      );
      // Bring the inspector's Vertical pipe section (from / to, length) into view.
      await evaluate(`(() => {
        const aside = document.querySelector('aside[aria-label="Selection"]');
        const h = aside && [...aside.querySelectorAll('h2,h3,h4,button,p')].find(
          (e) => e.textContent.trim() === 'Vertical pipe');
        let box = h && h.parentElement;
        while (box && !(box.scrollHeight > box.clientHeight && /auto|scroll/.test(getComputedStyle(box).overflowY)))
          box = box.parentElement;
        if (!box) return false;
        box.scrollTop += h.getBoundingClientRect().top - box.getBoundingClientRect().top - 12;
        return true;
      })()`);
      await sleep(400);
      await shot('riser-piece.png');
    } else {
      console.log('no cold water drop on the riser sheet: riser-piece.png skipped');
    }
  }

  // --- Takeoff: approve, exports.
  await go(`/projects/${projectId}/takeoff`, 5000);
  await clickButton('Approve takeoff');
  await sleep(600);
  await click(`document.querySelector('[role="dialog"] textarea')`, 'note');
  await typeText('Bid set, addendum 1');
  await shot('approve.png');
  await click(
    `[...document.querySelectorAll('[role="dialog"] button')].find((b) => b.textContent.trim() === 'Approve takeoff')`,
    'confirm approval',
  );
  await sleep(1500);
  await dismissToasts();
  await clickButton('More export options');
  await sleep(500);
  await shot('takeoff-approved.png');
  await press('Escape');

  // The Valves & specialties group of the takeoff table.
  await evaluate(`(() => {
    const el = [...document.querySelectorAll('button[aria-expanded]')].find((e) =>
      e.textContent.trim().startsWith('Valves & specialties'));
    if (el) window.scrollBy(0, el.getBoundingClientRect().top - 140);
    return Boolean(el);
  })()`);
  await sleep(500);
  await shot('takeoff-valves.png');

  // --- Settings, comparison, history.
  await go(`/projects/${projectId}/settings`, 5000);
  await shot('settings.png');
  await evaluate(`(() => {
    const p = [...document.querySelectorAll('p')].find((e) => e.textContent.trim() === 'Single-storey heights');
    if (p) window.scrollBy(0, p.getBoundingClientRect().top - 72);
    return Boolean(p);
  })()`);
  await sleep(400);
  await shot('settings-heights.png');
  await scrollToHeading('Hangers');
  await shot('settings-hangers.png');
  await scrollToHeading('Excel template');
  await shot('settings-template.png');

  await go(`/projects/${projectId}/compare`, 6000);
  await shot('compare.png');

  await go(`/projects/${projectId}/activity`, 5000);
  await shot('activity.png');

  // --- Administrator: users and roles, account changes.
  await api('POST', '/auth/logout');
  await api('POST', '/auth/login', { email: 'avery.admin@example.test', password: adminPassword });
  const vic = await api('POST', '/users', {
    email: 'vic@example.test',
    name: 'Vic Viewer',
    role: 'viewer',
  });
  const sam = await api('POST', '/users', {
    email: 'sam@example.test',
    name: 'Sam Summer',
    role: 'viewer',
  });
  await api('PATCH', `/users/${sam.body.user.id}`, { role: 'estimator' });
  await api('PATCH', `/users/${erin.body.user.id}`, { reset_password: true });
  await go('/admin/users', 4000);
  await shot('users.png');
  await clickButton('Add user');
  await sleep(500);
  await typeText('Pat Project Manager');
  await shot('add-user.png');
  await press('Escape');

  // --- A view-only account on the drawing.
  await api('POST', '/auth/logout');
  await api('POST', '/auth/login', {
    email: 'vic@example.test',
    password: vic.body.temporary_password,
  });
  await api('POST', '/auth/password', {
    current_password: vic.body.temporary_password,
    new_password: secret(),
  });
  await go(`/projects/${projectId}/sheets/${sheetId}`, 6000);
  await press('n');
  await sleep(1500);
  await shot('view-only.png');
}

// ------------------------------------------------------------------ run

try {
  if (guide) await guideShots();
  else await readmeShots();
} finally {
  ws.close();
  chrome.kill();
}
process.exit(0);
