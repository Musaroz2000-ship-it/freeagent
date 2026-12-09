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
  args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage',
    '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
});
const page = await browser.newPage();
page.on('pageerror', (e) => errors.push(`PAGEERROR: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error') errors.push(`CONSOLE: ${m.text()}`); });
page.on('requestfailed', (r) => errors.push(`REQFAIL: ${r.url()} ${r.failure()?.errorText}`));

const cdp = await page.createCDPSession();
const touch = (type, x, y) => cdp.send('Input.dispatchTouchEvent', {
  type,
  touchPoints: type === 'touchEnd' ? [] : [{ x, y, id: 1, radiusX: 6, radiusY: 6, force: 1 }],
});

async function boot(viewport) {
  await page.setViewport(viewport);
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
  // the intro radio call is scheduled 1.5s after the mission starts
  await wait(1800);
  await page.evaluate(() => {
    const g = window.__game;
    while (g.dialogOpen) g.advanceDialog();
    g.paused = true;
  });
}

const layout = () => page.evaluate(() => {
  const r = (el) => {
    const b = el.getBoundingClientRect();
    return { l: b.left, t: b.top, r: b.right, b: b.bottom, w: b.width, h: b.height };
  };
  const byId = (id) => r(document.getElementById(id));
  const overlap = (a, b) => !(a.r <= b.l || b.r <= a.l || a.b <= b.t || b.b <= a.t);
  const show = (id) => { const el = document.getElementById(id); el.classList.remove('hidden'); return el; };
  const hide = (id) => document.getElementById(id).classList.add('hidden');

  const objective = show('objective');
  document.getElementById('objective-text').textContent = 'Meet Rex at the Neon Spire';
  const prompt = show('prompt');
  prompt.textContent = 'Enter Sedan';
  const dialog = show('dialog');
  document.getElementById('dialog-text').textContent = 'Meet me at the Neon Spire plaza. We will talk business.';
  const rects = {
    objective: r(objective), prompt: r(prompt), dialog: r(dialog),
    joystick: byId('joystick'), buttons: byId('touch-buttons'),
    minimap: byId('minimap-wrap'), bars: byId('health-fill'), money: byId('money'),
    bottomRight: byId('hud-bottomright'),
  };
  hide('objective'); hide('prompt'); hide('dialog');
  const btns = [...document.querySelectorAll('#touch-buttons .tbtn')].map((el) => ({ id: el.id, ...r(el) }));
  return {
    vw: innerWidth, vh: innerHeight, rects, btns,
    overlaps: {
      joystickButtons: overlap(rects.joystick, rects.buttons),
      objectiveMinimap: overlap(rects.objective, rects.minimap),
      promptButtons: overlap(rects.prompt, rects.buttons),
      dialogButtons: overlap(rects.dialog, rects.buttons),
      hudRightButtons: overlap(rects.bottomRight, rects.buttons),
    },
    touchUI: document.body.classList.contains('touch-ui'),
    isTouch: window.__game.input.isTouch,
    minimapW: rects.minimap.w,
    btnSize: getComputedStyle(document.documentElement).getPropertyValue('--btn-size').trim(),
    safeTop: getComputedStyle(document.documentElement).getPropertyValue('--safe-t').trim(),
    controlsHidden: document.getElementById('mobile-controls').classList.contains('hidden'),
    canvasTouchAction: getComputedStyle(document.getElementById('game')).touchAction,
    overscroll: getComputedStyle(document.body).overscrollBehavior,
    scroll: { x: scrollX, y: scrollY },
  };
});

// ---------------- portrait 390x844 ----------------
await boot({ width: 390, height: 844, isMobile: true, hasTouch: true, deviceScaleFactor: 2 });
check('portrait: game boots', await page.evaluate(() => !!(window.__game && window.__game.city)));
const portrait = await layout();
check('portrait: touch UI detected', portrait.touchUI && portrait.isTouch && !portrait.controlsHidden);
check('portrait: joystick is a large target', portrait.rects.joystick.w >= 120,
  `${Math.round(portrait.rects.joystick.w)}px`);
const minBtn = Math.min(...portrait.btns.map((b) => Math.min(b.w, b.h)));
check('portrait: all touch buttons >= 48px', minBtn >= 48, `smallest ${Math.round(minBtn)}px`);
const inside = (rc) => rc.l >= -1 && rc.t >= -1 && rc.r <= portrait.vw + 1 && rc.b <= portrait.vh + 1;
check('portrait: controls fit the viewport',
  inside(portrait.rects.joystick) && inside(portrait.rects.buttons) && portrait.btns.every(inside));
check('portrait: joystick and buttons do not overlap', !portrait.overlaps.joystickButtons);
check('portrait: HUD is compact', portrait.minimapW <= 130 && portrait.rects.bars.w <= 140,
  `minimap ${Math.round(portrait.minimapW)}px, bar ${Math.round(portrait.rects.bars.w)}px`);
check('portrait: objective clear of minimap and controls',
  !portrait.overlaps.objectiveMinimap && portrait.rects.objective.b < portrait.rects.buttons.t,
  `objective bottom ${Math.round(portrait.rects.objective.b)}`);
check('portrait: prompt and dialogue clear of touch buttons',
  !portrait.overlaps.promptButtons && !portrait.overlaps.dialogButtons);
check('portrait: HUD panels clear of touch buttons', !portrait.overlaps.hudRightButtons);
check('portrait: safe-area insets exposed', portrait.safeTop !== '' && portrait.safeTop !== 'undefined',
  `--safe-t=${portrait.safeTop}`);
const safeShift = await page.evaluate(() => {
  const html = document.documentElement;
  const topLeft = document.getElementById('hud-topleft');
  const joy = document.getElementById('joystick');
  const top0 = topLeft.getBoundingClientRect().top;
  const joyBottom0 = joy.getBoundingClientRect().bottom;
  html.style.setProperty('--safe-t', '44px');
  html.style.setProperty('--safe-b', '34px');
  const top1 = topLeft.getBoundingClientRect().top;
  const joyBottom1 = joy.getBoundingClientRect().bottom;
  html.style.removeProperty('--safe-t');
  html.style.removeProperty('--safe-b');
  return { dTop: top1 - top0, dJoy: joyBottom1 - joyBottom0 };
});
check('portrait: notches push HUD and controls inward',
  Math.round(safeShift.dTop) === 44 && Math.round(safeShift.dJoy) === -34,
  JSON.stringify(safeShift));
check('portrait: canvas blocks scroll and zoom', portrait.canvasTouchAction === 'none');
check('portrait: page did not scroll', portrait.scroll.x === 0 && portrait.scroll.y === 0);
await page.screenshot({ path: 'tests/mobile-portrait.png' });

// pause button
const pauseRect = await page.evaluate(() => {
  window.__game.paused = false;
  const b = document.getElementById('btn-pause').getBoundingClientRect();
  return { cx: b.left + b.width / 2, cy: b.top + b.height / 2 };
});
await touch('touchStart', pauseRect.cx, pauseRect.cy);
await touch('touchEnd');
await wait(350);
const pauseState = await page.evaluate(() => ({
  paused: window.__game.paused,
  screen: window.__game.menus.current,
}));
check('touch: pause button opens the pause menu',
  pauseState.paused && pauseState.screen === 'screen-pause', JSON.stringify(pauseState));
await page.evaluate(() => document.getElementById('btn-resume').click());
await wait(120);
const resumeState = await page.evaluate(() => ({ paused: window.__game.paused, inGame: window.__game.inGame }));
check('touch: resume button returns to the game', !resumeState.paused && resumeState.inGame);
await page.evaluate(() => { window.__game.paused = true; });

// dead zone
const joy = await page.evaluate(() => {
  const b = document.getElementById('joystick').getBoundingClientRect();
  return { cx: b.left + b.width / 2, cy: b.top + b.height / 2 };
});
await touch('touchStart', joy.cx, joy.cy);
await touch('touchMove', joy.cx, joy.cy - 4);
await wait(40);
const dead = await page.evaluate(() => ({ x: window.__game.input.touch.moveX, y: window.__game.input.touch.moveY }));
check('joystick: dead zone ignores tiny drags', dead.x === 0 && dead.y === 0, JSON.stringify(dead));

await touch('touchMove', joy.cx, joy.cy - 90);
await wait(60);
const pushed = await page.evaluate(() => {
  const g = window.__game;
  return {
    x: g.input.touch.moveX, y: g.input.touch.moveY,
    dragging: document.getElementById('joystick').classList.contains('dragging'),
    stick: document.getElementById('joystick-stick').style.transform,
  };
});
check('joystick: drag produces clamped forward axis',
  pushed.y <= -0.9 && Math.abs(pushed.x) < 0.05 && pushed.y >= -1, JSON.stringify({ x: pushed.x, y: pushed.y }));
check('joystick: visual press feedback', pushed.dragging);

const walked = await page.evaluate(() => {
  const g = window.__game;
  const p0 = { x: g.player.pos.x, z: g.player.pos.z };
  for (let i = 0; i < 90; i++) g.update(1 / 60);
  const p1 = { x: g.player.pos.x, z: g.player.pos.z };
  return Math.hypot(p1.x - p0.x, p1.z - p0.z);
});
check('joystick: moves the player', walked > 2, `moved ${walked.toFixed(2)} units`);

await touch('touchEnd');
await wait(60);
const released = await page.evaluate(() => ({
  x: window.__game.input.touch.moveX, y: window.__game.input.touch.moveY,
  dragging: document.getElementById('joystick').classList.contains('dragging'),
}));
check('joystick: releases cleanly', released.x === 0 && released.y === 0 && !released.dragging);

// walking toward the spire can open a story dialogue; close it before the
// button tests so the dialog advance loop does not consume the presses.
await page.evaluate(() => {
  const g = window.__game;
  while (g.dialogOpen) g.advanceDialog();
  g.paused = true;
});

// weapon switch + medkit
const weaponState = await page.evaluate(() => {
  const g = window.__game;
  g.state.weapons.pistol = true;
  g.state.ammo.pistol = 12;
  g.selectWeapon('fists');
  const b = document.getElementById('btn-weapon').getBoundingClientRect();
  return { cx: b.left + b.width / 2, cy: b.top + b.height / 2, weapon: g.player.weapon };
});
await touch('touchStart', weaponState.cx, weaponState.cy);
await touch('touchEnd');
await wait(50);
const weaponAfter = await page.evaluate(() => {
  const g = window.__game;
  const pressed = document.getElementById('btn-weapon').classList.contains('pressed');
  g.update(1 / 60);
  return { weapon: g.player.weapon, label: document.getElementById('btn-weapon-label').textContent, pressed };
});
check('touch: weapon button cycles weapons', weaponState.weapon === 'fists' && weaponAfter.weapon === 'pistol',
  `${weaponState.weapon} -> ${weaponAfter.weapon}`);
check('touch: weapon button updates its icon', weaponAfter.label === 'PST');

const medkitRect = await page.evaluate(() => {
  const g = window.__game;
  g.player.health = 40;
  g.state.health = 40;
  g.state.inventory.medkit = 2;
  g.hud.setMedkits(2);
  const b = document.getElementById('btn-medkit').getBoundingClientRect();
  return { cx: b.left + b.width / 2, cy: b.top + b.height / 2 };
});
await touch('touchStart', medkitRect.cx, medkitRect.cy);
await touch('touchEnd');
await wait(50);
const medkitAfter = await page.evaluate(() => {
  const g = window.__game;
  g.update(1 / 60);
  return {
    health: g.player.health,
    medkits: g.state.inventory.medkit,
    badge: document.getElementById('medkit-count').textContent,
  };
});
check('touch: medkit button heals and decrements', medkitAfter.health === 90 && medkitAfter.medkits === 1,
  `health ${medkitAfter.health}, ${medkitAfter.medkits} left`);
check('touch: medkit badge updates', medkitAfter.badge === '1');

// touch interact can enter a vehicle
const vehicleTest = await page.evaluate(async () => {
  const g = window.__game;
  while (g.dialogOpen) g.advanceDialog();
  const { spawnVehicle } = await import('/src/entities/vehicle.js');
  const v = spawnVehicle(g.scene, g.city, 'sedan', g.player.pos.x + 1.5, g.player.pos.z, 0);
  g.vehicles.push(v);
  const b = document.getElementById('btn-interact').getBoundingClientRect();
  return { cx: b.left + b.width / 2, cy: b.top + b.height / 2 };
});
await touch('touchStart', vehicleTest.cx, vehicleTest.cy);
await touch('touchEnd');
await wait(50);
const inCar = await page.evaluate(() => {
  const g = window.__game;
  g.update(1 / 60);
  const entered = !!g.player.inVehicle;
  g.exitVehicle();
  return entered;
});
check('touch: interact button enters a vehicle', inCar);

// ---------------- landscape 844x390 ----------------
await page.setViewport({ width: 844, height: 390, isMobile: true, hasTouch: true, deviceScaleFactor: 2 });
await wait(300);
await page.evaluate(() => { window.__game.resize(); window.__game.paused = true; });
const landscape = await layout();
check('landscape: game still running', await page.evaluate(() => window.__game.inGame && !window.__game.controlsHidden));
check('landscape: compact control sizing applied', landscape.btnSize === '52px' &&
  landscape.rects.joystick.w <= 120, `btn ${landscape.btnSize}, joystick ${Math.round(landscape.rects.joystick.w)}px`);
const minBtnL = Math.min(...landscape.btns.map((b) => Math.min(b.w, b.h)));
check('landscape: all touch buttons >= 48px', minBtnL >= 48, `smallest ${Math.round(minBtnL)}px`);
const insideL = (rc) => rc.l >= -1 && rc.t >= -1 && rc.r <= landscape.vw + 1 && rc.b <= landscape.vh + 1;
check('landscape: controls fit the viewport',
  insideL(landscape.rects.joystick) && insideL(landscape.rects.buttons) && landscape.btns.every(insideL));
check('landscape: joystick and buttons do not overlap', !landscape.overlaps.joystickButtons);
check('landscape: minimap shrinks for low height', landscape.minimapW <= 100,
  `${Math.round(landscape.minimapW)}px`);
check('landscape: dialogue sits between the control clusters',
  landscape.rects.dialog.l >= landscape.rects.joystick.r - 1 &&
  landscape.rects.dialog.r <= landscape.rects.buttons.l + 1,
  `dialog ${Math.round(landscape.rects.dialog.l)}..${Math.round(landscape.rects.dialog.r)}`);
check('landscape: objective clear of minimap and controls',
  !landscape.overlaps.objectiveMinimap && landscape.rects.objective.b < landscape.rects.buttons.t);
check('landscape: HUD panels clear of touch buttons', !landscape.overlaps.hudRightButtons);
check('landscape: page did not scroll', landscape.scroll.x === 0 && landscape.scroll.y === 0);
await page.screenshot({ path: 'tests/mobile-landscape.png' });

// joystick still drives the player after rotation
const joyL = await page.evaluate(() => {
  const b = document.getElementById('joystick').getBoundingClientRect();
  return { cx: b.left + b.width / 2, cy: b.top + b.height / 2 };
});
await touch('touchStart', joyL.cx, joyL.cy);
await touch('touchMove', joyL.cx + 70, joyL.cy);
await wait(60);
const movedL = await page.evaluate(() => {
  const g = window.__game;
  const p0 = { x: g.player.pos.x, z: g.player.pos.z };
  for (let i = 0; i < 75; i++) g.update(1 / 60);
  const p1 = { x: g.player.pos.x, z: g.player.pos.z };
  return { x: g.input.touch.moveX, y: g.input.touch.moveY, dist: Math.hypot(p1.x - p0.x, p1.z - p0.z) };
});
await touch('touchEnd');
check('landscape: joystick strafes and moves the player',
  movedL.x >= 0.9 && movedL.dist > 2, `x=${movedL.x.toFixed(2)} moved ${movedL.dist.toFixed(2)}`);

// scroll guard on the canvas
await page.evaluate(() => window.scrollTo(0, 0));
await touch('touchStart', 700, 120);
await touch('touchMove', 700, 40);
await touch('touchEnd');
await wait(80);
const scrolled = await page.evaluate(() => ({ x: scrollX, y: scrollY }));
check('touch drag on canvas does not scroll the page', scrolled.x === 0 && scrolled.y === 0);

// ---------------- very narrow portrait 320x568 ----------------
await page.setViewport({ width: 320, height: 568, isMobile: true, hasTouch: true, deviceScaleFactor: 2 });
await wait(300);
await page.evaluate(() => { window.__game.resize(); window.__game.paused = true; });
const narrow = await layout();
check('narrow: joystick and buttons do not overlap', !narrow.overlaps.joystickButtons,
  `joystick right ${Math.round(narrow.rects.joystick.r)}, buttons left ${Math.round(narrow.rects.buttons.l)}`);
const minBtnN = Math.min(...narrow.btns.map((b) => Math.min(b.w, b.h)));
check('narrow: touch targets >= 48px', minBtnN >= 48, `smallest ${Math.round(minBtnN)}px`);
const insideN = (rc) => rc.l >= -1 && rc.t >= -1 && rc.r <= narrow.vw + 1 && rc.b <= narrow.vh + 1;
check('narrow: controls fit the viewport', insideN(narrow.rects.joystick) && insideN(narrow.rects.buttons));

console.log('\nERRORS:', errors.length);
for (const e of errors.slice(0, 15)) console.log(' -', e);
const failed = results.filter((r) => !r.ok);
console.log(`\nRESULT: ${results.length - failed.length}/${results.length} checks passed`);
await browser.close();
process.exit(failed.length || errors.length ? 1 : 0);
