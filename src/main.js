import { Game } from './game.js';
import { Store } from './core/state.js';

const loadFill = document.getElementById('loadbar-fill');
const loadStatus = document.getElementById('loadstatus');

function progress(v, text) {
  loadFill.style.width = `${Math.round(v * 100)}%`;
  if (text) loadStatus.textContent = text;
}

async function boot() {
  const store = new Store();
  const canvas = document.getElementById('game');
  const game = new Game(canvas, store);
  window.__game = game;
  try {
    await game.init(progress);
  } catch (err) {
    console.error(err);
    loadStatus.textContent = `Failed to start: ${err.message}`;
    return;
  }
  document.getElementById('screen-loading').classList.add('hidden');
  game.menus.openMainMenu();
  progress(1, 'Ready');
}

boot();
