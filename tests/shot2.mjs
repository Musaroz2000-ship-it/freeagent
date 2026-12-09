import puppeteer from 'puppeteer-core';
const browser = await puppeteer.launch({executablePath:'/usr/bin/chromium',headless:'new',protocolTimeout:600000,args:['--no-sandbox','--disable-dev-shm-usage','--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
const page = await browser.newPage();
await page.setViewport({width:1280,height:720});
page.on('pageerror', e=>console.log('PAGEERROR', e.message));
await page.goto('http://127.0.0.1:12000/', {waitUntil:'networkidle2'});
await page.evaluate(()=>localStorage.setItem('neoncity_settings_v1', JSON.stringify({quality:'high',shadows:true,volume:0,sensitivity:100,invertY:false,showFps:true})));
await page.reload({waitUntil:'networkidle2'});
await page.waitForFunction(()=>window.__game && window.__game.city);
await page.evaluate(()=>{const g=window.__game; window.step=(n,dt=1/60)=>{g.paused=true;for(let i=0;i<n;i++){g.update(dt);g.render(dt);}}; document.getElementById('btn-new').click();});
await new Promise(r=>setTimeout(r,400));
const shots = [
  ['rain-plaza', () => { const g=window.__game; while(g.dialogOpen) g.advanceDialog(); g.hour=21.5; g.env.setWeather('rain'); g.player.teleport(75, 175); g.camYaw = Math.PI; step(240); }],
  ['spire-dusk', () => { const g=window.__game; g.hour=18.6; g.env.setWeather('clear'); g.player.teleport(60, 175); g.camYaw = Math.PI*0.95; step(120); }],
  ['street-night', () => { const g=window.__game; g.hour=23; g.player.teleport(100, 250); g.camYaw = Math.PI*0.5; step(120); }],
];
for (const [name, fn] of shots) {
  await page.evaluate(fn);
  await page.screenshot({path:`tests/shot-${name}.png`});
  console.log('shot', name);
}
await browser.close();
