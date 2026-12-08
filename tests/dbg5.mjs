import puppeteer from 'puppeteer-core';
const browser = await puppeteer.launch({executablePath:'/usr/bin/chromium',headless:'new',args:['--no-sandbox','--disable-dev-shm-usage','--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
const page = await browser.newPage();
await page.setViewport({width:800,height:600});
page.on('pageerror', e=>console.log('PAGEERROR', e.message));
await page.goto('http://127.0.0.1:12000/', {waitUntil:'networkidle2'});
await page.evaluate(()=>localStorage.setItem('neoncity_settings_v1', JSON.stringify({quality:'low',shadows:false,volume:0,sensitivity:100,invertY:false,showFps:true})));
await page.reload({waitUntil:'networkidle2'});
await page.waitForFunction(()=>window.__game && window.__game.city);
await page.evaluate(()=>{const g=window.__game; window.step=(n,dt=1/60)=>{g.paused=true;for(let i=0;i<n;i++){g.update(dt);g.render(dt);}}; document.getElementById('btn-new').click();});
await new Promise(r=>setTimeout(r,400));
console.log(await page.evaluate(async ()=>{
  const g=window.__game;
  const THREE=await import('three');
  while(g.dialogOpen) g.advanceDialog();
  step(30);
  const ped=g.npcs.peds[0];
  ped.pos.set(g.player.pos.x+Math.sin(g.camYaw+Math.PI)*6,0,g.player.pos.z+Math.cos(g.camYaw+Math.PI)*6);
  step(1);
  const dir=new THREE.Vector3(); g.camera.getWorldDirection(dir);
  const rc=new THREE.Raycaster(); rc.setFromCamera(new THREE.Vector2(0,0), g.camera);
  const targets=[];
  for(const p of g.npcs.peds) if(!p.dead) targets.push(p.group);
  for(const v of [...g.vehicles,...g.npcs.traffic,...g.npcs.police]) targets.push(v.group);
  const hits=rc.intersectObjects(targets,true);
  return {cam:g.camera.position.toArray().map(n=>+n.toFixed(1)), dir:dir.toArray().map(n=>+n.toFixed(2)), ped:{x:+ped.pos.x.toFixed(1),z:+ped.pos.z.toFixed(1),dead:ped.dead}, hits:hits.length,
    hitInfo: hits.slice(0,3).map(h=>({d:+h.distance.toFixed(1), obj:h.object.type, hasPed:!!h.object.parent?.userData?.ped, hasVeh:!!h.object.parent?.userData?.vehicle})),
    nTargets:targets.length, inV:!!g.player.inVehicle, dialog:g.dialogOpen, player:{x:g.player.pos.x,z:g.player.pos.z}};
}));
await browser.close();
