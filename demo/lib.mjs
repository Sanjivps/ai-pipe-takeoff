// Recording toolkit for the product demo: headless Chrome via playwright-core, frames
// captured with the DevTools screencast (crisp, change-driven), an on-screen cursor,
// plain captions / title cards, and ffmpeg assembly to H.264.
import { execFileSync } from 'node:child_process';
import { mkdirSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { chromium } from 'playwright-core';

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const CHROME = process.env.CHROME ?? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';

// Injected into every page: cursor, click ripple, caption bar and title card layers.
const OVERLAY_SCRIPT = `
(() => {
  if (window.__demo) return;
  const css = \`
    #demo-cursor{position:fixed;left:0;top:0;width:22px;height:22px;z-index:2147483647;pointer-events:none;
      transform:translate(-100px,-100px);transition:none;filter:drop-shadow(0 1px 1.5px rgba(0,0,0,.35))}
    .demo-ripple{position:fixed;width:34px;height:34px;margin:-17px 0 0 -17px;border-radius:50%;
      border:2px solid rgba(37,99,235,.85);z-index:2147483646;pointer-events:none;animation:demoRipple .45s ease-out forwards}
    @keyframes demoRipple{from{transform:scale(.3);opacity:1}to{transform:scale(1.25);opacity:0}}
    #demo-caption{position:fixed;left:50%;bottom:44px;transform:translate(-50%,12px);z-index:2147483645;pointer-events:none;
      max-width:1100px;padding:14px 26px;border-radius:12px;background:rgba(15,23,42,.92);color:#fff;
      font:500 24px/1.35 Inter,ui-sans-serif,system-ui,sans-serif;letter-spacing:-.01em;text-align:center;
      opacity:0;transition:opacity .35s ease,transform .35s ease;box-shadow:0 8px 30px rgba(15,23,42,.25)}
    #demo-caption.show{opacity:1;transform:translate(-50%,0)}
    #demo-card{position:fixed;inset:0;z-index:2147483644;background:#fff;display:flex;flex-direction:column;
      align-items:center;justify-content:center;gap:18px;opacity:0;pointer-events:none;transition:opacity .5s ease;
      font-family:Inter,ui-sans-serif,system-ui,sans-serif;color:#0f172a;text-align:center;padding:0 120px}
    #demo-card.show{opacity:1}
    #demo-card h1{font-size:54px;font-weight:600;letter-spacing:-.025em;margin:0;line-height:1.15}
    #demo-card p{font-size:26px;color:#475569;margin:0;line-height:1.45;max-width:1150px}
    #demo-card .stats{display:flex;gap:64px;margin-top:24px}
    #demo-card .stat{display:flex;flex-direction:column;align-items:center;gap:8px}
    #demo-card .stat b{display:block;font-size:46px;line-height:1.1;font-weight:600;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
    #demo-card .stat span{display:block;font-size:19px;line-height:1.3;color:#64748b}
  \`;
  const install = () => {
    if (document.getElementById('demo-cursor')) return;
    const style = document.createElement('style'); style.textContent = css; document.head.appendChild(style);
    const cur = document.createElement('div'); cur.id = 'demo-cursor';
    cur.innerHTML = '<svg width="22" height="22" viewBox="0 0 22 22"><path d="M3 2l15 8.2-6.6 1.5-3.2 6.3z" fill="#0f172a" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>';
    document.body.appendChild(cur);
    const cap = document.createElement('div'); cap.id = 'demo-caption'; document.body.appendChild(cap);
    const card = document.createElement('div'); card.id = 'demo-card'; document.body.appendChild(card);
    document.addEventListener('mousemove', (e) => { cur.style.transform = 'translate(' + (e.clientX - 3) + 'px,' + (e.clientY - 2) + 'px)'; }, true);
    document.addEventListener('mousedown', (e) => {
      const r = document.createElement('div'); r.className = 'demo-ripple';
      r.style.left = e.clientX + 'px'; r.style.top = e.clientY + 'px';
      document.body.appendChild(r); setTimeout(() => r.remove(), 500);
    }, true);
  };
  window.__demo = {
    caption(text) {
      install(); const el = document.getElementById('demo-caption');
      if (!text) { el.classList.remove('show'); return; }
      el.textContent = text; el.classList.add('show');
    },
    card(html) {
      install(); const el = document.getElementById('demo-card');
      if (!html) { el.classList.remove('show'); return; }
      el.innerHTML = html; el.classList.add('show');
    },
  };
  if (document.body) install(); else document.addEventListener('DOMContentLoaded', install);
})();
`;

export async function launch({ width = 1600, height = 900, scale = 1.2 } = {}) {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true, args: ['--hide-scrollbars'] });
  const context = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: scale });
  await context.addInitScript(OVERLAY_SCRIPT);
  const page = await context.newPage();
  return { browser, context, page, mouse: { x: width / 2, y: height / 2 } };
}

/** Change-driven frame capture through the DevTools screencast. */
export async function startRecording(session, framesDir) {
  rmSync(framesDir, { recursive: true, force: true });
  mkdirSync(framesDir, { recursive: true });
  const cdp = await session.context.newCDPSession(session.page);
  const frames = [];
  let n = 0;
  cdp.on('Page.screencastFrame', async ({ data, metadata, sessionId }) => {
    const file = join(framesDir, `f${String(n++).padStart(6, '0')}.jpg`);
    writeFileSync(file, Buffer.from(data, 'base64'));
    frames.push({ file, t: Date.now() / 1000 }); // arrival time: same clock as stop()
    try { await cdp.send('Page.screencastFrameAck', { sessionId }); } catch { /* closing */ }
  });
  const { width, height } = session.page.viewportSize();
  const px = (v) => Math.round(v * 1.2);
  await cdp.send('Page.startScreencast', { format: 'jpeg', quality: 94, maxWidth: px(width), maxHeight: px(height), everyNthFrame: 1 });
  return {
    async stop() {
      await sleep(300);
      const end = Date.now() / 1000;
      await cdp.send('Page.stopScreencast');
      return { frames, end };
    },
  };
}

/** Assemble change-driven frames into a constant-rate H.264 MP4 (resampled exactly). */
export function assemble({ frames, end }, outFile, { fps = 30 } = {}) {
  if (!frames.length) throw new Error('no frames captured');
  const dir = outFile.replace(/\.mp4$/, '.cfr');
  rmSync(dir, { recursive: true, force: true });
  mkdirSync(dir, { recursive: true });
  const t0 = frames[0].t;
  const total = Math.ceil((end - t0) * fps);
  let j = 0;
  for (let k = 0; k < total; k++) {
    const t = t0 + k / fps;
    while (j + 1 < frames.length && frames[j + 1].t <= t) j++;
    symlinkSync(frames[j].file, join(dir, `c${String(k).padStart(6, '0')}.jpg`));
  }
  execFileSync('ffmpeg', [
    '-y', '-loglevel', 'error', '-framerate', String(fps), '-i', join(dir, 'c%06d.jpg'),
    '-vf', 'scale=1920:1080:flags=lanczos,format=yuv420p',
    '-c:v', 'libx264', '-preset', 'slow', '-crf', '18', '-movflags', '+faststart', outFile,
  ], { stdio: 'inherit' });
}

// ------------------------------------------------------------------ interaction

const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);

/** Glide the visible cursor to (x, y). */
export async function moveTo(s, x, y, ms = 650) {
  const { x: x0, y: y0 } = s.mouse;
  const steps = Math.max(8, Math.round(ms / 16));
  for (let i = 1; i <= steps; i++) {
    const k = ease(i / steps);
    await s.page.mouse.move(x0 + (x - x0) * k, y0 + (y - y0) * k);
    await sleep(ms / steps);
  }
  s.mouse = { x, y };
}

async function center(locator) {
  await locator.waitFor({ state: 'visible', timeout: 15000 });
  await locator.scrollIntoViewIfNeeded();
  const b = await locator.boundingBox();
  if (!b) throw new Error('element has no box');
  return { x: b.x + b.width / 2, y: b.y + b.height / 2 };
}

export async function hover(s, locator, ms = 650) {
  const c = await center(locator);
  await moveTo(s, c.x, c.y, ms);
  return c;
}

export async function click(s, locator, { ms = 650, pause = 250 } = {}) {
  const c = await hover(s, locator, ms);
  await sleep(120);
  await s.page.mouse.down();
  await sleep(70);
  await s.page.mouse.up();
  await sleep(pause);
  return c;
}

export async function clickAt(s, x, y, { ms = 650, pause = 200, double = false } = {}) {
  await moveTo(s, x, y, ms);
  await sleep(100);
  await s.page.mouse.click(x, y, double ? { clickCount: 2 } : undefined);
  await sleep(pause);
}

/** Type like a person. */
export async function typeText(s, text, delay = 45) {
  await s.page.keyboard.type(text, { delay });
}

/** Smooth zoom with ctrl+wheel around the current cursor position. */
export async function wheelZoom(s, ticks, { delta = -60, gap = 28 } = {}) {
  await s.page.keyboard.down('Control');
  for (let i = 0; i < Math.abs(ticks); i++) {
    await s.page.mouse.wheel(0, ticks > 0 ? delta : -delta);
    await sleep(gap);
  }
  await s.page.keyboard.up('Control');
}

export async function caption(s, text, hold = 0) {
  await s.page.evaluate((t) => window.__demo?.caption(t), text);
  if (hold) await sleep(hold);
}

export async function card(s, html, hold = 0) {
  await s.page.evaluate((h) => window.__demo?.card(h), html);
  if (hold) await sleep(hold);
}
