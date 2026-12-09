import { STARTING_CASH } from './economy.js';

const SAVE_KEY = 'neoncity_save_v1';
const SETTINGS_KEY = 'neoncity_settings_v1';
const TUTORIAL_KEY = 'neoncity_tutorial_v1';

export const DEFAULT_SETTINGS = {
  quality: 'high',
  shadows: true,
  volume: 70,
  sensitivity: 100,
  invertY: false,
  showFps: false,
};

export const CLOTHES = [
  { id: 'teal', color: 0x18c8c8, name: 'Teal Jacket' },
  { id: 'magenta', color: 0xe8327e, name: 'Magenta Bomber' },
  { id: 'violet', color: 0x7b4bd8, name: 'Violet Hoodie' },
  { id: 'amber', color: 0xd8a018, name: 'Amber Fit' },
  { id: 'white', color: 0xd8e4ee, name: 'Cloud Whites' },
  { id: 'black', color: 0x24262e, name: 'Night Ops' },
];

export function freshState() {
  return {
    version: 1,
    money: STARTING_CASH,
    health: 100,
    armor: 0,
    wanted: 0,
    weapons: { fists: true, pistol: false, smg: false },
    ammo: { pistol: 0, smg: 0 },
    weapon: 'fists',
    inventory: { medkit: 1, burger: 0 },
    clothes: 'teal',
    ownedVehicles: [],
    property: false,
    missionStage: 0,
    missionsDone: [],
    courierJob: null,
    courierRuns: 0,
    xp: 0,
    level: 1,
    reputation: 0,
    playtime: 0,
    position: { x: 0, y: 0, z: 60 },
    timeOfDay: 17.5,
    taxiJob: null,
  };
}

export class Store {
  constructor() {
    this.settings = { ...DEFAULT_SETTINGS, ...this._read(SETTINGS_KEY, {}) };
    this.state = null;
    this.autosaveTimer = 0;
  }

  _read(key, fallback) {
    try { const raw = localStorage.getItem(key); return raw ? JSON.parse(raw) : fallback; } catch (_) { return fallback; }
  }
  _write(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); return true; } catch (_) { return false; }
  }

  hasSave() { return !!this._read(SAVE_KEY, null); }

  hasSeenTutorial() { return !!this._read(TUTORIAL_KEY, false); }
  markTutorialSeen() { this._write(TUTORIAL_KEY, true); }
  resetTutorial() { localStorage.removeItem(TUTORIAL_KEY); }

  newGame() {
    this.state = freshState();
    this.save();
    return this.state;
  }

  load() {
    const data = this._read(SAVE_KEY, null);
    if (!data) return null;
    this.state = { ...freshState(), ...data };
    this.state.weapons = { ...freshState().weapons, ...(data.weapons || {}) };
    this.state.ammo = { ...freshState().ammo, ...(data.ammo || {}) };
    this.state.inventory = { ...freshState().inventory, ...(data.inventory || {}) };
    return this.state;
  }

  save() {
    if (!this.state) return false;
    return this._write(SAVE_KEY, this.state);
  }

  saveSettings() { this._write(SETTINGS_KEY, this.settings); }
  resetSave() { localStorage.removeItem(SAVE_KEY); }
}

export function xpForLevel(level) { return Math.floor(120 * Math.pow(level, 1.45)); }
