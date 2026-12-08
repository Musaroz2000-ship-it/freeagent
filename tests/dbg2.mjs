import puppeteer from 'puppeteer-core';
const browser = await puppeteer.launch({executablePath:'/usr/bin/chromium',headless:'new',args:['--no-sandbox','--disable-dev-shm-usage','--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
const page = await browser.newPage();
page.on('pageerror', e=>console.log('PAGEERROR', e.message));
await page.goto('http://127.0.0.1:12000/', {waitUntil:'networkidle2'});
await page.waitForFunction(()=>window.__game && window.__game.city);
await page.evaluate(()=>document.getElementById('btn-new').click());
await new Promise(r=>setTimeout(r,1000));
console.log('before:', await page.evaluate(()=>{const g=window.__game;return {paused:g.paused,pos:{x:g.player.pos.x,z:g.player.pos.z},vel:{x:g.player.vel.x,z:g.player.vel.z},inV:!!g.player.inVehicle,camYaw:g.camYaw};}));
await page.evaluate(()=>{window.__game.input.keys.add('KeyW');});
for (let i=0;i<5;i++){
  await new Promise(r=>setTimeout(r,500));
  console.log(i, await page.evaluate(()=>{const g=window.__game;return {paused:g.paused,keys:[...g.input.keys],pos:{x:+g.player.pos.x.toFixed(2),z:+g.player.pos.z.toFixed(2)},vel:{x:+g.player.vel.x.toFixed(2),z:+g.player.vel.z.toFixed(2)},axis:g.input.moveAxis(),inV:!!g.player.inVehicle};}));
}
await browser.close();
