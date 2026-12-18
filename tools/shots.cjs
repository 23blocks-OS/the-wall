// Headless screenshots of the demo wall (tools/demo.py) for docs/img/. Nothing opens on the screen.
//   python3 tools/demo.py 23140 &
//   node tools/shots.cjs <playwright module dir> http://127.0.0.1:23140 http://127.0.0.1:23141 docs/img
// bypassCSP: the page's strict CSP forbids eval, which Playwright's waitForFunction uses; the page itself needs none.
// Shared view = the TCP port anyone on the network may open (counts only). Owner view = the login gate (password "demo").
const [pwDir, shared, owner, out] = process.argv.slice(2);
const { chromium } = require(pwDir);
const sizes = {
  desktop: { viewport: { width: 1440, height: 900 } },
  phone: { viewport: { width: 390, height: 844 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true },
};
const shots = [
  ['shared', 'desktop', 'main'], ['owner', 'desktop', 'main'],
  ['shared', 'desktop', 'calendar'], ['owner', 'desktop', 'calendar'],
  ['shared', 'desktop', 'mail'], ['owner', 'desktop', 'mail'],
  ['shared', 'desktop', 'machines'],
  ['shared', 'phone', 'main'], ['owner', 'phone', 'mail'], ['owner', 'phone', 'calendar'],
];
(async () => {
  const browser = await chromium.launch({ headless: true, channel: 'chrome' });
  const errors = [];
  const ctxs = {};
  for (const key of new Set(shots.map(([v, s]) => v + ' ' + s).concat('shared phone'))) {
    const [view, size] = key.split(' ');
    const ctx = await browser.newContext({ ...sizes[size], colorScheme: 'light', reducedMotion: 'reduce', bypassCSP: true });
    if (view === 'owner') {
      const p = await ctx.newPage();
      await p.goto(owner + '/login', { waitUntil: 'load' });
      await p.fill('input[name=password]', 'demo');
      await Promise.all([p.waitForNavigation(), p.click('button[type=submit]')]);
      await p.close();
    }
    ctxs[key] = ctx;
  }
  for (const [view, size, pg] of shots) {
    const page = await ctxs[view + ' ' + size].newPage();
    page.on('pageerror', e => errors.push(`${view}/${size}/${pg}: ${e.message}`));
    await page.goto((view === 'owner' ? owner : shared) + '/#' + pg, { waitUntil: 'load', timeout: 30000 });
    await page.waitForFunction(() => /live/.test(document.getElementById('foot-live')?.textContent || ''), null, { timeout: 30000 });
    await page.waitForTimeout(800);
    const mode = await page.evaluate(() => document.getElementById('foot-live').textContent);
    if (view === 'owner' && !/details/.test(mode)) errors.push(`${view}/${size}/${pg}: owner view shows no details (${mode})`);
    if (view === 'shared' && /details/.test(mode)) errors.push(`${view}/${size}/${pg}: shared view shows details`);
    if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1)) errors.push(`${view}/${size}/${pg}: horizontal overflow`);
    await page.screenshot({ path: `${out}/${size}-${view}-${pg}.png`, fullPage: size === 'phone' });
    await page.close();
  }
  // the phone menu, open
  const pm = await ctxs['shared phone'].newPage();
  await pm.goto(shared + '/#main', { waitUntil: 'load' });
  await pm.waitForTimeout(800);
  await pm.click('#pgb');
  await pm.waitForTimeout(200);
  await pm.screenshot({ path: `${out}/phone-shared-menu.png` });
  // the kiosk screen (?screen=office), as a TV in the office shows it
  const k = await (await browser.newContext({ viewport: { width: 1920, height: 1080 }, colorScheme: 'light', bypassCSP: true })).newPage();
  k.on('pageerror', e => errors.push(`kiosk: ${e.message}`));
  await k.goto(shared + '/?screen=office', { waitUntil: 'load' });
  await k.waitForTimeout(1500);
  await k.screenshot({ path: `${out}/kiosk-office.png` });
  await browser.close();
  if (errors.length) { console.error(errors.join('\n')); process.exit(1); }
  console.log('ok: screenshots in ' + out);
})();
