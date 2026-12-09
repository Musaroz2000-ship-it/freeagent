import puppeteer from 'puppeteer-core';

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
await page.evaluate(() => localStorage.setItem('neoncity_settings_v1', JSON.stringify({
  quality: 'low', shadows: false, volume: 0, sensitivity: 100, invertY: false, showFps: false,
})));
await page.reload({ waitUntil: 'networkidle2' });
await page.waitForFunction(() => window.__game && window.__game.city, { timeout: 60000 });
check('page loads and engine boots', true);

await page.evaluate(() => document.getElementById('btn-new').click());
await new Promise((r) => setTimeout(r, 300));
check('new game starts', await page.evaluate(() => window.__game.inGame && !window.__game.paused));

// Signal heads exist and expose emissive red/amber/green lamps.
const signals = await page.evaluate(() => {
  const T = window.__game.npcs.trafficSystem;
  T.setPhase('x');
  const xGreen = T.lampMats.x.green.emissiveIntensity;
  const xRed = T.lampMats.x.red.emissiveIntensity;
  const zGreen = T.lampMats.z.green.emissiveIntensity;
  const zRed = T.lampMats.z.red.emissiveIntensity;
  const amber = T.lampMats.x.amber.emissive.getHex();
  T.setPhase('z');
  const swapped = {
    xGreen: T.lampMats.x.green.emissiveIntensity,
    xRed: T.lampMats.x.red.emissiveIntensity,
    zGreen: T.lampMats.z.green.emissiveIntensity,
    zRed: T.lampMats.z.red.emissiveIntensity,
  };
  return {
    xGreen, xRed, zGreen, zRed, amber, swapped,
    headCount: T.heads.length,
    lampInstances: T.lampMeshes.x.red.count + T.lampMeshes.z.red.count,
    stopLines: T.group.children.length,
  };
});
check('signal heads and lamps are built',
  signals.headCount > 0 && signals.lampInstances > 0 && signals.stopLines > 0,
  `${signals.headCount} heads, ${signals.lampInstances} red lamps`);
check('two-phase lights swap red/green',
  signals.xGreen > 1 && signals.xRed < 0.2 && signals.zGreen < 0.2 && signals.zRed > 1 &&
  signals.swapped.xGreen < 0.2 && signals.swapped.xRed > 1 &&
  signals.swapped.zGreen > 1 && signals.swapped.zRed < 0.2,
  `amber #${signals.amber.toString(16)}`);

// A car approaching a red light must stop before the junction, then move on green.
const red = await page.evaluate(async () => {
  const g = window.__game;
  while (g.dialogOpen) g.advanceDialog();
  const { spawnVehicle } = await import('/src/entities/vehicle.js');
  const T = g.npcs.trafficSystem;

  g.npcs.maxTraffic = 0;
  g.npcs.maxPeds = 0;
  g.npcs.trafficTimer = 1e9;
  for (const v of g.npcs.traffic) g.scene.remove(v.group);
  g.npcs.traffic.length = 0;
  for (const p of g.npcs.peds) g.scene.remove(p.group);
  g.npcs.peds.length = 0;

  const node = g.city.roadGraph.nodes[g.city.roadGraph.idx(5, 5)];
  const laneOff = T.laneOffset(0);
  const car = spawnVehicle(g.scene, g.city, 'sedan', node.x - 60, node.z - laneOff, Math.PI / 2);
  car.isTraffic = true;
  car.lane = 0;
  car.laneOffset = laneOff;
  car.ai = { node, next: node, prevId: node.id, lane: 0, laneOffset: laneOff, laneTimer: 1e9, stuck: 0 };
  g.npcs.traffic.push(car);

  const startDist = Math.hypot(node.x - car.pos.x, node.z - car.pos.z);
  T.setOverride({ x: 'red', z: 'green' }); // hold X red for the test
  const signalX = T.signalForAxis('x');
  for (let i = 0; i < 480; i++) g.update(1 / 60);

  const stoppedSpeed = Math.abs(car.speed);
  const stoppedDist = Math.hypot(node.x - car.pos.x, node.z - car.pos.z);
  const laneError = Math.abs(car.pos.z - (node.z - laneOff));

  T.setPhase('x'); // green for X
  const before = Math.hypot(node.x - car.pos.x, node.z - car.pos.z);
  for (let i = 0; i < 150; i++) g.update(1 / 60);
  const after = Math.hypot(node.x - car.pos.x, node.z - car.pos.z);

  return {
    signalX, stoppedSpeed, stoppedDist, laneError,
    approached: startDist - stoppedDist,
    movedOnGreen: before - after,
    speedOnGreen: Math.abs(car.speed),
  };
});
check('car stops at a red light',
  red.signalX === 'red' && red.stoppedSpeed < 0.6 && red.stoppedDist > 10 && red.approached > 20,
  `speed ${red.stoppedSpeed.toFixed(2)}, ${red.stoppedDist.toFixed(1)} from junction after ${red.approached.toFixed(0)} units`);
check('car keeps to the right-hand lane',
  red.laneError < 1.5, `lane error ${red.laneError.toFixed(2)} units`);
check('car resumes on green',
  red.movedOnGreen > 3 && red.speedOnGreen > 2,
  `moved ${red.movedOnGreen.toFixed(1)} units, speed ${red.speedOnGreen.toFixed(1)}`);

// A car queued behind a stopped car should honk and take the clear lane.
const blocked = await page.evaluate(async () => {
  const g = window.__game;
  const { spawnVehicle } = await import('/src/entities/vehicle.js');
  const T = g.npcs.trafficSystem;
  for (const v of g.npcs.traffic) g.scene.remove(v.group);
  g.npcs.traffic.length = 0;

  const node = g.city.roadGraph.nodes[g.city.roadGraph.idx(6, 6)];
  const laneOff = T.laneOffset(0);
  const make = (x) => {
    const car = spawnVehicle(g.scene, g.city, 'sedan', x, node.z - laneOff, Math.PI / 2);
    car.isTraffic = true;
    car.lane = 0;
    car.laneOffset = laneOff;
    car.ai = { node, next: node, prevId: node.id, lane: 0, laneOffset: laneOff, laneTimer: 1e9, stuck: 0 };
    g.npcs.traffic.push(car);
    return car;
  };
  const lead = make(node.x - 26);
  const rear = make(node.x - 34);
  T.setOverride({ x: 'red', z: 'green' });
  for (let i = 0; i < 420; i++) g.update(1 / 60);

  return {
    rearLane: rear.ai.lane,
    honked: rear.honkCooldown > 0,
    gap: Math.hypot(lead.pos.x - rear.pos.x, lead.pos.z - rear.pos.z),
  };
});
check('blocked car honks and takes the clear lane',
  blocked.rearLane === 1 && blocked.honked && blocked.gap > 3,
  `lane ${blocked.rearLane}, honked ${blocked.honked}, gap ${blocked.gap.toFixed(1)}`);

// 60 simulated seconds of live traffic must not deadlock.
const sim = await page.evaluate(() => {
  const g = window.__game;
  const T = g.npcs.trafficSystem;
  while (g.dialogOpen) g.advanceDialog();

  for (const v of g.npcs.traffic) g.scene.remove(v.group);
  g.npcs.traffic.length = 0;
  for (const p of g.npcs.peds) g.scene.remove(p.group);
  g.npcs.peds.length = 0;
  g.npcs.maxPeds = 0;
  g.npcs.maxTraffic = 14;
  g.npcs.trafficTimer = 1e9;
  g.npcs.populate(g.player, 0, 14);
  T.setPhase('x');

  const tracks = new Map();
  const phases = new Set();
  for (const v of g.npcs.traffic) {
    tracks.set(v.id, { last: { x: v.pos.x, z: v.pos.z }, dist: 0, frames: 0 });
  }

  for (let i = 0; i < 3600; i++) {
    g.update(1 / 60);
    phases.add(`${T.signalForAxis('x')}/${T.signalForAxis('z')}`);
    for (const v of g.npcs.traffic) {
      let t = tracks.get(v.id);
      if (!t) { t = { last: { x: v.pos.x, z: v.pos.z }, dist: 0, frames: 0 }; tracks.set(v.id, t); }
      const d = Math.hypot(v.pos.x - t.last.x, v.pos.z - t.last.z);
      if (d < 40) t.dist += d; // ignore recycle teleports
      t.last.x = v.pos.x;
      t.last.z = v.pos.z;
      t.frames++;
    }
  }

  const dists = [...tracks.values()].filter((t) => t.frames > 600).map((t) => t.dist).sort((a, b) => a - b);
  const n = dists.length;
  return {
    cars: g.npcs.traffic.length,
    tracked: n,
    median: n ? dists[Math.floor(n / 2)] : 0,
    moved: dists.filter((d) => d > 30).length,
    min: n ? dists[0] : 0,
    max: n ? dists[n - 1] : 0,
    phases: [...phases],
  };
});
console.log('traffic 60s trace:', JSON.stringify(sim));
check('traffic keeps moving for 60 simulated seconds',
  sim.tracked >= 8 && sim.moved >= Math.ceil(sim.tracked * 0.7) && sim.median > 40,
  `${sim.moved}/${sim.tracked} cars moved, median ${sim.median.toFixed(0)} units`);
check('lights alternate both phases during the run',
  sim.phases.includes('green/red') && sim.phases.includes('red/green'),
  sim.phases.join(' '));

console.log('\nERRORS:', errors.length);
for (const e of errors.slice(0, 15)) console.log(' -', e);
const failed = results.filter((r) => !r.ok);
console.log(`\nRESULT: ${results.length - failed.length}/${results.length} checks passed`);
await browser.close();
process.exit(failed.length || errors.length ? 1 : 0);
