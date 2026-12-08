import puppeteer from 'puppeteer-core';
const browser = await puppeteer.launch({executablePath:'/usr/bin/chromium',headless:'new',args:['--no-sandbox','--disable-dev-shm-usage','--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
const page = await browser.newPage();
page.on('pageerror', e=>console.log('PAGEERROR', e.message));
page.on('console', m=>{ if(m.type()==='error') console.log('CONSOLE', m.text()); });
await page.goto('http://127.0.0.1:12000/', {waitUntil:'networkidle2'});
await page.waitForFunction(()=>window.__game && window.__game.city);
await page.evaluate(()=>document.getElementById('btn-new').click());
await new Promise(r=>setTimeout(r,1200));
console.log(await page.evaluate(()=>{
  const g=window.__game;
  return {running:g.running,paused:g.paused,inGame:g.inGame,dialog:g.dialogOpen,vis:document.visibilityState,
    clockDelta:g.clock.getDelta(), calls:g.renderer.info.render.calls, frame:g.renderer.info.render.frame,
    stateMoney:g.state?.money, hp:g.player.health, htmlMenuHidden:document.getElementById('screen-menu').classList.contains('hidden')};
}));
console.log('raf test:', await page.evaluate(()=>new Promise(res=>{let n=0;const t0=performance.now();function f(){n++; if(performance.now()-t0<1000) requestAnimationFrame(f); else res(n);} requestAnimationFrame(f);})));
console.log('after1s:', await page.evaluate(()=>{const g=window.__game;return {frame:g.renderer.info.render.frame,fps:g.fpsValue,peds:g.npcs.peds.length};}));
await browser.close();
