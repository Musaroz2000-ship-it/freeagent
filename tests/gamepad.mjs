import puppeteer from 'puppeteer-core';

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

// Install a fake controller before any page script runs so Input sees it at boot.
await page.evaluateOnNewDocument(() => {
  const pad = {
    connected: true,
    id: 'Fake Xbox Controller (STANDARD GAMEPAD Vendor: 045e Product: 02fd)',
    index: 0,
    mapping: 'standard',
    timestamp: 0,
    axes: [0, 0, 0, 0],
    buttons: Array.from({ length: 17 }, () => ({ pressed: false, value: 0 })),
  };
  window.__pad = pad;
  window.__padReset = () => {
    pad.connected = true;
    pad.id = 'Fake Xbox Controller (STANDARD GAMEPAD Vendor: 045e Product: 02fd)';
    pad.axes = [0, 0, 0, 0];
    for (const b of pad.buttons) { b.pressed = false; b.value = 0; }
  };
  window.__padButton = (i, down) => { pad.buttons[i].pressed = !!down; pad.buttons[i].value = down ? 1 : 0; };
  window.__padAxis = (i, value) => { pad.axes[i] = value; };
  Object.defineProperty(navigator, 'getGamepads', {
    configurable: true,
    value: () => (pad.connected ? [pad] : [null]),
  });
});

await page.goto(URL, { waitUntil: 'networkidle2', timeout: 60000 });
await page.evaluate(() => localStorage.setItem('neoncity_settings_v1', JSON.stringify({
  quality: 'low', shadows: false, volume: 0, sensitivity: 100, invertY: false, showFps: false,
})));
await page.reload({ waitUntil: 'networkidle2' });
await page.waitForFunction(() => window.__game && window.__game.city, { timeout: 60000 });
check('page loads and engine boots', true);

await page.evaluate(() => {
  const g = window.__game;
  window.step = (n, dt = 1 / 60) => {
    g.paused = true;
    for (let i = 0; i < n; i++) { g.update(dt); if (i % 2 === 0) g.render(dt); }
  };
  window.prepare = () => {
    const pad = window.__pad;
    window.__padReset();
    g.player.inVehicle = null;
    g.player.group.visible = true;
    g.player.dead = false;
    g.player.health = 100;
    g.player.teleport(75, 140, Math.PI);
    g.player.onGround = true;
    g.player.vel.set(0, 0, 0);
    g.setWanted(0);
    g.npcs.clearWanted();
    g.attackCooldown = 0;
    let guard = 0;
    while (g.dialogOpen && guard++ < 30) g.advanceDialog();
    g.menus.hideAll();
    g.input._gpPrev = {};
    g.input.pollGamepad();
    return pad;
  };
});
await page.evaluate(() => document.getElementById('btn-new').click());
await wait(1800);
await page.evaluate(() => {
  const g = window.__game;
  let guard = 0;
  while (g.dialogOpen && guard++ < 30) g.advanceDialog();
});
check('new game starts', await page.evaluate(() => window.__game.inGame && !window.__game.paused));

// --- connection detection + on-screen hint ---
const connected = await page.evaluate(() => {
  const g = window.__game;
  window.__pad.connected = false;
  g.input.pollGamepad();
  window.__pad.connected = true;
  g.input.pollGamepad();
  const hint = document.getElementById('gamepad-hint');
  return {
    connected: g.input.gamepad.connected,
    layout: g.input.gamepad.layout,
    id: g.input.gamepad.id,
    hintVisible: !hint.classList.contains('hidden'),
    hintTitle: document.getElementById('gamepad-hint-title').textContent,
    hintSub: document.getElementById('gamepad-hint-sub').textContent,
  };
});
check('controller detected on boot', connected.connected && connected.layout === 'xbox', connected.id);
check('controller connection hint appears', connected.hintVisible && /Xbox/i.test(connected.hintTitle) && /Right stick/.test(connected.hintSub), connected.hintTitle);

const playstation = await page.evaluate(() => {
  const g = window.__game;
  window.__pad.id = 'DualSense Wireless Controller';
  g.input.pollGamepad();
  const hint = document.getElementById('gamepad-hint');
  return {
    layout: g.input.gamepad.layout,
    hintTitle: document.getElementById('gamepad-hint-title').textContent,
    hintVisible: !hint.classList.contains('hidden'),
  };
});
check('PlayStation layout detected', playstation.layout === 'playstation' && /PlayStation/i.test(playstation.hintTitle) && playstation.hintVisible, playstation.hintTitle);

// --- left stick movement + dead zone ---
const deadzone = await page.evaluate(() => {
  const g = window.__game;
  const pad = window.prepare();
  pad.axes[0] = 0.12;
  pad.axes[1] = -0.12;
  g.input.pollGamepad();
  const inside = g.input.moveAxis();
  pad.axes[0] = 0.9;
  pad.axes[1] = -0.9;
  g.input.pollGamepad();
  const outside = g.input.moveAxis();
  return { inside, outside };
});
check('stick dead zone ignores small input', deadzone.inside.x === 0 && deadzone.inside.y === 0,
  `x=${deadzone.inside.x.toFixed(2)} y=${deadzone.inside.y.toFixed(2)}`);
check('stick past dead zone produces movement', deadzone.outside.x > 0 && deadzone.outside.y > 0,
  `x=${deadzone.outside.x.toFixed(2)} y=${deadzone.outside.y.toFixed(2)}`);

const walk = await page.evaluate(() => {
  const g = window.__game;
  const pad = window.prepare();
  const p0 = { x: g.player.pos.x, z: g.player.pos.z };
  pad.axes[1] = -1;
  step(90);
  pad.axes[1] = 0;
  const p1 = { x: g.player.pos.x, z: g.player.pos.z };
  return { moved: Math.hypot(p1.x - p0.x, p1.z - p0.z), y: g.player.pos.y };
});
check('left stick moves the player', walk.moved > 3, `moved ${walk.moved.toFixed(2)} units`);

// --- right stick camera ---
const camera = await page.evaluate(() => {
  const g = window.__game;
  const pad = window.prepare();
  const yaw0 = g.camYaw;
  const pitch0 = g.camPitch;
  pad.axes[2] = 1;
  pad.axes[3] = 1;
  step(12);
  pad.axes[2] = 0;
  pad.axes[3] = 0;
  return { yaw0, yaw1: g.camYaw, pitch0, pitch1: g.camPitch };
});
check('right stick rotates the camera', Math.abs(camera.yaw1 - camera.yaw0) > 0.1,
  `yaw ${camera.yaw0.toFixed(2)} -> ${camera.yaw1.toFixed(2)}`);
check('right stick pitch changes camera height', Math.abs(camera.pitch1 - camera.pitch0) > 0.05,
  `pitch ${camera.pitch0.toFixed(2)} -> ${camera.pitch1.toFixed(2)}`);

// --- LT aim ---
const aim = await page.evaluate(() => {
  const g = window.__game;
  window.prepare();
  g.state.weapons.pistol = true;
  g.state.ammo.pistol = 30;
  g.selectWeapon('pistol');
  window.__padButton(6, true);
  step(3);
  const aiming = g.player.aiming;
  const crosshair = !document.getElementById('crosshair').classList.contains('hidden');
  window.__padButton(6, false);
  step(1);
  return { aiming, crosshair };
});
check('LT aims with the pistol', aim.aiming && aim.crosshair);

// --- RT shooting ---
const shoot = await page.evaluate(() => {
  const g = window.__game;
  window.prepare();
  g.state.weapons.pistol = true;
  g.state.ammo.pistol = 30;
  g.selectWeapon('pistol');
  g.attackCooldown = 0;
  const ped = g.npcs.peds[0];
  if (ped) {
    ped.dead = false;
    ped.pos.set(
      g.player.pos.x + Math.sin(g.camYaw + Math.PI) * 6,
      0,
      g.player.pos.z + Math.cos(g.camYaw + Math.PI) * 6,
    );
  }
  step(1);
  const ammo0 = g.state.ammo.pistol;
  window.__padButton(7, true);
  step(1);
  const ammo1 = g.state.ammo.pistol;
  window.__padButton(7, false);
  step(1);
  return { ammo0, ammo1, wanted: g.state.wanted };
});
check('RT fires the equipped weapon', shoot.ammo1 < shoot.ammo0, `${shoot.ammo0} -> ${shoot.ammo1}`);
check('firing at a target raises the wanted level', shoot.wanted > 0, `wanted=${shoot.wanted}`);

// --- A jump ---
const jump = await page.evaluate(() => {
  const g = window.__game;
  const pad = window.prepare();
  window.__padButton(0, true);
  let maxY = 0;
  for (let i = 0; i < 60; i++) { g.update(1 / 60); maxY = Math.max(maxY, g.player.pos.y); }
  window.__padButton(0, false);
  step(30);
  return maxY;
});
check('A jumps', jump > 0.6, `peak y=${jump.toFixed(2)}`);

// --- Y sprint ---
const sprint = await page.evaluate(() => {
  const g = window.__game;
  const pad = window.prepare();
  pad.axes[1] = -1;
  step(20);
  const walkSpeed = Math.hypot(g.player.vel.x, g.player.vel.z);
  window.__padButton(3, true);
  step(40);
  const runSpeed = Math.hypot(g.player.vel.x, g.player.vel.z);
  const sprinting = g.player.sprinting;
  window.__padButton(3, false);
  pad.axes[1] = 0;
  step(10);
  return { sprinting, walkSpeed, runSpeed };
});
check('Y sprints', sprint.sprinting && sprint.runSpeed > sprint.walkSpeed + 1,
  `walk ${sprint.walkSpeed.toFixed(1)} -> run ${sprint.runSpeed.toFixed(1)}`);

// --- X enter / exit vehicle ---
const vehicle = await page.evaluate(async () => {
  const g = window.__game;
  window.prepare();
  const { spawnVehicle } = await import('/src/entities/vehicle.js');
  g.vehicles = [];
  g.npcs.traffic.length = 0;
  g.npcs.police.length = 0;
  const v = spawnVehicle(g.scene, g.city, 'sedan', g.player.pos.x + 2.2, g.player.pos.z, 0);
  g.vehicles.push(v);
  g.input.pressedKeys.clear();
  window.__padButton(2, true);
  step(1);
  const entered = g.player.inVehicle === v;
  window.__padButton(2, false);
  step(2);
  window.__padButton(2, true);
  step(1);
  const exited = !g.player.inVehicle;
  window.__padButton(2, false);
  return { entered, exited, inVehicle: !!g.player.inVehicle };
});
check('X enters a vehicle', vehicle.entered, `inVehicle=${vehicle.inVehicle}`);
check('X exits a vehicle', vehicle.exited);

// --- B interact (mapping consumed by the game) ---
const interact = await page.evaluate(() => {
  const g = window.__game;
  window.prepare();
  window.__padButton(1, true);
  g.input.pollGamepad();
  const pressed = g.input.interactPressed();
  window.__padButton(1, false);
  return pressed;
});
check('B interacts', interact);

// --- LB / RB cycle weapons ---
const weapons = await page.evaluate(() => {
  const g = window.__game;
  window.prepare();
  g.state.weapons.pistol = true;
  g.state.weapons.smg = true;
  g.selectWeapon('fists', true);
  window.__padButton(5, true);
  step(1);
  window.__padButton(5, false);
  const afterRB = g.player.weapon;
  window.__padButton(4, true);
  step(1);
  window.__padButton(4, false);
  const afterLB = g.player.weapon;
  return { afterRB, afterLB };
});
check('RB cycles to the next weapon', weapons.afterRB === 'pistol', weapons.afterRB);
check('LB cycles to the previous weapon', weapons.afterLB === 'fists', weapons.afterLB);

// --- D-pad advances dialogue ---
const dialog = await page.evaluate(() => {
  const g = window.__game;
  window.prepare();
  g.showDialogue('TEST', ['line one', 'line two'], () => {});
  const first = document.getElementById('dialog-text').textContent;
  window.__padButton(13, true);
  g.updateDialog(1 / 60);
  window.__padButton(13, false);
  const second = document.getElementById('dialog-text').textContent;
  window.__padButton(15, true);
  g.updateDialog(1 / 60);
  window.__padButton(15, false);
  const closed = !g.dialogOpen;
  return { first, second, closed };
});
check('D-pad advances dialogue', dialog.first === 'line one' && dialog.second === 'line two' && dialog.closed,
  `${dialog.first} -> ${dialog.second}`);

// --- Start pauses and resumes ---
const pauseFlow = await page.evaluate(() => {
  const g = window.__game;
  window.__padReset();
  g.player.inVehicle = null;
  g.player.group.visible = true;
  g.input._gpPrev = {};
  g.input.pollGamepad();
  g.paused = false;
  g.menus.hideAll();

  window.__padButton(9, true);
  g.input.pollGamepad();
  const paused = {
    paused: g.paused,
    screen: !document.getElementById('screen-pause').classList.contains('hidden'),
    current: g.menus.current,
  };

  window.__padButton(9, false);
  g.input.pollGamepad();
  window.__padButton(9, true);
  g.input.pollGamepad();
  const resumed = { paused: g.paused, current: g.menus.current };

  window.__padButton(9, false);
  g.input.pollGamepad();
  return { paused, resumed };
});
check('Start pauses the game', pauseFlow.paused.paused && pauseFlow.paused.screen && pauseFlow.paused.current === 'screen-pause',
  JSON.stringify(pauseFlow.paused));
check('Start resumes the game', !pauseFlow.resumed.paused && pauseFlow.resumed.current === null,
  JSON.stringify(pauseFlow.resumed));

// --- pause / settings screens list controller bindings ---
const bindings = await page.evaluate(() => {
  const g = window.__game;
  g.paused = true;
  g.menus.openSettings('pause');
  const text = document.getElementById('pad-bindings').textContent;
  const visible = !document.getElementById('pad-bindings').classList.contains('hidden');
  const pauseText = document.querySelector('#screen-pause .pad-hint')?.textContent || '';
  g.menus.hideAll();
  return { text, visible, pauseText };
});
check('settings lists controller bindings',
  bindings.visible && /Right stick/.test(bindings.text) && /RT \/ R2/.test(bindings.text)
  && /Start \/ Options/.test(bindings.text) && /D-pad/.test(bindings.text));
check('pause screen shows a controller hint', /Start/.test(bindings.pauseText) && /D-pad/.test(bindings.pauseText), bindings.pauseText);

// --- keyboard still works with a pad connected ---
const keyboard = await page.evaluate(() => {
  const g = window.__game;
  const pad = window.prepare();
  pad.axes = [0, 0, 0, 0];
  g.input.keys.add('KeyW');
  step(70);
  g.input.keys.delete('KeyW');
  return { moved: Math.hypot(g.player.pos.x - 75, g.player.pos.z - 140), weapon: g.player.weapon };
});
check('keyboard still moves the player', keyboard.moved > 2, `moved ${keyboard.moved.toFixed(2)} units`);

// --- touch layout is unaffected ---
const touch = await page.evaluate(() => {
  const g = window.__game;
  window.prepare();
  g.input.isTouch = true;
  g.input.touch.moveX = 0.8;
  g.input.touch.moveY = -0.6;
  const axis = g.input.moveAxis();
  g.input.touch.moveX = 0;
  g.input.touch.moveY = 0;
  g.input.isTouch = false;
  return axis;
});
check('touch joystick still feeds movement', touch.x > 0 && touch.y > 0, `x=${touch.x.toFixed(2)} y=${touch.y.toFixed(2)}`);

// --- disconnect clears state and hides the hint ---
const disconnected = await page.evaluate(() => {
  const g = window.__game;
  window.__pad.connected = false;
  g.input.pollGamepad();
  return {
    connected: g.input.gamepad.connected,
    hintHidden: document.getElementById('gamepad-hint').classList.contains('hidden'),
    axis: g.input.moveAxis(),
  };
});
check('disconnect hides the hint and clears the pad', !disconnected.connected && disconnected.hintHidden,
  `axis x=${disconnected.axis.x.toFixed(2)}`);

console.log('\nERRORS:', errors.length);
for (const e of errors.slice(0, 15)) console.log(' -', e);
const failed = results.filter((r) => !r.ok);
console.log(`\nRESULT: ${results.length - failed.length}/${results.length} checks passed`);
await browser.close();
process.exit(failed.length || errors.length ? 1 : 0);
