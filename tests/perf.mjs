// Rendering benchmark: draw calls, triangles and frame time per quality preset.
// Usage: python3 -m http.server 12000 & node tests/perf.mjs
//
// The headless browser renders through SwiftShader (CPU rasterisation), so the
// syncMs column is a relative fill-rate indicator, not a GPU frame time.
import puppeteer from 'puppeteer-core';

const URL = process.env.URL || 'http://127.0.0.1:12000/';
const WIDTH = 1024, HEIGHT = 768;
const YAWS = [Math.PI, Math.PI / 2, 0, -Math.PI / 2];

const browser = await puppeteer.launch({
  executablePath: '/usr/bin/chromium',
  headless: 'new',
  args: ['--no-sandbox', '--disable-setuid-sandbox', '--disable-dev-shm-usage',
    '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader',
    `--window-size=${WIDTH},${HEIGHT}`],
});
const page = await browser.newPage();
await page.setViewport({ width: WIDTH, height: HEIGHT });
page.on('pageerror', (e) => console.log('PAGEERROR', e.message));
// Deterministic world so runs at different quality settings are comparable.
await page.evaluateOnNewDocument(() => {
  let seed = 1234567;
  Math.random = () => { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; };
});

const results = {};

for (const quality of ['low', 'medium', 'high']) {
  await page.goto(URL, { waitUntil: 'networkidle2', timeout: 60000 });
  await page.evaluate((q) => localStorage.setItem('neoncity_settings_v1', JSON.stringify({
    quality: q, shadows: q !== 'low', volume: 0, sensitivity: 100, invertY: false, showFps: true,
  })), quality);
  await page.reload({ waitUntil: 'networkidle2' });
  await page.waitForFunction(() => window.__game && window.__game.city, { timeout: 60000 });
  await page.evaluate(() => document.getElementById('btn-new').click());
  await new Promise((r) => setTimeout(r, 300));
  await page.evaluate(() => {
    const g = window.__game;
    g.paused = true;
    while (g.dialogOpen) g.advanceDialog();
    g.env.setWeather('clear');
    g.env.weatherTimer = 1e9;
    g.npcs.maxPeds = g.npcs.peds.length;
    g.npcs.maxTraffic = g.npcs.traffic.length;
    g.npcs.pedSpawnTimer = 1e9;
    g.npcs.trafficTimer = 1e9;
    window.bench = (frames, sync) => {
      const median = (a) => { const s = [...a].sort((x, y) => x - y); return s[Math.floor(s.length / 2)]; };
      const gl = g.renderer.getContext();
      const times = [];
      let calls = 0, tris = 0;
      for (let i = 0; i < frames; i++) {
        const t0 = performance.now();
        g.update(1 / 60);
        g.render(1 / 60);
        if (sync) { const px = new Uint8Array(4); gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, px); }
        times.push(performance.now() - t0);
        calls += g.renderer.info.render.calls;
        tris += g.renderer.info.render.triangles;
      }
      return { calls: calls / frames, triangles: tris / frames, frameMs: median(times) };
    };
    window.setScene = (hour, yaw) => {
      g.hour = hour;
      g.camYaw = yaw;
      g.player.teleport(75, 140, 0);
      for (let i = 0; i < 15; i++) g.update(1 / 60);
    };
  });

  const scenes = {};
  for (const [name, hour] of [['day', 13], ['night', 21.5]]) {
    const calls = [], tris = [];
    for (const yaw of YAWS) {
      await page.evaluate(([h, y]) => window.setScene(h, y), [hour, yaw]);
      const r = await page.evaluate(() => window.bench(20, false));
      calls.push(r.calls); tris.push(r.triangles);
    }
    await page.evaluate(([h, y]) => window.setScene(h, y), [hour, YAWS[0]]);
    const sync = await page.evaluate(() => window.bench(8, true));
    scenes[name] = {
      calls: +(calls.reduce((a, b) => a + b, 0) / calls.length).toFixed(1),
      triangles: Math.round(tris.reduce((a, b) => a + b, 0) / tris.length),
      frameMs: +sync.frameMs.toFixed(1),
    };
  }
  // police pursuit scene
  await page.evaluate(() => {
    const g = window.__game;
    g.setWanted(0); g.npcs.clearWanted();
    g.hour = 21.5; g.camYaw = Math.PI; g.player.teleport(75, 140, 0);
    g.setWanted(3);
    for (let i = 0; i < 300; i++) g.update(1 / 60);
  });
  const wanted = await page.evaluate(() => window.bench(30, false));
  const sync = await page.evaluate(() => window.bench(8, true));
  scenes['night-wanted'] = { calls: +wanted.calls.toFixed(1), triangles: Math.round(wanted.triangles), frameMs: +sync.frameMs.toFixed(1) };
  results[quality] = scenes;
  console.log(quality, JSON.stringify(scenes));
}

console.log('\nPERF_JSON ' + JSON.stringify(results));
await browser.close();
