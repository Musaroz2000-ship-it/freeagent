import { CLOTHES } from '../core/state.js';

const $ = (id) => document.getElementById(id);

const SHOP_STOCK = {
  weapon: [
    { id: 'pistol', name: 'Pistol', desc: 'Reliable sidearm', price: 300, kind: 'weapon' },
    { id: 'pistol-ammo', name: 'Pistol ammo x30', desc: '9mm rounds', price: 60, kind: 'ammo', weapon: 'pistol', count: 30 },
    { id: 'smg', name: 'SMG', desc: 'Full-auto, fast fire rate', price: 1200, kind: 'weapon' },
    { id: 'smg-ammo', name: 'SMG ammo x60', desc: '9mm rounds', price: 110, kind: 'ammo', weapon: 'smg', count: 60 },
    { id: 'armor', name: 'Body armor', desc: 'Absorbs 70% of damage', price: 250, kind: 'armor' },
  ],
  clothes: [],
  cars: [
    { id: 'sedan', name: 'Sedan', desc: 'Balanced daily driver', price: 1800, kind: 'car', type: 'sedan' },
    { id: 'sports', name: 'Vortex GT', desc: 'Top speed 195 km/h', price: 6200, kind: 'car', type: 'sports' },
    { id: 'muscle', name: 'Thunder V8', desc: 'Raw power', price: 4200, kind: 'car', type: 'muscle' },
    { id: 'motorcycle', name: 'Neon Blade', desc: 'Fastest thing on two wheels', price: 3600, kind: 'car', type: 'motorcycle' },
  ],
  food: [
    { id: 'burger', name: 'Byte Burger', desc: 'Restores 25 health', price: 25, kind: 'heal', amount: 25 },
    { id: 'medkit', name: 'Medkit', desc: 'Restores 60 health', price: 120, kind: 'heal', amount: 60 },
  ],
  hospital: [
    { id: 'fullheal', name: 'Full treatment', desc: 'Restore all health', price: 100, kind: 'heal', amount: 100 },
  ],
  safehouse: [],
  garage: [],
};

export class Menus {
  constructor(game) {
    this.game = game;
    this.stack = [];
    this.settingsReturn = 'menu';
    this._bind();
  }

  _bind() {
    const g = this.game;
    const click = (id, fn) => $(id)?.addEventListener('click', () => { g.audio?.sfx('ui'); fn(); });

    click('btn-new', () => g.newGame());
    click('btn-continue', () => g.continueGame());
    click('btn-settings', () => this.openSettings('menu'));
    click('btn-credits', () => this.show('screen-credits'));
    click('btn-credits-back', () => this.show('screen-menu'));

    click('btn-resume', () => g.resume());
    click('btn-radio', () => g.cycleStation());
    click('btn-save', () => { g.saveGame(); g.hud.toast('Game saved', 'good'); });
    click('btn-pause-settings', () => this.openSettings('pause'));
    click('btn-quit', () => g.quitToMenu());

    click('btn-settings-back', () => {
      this._applySettings();
      this.show(this.settingsReturn === 'pause' ? 'screen-pause' : 'screen-menu');
    });

    click('btn-map-close', () => { this.hide('screen-map'); g.resume(); });
    click('btn-inv-close', () => { this.hide('screen-inventory'); g.resume(); });
    click('btn-shop-close', () => { this.hide('screen-shop'); g.resume(); });
    click('btn-respawn', () => g.respawn());
    click('btn-gameover-menu', () => g.quitToMenu());

    for (const el of document.querySelectorAll('#set-quality,#set-shadows,#set-volume,#set-music,#set-sfx,#set-sensitivity,#set-inverty,#set-fps')) {
      el.addEventListener('change', () => this._applySettings());
      el.addEventListener('input', () => this._applySettings());
    }

    // A very quiet tick as the pointer moves between menu controls.
    this._hoverTarget = null;
    document.addEventListener('mouseover', (e) => {
      const el = e.target?.closest?.('button, .swatch, .shop-item');
      if (!el || el === this._hoverTarget || !el.closest('.screen, #mobile-controls')) return;
      this._hoverTarget = el;
      g.audio?.sfx('uiHover');
    });
    document.addEventListener('mouseout', (e) => {
      if (e.target === this._hoverTarget) this._hoverTarget = null;
    });
  }

  _applySettings() {
    const s = this.game.store.settings;
    s.quality = $('set-quality').value;
    s.shadows = $('set-shadows').checked;
    s.volume = Number($('set-volume').value);
    s.musicVolume = Number($('set-music').value);
    s.sfxVolume = Number($('set-sfx').value);
    s.sensitivity = Number($('set-sensitivity').value);
    s.invertY = $('set-inverty').checked;
    s.showFps = $('set-fps').checked;
    s.radioStation = this.game.audio?.station?.id || s.radioStation;
    this.game.store.saveSettings();
    this.game.applySettings();
  }

  syncSettingsUI() {
    const s = this.game.store.settings;
    $('set-quality').value = s.quality;
    $('set-shadows').checked = s.shadows;
    $('set-volume').value = s.volume;
    $('set-music').value = s.musicVolume;
    $('set-sfx').value = s.sfxVolume;
    $('set-sensitivity').value = s.sensitivity;
    $('set-inverty').checked = s.invertY;
    $('set-fps').checked = s.showFps;
  }

  syncRadioLabel() {
    const el = $('btn-radio');
    if (!el) return;
    const label = this.game.audio?.stationShort || 'SYNTHWAVE';
    el.textContent = `RADIO · ${label}`;
    el.setAttribute('aria-label', `Radio station ${label}. Activate to change station.`);
  }

  show(id) {
    for (const s of document.querySelectorAll('.screen')) {
      if (s.id === 'screen-loading') continue;
      s.classList.toggle('hidden', s.id !== id);
    }
    this.current = id;
  }

  hide(id) {
    $(id)?.classList.add('hidden');
    if (this.current === id) this.current = null;
  }

  hideAll() {
    for (const s of document.querySelectorAll('.screen')) s.classList.add('hidden');
    this.current = null;
  }

  openMainMenu() {
    const g = this.game;
    $('btn-continue').disabled = !g.store.hasSave();
    this.syncSettingsUI();
    this.show('screen-menu');
  }

  openPause() {
    this.syncRadioLabel();
    this.show('screen-pause');
  }

  openSettings(returnTo = 'menu') {
    this.settingsReturn = returnTo;
    this.syncSettingsUI();
    this.show('screen-settings');
  }

  openMap() {
    this.show('screen-map');
    this.game.hud.mapOpen = true;
    this.game.hud.drawBigMap(this.game);
  }

  closeMap() {
    this.hide('screen-map');
    this.game.hud.mapOpen = false;
  }

  openInventory() {
    const g = this.game;
    const st = g.state;
    const list = $('inv-list');
    list.innerHTML = '';
    const row = (name, value) => {
      const d = document.createElement('div');
      d.className = 'inv-item';
      d.innerHTML = `<span>${name}</span><span>${value}</span>`;
      list.appendChild(d);
    };
    row('Money', `$${st.money.toLocaleString('en-US')}`);
    row('Health', `${Math.round(g.player.health)} / 100`);
    row('Armor', `${Math.round(g.player.armor)} / 100`);
    row('Pistol', st.weapons.pistol ? `${st.ammo.pistol} rounds` : 'not owned');
    row('SMG', st.weapons.smg ? `${st.ammo.smg} rounds` : 'not owned');
    row('Medkits', st.inventory.medkit || 0);
    row('Reputation', st.reputation);
    row('Level', `${st.level} (${st.xp} XP)`);

    const clothes = $('inv-clothes');
    clothes.innerHTML = '';
    for (const c of CLOTHES) {
      const sw = document.createElement('div');
      sw.className = `swatch${st.clothes === c.id ? ' active' : ''}`;
      sw.style.background = `#${c.color.toString(16).padStart(6, '0')}`;
      sw.title = c.name;
      sw.addEventListener('click', () => {
        st.clothes = c.id;
        g.player.setClothes(c.id);
        g.audio?.sfx('ui');
        this.openInventory();
      });
      clothes.appendChild(sw);
    }
    this.show('screen-inventory');
  }

  openShop(shop) {
    const g = this.game;
    $('shop-title').textContent = shop.name;
    this.currentShop = shop;
    const list = $('shop-list');
    list.innerHTML = '';
    const st = g.state;

    const addItem = (item, disabled, action, label = null) => {
      const row = document.createElement('div');
      row.className = 'shop-item';
      row.innerHTML = `<div><div class="si-name">${item.name}</div><div class="si-desc">${item.desc}</div></div>`;
      const btn = document.createElement('button');
      btn.textContent = label || `$${item.price}`;
      btn.disabled = disabled;
      btn.addEventListener('click', () => { g.audio?.sfx('ui'); action(); this.openShop(shop); });
      row.appendChild(btn);
      list.appendChild(row);
    };

    if (shop.type === 'clothes') {
      for (const c of CLOTHES) {
        addItem({ name: c.name, desc: 'Change your outfit', price: 0 }, false, () => {
          st.clothes = c.id;
          g.player.setClothes(c.id);
          g.hud.toast(`Equipped ${c.name}`, 'good');
        }, st.clothes === c.id ? 'EQUIPPED' : 'WEAR');
      }
    } else if (shop.type === 'safehouse') {
      if (!st.property) {
        addItem({ name: 'Buy safehouse', desc: 'A place to save and rest', price: 2000 }, st.money < 2000, () => g.purchaseProperty());
      } else {
        addItem({ name: 'Rest until morning', desc: 'Heal and advance time to 08:00', price: 0 }, false, () => g.restAtSafehouse(), 'REST');
        addItem({ name: 'Save game', desc: 'Autosave is also on', price: 0 }, false, () => g.saveGame(), 'SAVE');
      }
    } else if (shop.type === 'garage') {
      const p = document.createElement('div');
      p.className = 'shop-item';
      p.innerHTML = '<div class="si-name">Mission drop-off</div><div class="si-desc">Deliver mission vehicles here.</div>';
      list.appendChild(p);
    } else {
      const stock = SHOP_STOCK[shop.type] || [];
      for (const item of stock) {
        let disabled = st.money < item.price;
        let label = null;
        if (item.kind === 'weapon' && st.weapons[item.id]) { disabled = true; label = 'OWNED'; }
        addItem(item, disabled, () => g.purchase(item), label);
      }
    }
    $('shop-money').textContent = `Cash: $${st.money.toLocaleString('en-US')}`;
    this.show('screen-shop');
  }

  showGameOver(title, sub) {
    $('gameover-title').textContent = title;
    $('gameover-sub').textContent = sub;
    this.show('screen-gameover');
  }
}
