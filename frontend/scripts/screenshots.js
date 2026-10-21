// Capture the README screenshots (docs/screenshots/*.png) from a running app with headless
// Chrome over the DevTools protocol. Use synthetic drawings only (never client sets).
//
//   CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
//   node scripts/screenshots.js <outDir> <baseUrl> <projectId> <sheetId>
//
// e.g. node scripts/screenshots.js ../docs/screenshots http://localhost:5173 <project> <P1.0A sheet>
// Needs Node 22+ (global fetch and WebSocket).
import { spawn } from 'node:child_process';
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [outDir, base, projectId, sheetId] = process.argv.slice(2);
if (!sheetId) {
  console.error('usage: node scripts/screenshots.js <outDir> <baseUrl> <projectId> <sheetId>');
  process.exit(2);
}
mkdirSync(outDir, { recursive: true });
const profile = mkdtempSync(join(tmpdir(), 'estimator-shots-'));

const chrome = spawn(
  process.env.CHROME ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  [
    '--headless=new',
    '--remote-debugging-port=9334',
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
    targets = await (await fetch('http://127.0.0.1:9334/json/list')).json();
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

ws.close();
chrome.kill();
process.exit(0);
