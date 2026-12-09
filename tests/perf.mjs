import puppeteer from 'puppeteer-core';
const q = process.argv[2] || 'medium';
const browser = await puppeteer.launch({executablePath:'/usr/bin/chromium',headless:'new',protocolTimeout:600000,args:['--no-sandbox','--disable-dev-shm-usage','--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
const page = await browser.newPage();
await page.setViewport({width:1280,height:720});
await page.goto('http://127.0.0.1:12000/', {waitUntil:'networkidle2'});
await page.evaluate((q)=>localStorage.setItem('neoncity_settings_v1', JSON.stringify({quality:q,shadows:q!=='low',volume:0,sensitivity:100,invertY:false,showFps:true})), q);
await page.reload({waitUntil:'networkidle2'});
await page.waitForFunction(()=>window.__game && window.__game.city);
await page.evaluate(()=>document.getElementById('btn-new').click());
await new Promise(r=>setTimeout(r,800));
console.log(await page.evaluate(()=>{
  const g=window.__game; while(g.dialogOpen) g.advanceDialog();
  const info=g.renderer.info.render;
  const t0=performance.now();
  for(let i=0;i<120;i++){ g.update(1/60); g.render(1/60); }
  const dt=(performance.now()-t0)/120;
  return {quality:g.settings?.quality, calls:info.calls, tris:info.triangles, ms:+dt.toFixed(2), fps:+(1000/dt).toFixed(1), programs:g.renderer.info.programs?.length};
}));
await browser.close();
