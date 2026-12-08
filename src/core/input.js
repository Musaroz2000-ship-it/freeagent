export class Input {
  constructor(canvas) {
    this.canvas = canvas;
    this.keys = new Set();
    this.pressedKeys = new Set();
    this.mouse = { dx: 0, dy: 0, left: false, right: false, leftPressed: false };
    this.wheel = 0;
    this.pointerLocked = false;
    this.touch = { moveX: 0, moveY: 0, lookX: 0, lookY: 0, sprint: false, attack: false, jumpPressed: false, interactPressed: false };
    this.isTouch = matchMedia('(pointer: coarse)').matches || 'ontouchstart' in window || navigator.maxTouchPoints > 0;
    this.sensitivity = 1;
    this.invertY = false;
    this.enabled = true;
    this._bindKeyboard();
    this._bindMouse();
    this._bindTouch();
  }

  _bindKeyboard() {
    addEventListener('keydown', (e) => {
      if (['Tab', 'Space', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(e.code)) e.preventDefault();
      if (!this.keys.has(e.code)) this.pressedKeys.add(e.code);
      this.keys.add(e.code);
    });
    addEventListener('keyup', (e) => this.keys.delete(e.code));
    addEventListener('blur', () => { this.keys.clear(); this.mouse.left = this.mouse.right = false; });
  }

  _bindMouse() {
    const c = this.canvas;
    c.addEventListener('mousedown', (e) => {
      if (e.button === 0) { this.mouse.left = true; this.mouse.leftPressed = true; }
      if (e.button === 2) this.mouse.right = true;
      if (this.enabled && !this.pointerLocked && e.target === c) this.requestLock();
    });
    addEventListener('mouseup', (e) => {
      if (e.button === 0) this.mouse.left = false;
      if (e.button === 2) this.mouse.right = false;
    });
    c.addEventListener('contextmenu', (e) => e.preventDefault());
    addEventListener('mousemove', (e) => {
      if (this.pointerLocked || this.mouse.left || this.mouse.right) {
        this.mouse.dx += e.movementX || 0;
        this.mouse.dy += e.movementY || 0;
      }
    });
    c.addEventListener('wheel', (e) => { this.wheel += Math.sign(e.deltaY); e.preventDefault(); }, { passive: false });
    document.addEventListener('pointerlockchange', () => {
      this.pointerLocked = document.pointerLockElement === c;
    });
  }

  requestLock() {
    if (this.isTouch) return;
    if (document.pointerLockElement === this.canvas) return;
    try {
      const pending = this.canvas.requestPointerLock?.();
      if (pending?.catch) pending.catch(() => { /* another lock request is in flight */ });
    } catch (_) { /* ignore */ }
  }
  releaseLock() { try { document.exitPointerLock?.(); } catch (_) { /* ignore */ } }

  _bindTouch() {
    const joy = document.getElementById('joystick');
    const stick = document.getElementById('joystick-stick');
    const btn = (id) => document.getElementById(id);
    let joyId = null, joyCenter = { x: 0, y: 0 }, lookId = null, lookLast = { x: 0, y: 0 };

    const setStick = (dx, dy, max = 52) => {
      const len = Math.hypot(dx, dy) || 1;
      const cl = Math.min(len, max);
      const nx = (dx / len) * cl, ny = (dy / len) * cl;
      stick.style.transform = `translate(calc(-50% + ${nx}px), calc(-50% + ${ny}px))`;
      this.touch.moveX = nx / max;
      this.touch.moveY = ny / max;
    };
    const resetStick = () => {
      stick.style.transform = 'translate(-50%,-50%)';
      this.touch.moveX = 0; this.touch.moveY = 0;
    };

    joy.addEventListener('touchstart', (e) => {
      const t = e.changedTouches[0]; joyId = t.identifier;
      const r = joy.getBoundingClientRect();
      joyCenter = { x: r.left + r.width / 2, y: r.top + r.height / 2 };
      setStick(t.clientX - joyCenter.x, t.clientY - joyCenter.y);
      e.preventDefault();
    }, { passive: false });
    joy.addEventListener('touchmove', (e) => {
      for (const t of e.changedTouches) if (t.identifier === joyId) {
        setStick(t.clientX - joyCenter.x, t.clientY - joyCenter.y);
      }
      e.preventDefault();
    }, { passive: false });
    const joyEnd = (e) => {
      for (const t of e.changedTouches) if (t.identifier === joyId) { joyId = null; resetStick(); }
    };
    joy.addEventListener('touchend', joyEnd);
    joy.addEventListener('touchcancel', joyEnd);

    // camera look: drag anywhere on the right half that is not a button
    addEventListener('touchstart', (e) => {
      if (!this.isTouch) return;
      for (const t of e.changedTouches) {
        if (t.clientX > innerWidth * 0.45 && !t.target.closest('button')) {
          lookId = t.identifier; lookLast = { x: t.clientX, y: t.clientY };
        }
      }
    }, { passive: true });
    addEventListener('touchmove', (e) => {
      for (const t of e.changedTouches) {
        if (t.identifier === lookId) {
          this.touch.lookX += t.clientX - lookLast.x;
          this.touch.lookY += t.clientY - lookLast.y;
          lookLast = { x: t.clientX, y: t.clientY };
        }
      }
    }, { passive: true });
    const lookEnd = (e) => { for (const t of e.changedTouches) if (t.identifier === lookId) lookId = null; };
    addEventListener('touchend', lookEnd);
    addEventListener('touchcancel', lookEnd);

    const hold = (id, on, off) => {
      const el = btn(id);
      if (!el) return;
      el.addEventListener('touchstart', (e) => { on(); e.preventDefault(); }, { passive: false });
      el.addEventListener('touchend', (e) => { off && off(); e.preventDefault(); }, { passive: false });
      el.addEventListener('mousedown', (e) => { on(); e.preventDefault(); });
      el.addEventListener('mouseup', () => off && off());
    };
    hold('btn-sprint', () => { this.touch.sprint = true; btn('btn-sprint').classList.add('active'); },
      () => { this.touch.sprint = false; btn('btn-sprint').classList.remove('active'); });
    hold('btn-attack', () => { this.touch.attack = true; this.touch.attackPressed = true; },
      () => { this.touch.attack = false; });
    hold('btn-jump', () => { this.touch.jumpPressed = true; });
    hold('btn-interact', () => { this.touch.interactPressed = true; });
    btn('btn-pause')?.addEventListener('click', () => { this.pressedKeys.add('Escape'); });
  }

  down(code) { return this.keys.has(code); }
  pressed(code) { return this.pressedKeys.has(code); }

  // combined axes: x right, y forward
  moveAxis() {
    let x = 0, y = 0;
    if (this.down('KeyW') || this.down('ArrowUp')) y += 1;
    if (this.down('KeyS') || this.down('ArrowDown')) y -= 1;
    if (this.down('KeyD') || this.down('ArrowRight')) x += 1;
    if (this.down('KeyA') || this.down('ArrowLeft')) x -= 1;
    if (this.isTouch) { x += this.touch.moveX; y -= this.touch.moveY; }
    const len = Math.hypot(x, y);
    if (len > 1) { x /= len; y /= len; }
    return { x, y };
  }

  sprint() { return this.down('ShiftLeft') || this.down('ShiftRight') || this.touch.sprint; }

  consumeLook() {
    const s = 0.0022 * this.sensitivity;
    const dx = this.mouse.dx * s + this.touch.lookX * 0.004 * this.sensitivity;
    const dy = (this.mouse.dy * s + this.touch.lookY * 0.004 * this.sensitivity) * (this.invertY ? -1 : 1);
    this.mouse.dx = this.mouse.dy = 0;
    this.touch.lookX = this.touch.lookY = 0;
    return { dx, dy };
  }

  attackPressed() {
    const p = this.mouse.leftPressed || this.touch.attackPressed || this.pressed('KeyJ');
    this.mouse.leftPressed = false;
    this.touch.attackPressed = false;
    return p;
  }
  attackHeld() { return this.mouse.left || this.touch.attack || this.down('KeyJ'); }

  interactPressed() {
    const p = this.pressed('KeyE') || this.touch.interactPressed || this.pressed('Enter');
    this.touch.interactPressed = false;
    return p;
  }
  enterExitPressed() { return this.pressed('KeyF'); }
  jumpPressed() { const p = this.pressed('Space') || this.touch.jumpPressed; this.touch.jumpPressed = false; return p; }

  endFrame() {
    this.pressedKeys.clear();
    this.mouse.leftPressed = false;
    this.touch.jumpPressed = false;
    this.touch.interactPressed = false;
    this.touch.attackPressed = false;
  }
}
