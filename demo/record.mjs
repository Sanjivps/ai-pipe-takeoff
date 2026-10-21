// Product demo: drives the real app (frontend + backend must be running) and writes
// demo/out/estimator-demo.mp4. Uses synthetic drawings only — never client sets.
//
//   APP=http://127.0.0.1:5174 API=http://127.0.0.1:8010 PDF=/path/to/demo-set.pdf node record.mjs
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  assemble, caption, card, click, clickAt, hover, launch, moveTo, sleep, startRecording, typeText, wheelZoom,
} from './lib.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const APP = process.env.APP ?? 'http://127.0.0.1:5174';
const API = process.env.API ?? 'http://127.0.0.1:8010';
const PDF = process.env.PDF;
const OUT = join(HERE, 'out');
if (!PDF) throw new Error('set PDF=/path/to/demo-set.pdf (synthetic set)');
mkdirSync(OUT, { recursive: true });

const s = await launch({ width: 1600, height: 900, scale: 1.2 });
const { page } = s;
page.setDefaultTimeout(30000);

// Sheet points -> screen pixels, using the overlay SVG's live transform.
async function toScreen(x, y) {
  return page.evaluate(([px, py]) => {
    const g = document.querySelector('g[data-layer="pipes"]');
    const pt = g.ownerSVGElement.createSVGPoint();
    pt.x = px; pt.y = py;
    const r = pt.matrixTransform(g.getScreenCTM());
    return { x: r.x, y: r.y };
  }, [x, y]);
}
async function api(path) {
  const r = await fetch(API + path);
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json();
}

// ---- prepare (not recorded): start from an empty project list
for (const p of await api('/api/projects')) await fetch(`${API}/api/projects/${p.id}`, { method: 'DELETE' });
await page.goto(APP + '/');
await page.evaluate(() => localStorage.setItem('estimator.viewer.hints.v1', 'dismissed'));
await page.reload();
await page.getByRole('button', { name: 'New project' }).first().waitFor();
await sleep(500);

const rec = await startRecording(s, join(OUT, 'frames'));
const T0 = Date.now();
const mark = (n) => console.log(`${((Date.now() - T0) / 1000).toFixed(1)}s  ${n}`);

// ---- 1. Title
mark('1. Title');
await card(s, `<h1>Pipe takeoff from PDF drawings</h1>
  <p>Upload a plumbing or mechanical drawing set. Pipes, fittings and fixtures are found automatically. Your estimators review and export.</p>`, 3600);
await card(s, null, 600);

// ---- 2. New project
mark('2. New project');
await caption(s, 'Start a project and add the drawing set.');
await sleep(600);
await click(s, page.getByRole('button', { name: 'New project' }).first());
await page.getByLabel('Project name').waitFor();
await sleep(300);
await click(s, page.getByLabel('Project name'), { ms: 400 });
await typeText(s, 'Meridian Music, Store 214', 28);
await click(s, page.getByLabel('Client'), { ms: 400 });
await typeText(s, 'Bayside Mechanical', 28);
await sleep(300);
await click(s, page.getByRole('button', { name: 'Create project' }));
await page.locator('input[type=file]').first().waitFor({ state: 'attached' });
await sleep(700);

// ---- 3. Upload + automatic analysis
mark('3. Upload + automatic analysis');
await caption(s, 'Drop in the whole set. Every sheet is read, sorted and scaled automatically.');
const drop = page.getByText('Drop', { exact: false }).first();
await hover(s, drop, 700);
await sleep(300);
await page.locator('input[type=file]').first().setInputFiles({
  name: 'Meridian_Music_MEP_Set.pdf', mimeType: 'application/pdf', buffer: readFileSync(PDF),
});
await page.locator('a[title^="Open"]', { hasText: 'P1.0A' }).first().waitFor({ timeout: 60000 });
await page.getByText('Ready', { exact: true }).first().waitFor({ timeout: 60000 });
await sleep(2600);

// ---- 4. Detection on the plan
mark('4. Detection on the plan');
const projectId = page.url().split('/projects/')[1].split('/')[0];
const sheets = await api(`/api/projects/${projectId}/sheets`);
const plan = sheets.find((x) => x.sheet_number === 'P1.0A');
await page.addStyleTag({ content: 'g[data-layer=pipes],g[data-layer=fittings],g[data-layer=fixtures],g[data-layer=review]{transition:opacity 1.6s ease} html.demo-hide g[data-layer=pipes],html.demo-hide g[data-layer=fittings],html.demo-hide g[data-layer=fixtures],html.demo-hide g[data-layer=review]{opacity:0}' });
await page.evaluate(() => document.documentElement.classList.add('demo-hide'));
await click(s, page.locator('a[title^="Open"]', { hasText: 'P1.0A' }).first());
await page.locator('g[data-layer="pipes"] polyline').first().waitFor({ state: 'attached' });
await sleep(800);
await caption(s, 'The plumbing plan, exactly as drawn.');
await sleep(2200);
await caption(s, 'Every pipe is traced, sized and assigned to its system.');
await page.evaluate(() => document.documentElement.classList.remove('demo-hide'));
await sleep(2400);

// zoom into the restroom core
const core = await toScreen(520, 330);
await moveTo(s, core.x, core.y, 800);
await wheelZoom(s, 6, { delta: -60, gap: 60 });
await sleep(700);

// hover a labeled sanitary main to show the tooltip
const detail = await api(`/api/sheets/${plan.id}`);
const main = detail.pipes
  .filter((p) => p.system === 'SAN' && p.size_in === 4 && !p.existing)
  .sort((a, b) => (b.length_ft ?? 0) - (a.length_ft ?? 0))[0];
if (main) {
  const [a, b] = [main.points[0], main.points[1]];
  const mid = await toScreen((a[0] + b[0]) / 2, (a[1] + b[1]) / 2);
  await moveTo(s, mid.x, mid.y, 900);
  await sleep(1900);
}
await caption(s, 'Fittings and fixtures are counted from the same drawing.');
const wc = detail.fixtures.find((f) => f.type === 'water_closet');
if (wc) {
  const c = await toScreen((wc.bbox[0] + wc.bbox[2]) / 2, (wc.bbox[1] + wc.bbox[3]) / 2);
  await moveTo(s, c.x, c.y, 800);
  await sleep(1300);
}
const tee = detail.fittings.find((f) => f.type === 'tee' && f.system === 'CW');
if (tee) {
  const c = await toScreen(tee.x, tee.y);
  await moveTo(s, c.x, c.y, 800);
  await sleep(1300);
}

// ---- 5. Review loop
mark('5. Review loop');
await caption(s, 'Anything uncertain is flagged. Step through, fix, and mark it verified.');
await click(s, page.getByRole('button', { name: /Needs review/ }).first());
await sleep(1400);
const verify = page.getByRole('button', { name: 'Mark verified' }).first();
if (await verify.isVisible().catch(() => false)) {
  await click(s, verify);
  await sleep(1400);
}

// ---- 6. Draw a missed run
mark('6. Draw a missed run');
await page.keyboard.press('Escape');
await caption(s, 'Add anything that was missed. Lengths come from the sheet scale.');
await click(s, page.getByRole('button', { name: 'Fit sheet' }).first(), { ms: 600, pause: 500 });
const room = await toScreen(985, 400);
await moveTo(s, room.x, room.y, 700);
await wheelZoom(s, 7, { delta: -60, gap: 60 });
await sleep(500);
await click(s, page.getByRole('button', { name: /Draw pipe/ }).first(), { ms: 600 });
const a1 = await toScreen(940, 455), a2 = await toScreen(1032, 455), a3 = await toScreen(1032, 352);
await clickAt(s, a1.x, a1.y, { ms: 700 });
await moveTo(s, a2.x, a2.y, 700);
await clickAt(s, a2.x, a2.y, { ms: 120 });
await moveTo(s, a3.x, a3.y, 600);
await clickAt(s, a3.x, a3.y, { ms: 120 });
await sleep(250);
await page.keyboard.press('Enter');
await sleep(700);
const cwChip = page.locator('[role=radiogroup][aria-label="System"] [role=radio][aria-label="Domestic Cold Water"]').first();
if (await cwChip.isVisible().catch(() => false)) {
  await click(s, cwChip, { ms: 600 });
  await sleep(500);
}
const sizeTrigger = page.getByLabel('Size', { exact: true }).first();
if (await sizeTrigger.isVisible().catch(() => false)) {
  await click(s, sizeTrigger, { ms: 500 });
  const opt = page.getByRole('option', { name: '3/4"', exact: true }).first();
  if (await opt.isVisible().catch(() => false)) await click(s, opt, { ms: 500 });
  await sleep(900);
}

// ---- 7. Takeoff
mark('7. Takeoff');
await page.keyboard.press('Escape');
await caption(s, 'The takeoff updates as you go: pipe by size and material, fittings and fixtures.');
await click(s, page.getByLabel('Back to sheets').first());
await click(s, page.getByRole('link', { name: 'Takeoff' }).first());
await page.getByRole('button', { name: 'Export to Excel' }).waitFor();
await sleep(1500);
await moveTo(s, 800, 620, 700);
for (let i = 0; i < 4; i++) { await page.mouse.wheel(0, 130); await sleep(200); }
await sleep(700);
for (let i = 0; i < 5; i++) { await page.mouse.wheel(0, -120); await sleep(90); }
await sleep(400);

// ---- 8. Export
mark('8. Export');
await caption(s, 'Export to Excel, CSV, or a marked-up PDF for the estimate file.');
await hover(s, page.getByRole('button', { name: 'Marked-up PDF' }));
await sleep(700);
await hover(s, page.getByRole('button', { name: 'CSV' }));
await sleep(400);
await click(s, page.getByRole('button', { name: 'Export to Excel' }));
await sleep(1100);

// marked-up PDF page as a still
const pdfBytes = Buffer.from(await (await fetch(`${API}/api/projects/${projectId}/export.pdf`)).arrayBuffer());
writeFileSync(join(OUT, 'marked.pdf'), pdfBytes);
const png = join(OUT, 'marked-p2.png');
execFileSync(join(HERE, '..', 'backend', '.venv', 'bin', 'python'), ['-c', `
import cv2, sys
from app.pipeline.pdf_engine import PdfFile
d = PdfFile(sys.argv[1]); p = next(pg for pg in d if pg.width > 1500)
clip = (p.width*0.03, p.height*0.05, p.width*0.48, p.height*0.42)
cv2.imwrite(sys.argv[2], cv2.cvtColor(p.render(100, clip=clip), cv2.COLOR_RGB2BGR))`, join(OUT, 'marked.pdf'), png],
  { cwd: join(HERE, '..', 'backend') });
const img = `data:image/png;base64,${readFileSync(png).toString('base64')}`;
await caption(s, null);
await card(s, `<img src="${img}" style="max-width:1360px;max-height:640px;border:1px solid #e2e8f0;border-radius:8px;box-shadow:0 10px 40px rgba(15,23,42,.12)"/>
  <p style="font-size:22px">Marked-up PDF: every counted item drawn on the original sheets.</p>`, 3600);

// ---- 9. Close
mark('9. Close');
const t = await api(`/api/projects/${projectId}/takeoff`);
const sheetsRead = (await api(`/api/projects/${projectId}/sheets`)).length;
const fmt = (n) => Math.round(n).toLocaleString('en-US');
await card(s, `<h1>From drawing set to takeoff</h1>
  <div class="stats">
    <div class="stat"><b>${sheetsRead}</b><span>sheets read</span></div>
    <div class="stat"><b>${fmt(t.summary.total_pipe_ft)} LF</b><span>pipe measured</span></div>
    <div class="stat"><b>${fmt(t.summary.fittings)}</b><span>fittings</span></div>
    <div class="stat"><b>${fmt(t.summary.fixtures)}</b><span>fixtures</span></div>
  </div>
  <p style="margin-top:26px">Analysis takes seconds. Estimators review instead of tracing.</p>`, 4600);

mark('end');
const result = await rec.stop();
await s.browser.close();
assemble(result, join(OUT, 'estimator-demo.mp4'));
console.log('frames', result.frames.length, '->', join(OUT, 'estimator-demo.mp4'));
