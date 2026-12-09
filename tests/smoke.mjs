import puppeteer from 'puppeteer-core';

const URL = process.env.URL || 'http://127.0.0.1:12000/';
const errors = [];
const logs = [];

const browser = await puppeteer.launch({
  executablePath: '/usr/bin/chromium',
  headless: 'new',
  args: [
    '--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage',
    '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader',
    '--window-size=1280,800',
  ],
});
const page = await browser.newPage();
await page.setViewport({ width: 1280, height: 800 });
page.on('console', (m) => {
  const t = m.text();
  logs.push(`[${m.type()}] ${t}`);
  if (m.type() === 'error') errors.push(t);
});
page.on('pageerror', (e) => errors.push(`PAGEERROR: ${e.message}`));
page.on('requestfailed', (r) => errors.push(`REQFAIL: ${r.url()} ${r.failure()?.errorText}`));

await page.goto(URL, { waitUntil: 'networkidle2', timeout: 60000 });
await page.waitForFunction(() => window.__game && window.__game.city, { timeout: 60000 });
await page.evaluate(() => localStorage.setItem('neoncity_tutorial_v1', 'true'));

const menuVisible = await page.evaluate(() => !document.getElementById('screen-menu').classList.contains('hidden'));
console.log('menu visible:', menuVisible);

await page.evaluate(() => document.getElementById('btn-new').click());
await new Promise((r) => setTimeout(r, 1500));

const startState = await page.evaluate(() => {
  const g = window.__game;
  return {
    inGame: g.inGame, paused: g.paused, health: g.player.health,
    pos: { x: g.player.pos.x, z: g.player.pos.z },
    buildings: g.city.buildings.length,
    colliders: g.city.colliders.length,
    peds: g.npcs.peds.length,
    traffic: g.npcs.traffic.length,
    money: g.state.money,
    stage: g.missions.stage,
    drawCalls: g.renderer.info.render.calls,
    triangles: g.renderer.info.render.triangles,
  };
});
console.log('start:', JSON.stringify(startState));

// walk forward
await page.evaluate(() => window.__game.input.keys.add('KeyW'));
await new Promise((r) => setTimeout(r, 1500));
await page.evaluate(() => window.__game.input.keys.delete('KeyW'));
const afterWalk = await page.evaluate(() => {
  const g = window.__game;
  return { x: g.player.pos.x, z: g.player.pos.z };
});
console.log('after walk:', JSON.stringify(afterWalk));

// spawn a car next to the player, enter it, drive
const driveResult = await page.evaluate(async () => {
  const g = window.__game;
  const { spawnVehicle } = await import('/src/entities/vehicle.js');
  const v = spawnVehicle(g.scene, g.city, 'sedan', g.player.pos.x + 3, g.player.pos.z, 0);
  g.vehicles.push(v);
  g.tryEnterVehicle();
  const entered = g.player.inVehicle === v;
  const before = { x: v.pos.x, z: v.pos.z };
  g.input.keys.add('KeyW');
  return { entered, before };
});
await new Promise((r) => setTimeout(r, 1800));
const driveAfter = await page.evaluate(() => {
  const g = window.__game;
  g.input.keys.delete('KeyW');
  const v = g.player.inVehicle;
  return { inVehicle: !!v, speed: v ? v.speed : 0, pos: v ? { x: v.pos.x, z: v.pos.z } : null, speedHud: document.getElementById('speed-value').textContent };
});
console.log('drive:', JSON.stringify({ ...driveResult, ...driveAfter }));

await page.evaluate(() => { const g = window.__game; if (g.player.inVehicle) g.exitVehicle(); });
await new Promise((r) => setTimeout(r, 400));

// shooting / wanted
const combat = await page.evaluate(async () => {
  const g = window.__game;
  g.state.weapons.pistol = true;
  g.state.ammo.pistol = 30;
  g.selectWeapon('pistol');
  const before = g.state.ammo.pistol;
  g.input.mouse.leftPressed = true;
  await new Promise((r) => setTimeout(r, 120));
  return { ammoBefore: before, ammoAfter: g.state.ammo.pistol, wanted: g.state.wanted };
});
console.log('combat:', JSON.stringify(combat));

// mission marker exists and objective text
const mission = await page.evaluate(() => {
  const g = window.__game;
  return { stage: g.missions.stage, marker: !!g.missions.activeMarker, objective: document.getElementById('objective-text').textContent };
});
console.log('mission:', JSON.stringify(mission));

// save / load
const save = await page.evaluate(() => {
  const g = window.__game;
  g.saveGame(true);
  const raw = localStorage.getItem('neoncity_save_v1');
  return { saved: !!raw, bytes: raw?.length || 0 };
});
console.log('save:', JSON.stringify(save));

// mobile viewport check
await page.setViewport({ width: 390, height: 844, isMobile: true, hasTouch: true });
await new Promise((r) => setTimeout(r, 600));
const mobile = await page.evaluate(() => ({
  controlsVisible: !document.getElementById('mobile-controls').classList.contains('hidden'),
  minimap: document.getElementById('minimap').getBoundingClientRect().width,
}));
console.log('mobile:', JSON.stringify(mobile));

await page.setViewport({ width: 1280, height: 800 });
await new Promise((r) => setTimeout(r, 800));
await page.screenshot({ path: 'tests/screenshot-game.png' });

console.log('fps:', await page.evaluate(() => window.__game.fpsValue));
console.log('ERRORS:', errors.length);
for (const e of errors.slice(0, 20)) console.log(' -', e);
await browser.close();
process.exit(errors.length ? 1 : 0);
