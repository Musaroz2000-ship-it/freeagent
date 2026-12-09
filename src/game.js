import * as THREE from 'three';
import { City, districtAt } from './world/city.js';
import { Environment } from './world/env.js';
import { Player } from './entities/player.js';
import { Vehicle, VEHICLE_TYPES, spawnVehicle } from './entities/vehicle.js';
import { NPCManager } from './entities/npc.js';
import { MissionSystem } from './systems/missions.js';
import { HUD } from './ui/hud.js';
import { Menus } from './ui/menus.js';
import { Input } from './core/input.js';
import { AudioSystem } from './core/audio.js';
import { xpForLevel } from './core/state.js';
import { PRICES, FEES } from './core/economy.js';

const $ = (id) => document.getElementById(id);

export class Game {
  constructor(canvas, store) {
    this.canvas = canvas;
    this.store = store;
    this.state = null;
    this.running = false;
    this.paused = true;
    this.inGame = false;
    this.dialogOpen = false;
    this.dialogQueue = [];
    this.dialogDone = null;
    this.clock = new THREE.Clock();
    this.camYaw = Math.PI;
    this.camPitch = 0.22;
    this.camDist = 6.2;
    this.mouseIdle = 0;
    this.shake = 0;
    this.vehicles = [];
    this.policeSpawnTimer = 0;
    this.wantedTimer = 0;
    this.autosave = 0;
    this.attackCooldown = 0;
    this.fpsAccum = 0;
    this.fpsFrames = 0;
    this.fpsValue = 0;
    this.lastDistrict = '';
    this.nightFactor = 0;
    this.hour = 17.5;
    this.purchaseCounter = 0;
    this.bustedCooldown = 0;
    this.wastedCooldown = 0;
  }

  async init(progress = () => {}) {
    const renderer = new THREE.WebGLRenderer({ canvas: this.canvas, antialias: true, powerPreference: 'high-performance' });
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    renderer.setSize(innerWidth, innerHeight);
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.18;
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer = renderer;

    const scene = new THREE.Scene();
    this.scene = scene;
    this.camera = new THREE.PerspectiveCamera(62, innerWidth / innerHeight, 0.1, 2600);
    this.camera.position.set(0, 8, 20);

    this.audio = new AudioSystem(this.store.settings.volume / 100);
    this.input = new Input(this.canvas);
    this.input.onPause = () => {
      if (!this.inGame || this.dialogOpen) return;
      if (this.paused) this.resume(); else this.pause();
    };
    this.input.sensitivity = this.store.settings.sensitivity / 100;
    this.input.invertY = this.store.settings.invertY;

    progress(0.1, 'Zoning districts…');
    await new Promise((r) => setTimeout(r, 20));
    this.city = new City(scene, this.store.settings.quality);

    progress(0.45, 'Raising skyline…');
    await new Promise((r) => setTimeout(r, 20));
    this.env = new Environment(scene, this.store.settings.quality);

    progress(0.62, 'Spawning citizens…');
    await new Promise((r) => setTimeout(r, 20));
    this.player = new Player(scene, this.city);
    this.npcs = new NPCManager(scene, this.city, this);
    this.missions = new MissionSystem(this);
    this.hud = new HUD(this);
    this.menus = new Menus(this);

    this.applySettings();
    this._bindWindow();
    progress(0.9, 'Tuning the neon…');
    await new Promise((r) => setTimeout(r, 20));

    addEventListener('resize', () => this.resize());
    this.resize();

    progress(1, 'Ready');
    this.menus.openMainMenu();
    this._renderIdle();
    return this;
  }

  _renderIdle() {
    this.clock.getDelta();
    const loop = () => {
      if (!this.inGame) {
        this.camera.position.set(Math.sin(performance.now() * 0.0001) * 60, 26, 70);
        this.camera.lookAt(0, 10, 0);
        this.city.update(0.016, 0.4, 0);
        this.renderer.render(this.scene, this.camera);
        requestAnimationFrame(loop);
      }
    };
    loop();
  }

  _bindWindow() {
    this.canvas.addEventListener('click', () => {
      if (this.inGame && !this.paused && !this.dialogOpen) this.input.requestLock();
      this.audio.init();
      this.audio.resume();
    });
    // Address-bar / orientation changes do not always fire window resize on
    // mobile browsers, so listen to both viewport sources.
    const onViewportChange = () => {
      clearTimeout(this._resizeTimer);
      this._resizeTimer = setTimeout(() => this.resize(), 60);
    };
    addEventListener('orientationchange', onViewportChange);
    window.visualViewport?.addEventListener('resize', onViewportChange);
    addEventListener('keydown', (e) => {
      if (e.code === 'Escape') {
        if (this.inGame) {
          if (this.dialogOpen) return;
          if (this.menus.current === 'screen-tutorial') { this.menus.closeTutorial(); return; }
          if (this.menus.current === 'screen-settings') { this.menus.show(this.menus.settingsReturn === 'pause' ? 'screen-pause' : 'screen-menu'); return; }
          if (this.menus.current === 'screen-map') { this.menus.closeMap(); this.resume(); return; }
          if (this.menus.current === 'screen-inventory') { this.menus.hide('screen-inventory'); this.resume(); return; }
          if (this.paused) this.resume(); else this.pause();
        }
      }
      if (!this.inGame) return;
      // pause() opens the pause screen, so the overlay must be shown after it
      if (e.code === 'KeyM' && !this.paused) { this.pause(); this.menus.openMap(); }
      if (e.code === 'KeyI' && !this.paused) { this.pause(); this.menus.openInventory(); }
      if (e.code === 'Digit1') this.selectWeapon('fists');
      if (e.code === 'Digit2') this.selectWeapon('pistol');
      if (e.code === 'Digit3') this.selectWeapon('smg');
      if (e.code === 'KeyH') this.useMedkit();
    });
    this.canvas.addEventListener('mousedown', () => this.audio.init());
    addEventListener('touchstart', () => this.audio.init(), { passive: true });
  }

  resize() {
    const w = Math.max(1, innerWidth), h = Math.max(1, innerHeight);
    this.renderer.setSize(w, h);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    const touchUI = !!this.input.isTouch;
    document.body.classList.toggle('touch-ui', touchUI);
    $('mobile-controls').classList.toggle('hidden', !touchUI || !this.inGame);
  }

  // ---------- lifecycle ----------
  newGame() {
    this.state = this.store.newGame();
    this.state.position = { x: 75, y: 0, z: 140 };
    this.state.timeOfDay = 17.5;
    this.startGame(true);
  }

  continueGame() {
    const st = this.store.load();
    if (!st) { this.newGame(); return; }
    this.state = st;
    this.startGame(false);
  }

  startGame(isNew) {
    this.menus.hideAll();
    this.inGame = true;
    this.paused = false;
    this.hud.show();
    this.resize();
    this.player.teleport(this.state.position.x, this.state.position.z, 0);
    this.player.health = this.state.health;
    this.player.armor = this.state.armor;
    this.player.setClothes(this.state.clothes);
    this.selectWeapon(this.state.weapon, true);
    this.hour = this.state.timeOfDay ?? 17.5;
    this.npcs.reset();
    this.vehicles = [];
    this.missions = new MissionSystem(this);
    if (isNew) {
      this.state.missionStage = 0;
      this.state.courierJob = null;
      this.missions.start();
    } else {
      this.missions.loadSaveState({ stage: this.state.missionStage, started: true });
      this.missions.restoreCourier(this.state.courierJob);
    }
    this.npcs.populate(this.player);
    this.setWanted(this.state.wanted || 0);
    this.hud.setMoney(this.state.money);
    this.hud.setHealth(this.player.health, this.player.armor);
    this.hud.setMedkits(this.state.inventory.medkit || 0);
    this.hud.banner('NEON CITY', isNew ? 'Welcome to the city of neon and bad decisions' : 'Welcome back');
    this.audio.init();
    this.audio.resume();
    this.clock.getDelta();
    this.running = true;
    this._loop();
    if (isNew && !this.store.hasSeenTutorial()) {
      this.tutorialOpen = true;
      this.paused = true;
      this.input.releaseLock();
      this.menus.openTutorial('game');
    }
    if (isNew) this.saveGame();
  }

  pause() {
    if (!this.inGame || this.paused) return;
    this.paused = true;
    this.input.releaseLock();
    this.input.resetTouch();
    this.menus.openPause();
  }

  resume() {
    if (!this.inGame) return;
    this.menus.hideAll();
    this.paused = false;
    this.tutorialOpen = false;
    this.clock.getDelta();
    this.input.requestLock();
  }

  quitToMenu() {
    this.saveGame();
    this.inGame = false;
    this.paused = true;
    this.running = false;
    this.hud.show(false);
    this.hud.mapOpen = false;
    $('mobile-controls').classList.add('hidden');
    this.input.releaseLock();
    this.input.resetTouch();
    this.audio.stopMusic();
    this.menus.openMainMenu();
    this._renderIdle();
  }

  // ---------- main loop ----------
  _loop() {
    if (!this.running) return;
    requestAnimationFrame(() => this._loop());
    const dt = Math.min(0.05, this.clock.getDelta());
    if (!this.paused && !this.dialogOpen) this.update(dt);
    else if (this.dialogOpen) this.updateDialog(dt);
    this.render(dt);
  }

  update(dt) {
    const st = this.state;
    this.bustedCooldown = Math.max(0, (this.bustedCooldown || 0) - dt);
    this.wastedCooldown = Math.max(0, (this.wastedCooldown || 0) - dt);
    st.playtime += dt;
    this.hour = (this.hour + dt * (24 / (12 * 60))) % 24;
    st.timeOfDay = this.hour;

    const look = this.input.consumeLook();
    if (look.dx || look.dy) this.mouseIdle = 0;
    this.mouseIdle += dt;
    this.camYaw -= look.dx;
    this.camPitch = THREE.MathUtils.clamp(this.camPitch - look.dy, -0.15, 1.1);

    const night = this.env.update(dt, this.hour, this.camera, this.player.pos);
    this.nightFactor = night.nightFactor;
    this.city.update(dt, this.nightFactor, this.env.rainIntensity);
    this.audio.setRain(this.env.weather === 'clear' ? 0 : this.env.rainIntensity);
    this.audio.setSiren(this.state.wanted > 0 ? Math.min(3, this.state.wanted) : 0);

    if (this.player.inVehicle) {
      const v = this.player.inVehicle;
      const axis = this.input.moveAxis();
      const throttle = axis.y;
      const steer = axis.x;
      const brake = this.input.down('Space') ? 1 : 0;
      v.update(dt, { throttle, steer, brake }, this);
      v.setHeadlights(this.nightFactor > 0.35);
      v._updateSiren(dt);
      this.player.pos.copy(v.pos);
      this.player.yaw = v.yaw;
      if (this.mouseIdle > 1.2) {
        let target = v.yaw + Math.PI;
        let d = target - this.camYaw;
        while (d > Math.PI) d -= Math.PI * 2;
        while (d < -Math.PI) d += Math.PI * 2;
        this.camYaw += d * Math.min(1, dt * 3);
      }
      this.audio.updateEngine(true, Math.min(1, Math.abs(v.speed) / v.spec.maxSpeed));
      this.hud.setSpeed(Math.abs(v.speed) * 3.6, v.speed < -0.5 ? 'R' : 'D');
      this.hud.setAiming(false);
      const shop = this.city.shopAt(v.pos.x, v.pos.z);
      const interact = this.input.interactPressed();
      if (shop) {
        this.hud.setPrompt(`<kbd>E</kbd> ${shop.name} — ${shop.desc}`);
        if (interact) { this.openShop(shop); return; }
      } else {
        this.hud.setPrompt(this.input.isTouch ? 'Exit vehicle' : '<kbd>F</kbd> Exit vehicle');
      }
      if (this.input.enterExitPressed() || (this.input.isTouch && interact && !shop)) this.exitVehicle();
      if (v.health <= 0) this.onVehicleDestroyed(v);
    } else {
      this.player.update(dt, this.input, this.camYaw, this);
      this.audio.updateEngine(false, 0);
      this.hud.setSpeed(null);
      this.hud.setAiming(this.player.aiming && (this.player.weapon === 'pistol' || this.player.weapon === 'smg'));
      this._interactions();
      const touchEnter = this.input.isTouch && this.input.interactPressed();
      if (this.input.enterExitPressed() || touchEnter) this.tryEnterVehicle();
    }

    if (this.input.weaponPressed()) this.cycleWeapon();
    if (this.input.medkitPressed()) this.useMedkit();

    this.npcs.update(dt, this.player, this);
    this.missions.update(dt);
    this._updateWanted(dt);
    this._combat(dt);

    // district + clock
    const d = districtAt(this.player.pos.x, this.player.pos.z);
    if (d !== this.lastDistrict) { this.lastDistrict = d; this.hud.setDistrict(d); }
    this.hud.setClock(this.hour, this.env.weather);
    this.hud.setHealth(this.player.health, this.player.armor);
    this.hud.setMoney(this.state.money);
    this.hud.update(dt, this);

    // autosave
    this.autosave += dt;
    if (this.autosave > 60) { this.autosave = 0; this.saveGame(true); }

    if (this.player.health <= 0 && !this.player.dead) this.player.dead = true;
    if (this.player.dead) this.onWasted();

    // fps
    this.fpsAccum += dt; this.fpsFrames++;
    if (this.fpsAccum > 0.5) {
      this.fpsValue = Math.round(this.fpsFrames / this.fpsAccum);
      this.fpsAccum = 0; this.fpsFrames = 0;
      this.hud.setFps(this.fpsValue);
    }
    this.input.endFrame();
  }

  updateDialog(dt) {
    if (this.input.pressed('Space') || this.input.pressed('Enter') || this.input.touch.attackPressed) {
      this.advanceDialog();
    }
    this.input.endFrame();
    this.hud.update(dt, this);
    this.city.update(dt, this.nightFactor, this.env.rainIntensity);
    this.env.update(dt, this.hour, this.camera, this.player.pos);
  }

  render(dt) {
    const target = new THREE.Vector3(this.player.pos.x, this.player.pos.y + 1.55, this.player.pos.z);
    let dist = this.camDist;
    if (this.player.inVehicle) dist = 9.5;
    if (this.player.aiming && !this.player.inVehicle) dist = 3.6;
    const pitch = this.camPitch;
    const desired = new THREE.Vector3(
      target.x + Math.sin(this.camYaw) * Math.cos(pitch) * dist,
      target.y + Math.sin(pitch) * dist + 0.6,
      target.z + Math.cos(this.camYaw) * Math.cos(pitch) * dist
    );
    // camera building avoidance
    let safe = desired.clone();
    for (let s = 0; s < 6; s++) {
      let blocked = false;
      for (const c of this.city.nearbyColliders(safe.x, safe.z, 2)) {
        if (safe.x > c.minX - 0.4 && safe.x < c.maxX + 0.4 && safe.z > c.minZ - 0.4 && safe.z < c.maxZ + 0.4 && safe.y < c.height + 1) {
          blocked = true; break;
        }
      }
      if (!blocked) break;
      safe.lerpVectors(desired, target, (s + 1) / 6);
    }
    safe.y = Math.max(0.9, safe.y);
    if (this.shake > 0) {
      this.shake = Math.max(0, this.shake - dt * 2.5);
      safe.x += (Math.random() - 0.5) * this.shake;
      safe.y += (Math.random() - 0.5) * this.shake;
      safe.z += (Math.random() - 0.5) * this.shake;
    }
    this.camera.position.lerp(safe, 1 - Math.pow(0.001, dt));
    this.camera.lookAt(target);
    this.renderer.render(this.scene, this.camera);
  }

  get wanted() { return this.state?.wanted || 0; }

  // ---------- interactions ----------
  _interactions() {
    const p = this.player;
    let prompt = null;
    const shop = this.city.shopAt(p.pos.x, p.pos.z);
    if (shop) {
      prompt = `<kbd>E</kbd> ${shop.name} — ${shop.desc}`;
      if (this.input.interactPressed()) { this.openShop(shop); return; }
    }
    const taxi = this._nearestVehicle(5, 'taxi');
    if (!prompt && taxi && this.missions.taxiAvailable()) {
      prompt = '<kbd>E</kbd> Taxi job — earn cash driving fares';
      if (this.input.interactPressed()) { this.missions.startTaxi(taxi); return; }
    }
    const van = this._nearestVehicle(5, 'van');
    if (!prompt && van && !van.isMissionCar && this.missions.courierAvailable()) {
      prompt = '<kbd>E</kbd> Courier job — deliver packages for cash';
      if (this.input.interactPressed()) { this.missions.startCourier(van); return; }
    }
    if (!prompt) {
      const v = this._nearestVehicle(5.5);
      if (v) {
        prompt = `<kbd>F</kbd> Enter ${VEHICLE_TYPES[v.type]?.name || v.type}`;
      }
    }
    this.hud.setPrompt(prompt);
  }

  _nearestVehicle(maxDist, type = null) {
    let best = null, bd = maxDist;
    const list = [...this.vehicles, ...this.npcs.traffic, ...this.npcs.police];
    for (const v of list) {
      if (v === this.player.inVehicle) continue;
      if (type && v.type !== type) continue;
      const d = Math.hypot(v.pos.x - this.player.pos.x, v.pos.z - this.player.pos.z);
      if (d < bd) { bd = d; best = v; }
    }
    return best;
  }

  tryEnterVehicle() {
    const v = this._nearestVehicle(5.5);
    if (!v) return;
    const idxT = this.npcs.traffic.indexOf(v);
    if (idxT >= 0) { this.npcs.traffic.splice(idxT, 1); this.addWanted(1); }
    const idxP = this.npcs.police.indexOf(v);
    if (idxP >= 0) { this.npcs.police.splice(idxP, 1); this.addWanted(1); }
    if (!this.vehicles.includes(v)) this.vehicles.push(v);
    this.player.inVehicle = v;
    v.driver = this.player;
    this.player.group.visible = false;
    this.audio.sfx('ui');
    this.hud.toast(`${VEHICLE_TYPES[v.type]?.name || 'Vehicle'} — drive carefully`, '');
  }

  exitVehicle() {
    const v = this.player.inVehicle;
    if (!v) return;
    v.driver = null;
    const side = new THREE.Vector3(Math.cos(v.yaw), 0, -Math.sin(v.yaw)).multiplyScalar(v.spec.width / 2 + 1.2);
    this.player.pos.set(v.pos.x + side.x, 0, v.pos.z + side.z);
    v.setHeadlights(false);
    this.player.inVehicle = null;
    this.player.group.visible = true;
    this.player.vel.set(0, 0, 0);
    for (const h of this.city.circleCollide(this.player.pos, 0.5)) {
      this.player.pos.x += h.nx * h.depth;
      this.player.pos.z += h.nz * h.depth;
    }
    this.audio.sfx('ui');
  }

  openShop(shop) {
    this.pause();
    this.menus.openShop(shop);
  }

  // ---------- combat ----------
  _combat(dt) {
    this.attackCooldown = Math.max(0, this.attackCooldown - dt);
    if (this.player.inVehicle || this.dialogOpen) return;
    const wantAttack = this.input.attackPressed() || (this.input.attackHeld() && this.player.weapon === 'smg');
    if (!wantAttack || this.attackCooldown > 0) return;

    if (this.player.weapon === 'fists') {
      this.attackCooldown = 0.42;
      this.player.phase += 2;
      this.audio.sfx('punch');
      const fwd = new THREE.Vector3(Math.sin(this.player.yaw), 0, Math.cos(this.player.yaw));
      let hit = false;
      for (const ped of this.npcs.peds) {
        if (ped.dead) continue;
        const dx = ped.pos.x - this.player.pos.x, dz = ped.pos.z - this.player.pos.z;
        const d = Math.hypot(dx, dz);
        if (d > 2.7) continue;
        const dot = (dx / d) * fwd.x + (dz / d) * fwd.z;
        if (dot < 0.35) continue;
        ped.kill();
        hit = true;
        this.addWanted(1);
        this.hud.toast('Assault witnessed', 'bad');
        this.audio.sfx('hurt');
        break;
      }
      if (hit) this.shake = 0.25;
      return;
    }

    // firearms
    const ammoKey = this.player.weapon;
    if ((this.state.ammo[ammoKey] || 0) <= 0) {
      this.audio.sfx('ui');
      this.hud.toast('Out of ammo', 'bad');
      this.attackCooldown = 0.5;
      return;
    }
    this.attackCooldown = this.player.weapon === 'smg' ? 0.11 : 0.34;
    this.state.ammo[ammoKey]--;
    this.audio.sfx(this.player.weapon === 'smg' ? 'smg' : 'gunshot');
    this.player.muzzle.intensity = 6;
    this.shake = 0.18;
    this.hud.setWeapon(this.player.weapon === 'smg' ? 'SMG' : 'PISTOL', this.state.ammo[ammoKey]);

    const targets = [];
    for (const ped of this.npcs.peds) if (!ped.dead) targets.push(ped.group);
    for (const v of [...this.vehicles, ...this.npcs.traffic, ...this.npcs.police]) targets.push(v.group);
    this.player.yaw = this.camYaw + Math.PI;
    const origin = new THREE.Vector3(this.player.pos.x, 1.3, this.player.pos.z);
    const dir = new THREE.Vector3(Math.sin(this.player.yaw), 0, Math.cos(this.player.yaw));
    const raycaster = new THREE.Raycaster(origin, dir, 0.2, 160);
    const hits = raycaster.intersectObjects(targets, true);
    this._tracer(origin, dir, hits.length ? hits[0].distance : 60);
    if (hits.length) {
      const hit = hits[0];
      let obj = hit.object;
      while (obj && !obj.userData.ped && !obj.userData.vehicle) obj = obj.parent;
      if (obj?.userData.ped) {
        obj.userData.ped.kill();
        this.addWanted(2);
        this.hud.toast('Shots fired — police alerted', 'bad');
        this.audio.sfx('hurt');
      } else if (obj?.userData.vehicle) {
        const v = obj.userData.vehicle;
        v.health -= 18;
        if (v.isPolice) this.addWanted(2);
        if (v.health <= 0) this.onVehicleDestroyed(v);
      }
    }
    for (const ped of this.npcs.peds) {
      if (!ped.dead && Math.hypot(ped.pos.x - this.player.pos.x, ped.pos.z - this.player.pos.z) < 40) ped.state = 'flee';
    }
    this.hud.setWeapon(this.player.weapon === 'smg' ? 'SMG' : 'PISTOL', this.state.ammo[ammoKey]);
  }

  selectWeapon(w, silent = false) {
    if (w === 'pistol' && !this.state.weapons.pistol) w = 'fists';
    if (w === 'smg' && !this.state.weapons.smg) w = 'fists';
    this.player.setWeapon(w);
    this.state.weapon = w;
    const ammo = w === 'fists' ? null : (this.state.ammo[w] || 0);
    this.hud.setWeapon(w === 'fists' ? 'FISTS' : w === 'smg' ? 'SMG' : 'PISTOL', ammo);
    if (!silent) this.audio.sfx('ui');
  }

  cycleWeapon() {
    const order = ['fists'];
    if (this.state.weapons.pistol) order.push('pistol');
    if (this.state.weapons.smg) order.push('smg');
    const next = order[(order.indexOf(this.player.weapon) + 1) % order.length] || 'fists';
    this.selectWeapon(next);
  }

  // ---------- wanted / police ----------
  addWanted(n) { this.setWanted(Math.min(5, (this.state.wanted || 0) + n)); }

  setWanted(n) {
    this.state.wanted = Math.max(0, Math.min(5, n));
    this.hud.setWanted(this.state.wanted);
    if (this.state.wanted === 0) {
      this.npcs.clearWanted();
      this.wantedTimer = 0;
      this.audio.setSiren(0);
    } else {
      this.wantedTimer = 0;
      this.policeSpawnTimer = 0.5;
    }
  }

  _updateWanted(dt) {
    if (this.state.wanted <= 0) return;
    let nearest = Infinity;
    for (const v of this.npcs.police) nearest = Math.min(nearest, Math.hypot(v.pos.x - this.player.pos.x, v.pos.z - this.player.pos.z));
    if (nearest > 70) {
      this.wantedTimer += dt;
      if (this.wantedTimer > 10) {
        this.wantedTimer = 0;
        this.setWanted(this.state.wanted - 1);
        this.hud.toast(this.state.wanted > 0 ? 'You lost one star' : 'You lost the police', 'good');
        if (this.state.wanted > 0 && this.npcs.police.length) {
          const v = this.npcs.police.pop();
          this.scene.remove(v.group);
        }
      }
    } else this.wantedTimer = 0;

    this.policeSpawnTimer -= dt;
    const desired = Math.min(4, this.state.wanted);
    if (this.policeSpawnTimer <= 0 && this.npcs.police.length < desired) {
      this.npcs.spawnPoliceNear(this.player, this.state.wanted);
      this.policeSpawnTimer = 3;
    }
  }

  _tracer(origin, dir, dist) {
    const end = origin.clone().addScaledVector(dir, dist);
    const geo = new THREE.BufferGeometry().setFromPoints([origin, end]);
    const mat = new THREE.LineBasicMaterial({ color: 0xffe08a, transparent: true, opacity: 0.85 });
    const line = new THREE.Line(geo, mat);
    this.scene.add(line);
    setTimeout(() => { this.scene.remove(line); geo.dispose(); mat.dispose(); }, 70);
  }

  onPoliceShoot(v, dist) {
    this.audio.sfx('gunshot');
    const dmg = 3 + Math.random() * 5;
    this.player.takeDamage(dmg);
    this.hud.damageFlash();
    this.shake = 0.15;
    this.hud.setHealth(this.player.health, this.player.armor);
  }

  onBusted() {
    if (this.bustedCooldown > 0) return;
    this.bustedCooldown = 5;
    this.audio.sfx('wasted');
    this.player.dead = false;
    const fee = Math.min(FEES.bustedCap, Math.floor(this.state.money * FEES.bustedFraction));
    this.state.money = Math.max(0, this.state.money - fee);
    this.state.wanted = 0;
    this.state.ammo.pistol = Math.max(0, Math.floor(this.state.ammo.pistol * 0.5));
    this.npcs.clearWanted();
    this.missions?.cancelTimedJobs('you were busted');
    this.menus.showGameOver('BUSTED', `The NCPD took you in. A $${fee} fine was deducted from your cash.`);
    this.paused = true;
    this.input.releaseLock();
    this.hud.setWanted(0);
    this.player.inVehicle = null;
    this.player.group.visible = true;
  }

  onWasted() {
    if (this.wastedCooldown > 0) return;
    this.wastedCooldown = 5;
    this.audio.sfx('wasted');
    const fee = Math.min(FEES.wastedCap, Math.floor(this.state.money * FEES.wastedFraction));
    this.state.money = Math.max(0, this.state.money - fee);
    this.state.wanted = 0;
    this.npcs.clearWanted();
    this.missions?.cancelTimedJobs('you were wasted');
    this.menus.showGameOver('WASTED', fee > 0
      ? `You woke up in St. Neon Hospital. A $${fee} medical bill was deducted.`
      : 'You woke up in St. Neon Hospital. With no cash there was no medical bill.');
    this.paused = true;
    this.input.releaseLock();
    this.hud.setWanted(0);
  }

  respawn() {
    this.menus.hideAll();
    this.paused = false;
    this.player.dead = false;
    this.player.health = 100;
    this.player.armor = 0;
    this.player.inVehicle = null;
    this.player.group.visible = true;
    this.player.teleport(-225, 95, Math.PI);
    this.state.health = 100;
    this.state.armor = 0;
    this.state.wanted = 0;
    this.setWanted(0);
    this.wastedCooldown = 0;
    this.bustedCooldown = 0;
    this.hud.setHealth(100, 0);
    this.saveGame();
    this.clock.getDelta();
  }

  onVehicleCrash(v, speed) {
    if (speed > 8) {
      this.audio.sfx('crash');
      this.shake = 0.35;
      if (this.player.inVehicle === v) {
        this.player.takeDamage(Math.min(25, speed * 0.6));
        this.hud.damageFlash();
      }
    }
  }

  onVehicleDestroyed(v) {
    if (v === this.player.inVehicle) {
      this.player.inVehicle = null;
      this.player.group.visible = true;
      this.player.pos.copy(v.pos);
      this.player.takeDamage(45);
      this.hud.damageFlash();
      this.hud.toast('Vehicle destroyed!', 'bad');
    }
    this.scene.remove(v.group);
    for (const arr of [this.vehicles, this.npcs.traffic, this.npcs.police]) {
      const i = arr.indexOf(v);
      if (i >= 0) arr.splice(i, 1);
    }
    this.missions?.handleVehicleDestroyed(v);
  }

  onPedKilledByPlayer() {
    this.addWanted(2);
    this.hud.toast('Hit and run — police alerted', 'bad');
    this.audio.sfx('hurt');
  }

  // ---------- economy / progression ----------
  addMoney(n) {
    this.state.money += n;
    this.hud.setMoney(this.state.money);
  }

  addXp(n) {
    this.state.xp += n;
    const need = xpForLevel(this.state.level);
    if (this.state.xp >= need) {
      this.state.xp -= need;
      this.state.level++;
      this.state.reputation++;
      this.audio.sfx('levelup');
      this.hud.toast(`Level up! You are now level ${this.state.level}`, 'good');
    }
  }

  purchase(item) {
    const st = this.state;
    if (st.money < item.price) { this.hud.toast('Not enough cash', 'bad'); return false; }
    if (item.kind === 'weapon') {
      st.weapons[item.id] = true;
      st.money -= item.price;
      this.selectWeapon(item.id);
      this.hud.toast(`${item.name} purchased`, 'good');
    } else if (item.kind === 'ammo') {
      st.ammo[item.weapon] = (st.ammo[item.weapon] || 0) + item.count;
      st.money -= item.price;
      this.hud.toast(`+${item.count} ${item.weapon} rounds`, 'good');
      if (st.weapon === item.weapon) this.hud.setWeapon(item.weapon.toUpperCase(), st.ammo[item.weapon]);
    } else if (item.kind === 'armor') {
      st.armor = 100;
      this.player.armor = 100;
      st.money -= item.price;
      this.hud.toast('Body armor equipped', 'good');
    } else if (item.kind === 'heal') {
      if (this.player.health >= 100) { this.hud.toast('Health is already full', 'bad'); return false; }
      this.player.heal(item.amount);
      st.health = this.player.health;
      st.money -= item.price;
      this.hud.toast(`Health restored`, 'good');
    } else if (item.kind === 'car') {
      st.money -= item.price;
      st.ownedVehicles.push(item.type);
      const node = this.city.randomRoadNode(30, this.player.pos, 60);
      const v = spawnVehicle(this.scene, this.city, item.type, node.x + 5, node.z + 5, 0);
      this.vehicles.push(v);
      this.hud.toast(`${item.name} delivered nearby`, 'good');
    }
    this.hud.setMoney(st.money);
    this.hud.setHealth(this.player.health, this.player.armor);
    this.audio.sfx('cash');
    this.saveGame();
    return true;
  }

  purchaseProperty() {
    if (this.state.money < PRICES.safehouse) { this.hud.toast('Not enough cash', 'bad'); return; }
    this.state.money -= PRICES.safehouse;
    this.state.property = true;
    this.hud.toast('Safehouse purchased! You can now save and rest here.', 'good');
    this.audio.sfx('cash');
    this.hud.setMoney(this.state.money);
    this.saveGame();
  }

  repairCost(v) {
    if (!v) return 0;
    const missing = Math.max(0, 100 - v.health);
    if (missing < 0.5) return 0;
    return Math.min(FEES.repairMax, Math.max(FEES.repairMin, Math.ceil(missing * FEES.repairPerPoint)));
  }

  repairVehicle(v) {
    if (!v) return false;
    const cost = this.repairCost(v);
    if (cost <= 0) { this.hud.toast('Vehicle is already at full condition', 'good'); return false; }
    if (this.state.money < cost) { this.hud.toast('Not enough cash', 'bad'); return false; }
    this.state.money -= cost;
    v.health = 100;
    this.hud.setMoney(this.state.money);
    this.hud.toast(`Vehicle repaired (-$${cost})`, 'good');
    this.audio.sfx('cash');
    this.saveGame();
    return true;
  }

  useMedkit() {
    if (!this.state.inventory.medkit) { this.hud.toast('No medkits', 'bad'); return; }
    if (this.player.health >= 100) { this.hud.toast('Health is already full', 'bad'); return; }
    this.state.inventory.medkit--;
    this.hud.setMedkits(this.state.inventory.medkit);
    this.player.heal(50);
    this.state.health = this.player.health;
    this.hud.setHealth(this.player.health, this.player.armor);
    this.hud.toast('Medkit used (+50 health)', 'good');
    this.audio.sfx('pickup');
  }

  restAtSafehouse() {
    this.player.health = 100;
    this.state.health = 100;
    this.hour = 8;
    this.state.timeOfDay = 8;
    this.hud.toast('Rested until morning. Health restored.', 'good');
    this.saveGame();
  }

  // ---------- dialogue ----------
  showDialogue(speaker, lines, onDone) {
    this.dialogQueue = [...lines];
    this.dialogSpeaker = speaker;
    this.dialogDone = onDone;
    this.dialogOpen = true;
    this.hud.showDialog(speaker, this.dialogQueue.shift());
    this.input.releaseLock();
    this.input.resetTouch();
  }

  advanceDialog() {
    if (!this.dialogOpen) return;
    this.audio.sfx('ui');
    if (this.dialogQueue.length) {
      this.hud.showDialog(this.dialogSpeaker, this.dialogQueue.shift());
    } else {
      this.hud.hideDialog();
      this.dialogOpen = false;
      const cb = this.dialogDone;
      this.dialogDone = null;
      this.clock.getDelta();
      this.input.requestLock();
      if (cb) cb();
    }
  }

  // ---------- save ----------
  saveGame(silent = false) {
    if (!this.state) return;
    this.state.position = { x: this.player.pos.x, y: 0, z: this.player.pos.z };
    this.state.health = this.player.health;
    this.state.armor = this.player.armor;
    this.state.timeOfDay = this.hour;
    this.state.missionStage = this.missions.stage;
    this.state.courierJob = this.missions.getCourierSaveState();
    this.store.state = this.state;
    const ok = this.store.save();
    if (!silent && ok) this.hud.toast('Game saved', 'good');
  }

  applySettings() {
    const s = this.store.settings;
    this.audio?.setVolume(s.volume / 100);
    if (this.input) {
      this.input.sensitivity = s.sensitivity / 100;
      this.input.invertY = s.invertY;
    }
    if (this.renderer) {
      this.renderer.setPixelRatio(Math.min(devicePixelRatio, s.quality === 'high' ? 2 : s.quality === 'medium' ? 1.25 : 0.85));
      this.renderer.shadowMap.enabled = !!s.shadows && s.quality !== 'low';
      this.env.sun.castShadow = !!s.shadows && s.quality !== 'low';
      if (this.scene?.fog) this.scene.fog.density = s.quality === 'low' ? 0.006 : 0.0016;
    }
  }
}
