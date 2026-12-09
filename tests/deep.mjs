import puppeteer from 'puppeteer-core';
import { PRICES } from '../src/core/economy.js';

const URL = process.env.URL || 'http://127.0.0.1:12000/';
const errors = [];
const results = [];
const check = (name, ok, extra = '') => {
  results.push({ name, ok, extra });
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${extra ? '  — ' + extra : ''}`);
};

const browser = await puppeteer.launch({
  executablePath: '/usr/bin/chromium',
  headless: 'new',
  args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage',
    '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--window-size=1024,768'],
});
const page = await browser.newPage();
await page.setViewport({ width: 1024, height: 768 });
page.on('pageerror', (e) => errors.push(`PAGEERROR: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error') errors.push(`CONSOLE: ${m.text()}`); });
page.on('requestfailed', (r) => errors.push(`REQFAIL: ${r.url()} ${r.failure()?.errorText}`));

await page.goto(URL, { waitUntil: 'networkidle2', timeout: 60000 });
await page.evaluate(() => {
  localStorage.setItem('neoncity_settings_v1', JSON.stringify({
    quality: 'low', shadows: false, volume: 0, sensitivity: 100, invertY: false, showFps: true,
  }));
  localStorage.setItem('neoncity_tutorial_v1', 'true');
});
await page.reload({ waitUntil: 'networkidle2' });
await page.waitForFunction(() => window.__game && window.__game.city, { timeout: 60000 });
check('page loads and engine boots', true);

await page.evaluate(() => {
  const g = window.__game;
  window.step = (n, dt = 1 / 60) => {
    g.paused = true;
    for (let i = 0; i < n; i++) { g.update(dt); g.render(dt); }
  };
  window.advance = (n = 1) => { for (let i = 0; i < n; i++) g.advanceDialog(); };
});
await page.evaluate(() => document.getElementById('btn-new').click());
await new Promise((r) => setTimeout(r, 1800));
await page.evaluate(() => { const g = window.__game; let guard = 0; while (g.dialogOpen && guard++ < 20) g.advanceDialog(); });
check('new game starts', await page.evaluate(() => window.__game.inGame && !window.__game.paused));

// ================= UI flows =================
const pauseFlow = await page.evaluate(() => {
  const g = window.__game;
  const screen = document.getElementById('screen-pause');
  g.paused = false;
  window.dispatchEvent(new KeyboardEvent('keydown', { code: 'Escape', bubbles: true }));
  const opened = !screen.classList.contains('hidden') && g.paused && g.menus.current === 'screen-pause';
  window.dispatchEvent(new KeyboardEvent('keydown', { code: 'Escape', bubbles: true }));
  const closed = screen.classList.contains('hidden') && !g.paused && g.menus.current === null;
  return { opened, closed };
});
check('pause menu opens with Escape', pauseFlow.opened);
check('pause menu closes with Escape', pauseFlow.closed);

const mapFlow = await page.evaluate(() => {
  const g = window.__game;
  const screen = document.getElementById('screen-map');
  g.paused = false;
  window.dispatchEvent(new KeyboardEvent('keydown', { code: 'KeyM', bubbles: true }));
  const opened = !screen.classList.contains('hidden') && g.hud.mapOpen && g.paused && g.menus.current === 'screen-map';
  window.dispatchEvent(new KeyboardEvent('keydown', { code: 'Escape', bubbles: true }));
  const closed = screen.classList.contains('hidden') && !g.hud.mapOpen && !g.paused;
  return { opened, closed };
});
check('map screen opens with M', mapFlow.opened);
check('map screen closes with Escape', mapFlow.closed);

const invFlow = await page.evaluate(() => {
  const g = window.__game;
  const screen = document.getElementById('screen-inventory');
  g.paused = false;
  window.dispatchEvent(new KeyboardEvent('keydown', { code: 'KeyI', bubbles: true }));
  const rows = [...document.querySelectorAll('#inv-list .inv-item')].map((r) => r.textContent);
  const opened = !screen.classList.contains('hidden') && g.paused && g.menus.current === 'screen-inventory';
  document.getElementById('btn-inv-close').click();
  const closed = screen.classList.contains('hidden') && !g.paused;
  return { opened, closed, rows: rows.length, money: rows.some((t) => t.includes('Money')), health: rows.some((t) => t.includes('Health')) };
});
check('inventory opens with I and lists gear', invFlow.opened && invFlow.rows >= 8 && invFlow.money && invFlow.health, `${invFlow.rows} rows`);
check('inventory closes back to gameplay', invFlow.closed);

const settingsFlow = await page.evaluate(() => {
  const g = window.__game;
  const sel = document.getElementById('set-quality');
  const shadows = document.getElementById('set-shadows');
  const snap = () => ({
    quality: g.store.settings.quality,
    pixelRatio: g.renderer.getPixelRatio(),
    fog: g.scene.fog.density,
    shadows: g.renderer.shadowMap.enabled,
  });
  const before = snap();
  shadows.checked = true;
  sel.value = 'medium';
  sel.dispatchEvent(new Event('change', { bubbles: true }));
  const medium = snap();
  sel.value = 'low';
  sel.dispatchEvent(new Event('change', { bubbles: true }));
  const backToLow = snap();
  shadows.checked = false;
  shadows.dispatchEvent(new Event('change', { bubbles: true }));
  return { before, medium, backToLow, restored: snap() };
});
check('settings quality change applies to renderer and fog',
  settingsFlow.medium.quality === 'medium' && settingsFlow.medium.pixelRatio > settingsFlow.before.pixelRatio && settingsFlow.medium.fog < settingsFlow.before.fog,
  `pixelRatio ${settingsFlow.before.pixelRatio} → ${settingsFlow.medium.pixelRatio}, fog ${settingsFlow.before.fog} → ${settingsFlow.medium.fog}`);
check('low quality disables shadows even when enabled',
  settingsFlow.medium.shadows === true && settingsFlow.backToLow.shadows === false);
check('settings restored to low quality', settingsFlow.restored.quality === 'low' && settingsFlow.restored.shadows === false);

const shopFlow = await page.evaluate(() => {
  const g = window.__game;
  const screen = document.getElementById('screen-shop');
  g.state.money = 5000;
  g.state.weapons.pistol = false;
  g.state.weapons.smg = false;
  g.paused = false;
  g.openShop({ name: 'Ammu-Neon', type: 'weapon' });
  const opened = !screen.classList.contains('hidden') && g.paused;
  const first = document.querySelectorAll('#shop-list button')[0];
  const label = first.textContent;
  const money0 = g.state.money;
  first.click();
  const owned = document.querySelectorAll('#shop-list button')[0];
  const out = {
    opened,
    label,
    money0,
    money1: g.state.money,
    pistol: g.state.weapons.pistol,
    shopMoney: document.getElementById('shop-money').textContent,
    ownedLabel: owned.textContent,
    ownedDisabled: owned.disabled,
    stillOpen: !screen.classList.contains('hidden'),
  };
  document.getElementById('btn-shop-close').click();
  out.closed = screen.classList.contains('hidden') && !g.paused;
  return out;
});
check('shop screen opens', shopFlow.opened && shopFlow.label === `$${PRICES.pistol}`);
check('shop buy button deducts cash and grants item',
  shopFlow.money1 === shopFlow.money0 - PRICES.pistol && shopFlow.pistol === true, `$${shopFlow.money0} → $${shopFlow.money1}`);
check('shop cash readout updates', shopFlow.shopMoney.includes((5000 - PRICES.pistol).toLocaleString('en-US')), shopFlow.shopMoney);
check('purchased weapon is marked OWNED and disabled', shopFlow.ownedLabel === 'OWNED' && shopFlow.ownedDisabled === true);
check('shop closes back to gameplay', shopFlow.closed);

// ================= police chase / BUSTED / respawn =================
const chase = await page.evaluate(() => {
  const g = window.__game;
  g.menus.hideAll();
  g.player.inVehicle = null;
  g.player.group.visible = true;
  g.player.health = 100;
  g.player.dead = false;
  g.player.teleport(75, 140, 0);
  g.setWanted(3);
  let frames = 0;
  while (g.npcs.police.length === 0 && frames < 600) { step(1); frames++; }
  const wantedAtSpawn = g.state.wanted;
  const spawned = g.npcs.police.length;
  const dist = () => (g.npcs.police.length
    ? Math.min(...g.npcs.police.map((v) => Math.hypot(v.pos.x - g.player.pos.x, v.pos.z - g.player.pos.z)))
    : Infinity);
  const d0 = dist();
  step(240);
  let d1 = dist();
  let extra = 0;
  while (d1 > d0 - 5 && extra < 480) { step(60); extra += 60; d1 = dist(); }
  return { frames, spawned, wantedAtSpawn, d0, d1, extra };
});
check('police units spawn when wanted rises', chase.spawned > 0 && chase.wantedAtSpawn === 3,
  `${chase.spawned} unit(s) after ${chase.frames} frames`);
check('police units pursue the player', chase.d1 < chase.d0 - 5,
  `${chase.d0.toFixed(1)} → ${chase.d1.toFixed(1)} units (extra ${chase.extra} frames)`);

const busted = await page.evaluate(async () => {
  const g = window.__game;
  g.menus.hideAll();
  g.setWanted(0);
  g.npcs.clearWanted();
  g.bustedCooldown = 0;
  g.wastedCooldown = 0;
  g.player.dead = false;
  g.player.health = 100;
  g.state.health = 100;
  g.player.inVehicle = null;
  g.player.group.visible = true;
  g.player.teleport(0, 0, 0);
  const { spawnVehicle } = await import('/src/entities/vehicle.js');
  const cruiser = spawnVehicle(g.scene, g.city, 'police', 3, 0, 0);
  cruiser.isPolice = true;
  g.npcs.police.push(cruiser);
  step(2);
  const out = {
    gameover: !document.getElementById('screen-gameover').classList.contains('hidden'),
    title: document.getElementById('gameover-title').textContent,
    wanted: g.state.wanted,
  };
  // damage + heat the player, then respawn to prove the reset
  g.player.health = 21;
  g.state.wanted = 4;
  g.respawn();
  out.respawn = {
    health: g.player.health,
    stateHealth: g.state.health,
    wanted: g.state.wanted,
    hudWanted: document.getElementById('wanted').textContent,
    paused: g.paused,
    gameover: !document.getElementById('screen-gameover').classList.contains('hidden'),
    x: Math.round(g.player.pos.x),
    z: Math.round(g.player.pos.z),
    inVehicle: !!g.player.inVehicle,
  };
  return out;
});
check('BUSTED screen appears when a cruiser reaches the player', busted.gameover && busted.title === 'BUSTED');
check('BUSTED clears the wanted level', busted.wanted === 0);
check('respawn restores health and clears wanted',
  busted.respawn.health === 100 && busted.respawn.stateHealth === 100 && busted.respawn.wanted === 0 && busted.respawn.hudWanted === '');
check('respawn returns player to hospital and hides game over',
  busted.respawn.x === -225 && busted.respawn.z === 95 && busted.respawn.paused === false && busted.respawn.gameover === false && busted.respawn.inVehicle === false);

// ================= vehicle destruction =================
const wreck = await page.evaluate(async () => {
  const g = window.__game;
  g.setWanted(0);
  g.npcs.clearWanted();
  g.menus.hideAll();
  g.player.health = 100;
  g.player.armor = 0;
  g.player.dead = false;
  g.player.inVehicle = null;
  g.player.group.visible = true;
  g.player.teleport(-225, 95, 0);
  const { spawnVehicle } = await import('/src/entities/vehicle.js');
  const car = spawnVehicle(g.scene, g.city, 'sedan', g.player.pos.x + 2, g.player.pos.z, 0);
  g.vehicles.push(car);
  g.player.inVehicle = car;
  car.driver = g.player;
  g.player.group.visible = false;
  const inSceneBefore = g.scene.children.includes(car.group);
  car.health = 0;
  step(1);
  return {
    inSceneBefore,
    inSceneAfter: g.scene.children.includes(car.group),
    inVehicles: g.vehicles.includes(car),
    inTraffic: g.npcs.traffic.includes(car),
    inPolice: g.npcs.police.includes(car),
    inVehicle: g.player.inVehicle === car,
    health: g.player.health,
    visible: g.player.group.visible,
  };
});
check('vehicle destroyed at zero health is removed from the scene',
  wreck.inSceneBefore === true && wreck.inSceneAfter === false);
check('wrecked vehicle is removed from all vehicle lists',
  !wreck.inVehicles && !wreck.inTraffic && !wreck.inPolice);
check('player is ejected and hurt when their vehicle is destroyed',
  wreck.inVehicle === false && wreck.visible === true && wreck.health === 55, `health ${wreck.health}`);

// ================= weather =================
const weather = await page.evaluate(() => {
  const g = window.__game;
  g.paused = true;
  g.env.weatherTimer = 1e6;
  const apply = (w) => {
    g.env.setWeather(w);
    step(4);
    return {
      weather: g.env.weather,
      fog: g.scene.fog.density,
      rain: g.env.rain.visible,
      intensity: g.env.rainIntensity,
      hud: document.getElementById('weather').textContent,
    };
  };
  const states = { clear: apply('clear'), rain: apply('rain'), fog: apply('fog'), storm: apply('storm') };
  g.env.setWeather('clear');
  g.env.update(1 / 60, 12, g.camera, g.player.pos);
  const noon = {
    top: g.env.skyMat.uniforms.topColor.value.getHex(),
    night: g.env.nightFactor,
    sun: g.env.sun.intensity,
  };
  g.env.update(1 / 60, 0, g.camera, g.player.pos);
  const midnight = {
    top: g.env.skyMat.uniforms.topColor.value.getHex(),
    night: g.env.nightFactor,
    sun: g.env.sun.intensity,
  };
  return { states, noon, midnight };
});
check('clear weather: no rain and base fog',
  weather.states.clear.weather === 'clear' && !weather.states.clear.rain && weather.states.clear.fog === 0.0016 && weather.states.clear.hud === 'CLEAR');
check('rain weather: rain particles and thicker fog',
  weather.states.rain.weather === 'rain' && weather.states.rain.rain && weather.states.rain.fog === 0.004 && weather.states.rain.intensity === 1);
check('fog weather: dense fog and no rain',
  weather.states.fog.weather === 'fog' && !weather.states.fog.rain && weather.states.fog.fog === 0.012);
check('storm weather: heavy rain',
  weather.states.storm.weather === 'storm' && weather.states.storm.rain && weather.states.storm.intensity === 1.4);
check('sky and lighting respond to time of day',
  weather.noon.top !== weather.midnight.top && weather.noon.night < 0.1 && weather.midnight.night > 0.9 && weather.noon.sun > weather.midnight.sun,
  `top #${weather.noon.top.toString(16)} vs #${weather.midnight.top.toString(16)}`);

// ================= mission restart =================
const missionSave = await page.evaluate(() => {
  const g = window.__game;
  g.setWanted(0);
  g.npcs.clearWanted();
  g.menus.hideAll();
  g.player.dead = false;
  g.player.health = 100;
  g.player.inVehicle = null;
  g.player.group.visible = true;
  g.player.teleport(0, 60, 0);
  g.missions.setStage(3);
  g.saveGame(true);
  return {
    stage: g.missions.stage,
    saved: JSON.parse(localStorage.getItem('neoncity_save_v1')).missionStage,
    objective: document.getElementById('objective-text').textContent,
  };
});
check('save stores the current mission stage',
  missionSave.stage === 3 && missionSave.saved === 3 && missionSave.objective === 'Collect the 3 packages');

await page.reload({ waitUntil: 'networkidle2' });
await page.waitForFunction(() => window.__game && window.__game.city, { timeout: 60000 });
await page.evaluate(() => document.getElementById('btn-continue').click());
await new Promise((r) => setTimeout(r, 500));
const missionLoaded = await page.evaluate(() => ({
  stage: window.__game.missions.stage,
  marker: !!window.__game.missions.activeMarker,
  packages: window.__game.missions.packages.length,
  objective: document.getElementById('objective-text').textContent,
}));
check('continue restores the mission stage and objective',
  missionLoaded.stage === 3 && missionLoaded.marker && missionLoaded.packages === 3 && missionLoaded.objective === 'Collect the 3 packages',
  `stage ${missionLoaded.stage}, ${missionLoaded.packages} packages`);

console.log('\nERRORS:', errors.length);
for (const e of errors.slice(0, 15)) console.log(' -', e);
const failed = results.filter((r) => !r.ok);
console.log(`\nRESULT: ${results.length - failed.length}/${results.length} checks passed`);
await browser.close();
process.exit(failed.length || errors.length ? 1 : 0);
