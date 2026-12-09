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
  protocolTimeout: 600000,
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
    for (let i = 0; i < n; i++) { g.update(dt); if (i % 2 === 0) g.render(dt); }
  };
  window.advance = (n = 1) => { for (let i = 0; i < n; i++) g.advanceDialog(); };
});
await page.evaluate(() => document.getElementById('btn-new').click());
await new Promise((r) => setTimeout(r, 300));
check('new game starts', await page.evaluate(() => window.__game.inGame && !window.__game.paused));

// --- walking ---
const walk = await page.evaluate(() => {
  const g = window.__game;
  const p0 = { x: g.player.pos.x, z: g.player.pos.z };
  g.input.keys.add('KeyW');
  step(90);
  g.input.keys.delete('KeyW');
  const p1 = { x: g.player.pos.x, z: g.player.pos.z };
  return { moved: Math.hypot(p1.x - p0.x, p1.z - p0.z), p1 };
});
check('player walks with WASD', walk.moved > 3, `moved ${walk.moved.toFixed(2)} units`);

// --- jump ---
const jump = await page.evaluate(() => {
  const g = window.__game;
  g.input.touch.jumpPressed = true;
  let maxY = 0;
  for (let i = 0; i < 60; i++) { g.update(1 / 60); maxY = Math.max(maxY, g.player.pos.y); }
  return maxY;
});
check('jump works', jump > 0.6, `peak y=${jump.toFixed(2)}`);

// --- vehicle enter/drive/exit ---
const drive = await page.evaluate(async () => {
  const g = window.__game;
  while (g.dialogOpen) g.advanceDialog();
  const { spawnVehicle } = await import('/src/entities/vehicle.js');
  const v = spawnVehicle(g.scene, g.city, 'sedan', g.player.pos.x + 2.5, g.player.pos.z, 0);
  g.vehicles.push(v);
  g.input.pressedKeys.add('KeyF');
  g.update(1 / 60);
  const entered = g.player.inVehicle === v;
  const p0 = { x: v.pos.x, z: v.pos.z };
  g.input.keys.add('KeyW');
  for (let i = 0; i < 120; i++) g.update(1 / 60);
  g.input.keys.delete('KeyW');
  const speed = v.speed;
  const p1 = { x: v.pos.x, z: v.pos.z };
  const dist = Math.hypot(p1.x - p0.x, p1.z - p0.z);
  g.input.pressedKeys.add('KeyF');
  g.update(1 / 60);
  return { entered, speed, dist, exited: !g.player.inVehicle, hudSpeed: document.getElementById('speed-value').textContent };
});
check('enter vehicle (F)', drive.entered);
check('vehicle accelerates and moves', drive.speed > 5 && drive.dist > 10, `speed=${drive.speed.toFixed(1)} dist=${drive.dist.toFixed(1)}`);
check('speedometer updates', Number(drive.hudSpeed) > 10, `${drive.hudSpeed} km/h`);
check('exit vehicle (F)', drive.exited);

// --- combat ---
const combat = await page.evaluate(() => {
  const g = window.__game;
  while (g.dialogOpen) g.advanceDialog();
  g.state.weapons.pistol = true;
  g.state.ammo.pistol = 30;
  g.selectWeapon('pistol');
  const ped = g.npcs.peds[0];
  if (ped) {
    ped.pos.set(g.player.pos.x + Math.sin(g.camYaw + Math.PI) * 6, 0, g.player.pos.z + Math.cos(g.camYaw + Math.PI) * 6);
  }
  step(1);
  const ammo0 = g.state.ammo.pistol;
  g.input.mouse.leftPressed = true;
  step(1);
  step(1);
  return { ammo0, ammo1: g.state.ammo.pistol, wanted: g.state.wanted, pedDead: ped ? ped.dead : null, peds: g.npcs.peds.length };
});
check('shooting consumes ammo', combat.ammo1 < combat.ammo0, `${combat.ammo0} -> ${combat.ammo1}`);
check('shooting raises wanted level', combat.wanted > 0, `wanted=${combat.wanted}`);

// --- police spawn ---
const police = await page.evaluate(() => {
  const g = window.__game;
  g.setWanted(3);
  step(400);
  return { count: g.npcs.police.length, wanted: g.state.wanted };
});
check('police units spawn on wanted level', police.count > 0, `${police.count} units`);

// --- shop purchase ---
const shop = await page.evaluate((prices) => {
  const g = window.__game;
  g.setWanted(0);
  g.npcs.clearWanted();
  g.state.money = 5000;
  g.state.weapons.pistol = false;
  g.state.weapons.smg = false;
  g.purchase({ id: 'pistol', name: 'Pistol', price: prices.pistol, kind: 'weapon' });
  g.purchase({ id: 'armor', name: 'Body armor', price: prices.armor, kind: 'armor' });
  return { pistol: g.state.weapons.pistol, armor: g.player.armor, money: g.state.money };
}, PRICES);
check('shop purchase works', shop.pistol && shop.armor === 100, `money left $${shop.money}`);

// --- mission chain ---
const mission = await page.evaluate(() => {
  const g = window.__game;
  const out = { steps: [] };
  g.setWanted(0);
  g.npcs.clearWanted();
  g.player.inVehicle = null;
  g.player.group.visible = true;
  g.player.teleport(75, 120, 0);
  step(10);
  out.steps.push(['dialogue at spire', g.dialogOpen]);
  advance(2);
  step(5);
  out.steps.push(['stage1', g.missions.stage, !!g.missions.missionCar]);

  g.player.inVehicle = g.missions.missionCar;
  g.missions.missionCar.driver = g.player;
  step(5);
  out.steps.push(['stage2', g.missions.stage]);

  const garage = { x: -225, z: -225 };
  g.player.pos.set(garage.x, 0, garage.z);
  g.missions.missionCar.pos.set(garage.x, 0, garage.z);
  const money0 = g.state.money;
  step(5);
  out.steps.push(['stage3', g.missions.stage, g.state.money - money0]);

  const pkgs = [[525, 675], [-675, 525], [-525, -525]];
  for (const [x, z] of pkgs) {
    g.player.inVehicle = null;
    g.player.group.visible = true;
    g.player.teleport(x, z, 0);
    step(5);
  }
  out.steps.push(['stage4', g.missions.stage]);
  g.player.teleport(garage.x, garage.z, 0);
  step(5);
  out.steps.push(['stage5', g.missions.stage, g.state.wanted]);
  g.setWanted(0);
  g.npcs.clearWanted();
  step(5);
  out.steps.push(['stage6', g.missions.stage, g.state.property]);
  return out;
});
console.log('mission trace:', JSON.stringify(mission.steps));
check('mission stage 1 after meeting Rex', mission.steps[0][1] && mission.steps[1][1] === 1);
check('mission car spawned and stealable', mission.steps[1][2] === true && mission.steps[2][1] === 2);
check('delivery pays out', mission.steps[3][1] === 3 && mission.steps[3][2] >= 600, `+$${mission.steps[3][2]}`);
check('3 packages collected', mission.steps[4][1] === 4);
check('police heat triggers', mission.steps[5][1] === 5 && mission.steps[5][2] >= 2);
check('chapter completes and grants property', mission.steps[6][1] === 6 && mission.steps[6][2] === true);

// --- taxi job ---
const taxi = await page.evaluate(async () => {
  const g = window.__game;
  const { spawnVehicle } = await import('/src/entities/vehicle.js');
  const t = spawnVehicle(g.scene, g.city, 'taxi', g.player.pos.x + 2, g.player.pos.z, 0);
  g.npcs.traffic.push(t);
  g.missions.startTaxi(t);
  const started = !!g.missions.taxi;
  g.player.teleport(g.missions.taxi.pickup.x, g.missions.taxi.pickup.z, 0);
  step(5);
  const phase = g.missions.taxi?.phase;
  const money0 = g.state.money;
  g.player.teleport(g.missions.taxi.destination.x, g.missions.taxi.destination.z, 0);
  step(5);
  return { started, phase, earned: g.state.money - money0 };
});
check('taxi job start/pickup/finish', taxi.started && taxi.phase === 'drive' && taxi.earned > 0, `+$${taxi.earned}`);

// --- chapter two: stadium protection, docks theft, final chase ---
const chapter2 = await page.evaluate(() => {
  const g = window.__game;
  const out = {};
  // Rex's chapter-one dialogue starts chapter two when it is dismissed.
  while (g.dialogOpen) g.advanceDialog();
  while (g.dialogOpen) g.advanceDialog();
  out.started = g.missions.stage;
  g.player.inVehicle = null;
  g.player.group.visible = true;
  g.player.teleport(-650, -500, 0);
  step(10);
  out.protect = !!g.missions.protect;
  out.wanted = g.state.wanted;
  out.objective = document.getElementById('objective-text').textContent;
  g.missions.protect.timer = 0.05;
  step(10);
  out.afterProtect = g.missions.stage;
  out.van = !!g.missions.chapterCar;
  // steal the armored van
  g.player.inVehicle = g.missions.chapterCar;
  g.missions.chapterCar.driver = g.player;
  step(5);
  out.stolen = g.missions.chapterCarStolen;
  // deliver it to the garage
  g.missions.chapterCar.pos.set(-225, 0, -225);
  g.player.pos.set(-225, 0, -225);
  const money0 = g.state.money;
  step(5);
  out.afterDeliver = g.missions.stage;
  out.deliverPay = g.state.money - money0;
  out.chaseWanted = g.state.wanted;
  // shake the final pursuit
  g.setWanted(0);
  g.npcs.clearWanted();
  step(10);
  out.afterChase = g.missions.stage;
  out.completed = g.missions.completed;
  out.done = (g.state.missionsDone || []).includes('chapter_two');
  while (g.dialogOpen) g.advanceDialog();
  return out;
});
console.log('chapter two trace:', JSON.stringify(chapter2));
check('chapter two starts after chapter one', chapter2.started === 7);
check('stadium protection job starts', chapter2.protect && chapter2.wanted >= 2, `wanted=${chapter2.wanted}`);
check('protection objective in HUD', /Protect the client/i.test(chapter2.objective), chapter2.objective);
check('protection completes into docks theft', chapter2.afterProtect === 8 && chapter2.van);
check('docks van theft and delivery', chapter2.stolen === true && chapter2.afterDeliver === 9 && chapter2.deliverPay >= 1500, `+$${chapter2.deliverPay}`);
check('final chase starts with heat', chapter2.chaseWanted >= 3, `wanted=${chapter2.chaseWanted}`);
check('chapter two completes', chapter2.afterChase === 10 && chapter2.completed === true && chapter2.done === true);

// --- courier side job ---
const courier = await page.evaluate(async () => {
  const g = window.__game;
  const { spawnVehicle } = await import('/src/entities/vehicle.js');
  while (g.dialogOpen) g.advanceDialog();
  g.player.inVehicle = null;
  g.player.group.visible = true;
  g.player.teleport(0, 60, 0);
  const van = spawnVehicle(g.scene, g.city, 'van', g.player.pos.x + 2, g.player.pos.z, 0);
  g.npcs.traffic.push(van);
  g.input.pressedKeys.clear();
  g._interactions();
  const prompt = document.getElementById('prompt').textContent;
  g.missions.startCourier(van);
  const started = !!g.missions.courier;
  const startObjective = document.getElementById('objective-text').textContent;
  g.player.teleport(g.missions.courier.pickup.x, g.missions.courier.pickup.z, 0);
  step(5);
  const phase = g.missions.courier?.phase;
  const deliverObjective = document.getElementById('objective-text').textContent;
  const dest = g.missions.courier.destination;
  const money0 = g.state.money;
  g.player.teleport(dest.x, dest.z, 0);
  step(5);
  return {
    prompt, started, phase, startObjective, deliverObjective,
    earned: g.state.money - money0,
    finished: !g.missions.courier,
    runs: g.state.courierRuns,
  };
});
console.log('courier trace:', JSON.stringify(courier));
check('courier prompt appears near a van', /Courier job/i.test(courier.prompt), courier.prompt);
check('courier job starts with pickup timer', courier.started && /collect the package/i.test(courier.startObjective), courier.startObjective);
check('courier pickup switches to drop-off', courier.phase === 'deliver' && /deliver the package/i.test(courier.deliverObjective), courier.deliverObjective);
check('courier drop-off pays cash', courier.earned > 0 && courier.finished && courier.runs >= 1, `+$${courier.earned}`);

// --- save & reload ---
const saved = await page.evaluate(() => {
  const g = window.__game;
  while (g.dialogOpen) g.advanceDialog();
  g.missions.startCourier(null);
  g.state.money = 7777;
  g.player.teleport(123, 45, 0);
  g.saveGame(true);
  return JSON.parse(localStorage.getItem('neoncity_save_v1'));
});
check('save stores progress', saved.money === 7777 && Math.round(saved.position.x) === 123);
check('save stores chapter two and courier job', saved.missionStage === 10 && !!saved.courierJob, `stage=${saved.missionStage}`);
await page.reload({ waitUntil: 'networkidle2' });
await page.waitForFunction(() => window.__game && window.__game.city, { timeout: 60000 });
await page.evaluate(() => document.getElementById('btn-continue').click());
await new Promise((r) => setTimeout(r, 400));
const loaded = await page.evaluate(() => ({
  money: window.__game.state.money,
  x: window.__game.player.pos.x,
  stage: window.__game.missions.stage,
  completed: window.__game.missions.completed,
  courier: !!window.__game.missions.courier,
  objective: document.getElementById('objective-text').textContent,
}));
check('continue restores save', loaded.money === 7777 && Math.round(loaded.x) === 123, JSON.stringify(loaded));
check('continue restores chapter two and courier job', loaded.stage === 10 && loaded.completed === true && loaded.courier === true && /courier/i.test(loaded.objective), JSON.stringify(loaded));

// --- mobile layout ---
const mobile = await page.evaluate(() => {
  window.__game.input.isTouch = true;
  window.__game.resize();
  const mm = document.getElementById('minimap').getBoundingClientRect().width;
  return { controls: !document.getElementById('mobile-controls').classList.contains('hidden'), minimap: mm, hud: !document.getElementById('hud').classList.contains('hidden') };
});
check('mobile touch controls appear', mobile.controls, JSON.stringify(mobile));

console.log('\nERRORS:', errors.length);
for (const e of errors.slice(0, 15)) console.log(' -', e);
const failed = results.filter((r) => !r.ok);
console.log(`\nRESULT: ${results.length - failed.length}/${results.length} checks passed`);
await browser.close();
process.exit(failed.length || errors.length ? 1 : 0);
