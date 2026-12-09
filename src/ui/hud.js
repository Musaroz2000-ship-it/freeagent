import { CITY } from '../world/city.js';

const $ = (id) => document.getElementById(id);

export class HUD {
  constructor(game) {
    this.game = game;
    this.root = $('hud');
    this.healthFill = $('health-fill');
    this.armorFill = $('armor-fill');
    this.moneyEl = $('money');
    this.wantedEl = $('wanted');
    this.minimap = $('minimap');
    this.mctx = this.minimap.getContext('2d');
    this.bigmap = $('bigmap');
    this.bctx = this.bigmap.getContext('2d');
    this.objective = $('objective');
    this.objectiveText = $('objective-text');
    this.promptEl = $('prompt');
    this.toastStack = $('toast-stack');
    this.dialogEl = $('dialog');
    this.dialogSpeaker = $('dialog-speaker');
    this.dialogText = $('dialog-text');
    this.crosshair = $('crosshair');
    this.bannerEl = $('mission-banner');
    this.speedo = $('speedo');
    this.speedValue = $('speed-value');
    this.gearEl = $('gear');
    this.weaponEl = $('weapon-name');
    this.ammoEl = $('ammo');
    this.clockEl = $('clock-time');
    this.weatherEl = $('weather');
    this.districtEl = $('district');
    this.damageEl = $('damage-flash');
    this.fpsEl = $('fps');
    this._minimapTimer = 0;
    this._bannerTimer = null;
    this._toasts = [];
    this.mapOpen = false;
    // last written values, so per-frame HUD updates do not touch the DOM
    this._cache = {};
  }

  show(v = true) { this.root.classList.toggle('hidden', !v); }

  setHealth(h, armor) {
    const c = this._cache;
    if (c.health === h && c.armor === armor) return;
    c.health = h; c.armor = armor;
    this.healthFill.style.width = `${Math.max(0, Math.min(100, h))}%`;
    this.armorFill.style.width = `${Math.max(0, Math.min(100, armor))}%`;
  }

  setMoney(m) {
    const v = Math.floor(m);
    if (this._cache.money === v) return;
    this._cache.money = v;
    this.moneyEl.textContent = `$${v.toLocaleString('en-US')}`;
  }

  setWanted(n) {
    if (this._cache.wanted === n) return;
    this._cache.wanted = n;
    this.wantedEl.textContent = n > 0 ? '★'.repeat(n) + '☆'.repeat(Math.max(0, 5 - n)) : '';
  }

  setWeapon(name, ammo) {
    const c = this._cache;
    if (c.weapon === name && c.ammo === ammo) return;
    c.weapon = name; c.ammo = ammo;
    this.weaponEl.textContent = name.toUpperCase();
    this.ammoEl.textContent = ammo === null ? '' : `${ammo}`;
  }

  setObjective(text) {
    if (this._cache.objective === text) return;
    this._cache.objective = text;
    if (!text) { this.objective.classList.add('hidden'); return; }
    this.objective.classList.remove('hidden');
    this.objectiveText.textContent = text;
  }

  setPrompt(html) {
    if (this._cache.prompt === html) return;
    this._cache.prompt = html;
    if (!html) { this.promptEl.classList.add('hidden'); return; }
    this.promptEl.classList.remove('hidden');
    this.promptEl.innerHTML = html;
  }

  toast(text, type = '') {
    const el = document.createElement('div');
    el.className = `toast ${type}`;
    el.textContent = text;
    this.toastStack.appendChild(el);
    setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .4s'; }, 2600);
    setTimeout(() => el.remove(), 3200);
  }

  setClock(hour, weather) {
    const h = Math.floor(hour) % 24;
    const m = Math.floor((hour % 1) * 60);
    const time = `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
    const w = weather.toUpperCase();
    const c = this._cache;
    if (c.clock !== time) { c.clock = time; this.clockEl.textContent = time; }
    if (c.weather !== w) { c.weather = w; this.weatherEl.textContent = w; }
  }

  setDistrict(name) {
    if (this._cache.district === name) return;
    this._cache.district = name;
    this.districtEl.textContent = name;
  }

  setSpeed(kmh, gear) {
    const c = this._cache;
    if (kmh === null) {
      if (c.speedHidden) return;
      c.speedHidden = true;
      this.speedo.classList.add('hidden');
      return;
    }
    if (c.speedHidden) { c.speedHidden = false; this.speedo.classList.remove('hidden'); }
    const v = Math.round(kmh);
    if (c.speed === v && c.gear === gear) return;
    c.speed = v; c.gear = gear;
    this.speedValue.textContent = v;
    this.gearEl.textContent = gear;
  }

  setAiming(v) {
    if (this._cache.aiming === v) return;
    this._cache.aiming = v;
    this.crosshair.classList.toggle('hidden', !v);
  }

  showDialog(speaker, text) {
    this.dialogEl.classList.remove('hidden');
    this.dialogSpeaker.textContent = speaker;
    this.dialogText.textContent = text;
  }
  hideDialog() { this.dialogEl.classList.add('hidden'); }

  banner(title, sub = '') {
    $('banner-title').textContent = title;
    $('banner-sub').textContent = sub;
    this.bannerEl.classList.remove('hidden');
    requestAnimationFrame(() => this.bannerEl.classList.add('show'));
    clearTimeout(this._bannerTimer);
    this._bannerTimer = setTimeout(() => {
      this.bannerEl.classList.remove('show');
      setTimeout(() => this.bannerEl.classList.add('hidden'), 450);
    }, 3200);
  }

  damageFlash() {
    this.damageEl.style.opacity = '1';
    setTimeout(() => { this.damageEl.style.opacity = '0'; }, 160);
  }

  setFps(v) {
    if (!this.game.store.settings.showFps) { this.fpsEl.classList.add('hidden'); return; }
    this.fpsEl.classList.remove('hidden');
    this.fpsEl.textContent = `${v} FPS`;
  }

  update(dt, game) {
    this._minimapTimer -= dt;
    if (this._minimapTimer <= 0) {
      this._minimapTimer = 0.08;
      this.drawMinimap(game);
      if (this.mapOpen) this.drawBigMap(game);
    }
  }

  drawMinimap(game) {
    const ctx = this.mctx;
    const W = this.minimap.width, H = this.minimap.height;
    const p = game.player.pos;
    const view = 190;
    const scale = W / (view * 2);
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = '#08101c';
    ctx.fillRect(0, 0, W, H);

    ctx.save();
    ctx.translate(W / 2, H / 2);
    const tx = (x) => (x - p.x) * scale;
    const tz = (z) => (z - p.z) * scale;

    // roads
    ctx.strokeStyle = '#22304a';
    ctx.lineWidth = CITY.roadHalf * 2 * scale;
    for (let i = 0; i <= CITY.gridN; i++) {
      const c = -CITY.half + i * CITY.block;
      if (Math.abs(c - p.x) > view + 40) continue;
      ctx.beginPath(); ctx.moveTo(tx(c), -H / 2); ctx.lineTo(tx(c), H / 2); ctx.stroke();
    }
    for (let j = 0; j <= CITY.gridN; j++) {
      const c = -CITY.half + j * CITY.block;
      if (Math.abs(c - p.z) > view + 40) continue;
      ctx.beginPath(); ctx.moveTo(-W / 2, tz(c)); ctx.lineTo(W / 2, tz(c)); ctx.stroke();
    }

    // buildings
    ctx.fillStyle = '#2b3448';
    for (const b of game.city.buildings) {
      if (Math.abs(b.x - p.x) > view + 40 || Math.abs(b.z - p.z) > view + 40) continue;
      const w = Math.max(2, b.w * scale), h = Math.max(2, b.d * scale);
      ctx.fillRect(tx(b.x) - w / 2, tz(b.z) - h / 2, w, h);
    }

    // shops
    for (const s of game.city.shops) {
      if (Math.abs(s.x - p.x) > view + 20 || Math.abs(s.z - p.z) > view + 20) continue;
      ctx.fillStyle = s.type === 'safehouse' ? '#8b5cf6' : '#5dff9b';
      ctx.beginPath(); ctx.arc(tx(s.x), tz(s.z), 3.5, 0, Math.PI * 2); ctx.fill();
    }

    // mission marker
    if (game.missions.activeMarker) {
      const m = game.missions.activeMarker.position;
      const dx = tx(m.x), dz = tz(m.z);
      if (Math.abs(dx) < W / 2 && Math.abs(dz) < H / 2) {
        ctx.fillStyle = '#ffd166';
        ctx.beginPath(); ctx.arc(dx, dz, 5, 0, Math.PI * 2); ctx.fill();
      } else {
        const a = Math.atan2(dz, dx);
        const r = W / 2 - 14;
        ctx.fillStyle = '#ffd166';
        ctx.beginPath(); ctx.arc(Math.cos(a) * r, Math.sin(a) * r, 5, 0, Math.PI * 2); ctx.fill();
      }
    }

    // traffic
    for (const v of game.npcs.traffic) {
      if (Math.abs(v.pos.x - p.x) > view || Math.abs(v.pos.z - p.z) > view) continue;
      ctx.fillStyle = '#7f9bb8';
      ctx.fillRect(tx(v.pos.x) - 1.5, tz(v.pos.z) - 1.5, 3, 3);
    }
    // police
    for (const v of game.npcs.police) {
      ctx.fillStyle = Math.sin(performance.now() * 0.01) > 0 ? '#ff2233' : '#2255ff';
      ctx.beginPath(); ctx.arc(tx(v.pos.x), tz(v.pos.z), 3.5, 0, Math.PI * 2); ctx.fill();
    }
    // peds
    ctx.fillStyle = 'rgba(200,220,255,.5)';
    for (const pd of game.npcs.peds) {
      if (pd.dead) continue;
      if (Math.abs(pd.pos.x - p.x) > view || Math.abs(pd.pos.z - p.z) > view) continue;
      ctx.fillRect(tx(pd.pos.x) - 1, tz(pd.pos.z) - 1, 2, 2);
    }

    // player arrow
    ctx.save();
    ctx.translate(0, 0);
    ctx.rotate(-game.player.yaw + Math.PI);
    ctx.fillStyle = '#25f4ee';
    ctx.beginPath(); ctx.moveTo(0, -7); ctx.lineTo(5, 6); ctx.lineTo(0, 3); ctx.lineTo(-5, 6); ctx.closePath(); ctx.fill();
    ctx.restore();

    ctx.restore();
  }

  drawBigMap(game) {
    const ctx = this.bctx;
    const W = this.bigmap.width, H = this.bigmap.height;
    const scale = W / (CITY.half * 2);
    const tx = (x) => (x + CITY.half) * scale;
    const tz = (z) => (z + CITY.half) * scale;
    ctx.fillStyle = '#08101c'; ctx.fillRect(0, 0, W, H);

    ctx.fillStyle = '#1a2436';
    for (const b of game.city.buildings) {
      ctx.fillRect(tx(b.x - b.w / 2), tz(b.z - b.d / 2), Math.max(1.5, b.w * scale), Math.max(1.5, b.d * scale));
    }
    ctx.strokeStyle = '#2c3c58'; ctx.lineWidth = CITY.roadHalf * 2 * scale;
    for (let i = 0; i <= CITY.gridN; i++) {
      const c = -CITY.half + i * CITY.block;
      ctx.beginPath(); ctx.moveTo(tx(c), 0); ctx.lineTo(tx(c), H); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(0, tz(c)); ctx.lineTo(W, tz(c)); ctx.stroke();
    }

    for (const s of game.city.shops) {
      ctx.fillStyle = s.type === 'safehouse' ? '#8b5cf6' : '#5dff9b';
      ctx.beginPath(); ctx.arc(tx(s.x), tz(s.z), 5, 0, Math.PI * 2); ctx.fill();
    }
    if (game.missions.activeMarker) {
      const m = game.missions.activeMarker.position;
      ctx.fillStyle = '#ffd166';
      ctx.beginPath(); ctx.arc(tx(m.x), tz(m.z), 6, 0, Math.PI * 2); ctx.fill();
    }
    for (const v of game.npcs.police) {
      ctx.fillStyle = '#ff2233';
      ctx.beginPath(); ctx.arc(tx(v.pos.x), tz(v.pos.z), 4, 0, Math.PI * 2); ctx.fill();
    }
    ctx.save();
    ctx.translate(tx(game.player.pos.x), tz(game.player.pos.z));
    ctx.rotate(-game.player.yaw + Math.PI);
    ctx.fillStyle = '#25f4ee';
    ctx.beginPath(); ctx.moveTo(0, -10); ctx.lineTo(7, 8); ctx.lineTo(0, 4); ctx.lineTo(-7, 8); ctx.closePath(); ctx.fill();
    ctx.restore();
  }
}
