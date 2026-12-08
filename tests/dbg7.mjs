import puppeteer from 'puppeteer-core';
const browser = await puppeteer.launch({executablePath:'/usr/bin/chromium',headless:'new',args:['--no-sandbox','--disable-dev-shm-usage','--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
const page = await browser.newPage();
await page.setViewport({width:800,height:600});
page.on('pageerror', e=>console.log('PAGEERROR', e.message));
page.on('console', m=>{ if(m.type()==='error') console.log('CONSOLE', m.text()); });
await page.goto('http://127.0.0.1:12000/', {waitUntil:'networkidle2'});
await page.evaluate(()=>localStorage.setItem('neoncity_settings_v1', JSON.stringify({quality:'low',shadows:false,volume:0,sensitivity:100,invertY:false,showFps:true})));
await page.reload({waitUntil:'networkidle2'});
await page.waitForFunction(()=>window.__game && window.__game.city);
await page.evaluate(()=>{const g=window.__game; window.step=(n,dt=1/60)=>{g.paused=true;for(let i=0;i<n;i++){g.update(dt);g.render(dt);}}; document.getElementById('btn-new').click();});
await new Promise(r=>setTimeout(r,300));
console.log(await page.evaluate(()=>{
  const g=window.__game;
  while(g.dialogOpen) g.advanceDialog();
  g.setWanted(3);
  step(600);
  const pol = g.npcs.police.map(v=>({d:+Math.hypot(v.pos.x-g.player.pos.x,v.pos.z-g.player.pos.z).toFixed(1), speed:+v.speed.toFixed(1)}));
  const hud = document.getElementById('wanted-stars')?.textContent;
  return {police:pol.length, nearest:pol.map(p=>p.d).sort((a,b)=>a-b).slice(0,3), speeds:pol.map(p=>p.speed), wanted:g.state.wanted, hud};
}));
// busted: teleport a police car onto the player
console.log(await page.evaluate(()=>{
  const g=window.__game;
  const v=g.npcs.police[0];
  if(v){ v.pos.set(g.player.pos.x+2, 0, g.player.pos.z); step(30); }
  return {gameOver: !document.getElementById('screen-gameover').classList.contains('hidden'), title: document.getElementById('gameover-title')?.textContent, wanted:g.state.wanted, paused:g.paused};
}));
// weather cycle
console.log(await page.evaluate(()=>{
  const g=window.__game;
  const out=[];
  for(const w of ['clear','rain','fog','storm']){ g.env.setWeather(w); step(10); out.push([w, g.env.weather, +g.env.rainIntensity.toFixed(2)]); }
  return out;
}));
await browser.close();
