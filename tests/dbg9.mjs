import puppeteer from 'puppeteer-core';
const browser = await puppeteer.launch({executablePath:'/usr/bin/chromium',headless:'new',args:['--no-sandbox','--disable-dev-shm-usage','--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
const page = await browser.newPage();
await page.setViewport({width:640,height:480});
page.on('pageerror', e=>console.log('PAGEERROR', e.message));
await page.goto('http://127.0.0.1:12000/', {waitUntil:'networkidle2'});
await page.evaluate(()=>localStorage.setItem('neoncity_settings_v1', JSON.stringify({quality:'low',shadows:false,volume:0,sensitivity:100,invertY:false,showFps:true})));
await page.reload({waitUntil:'networkidle2'});
await page.waitForFunction(()=>window.__game && window.__game.city);
await page.evaluate(()=>{const g=window.__game; window.step=(n,dt=1/60)=>{g.paused=true;for(let i=0;i<n;i++){g.update(dt);g.render(dt);}}; document.getElementById('btn-new').click();});
await new Promise(r=>setTimeout(r,300));
console.log(await page.evaluate(()=>{
  const g=window.__game; while(g.dialogOpen) g.advanceDialog();
  g.player.teleport(0,0,0); g.setWanted(2); step(60);
  const v=g.npcs.police[0]; const out=[];
  for(let s=0;s<10;s++){
    step(120);
    const a=v.ai||{};
    out.push({t:(s+1)*2, pos:[+v.pos.x.toFixed(0),+v.pos.z.toFixed(0)], spd:+v.speed.toFixed(1), next: a.next?[+a.next.x.toFixed(0),+a.next.z.toFixed(0)]:null, path:a.path?.length, stuck:+(a.stuck||0).toFixed(1), yaw:+v.yaw.toFixed(2), d:+Math.hypot(v.pos.x,v.pos.z).toFixed(0)});
  }
  return out;
}));
await browser.close();
