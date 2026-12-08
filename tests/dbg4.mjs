import puppeteer from 'puppeteer-core';
const browser = await puppeteer.launch({executablePath:'/usr/bin/chromium',headless:'new',args:['--no-sandbox','--disable-dev-shm-usage','--use-gl=angle','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
const page = await browser.newPage();
await page.setViewport({width:800,height:600});
page.on('pageerror', e=>console.log('PAGEERROR', e.message));
await page.goto('http://127.0.0.1:12000/', {waitUntil:'networkidle2'});
await page.evaluate(()=>localStorage.setItem('neoncity_settings_v1', JSON.stringify({quality:'low',shadows:false,volume:0,sensitivity:100,invertY:false,showFps:true})));
await page.reload({waitUntil:'networkidle2'});
await page.waitForFunction(()=>window.__game && window.__game.city);
await page.evaluate(()=>{const g=window.__game; window.step=(n,dt=1/60)=>{g.paused=true;for(let i=0;i<n;i++)g.update(dt);}; document.getElementById('btn-new').click();});
await new Promise(r=>setTimeout(r,500));
console.log(await page.evaluate(async ()=>{
  const g=window.__game;
  const THREE = await import('three');
  step(120);
  const ped=g.npcs.peds[0];
  ped.pos.set(g.player.pos.x+Math.sin(g.camYaw+Math.PI)*6,0,g.player.pos.z+Math.cos(g.camYaw+Math.PI)*6);
  step(1);
  g.scene.updateMatrixWorld(true);
  const dir=new THREE.Vector3(); g.camera.getWorldDirection(dir);
  const rc=new THREE.Raycaster();
  rc.setFromCamera(new THREE.Vector2(0,0), g.camera);
  const hits=rc.intersectObjects([ped.group], true);
  const rc2=new THREE.Raycaster();
  rc2.set(new THREE.Vector3(g.player.pos.x,1.25,g.player.pos.z), dir);
  const hits2=rc2.intersectObjects([ped.group], true);
  return {pedPos:{x:ped.pos.x,z:ped.pos.z}, dead:ped.dead, cam:{x:g.camera.position.x,y:g.camera.position.y,z:g.camera.position.z}, dir:{x:dir.x,y:dir.y,z:dir.z},
    player:{x:g.player.pos.x,z:g.player.pos.z}, hits:hits.length, hits2:hits2.length, wanted:g.state.wanted, nPeds:g.npcs.peds.length,
    pedWorld:{x:ped.group.position.x,z:ped.group.position.z}};
}));
await browser.close();
