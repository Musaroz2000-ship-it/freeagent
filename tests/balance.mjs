import puppeteer from 'puppeteer-core';
import { PRICES, PAYOUTS, FEES, STARTING_CASH, STORY_PAYOUT_TOTAL } from '../src/core/economy.js';

const URL = process.env.URL || 'http://127.0.0.1:12000/';
const errors = [];
const results = [];
const check = (name, ok, extra = '') => {
  results.push({ name, ok, extra });
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${extra ? '  — ' + extra : ''}`);
};
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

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

const installHelpers = () => page.evaluate(() => {
  const g = window.__game;
  window.step = (n, dt = 1 / 60) => {
    g.paused = true;
    for (let i = 0; i < n; i++) {
      g.update(dt);
      if (i % 10 === 0) g.render(dt);
    }
  };
  window.advance = (n = 1) => { for (let i = 0; i < n; i++) g.advanceDialog(); };
  window.closeDialogs = () => { let guard = 0; while (g.dialogOpen && guard++ < 40) g.advanceDialog(); };
  window.resetPlayer = (x = 0, z = 60) => {
    g.menus.hideAll();
    g.paused = true;
    window.closeDialogs();
    g.player.inVehicle = null;
    g.player.group.visible = true;
    g.player.dead = false;
    g.player.health = 100;
    g.player.armor = 0;
    g.state.health = 100;
    g.state.armor = 0;
    g.state.wanted = 0;
    g.setWanted(0);
    g.npcs.clearWanted();
    g.wastedCooldown = 0;
    g.bustedCooldown = 0;
    g.player.teleport(x, z, 0);
  };
  window.clearVehicles = () => {
    for (const arr of [g.vehicles, g.npcs.traffic, g.npcs.police]) {
      for (const v of arr) g.scene.remove(v.group);
      arr.length = 0;
    }
  };
});

async function boot() {
  await page.goto(URL, { waitUntil: 'networkidle2', timeout: 60000 });
  await page.evaluate(() => {
    localStorage.setItem('neoncity_settings_v1', JSON.stringify({
      quality: 'low', shadows: false, volume: 0, sensitivity: 100, invertY: false, showFps: false,
    }));
    localStorage.setItem('neoncity_tutorial_v1', 'true');
  });
  await page.reload({ waitUntil: 'networkidle2' });
  await page.waitForFunction(() => window.__game && window.__game.city, { timeout: 60000 });
  await page.evaluate(() => document.getElementById('btn-new').click());
  await wait(1800);
  await page.evaluate(() => { window.__game.paused = true; let guard = 0; while (window.__game.dialogOpen && guard++ < 30) window.__game.advanceDialog(); });
  await installHelpers();
}

await boot();
check('page loads and engine boots', true);

// ================= economy =================
const economy = await page.evaluate(async () => {
  const eco = await import('/src/core/economy.js');
  return {
    start: eco.STARTING_CASH,
    prices: eco.PRICES,
    payouts: eco.PAYOUTS,
    fees: eco.FEES,
    total: eco.STORY_PAYOUT_TOTAL,
  };
});
check('starting cash is the documented $300', economy.start === STARTING_CASH, `$${economy.start}`);
check('story payouts total at least $9,000', STORY_PAYOUT_TOTAL >= 9000, `$${STORY_PAYOUT_TOTAL}`);
check('one minimum taxi fare covers pistol + ammo + armor',
  STARTING_CASH + PAYOUTS.taxi.min >= PRICES.pistol + PRICES.pistolAmmo + PRICES.armor,
  `$${STARTING_CASH + PAYOUTS.taxi.min} available vs $${PRICES.pistol + PRICES.pistolAmmo + PRICES.armor} kit`);
check('hospital and death fees are bounded',
  PRICES.hospital <= 100 && FEES.wastedCap <= 500 && FEES.repairMax <= 500,
  `hospital $${PRICES.hospital}, death cap $${FEES.wastedCap}, repair cap $${FEES.repairMax}`);

const taxiThenGear = await page.evaluate(async (prices) => {
  const g = window.__game;
  const { spawnVehicle } = await import('/src/entities/vehicle.js');
  window.resetPlayer(0, 60);
  g.state.money = 300;
  g.state.weapons.pistol = false;
  g.state.weapons.smg = false;
  g.state.ammo.pistol = 0;
  g.state.armor = 0;
  g.player.armor = 0;
  g.missions.cancelTimedJobs('test setup');
  const taxi = spawnVehicle(g.scene, g.city, 'taxi', 2, 60, 0);
  g.vehicles.push(taxi);
  g.missions.startTaxi(taxi);
  g.player.teleport(g.missions.taxi.pickup.x, g.missions.taxi.pickup.z, 0);
  window.step(2);
  g.player.teleport(g.missions.taxi.destination.x, g.missions.taxi.destination.z, 0);
  window.step(2);
  const earned = g.state.money - 300;
  const okWeapon = g.purchase({ id: 'pistol', name: 'Pistol', price: prices.pistol, kind: 'weapon' });
  const okAmmo = g.purchase({ id: 'pistol-ammo', name: 'Pistol ammo x30', price: prices.pistolAmmo, kind: 'ammo', weapon: 'pistol', count: prices.pistolAmmoCount });
  const okArmor = g.purchase({ id: 'armor', name: 'Body armor', price: prices.armor, kind: 'armor' });
  return {
    earned,
    okWeapon, okAmmo, okArmor,
    pistol: g.state.weapons.pistol,
    ammo: g.state.ammo.pistol,
    armor: g.player.armor,
    money: g.state.money,
    jobCleared: !g.missions.taxi,
  };
}, PRICES);
check('a taxi fare pays at least $200', taxiThenGear.earned >= PAYOUTS.taxi.min, `+$${taxiThenGear.earned}`);
check('one fare then buys pistol, ammo and armor',
  taxiThenGear.okWeapon && taxiThenGear.okAmmo && taxiThenGear.okArmor
  && taxiThenGear.pistol && taxiThenGear.ammo > 0 && taxiThenGear.armor === 100 && taxiThenGear.money >= 0,
  `$${taxiThenGear.money} left, ${taxiThenGear.ammo} rounds`);
check('finishing a timed job clears the job state', taxiThenGear.jobCleared);

const repair = await page.evaluate(async () => {
  const g = window.__game;
  const { spawnVehicle } = await import('/src/entities/vehicle.js');
  window.resetPlayer(0, 60);
  const car = spawnVehicle(g.scene, g.city, 'sedan', 2, 60, 0);
  g.vehicles.push(car);
  car.health = 50;
  const mid = g.repairCost(car);
  g.state.money = 1000;
  const paid = g.repairVehicle(car);
  const repairedHealth = car.health;
  car.health = 99;
  const minimum = g.repairCost(car);
  car.health = -50;
  const maximum = g.repairCost(car);
  return { mid, paid, health: repairedHealth, money: g.state.money, minimum, maximum };
});
check('repair costs $3 per missing health point', repair.mid === 150, `$${repair.mid}`);
check('repair charges cash and restores the vehicle', repair.paid && repair.health === 100 && repair.money === 850, `$${repair.money} left`);
check('repair has a $40 floor and $400 ceiling', repair.minimum === 40 && repair.maximum === 400, `$${repair.minimum}–$${repair.maximum}`);

// ================= softlock: mission car destroyed while delivering =================
const carRespawn = await page.evaluate(async () => {
  const g = window.__game;
  window.resetPlayer(450, 640);
  g.missions.started = true;
  g.missions.setStage(1);
  const car = g.missions.missionCar;
  g.player.inVehicle = car;
  car.driver = g.player;
  g.player.group.visible = false;
  window.step(1);
  const stage2 = g.missions.stage;
  car.health = 0;
  g.onVehicleDestroyed(car);
  const replacement = g.missions.missionCar;
  const marker = g.missions.activeMarker ? { x: g.missions.activeMarker.position.x, z: g.missions.activeMarker.position.z } : null;
  const out = {
    stage2,
    stageAfter: g.missions.stage,
    replaced: !!replacement && replacement !== car,
    health: replacement ? replacement.health : null,
    inScene: replacement ? g.scene.children.includes(replacement.group) : false,
    inVehicles: replacement ? g.vehicles.includes(replacement) : false,
    x: replacement ? Math.round(replacement.pos.x) : null,
    z: replacement ? Math.round(replacement.pos.z) : null,
    marker,
    objective: document.getElementById('objective-text').textContent,
  };
  // prove the replacement can still finish the delivery
  if (replacement) {
    g.player.inVehicle = replacement;
    replacement.driver = g.player;
    g.player.group.visible = false;
    window.step(1);
    replacement.pos.set(-225, 0, -225);
    g.player.pos.set(-225, 0, -225);
    const money0 = g.state.money;
    window.step(1);
    out.finishedStage = g.missions.stage;
    out.payout = g.state.money - money0;
  }
  return out;
});
check('destroying the mission car in the delivery stage respawns it', carRespawn.stage2 === 2 && carRespawn.replaced && carRespawn.health === 100);
check('replacement is in the scene and vehicle list at the docks',
  carRespawn.inScene && carRespawn.inVehicles && carRespawn.x === 450 && carRespawn.z === 640);
check('replacement marker and objective point the player back to the car',
  carRespawn.marker && Math.round(carRespawn.marker.x) === 450 && /Vortex GT/i.test(carRespawn.objective), carRespawn.objective);
check('the replacement car can still complete the delivery',
  carRespawn.finishedStage === 3 && carRespawn.payout >= PAYOUTS.story.carDelivery, `+$${carRespawn.payout}`);

// ================= softlock: chapter-two van destroyed while delivering =================
const vanRespawn = await page.evaluate(async () => {
  const g = window.__game;
  window.resetPlayer(600, 690);
  g.missions.removeChapterCar();
  g.missions.setStage(8);
  const van = g.missions.chapterCar;
  g.player.inVehicle = van;
  van.driver = g.player;
  g.player.group.visible = false;
  window.step(1);
  const stolen = g.missions.chapterCarStolen;
  van.health = 0;
  g.onVehicleDestroyed(van);
  const replacement = g.missions.chapterCar;
  const out = {
    stolen,
    stage: g.missions.stage,
    replaced: !!replacement && replacement !== van,
    health: replacement ? replacement.health : null,
    stolenAfter: g.missions.chapterCarStolen,
    objective: document.getElementById('objective-text').textContent,
  };
  if (replacement) {
    g.player.inVehicle = replacement;
    replacement.driver = g.player;
    g.player.group.visible = false;
    window.step(1);
    replacement.pos.set(-225, 0, -225);
    g.player.pos.set(-225, 0, -225);
    const money0 = g.state.money;
    window.step(1);
    out.finishedStage = g.missions.stage;
    out.payout = g.state.money - money0;
  }
  return out;
});
check('destroying the armored van during delivery respawns it',
  vanRespawn.stolen && vanRespawn.replaced && vanRespawn.health === 100 && vanRespawn.stage === 8 && !vanRespawn.stolenAfter);
check('the replacement van can still complete the delivery',
  vanRespawn.finishedStage === 9 && vanRespawn.payout >= PAYOUTS.story.vanDelivery, `+$${vanRespawn.payout}`);

// ================= softlock: client protection cannot stall =================
const protect = await page.evaluate(() => {
  const g = window.__game;
  window.resetPlayer(-650, -500);
  g.missions.removeChapterCar();
  g.missions.setStage(7);
  g.missions.protectStarted = false;
  g.missions.protect = null;
  window.step(2);
  const started = g.missions.protectStarted && !!g.missions.protect;
  const wanted = g.state.wanted;
  // Death during protection must not erase the stage.
  g.wastedCooldown = 0;
  g.player.health = 0;
  g.player.dead = false;
  window.step(1);
  const afterDeath = {
    stage: g.missions.stage,
    protect: !!g.missions.protect,
    protectStarted: g.missions.protectStarted,
    gameover: document.getElementById('gameover-title').textContent,
  };
  g.respawn();
  const afterRespawn = { stage: g.missions.stage, protect: !!g.missions.protect };
  // Simulate a lost protect object (save/load or scripted reset).
  g.missions.protect = null;
  window.step(1);
  const rearmed = !!g.missions.protect;
  // Stand far away with almost no time left: the grace clock must finish it.
  // Clear the ambush heat so police gunfire cannot skew the payout check.
  g.missions.protect.timer = 0.5;
  g.setWanted(0);
  g.npcs.clearWanted();
  g.player.teleport(300, 300, 0);
  const money0 = g.state.money;
  window.step(1200);
  return {
    started, wanted, afterDeath, afterRespawn, rearmed,
    stageAfter: g.missions.stage,
    payout: g.state.money - money0,
    van: !!g.missions.chapterCar,
  };
});
check('protection stage starts with a 3-star ambush', protect.started && protect.wanted === 3, `wanted=${protect.wanted}`);
check('dying during protection keeps the stage alive', protect.afterDeath.stage === 7 && protect.afterDeath.protect && protect.afterDeath.protectStarted, protect.afterDeath.gameover);
check('respawn during protection does not erase the client', protect.afterRespawn.stage === 7 && protect.afterRespawn.protect);
check('a lost protection state is re-armed automatically', protect.rearmed);
check('being far away cannot stall protection forever',
  protect.stageAfter === 8 && protect.van && protect.payout >= PAYOUTS.story.protect, `stage ${protect.stageAfter}, +$${protect.payout}`);

// ================= softlock: broke and unarmed can still earn =================
const broke = await page.evaluate(async () => {
  const g = window.__game;
  window.resetPlayer(0, 60);
  window.closeDialogs();
  g.missions.setStage(10, true);
  g.state.money = 0;
  g.state.weapons.pistol = false;
  g.state.weapons.smg = false;
  g.state.ammo.pistol = 0;
  g.state.ammo.smg = 0;
  window.clearVehicles();
  g.missions._incomeTimer = 0;
  window.step(2);
  const taxis = [...g.vehicles, ...g.npcs.traffic].filter((v) => v.type === 'taxi');
  const taxi = taxis.sort((a, b) => Math.hypot(a.pos.x - g.player.pos.x, a.pos.z - g.player.pos.z)
    - Math.hypot(b.pos.x - g.player.pos.x, b.pos.z - g.player.pos.z))[0] || null;
  const distance = taxi ? Math.hypot(taxi.pos.x - g.player.pos.x, taxi.pos.z - g.player.pos.z) : null;
  if (taxi) {
    g.missions.startTaxi(taxi);
    g.player.teleport(g.missions.taxi.pickup.x, g.missions.taxi.pickup.z, 0);
    window.step(2);
    g.player.teleport(g.missions.taxi.destination.x, g.missions.taxi.destination.z, 0);
    window.step(2);
  }
  return {
    spawned: !!taxi,
    distance,
    money: g.state.money,
    ammo: g.state.ammo.pistol + g.state.ammo.smg,
    objective: document.getElementById('objective-text').textContent,
  };
});
check('a broke, unarmed player gets a taxi within reach',
  broke.spawned && broke.distance !== null && broke.distance <= 120, broke.distance === null ? 'no taxi' : `${Math.round(broke.distance)} m`);
check('the guaranteed taxi can be worked for money',
  broke.money >= PAYOUTS.taxi.min && broke.ammo === 0, `+$${broke.money}`);

// ================= softlock: dying during a timed job cancels it =================
const jobDeath = await page.evaluate(async () => {
  const g = window.__game;
  window.resetPlayer(0, 60);
  window.closeDialogs();
  g.missions.setStage(0);
  g.missions.cancelTimedJobs('test setup');
  g.missions.startTaxi(null);
  const taxiBefore = { active: !!g.missions.taxi, marker: !!g.missions.activeMarker, objective: document.getElementById('objective-text').textContent };
  g.wastedCooldown = 0;
  g.player.health = 0;
  g.player.dead = false;
  window.step(1);
  const taxiAfter = {
    active: !!g.missions.taxi,
    marker: !!g.missions.activeMarker,
    objective: document.getElementById('objective-text').textContent,
    gameover: document.getElementById('gameover-title').textContent,
  };
  g.respawn();
  const taxiRespawn = { active: !!g.missions.taxi, marker: !!g.missions.activeMarker, objective: document.getElementById('objective-text').textContent };

  // Same guard for the courier job.
  g.missions.cancelTimedJobs('test setup');
  g.missions.startCourier(null);
  const courierBefore = { active: !!g.missions.courier, marker: !!g.missions.activeMarker };
  g.wastedCooldown = 0;
  g.player.health = 0;
  g.player.dead = false;
  window.step(1);
  const courierAfter = { active: !!g.missions.courier, marker: !!g.missions.activeMarker, objective: document.getElementById('objective-text').textContent };
  g.respawn();

  // Expiry (not death) must also restore the story marker cleanly.
  g.missions.cancelTimedJobs('test setup');
  g.missions.setStage(0);
  g.missions.startTaxi(null);
  g.missions.taxi.timer = 0.01;
  window.step(1);
  const expired = { active: !!g.missions.taxi, marker: !!g.missions.activeMarker, objective: document.getElementById('objective-text').textContent };
  return { taxiBefore, taxiAfter, taxiRespawn, courierBefore, courierAfter, expired };
});
check('a taxi job is active before death', jobDeath.taxiBefore.active && jobDeath.taxiBefore.marker);
check('dying cancels the taxi job immediately',
  !jobDeath.taxiAfter.active && !/Taxi/i.test(jobDeath.taxiAfter.objective) && jobDeath.taxiAfter.gameover === 'WASTED');
check('respawn after death leaves no dangling taxi job', !jobDeath.taxiRespawn.active && !/Taxi/i.test(jobDeath.taxiRespawn.objective));
check('dying cancels the courier job immediately',
  jobDeath.courierBefore.active && !jobDeath.courierAfter.active && !/Courier/i.test(jobDeath.courierAfter.objective));
check('job expiry restores the story marker and objective',
  !jobDeath.expired.active && jobDeath.expired.marker && /Meet Rex/i.test(jobDeath.expired.objective), jobDeath.expired.objective);

// ================= tutorial =================
await page.evaluate(() => localStorage.removeItem('neoncity_tutorial_v1'));
await page.reload({ waitUntil: 'networkidle2' });
await page.waitForFunction(() => window.__game && window.__game.city, { timeout: 60000 });
await page.evaluate(() => document.getElementById('btn-new').click());
await wait(400);
const firstRun = await page.evaluate(() => ({
  visible: !document.getElementById('screen-tutorial').classList.contains('hidden'),
  paused: window.__game.paused,
  tutorialOpen: !!window.__game.tutorialOpen,
  text: document.getElementById('screen-tutorial').textContent,
}));
check('first run shows the tutorial overlay and pauses',
  firstRun.visible && firstRun.paused && firstRun.tutorialOpen);
check('tutorial covers movement, camera, vehicles, shooting, wanted and saving',
  ['MOVE', 'CAMERA', 'VEHICLES', 'SHOOTING', 'WANTED', 'SAVING'].every((k) => firstRun.text.includes(k)));
await page.evaluate(() => document.getElementById('btn-tutorial-close').click());
await wait(100);
const dismissed = await page.evaluate(() => ({
  hidden: document.getElementById('screen-tutorial').classList.contains('hidden'),
  paused: window.__game.paused,
  seen: localStorage.getItem('neoncity_tutorial_v1'),
}));
check('tutorial is dismissible and resumes the game', dismissed.hidden && !dismissed.paused);
check('dismissing the tutorial records it as seen', dismissed.seen !== null);

// Dismiss the scheduled intro dialogue, then reach the tutorial from pause.
await wait(1600);
await page.evaluate(() => { const g = window.__game; let guard = 0; while (g.dialogOpen && guard++ < 30) g.advanceDialog(); });
await page.evaluate(() => {
  const g = window.__game;
  g.paused = false;
  window.dispatchEvent(new KeyboardEvent('keydown', { code: 'Escape', bubbles: true }));
  document.getElementById('btn-pause-tutorial').click();
});
const pauseTutorial = await page.evaluate(() => ({
  visible: !document.getElementById('screen-tutorial').classList.contains('hidden'),
  current: window.__game.menus.current,
  paused: window.__game.paused,
}));
check('pause menu opens the tutorial', pauseTutorial.visible && pauseTutorial.current === 'screen-tutorial' && pauseTutorial.paused);
await page.evaluate(() => document.getElementById('btn-tutorial-close').click());
await wait(80);
const backToPause = await page.evaluate(() => ({
  current: window.__game.menus.current,
  paused: window.__game.paused,
  hidden: document.getElementById('screen-tutorial').classList.contains('hidden'),
}));
check('closing the tutorial from pause returns to the pause menu',
  backToPause.current === 'screen-pause' && backToPause.paused && backToPause.hidden);

console.log('\nERRORS:', errors.length);
for (const e of errors.slice(0, 15)) console.log(' -', e);
const failed = results.filter((r) => !r.ok);
console.log(`\nRESULT: ${results.length - failed.length}/${results.length} checks passed`);
await browser.close();
process.exit(failed.length || errors.length ? 1 : 0);
