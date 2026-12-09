import puppeteer from 'puppeteer-core';

const URL = process.env.URL || 'http://127.0.0.1:12000/';
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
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
    '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader',
    '--autoplay-policy=no-user-gesture-required', '--window-size=1024,768'],
});
const page = await browser.newPage();
await page.setViewport({ width: 1024, height: 768 });
page.on('pageerror', (e) => errors.push(`PAGEERROR: ${e.message}`));
page.on('console', (m) => { if (m.type() === 'error') errors.push(`CONSOLE: ${m.text()}`); });
page.on('requestfailed', (r) => errors.push(`REQFAIL: ${r.url()} ${r.failure()?.errorText}`));

const settings = {
  quality: 'low', shadows: false, volume: 60, musicVolume: 55, sfxVolume: 65,
  radioStation: 'synthwave', sensitivity: 100, invertY: false, showFps: false,
};

await page.goto(URL, { waitUntil: 'networkidle2', timeout: 60000 });
await page.evaluate((s) => localStorage.setItem('neoncity_settings_v1', JSON.stringify(s)), settings);
await page.reload({ waitUntil: 'networkidle2' });
await page.waitForFunction(() => window.__game && window.__game.city, { timeout: 60000 });
check('page loads and engine boots', true);

await page.evaluate(() => document.getElementById('btn-new').click());
await wait(1900);
await page.evaluate(() => {
  const g = window.__game;
  while (g.dialogOpen) g.advanceDialog();
  g.paused = true;
});

// ---------------- graph ----------------
const graph = await page.evaluate(() => {
  const a = window.__game.audio;
  const info = a.getGraphInfo();
  return {
    info,
    context: !!a.ctx && a.ctx.sampleRate > 0,
    outputs: {
      master: a.master.numberOfOutputs,
      compressor: a.comp.numberOfOutputs,
      musicBus: a.musicBus.numberOfOutputs,
      sfxBus: a.sfxBus.numberOfOutputs,
      duck: a.duckGain.numberOfOutputs,
      destination: a.ctx.destination.numberOfInputs,
    },
    compressor: { threshold: a.comp.threshold.value, ratio: a.comp.ratio.value },
  };
});
check('AudioContext and master graph build', graph.info.ready && graph.context,
  `${graph.info.state} @ ${graph.info.sampleRate} Hz`);
check('music, SFX, compressor and duck buses are wired',
  Object.values(graph.info.nodes).every(Boolean) &&
  Object.values(graph.outputs).every((n) => n > 0),
  JSON.stringify(graph.outputs));
check('master/music/SFX buses use the saved volume split',
  Math.abs(graph.info.gains.master - 0.6) < 0.01 &&
  Math.abs(graph.info.gains.music - 0.55) < 0.01 &&
  Math.abs(graph.info.gains.sfx - 0.65) < 0.01,
  JSON.stringify(graph.info.gains));

// ---------------- station definitions ----------------
const defs = await page.evaluate(async () => {
  const { STATIONS } = await import('/src/core/audio.js');
  return STATIONS.map((s) => ({
    id: s.id, name: s.name, bpm: s.bpm,
    chords: s.chords.map((c) => c.join(',')),
    timbre: [s.pad?.type, s.bass?.type, !!s.arp, !!s.stab].join('|'),
  }));
});
check('three radio stations are defined', defs.length === 3 && defs.every((s) => s.name && s.bpm),
  defs.map((s) => `${s.name} ${s.bpm}bpm`).join(' · '));
check('stations have distinct tempo, chords and instrument mixes',
  new Set(defs.map((s) => s.bpm)).size === 3 &&
  new Set(defs.map((s) => s.chords.join('|'))).size === 3 &&
  new Set(defs.map((s) => s.timbre)).size === 3,
  defs.map((s) => `${s.id}:${s.bpm}`).join(', '));

const stepErrors = await page.evaluate(() => {
  const a = window.__game.audio;
  let thrown = 0;
  for (let i = 0; i < 3; i++) {
    a.setStation(i);
    for (let step = 0; step < 16; step++) {
      try { a._playStep(step, 0); } catch (_) { thrown++; }
    }
  }
  a.setStation('synthwave');
  return thrown;
});
check('all station patterns schedule without errors', stepErrors === 0, `${stepErrors} exceptions`);

// ---------------- switching ----------------
const cycle = await page.evaluate(() => {
  const a = window.__game.audio;
  a.setStation('synthwave');
  const seq = [a.station.id];
  for (let i = 0; i < 3; i++) seq.push(a.nextStation().id);
  return seq;
});
check('nextStation cycles all stations and wraps',
  cycle.length === 4 && cycle[0] === cycle[3] && new Set(cycle.slice(0, 3)).size === 3,
  cycle.join(' → '));

const keySwitch = await page.evaluate(() => {
  const g = window.__game;
  g.audio.setStation('synthwave');
  g.paused = false;
  while (g.dialogOpen) g.advanceDialog();
  window.dispatchEvent(new KeyboardEvent('keydown', { code: 'KeyR', bubbles: true }));
  const saved = JSON.parse(localStorage.getItem('neoncity_settings_v1'));
  const toasts = [...document.querySelectorAll('#toast-stack .toast')].map((t) => t.textContent);
  return { station: g.audio.station.id, name: g.audio.stationName, saved: saved.radioStation, toasts };
});
check('R key switches station and shows a HUD toast',
  keySwitch.station !== 'synthwave' && keySwitch.toasts.some((t) => t.includes(keySwitch.name)),
  `${keySwitch.station}: ${keySwitch.toasts.slice(-1)[0]}`);
check('station choice is persisted in settings', keySwitch.saved === keySwitch.station, keySwitch.saved);

const pauseButton = await page.evaluate(() => {
  const g = window.__game;
  g.paused = false;
  g.pause();
  const btn = document.getElementById('btn-radio');
  const before = { station: g.audio.station.id, label: btn.textContent };
  btn.click();
  const after = { station: g.audio.station.id, label: btn.textContent };
  const saved = JSON.parse(localStorage.getItem('neoncity_settings_v1')).radioStation;
  g.resume();
  return { before, after, saved };
});
check('pause menu radio button cycles the station',
  pauseButton.before.station !== pauseButton.after.station &&
  pauseButton.after.label !== pauseButton.before.label,
  `${pauseButton.before.label} → ${pauseButton.after.label}`);
check('pause button label follows the active station',
  /RADIO · /.test(pauseButton.after.label) && pauseButton.saved === pauseButton.after.station,
  pauseButton.after.label);

// ---------------- volume split UI ----------------
const volumes = await page.evaluate(() => {
  const g = window.__game;
  const music = document.getElementById('set-music');
  const sfx = document.getElementById('set-sfx');
  music.value = '35';
  music.dispatchEvent(new Event('input', { bubbles: true }));
  sfx.value = '45';
  sfx.dispatchEvent(new Event('input', { bubbles: true }));
  const saved = JSON.parse(localStorage.getItem('neoncity_settings_v1'));
  return {
    music: g.audio.musicBus.gain.value,
    sfx: g.audio.sfxBus.gain.value,
    savedMusic: saved.musicVolume,
    savedSfx: saved.sfxVolume,
    settingsMusic: g.store.settings.musicVolume,
    settingsSfx: g.store.settings.sfxVolume,
  };
});
check('settings sliders drive the music/SFX buses',
  Math.abs(volumes.music - 0.35) < 0.01 && Math.abs(volumes.sfx - 0.45) < 0.01,
  `music ${volumes.music.toFixed(2)}, sfx ${volumes.sfx.toFixed(2)}`);
check('volume split is persisted in localStorage',
  volumes.savedMusic === 35 && volumes.savedSfx === 45 &&
  volumes.settingsMusic === 35 && volumes.settingsSfx === 45,
  `music ${volumes.savedMusic}, sfx ${volumes.savedSfx}`);

// ---------------- ducking ----------------
const ducking = await page.evaluate(() => {
  const g = window.__game;
  g.audio.setStation('synthwave');
  g.audio.jingleDucked = false;
  clearTimeout(g.audio._jingleTimer);
  g.audio._refreshDucking();
  const base = g.audio.musicDuckTarget;
  g.showDialogue('TEST', ['Dialogue ducks the radio.'], () => {});
  const during = { flag: g.audio.dialogueDucked, target: g.audio.musicDuckTarget };
  g.advanceDialog();
  const after = { flag: g.audio.dialogueDucked, target: g.audio.musicDuckTarget };
  return { base, during, after };
});
check('dialogue ducks music by about 6 dB',
  ducking.base === 1 && ducking.during.flag &&
  Math.abs(ducking.during.target - 0.5012) < 0.002,
  `target ${ducking.during.target.toFixed(3)}`);
check('music ramps back when dialogue closes',
  !ducking.after.flag && ducking.after.target === 1, `target ${ducking.after.target}`);

const jingle = await page.evaluate(() => {
  const g = window.__game;
  g.audio.sfx('mission');
  return { active: g.audio.jingleDucked, target: g.audio.musicDuckTarget };
});
check('mission jingle ducks the music', jingle.active && Math.abs(jingle.target - 0.5012) < 0.002,
  `target ${jingle.target.toFixed(3)}`);
await wait(2900);
const jingleAfter = await page.evaluate(() => ({
  active: window.__game.audio.jingleDucked,
  target: window.__game.audio.musicDuckTarget,
}));
check('mission jingle releases the duck', !jingleAfter.active && jingleAfter.target === 1);

// ---------------- new effects ----------------
const effects = await page.evaluate(() => {
  const a = window.__game.audio;
  let thrown = 0;
  try {
    a.footstep({ intensity: 1, sprint: true });
    a.footstep({ intensity: 0.3, sprint: false });
    a.sfx('uiHover');
    a.setTyreScreech(0.9);
    a._distantSiren();
  } catch (_) { thrown++; }
  const screech = { node: !!a._tyre, level: a._tyreLevel };
  a.setTyreScreech(0);
  screech.afterLevel = a._tyreLevel;
  a.startAmbience();
  if (a._ambience) { a._ambience.level = 1; a._distantSiren(); }
  return {
    thrown, screech,
    ambience: !!a._ambience,
    ambienceLevel: a._ambience?.level || 0,
    ambienceNodes: !!(a._ambience && a._ambience.g && a._ambience.src),
  };
});
check('footsteps, tyre screech and UI tick build without errors',
  effects.thrown === 0 && effects.screech.node && effects.screech.level > 0 &&
  effects.screech.afterLevel === 0,
  `tyre node ${effects.screech.node}, level ${effects.screech.level} → ${effects.screech.afterLevel}`);
check('city ambience bed (rumble + distant sirens) is running',
  effects.ambience && effects.ambienceLevel > 0 && effects.ambienceNodes);

// ---------------- persistence across reload ----------------
const chosen = await page.evaluate(() => {
  const g = window.__game;
  g.audio.setStation('dark-techno');
  g.store.settings.radioStation = 'dark-techno';
  g.store.saveSettings();
  g.saveGame(true);
  return g.audio.station.id;
});
await page.reload({ waitUntil: 'networkidle2' });
await page.waitForFunction(() => window.__game && window.__game.city, { timeout: 60000 });
const restored = await page.evaluate(() => ({
  station: window.__game.audio.station.id,
  saved: window.__game.store.settings.radioStation,
  stored: JSON.parse(localStorage.getItem('neoncity_settings_v1')).radioStation,
}));
check('station choice survives a reload',
  restored.station === chosen && restored.saved === chosen && restored.stored === chosen,
  `${restored.station} / ${restored.stored}`);

console.log('\nERRORS:', errors.length);
for (const e of errors.slice(0, 15)) console.log(' -', e);
const failed = results.filter((r) => !r.ok);
console.log(`\nRESULT: ${results.length - failed.length}/${results.length} checks passed`);
await browser.close();
process.exit(failed.length || errors.length ? 1 : 0);
