export class Input {
  constructor(canvas) {
    this.canvas = canvas;
    this.keys = new Set();
    this.pressedKeys = new Set();
    this.mouse = { dx: 0, dy: 0, left: false, right: false, leftPressed: false };
    this.wheel = 0;
    this.pointerLocked = false;
    this.touch = {
      moveX: 0, moveY: 0, lookX: 0, lookY: 0, sprint: false, attack: false,
      jumpPressed: false, interactPressed: false, weaponPressed: false, medkitPressed: false,
    };
    this.isTouch = matchMedia('(pointer: coarse)').matches || 'ontouchstart' in window || navigator.maxTouchPoints > 0;
    this.joystickDeadZone = 0.16;
    this.sensitivity = 1;
    this.invertY = false;
    this.enabled = true;
    this.gamepadDeadZone = 0.18;
    this.gamepadLookSpeed = 0.042;
    this.triggerThreshold = 0.35;
    this.gamepad = {
      connected: false, id: '', index: null, layout: 'xbox',
      axes: { x: 0, y: 0, lookX: 0, lookY: 0 },
      buttons: {
        a: false, b: false, x: false, y: false, lb: false, rb: false,
        lt: false, rt: false, ltValue: 0, rtValue: 0,
        back: false, start: false, up: false, down: false, left: false, right: false,
      },
    };
    this.gpPressed = new Set();
    this._gpPrev = {};
    this.onGamepadChange = null;
    this._bindKeyboard();
    this._bindMouse();
    this._bindGestureGuards();
    this._bindTouch();
    this._bindGamepad();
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

  _bindGestureGuards() {
    // Keep the page from scrolling, bouncing or pinch-zooming while playing.
    // Scrollable panels (menus, shop lists) are left alone so long content works.
    const allowScroll = (target) => !!(target?.closest?.('.panel, input, select, textarea'));
    addEventListener('touchmove', (e) => {
      if (allowScroll(e.target)) return;
      if (e.cancelable) e.preventDefault();
    }, { passive: false });
    for (const type of ['gesturestart', 'gesturechange', 'gestureend']) {
      addEventListener(type, (e) => e.preventDefault(), { passive: false });
    }
    addEventListener('dblclick', (e) => {
      if (e.cancelable && e.target?.closest?.('#app')) e.preventDefault();
    }, { passive: false });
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
    if (!joy || !stick) return;

    let joyId = null;
    let joyCenter = { x: 0, y: 0 };
    let lookId = null;
    let lookLast = { x: 0, y: 0 };

    const stickTravel = () => Math.max(16, joy.clientWidth / 2 - stick.clientWidth / 2);
    const resetStick = () => {
      stick.style.transform = 'translate(-50%,-50%)';
      joy.classList.remove('dragging');
      this.touch.moveX = 0;
      this.touch.moveY = 0;
    };
    this._resetStick = resetStick;

    const setStick = (dx, dy) => {
      const max = stickTravel();
      const len = Math.hypot(dx, dy);
      const ux = len > 0.0001 ? dx / len : 0;
      const uy = len > 0.0001 ? dy / len : 0;
      const travel = Math.min(len, max);
      stick.style.transform = `translate(calc(-50% + ${ux * travel}px), calc(-50% + ${uy * travel}px))`;
      joy.classList.add('dragging');
      const mag = travel / max;
      if (mag <= this.joystickDeadZone) {
        this.touch.moveX = 0;
        this.touch.moveY = 0;
        return;
      }
      // Rescale past the dead zone so the full range is still usable.
      const scaled = Math.min(1, (mag - this.joystickDeadZone) / (1 - this.joystickDeadZone));
      this.touch.moveX = ux * scaled;
      this.touch.moveY = uy * scaled;
    };

    joy.addEventListener('touchstart', (e) => {
      if (joyId !== null) return;
      const t = e.changedTouches[0];
      if (!t) return;
      joyId = t.identifier;
      const r = joy.getBoundingClientRect();
      joyCenter = { x: r.left + r.width / 2, y: r.top + r.height / 2 };
      setStick(t.clientX - joyCenter.x, t.clientY - joyCenter.y);
      navigator.vibrate?.(8);
      e.preventDefault();
    }, { passive: false });
    joy.addEventListener('touchmove', (e) => {
      for (const t of e.changedTouches) {
        if (t.identifier === joyId) setStick(t.clientX - joyCenter.x, t.clientY - joyCenter.y);
      }
      e.preventDefault();
    }, { passive: false });
    const joyEnd = (e) => {
      for (const t of e.changedTouches) {
        if (t.identifier === joyId) { joyId = null; resetStick(); }
      }
    };
    joy.addEventListener('touchend', joyEnd);
    joy.addEventListener('touchcancel', joyEnd);

    // Camera look: drag on the right side of the screen, away from any control.
    const isControl = (el) => !!(el?.closest?.('button, #joystick, #touch-buttons, #dialog, .panel, .screen'));
    addEventListener('touchstart', (e) => {
      if (!this.isTouch || lookId !== null) return;
      for (const t of e.changedTouches) {
        if (t.clientX > innerWidth * 0.45 && !isControl(t.target)) {
          lookId = t.identifier;
          lookLast = { x: t.clientX, y: t.clientY };
          break;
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
      const press = (e) => {
        if (e.cancelable) e.preventDefault();
        if (el.classList.contains('pressed')) return;
        el.classList.add('pressed');
        navigator.vibrate?.(8);
        on?.();
      };
      const release = () => {
        if (!el.classList.contains('pressed')) return;
        el.classList.remove('pressed');
        off?.();
      };
      el.addEventListener('touchstart', press, { passive: false });
      el.addEventListener('touchend', release);
      el.addEventListener('touchcancel', release);
      el.addEventListener('mousedown', press);
      el.addEventListener('mouseup', release);
      el.addEventListener('mouseleave', release);
      el.addEventListener('blur', release);
    };
    hold('btn-sprint', () => { this.touch.sprint = true; btn('btn-sprint').classList.add('active'); },
      () => { this.touch.sprint = false; btn('btn-sprint').classList.remove('active'); });
    hold('btn-attack', () => { this.touch.attack = true; this.touch.attackPressed = true; },
      () => { this.touch.attack = false; });
    hold('btn-jump', () => { this.touch.jumpPressed = true; });
    hold('btn-interact', () => { this.touch.interactPressed = true; });
    hold('btn-weapon', () => { this.touch.weaponPressed = true; });
    hold('btn-medkit', () => { this.touch.medkitPressed = true; });
    btn('btn-pause')?.addEventListener('click', () => {
      if (this.onPause) this.onPause();
      else this.pressedKeys.add('Escape');
    });

    addEventListener('blur', () => resetStick());
    addEventListener('orientationchange', () => resetStick());
  }

  _bindGamepad() {
    if (typeof navigator.getGamepads !== 'function') return;
    const loop = () => {
      this.pollGamepad();
      requestAnimationFrame(loop);
    };
    requestAnimationFrame(loop);
  }

  // Read the first connected pad. Safe to call more than once per frame: edge
  // presses are de-duplicated by the previous-state snapshot.
  pollGamepad() {
    const getter = navigator.getGamepads;
    if (typeof getter !== 'function') return false;
    let pads;
    try { pads = getter.call(navigator); } catch (_) { return false; }

    let pad = null;
    if (pads) for (const p of pads) { if (p && p.connected !== false) { pad = p; break; } }
    const gp = this.gamepad;

    if (!pad) {
      if (gp.connected) {
        gp.connected = false;
        gp.id = '';
        gp.index = null;
        gp.axes.x = gp.axes.y = gp.axes.lookX = gp.axes.lookY = 0;
        this._gpPrev = {};
        this.gpPressed.clear();
        this.onGamepadChange?.(null);
      }
      return false;
    }

    const prevId = gp.id;
    const wasConnected = gp.connected;
    gp.connected = true;
    gp.id = pad.id || 'Controller';
    gp.index = pad.index ?? null;
    gp.layout = /054c|dualshock|dualsense|playstation|wireless controller/i.test(gp.id) ? 'playstation' : 'xbox';

    const axes = pad.axes || [];
    const dead = (v) => {
      const n = Number(v);
      if (!Number.isFinite(n)) return 0;
      const a = Math.abs(n);
      if (a <= this.gamepadDeadZone) return 0;
      return Math.sign(n) * Math.min(1, (a - this.gamepadDeadZone) / (1 - this.gamepadDeadZone));
    };
    gp.axes.x = dead(axes[0]);
    gp.axes.y = dead(axes[1]);
    gp.axes.lookX = dead(axes[2]);
    gp.axes.lookY = dead(axes[3]);

    const read = (i) => {
      const b = (pad.buttons || [])[i];
      if (b == null) return { down: false, value: 0 };
      if (typeof b === 'object') return { down: !!b.pressed || (b.value ?? 0) > 0.5, value: b.value ?? (b.pressed ? 1 : 0) };
      return { down: b > 0.5, value: b };
    };
    const a = read(0), b = read(1), x = read(2), y = read(3);
    const lb = read(4), rb = read(5), lt = read(6), rt = read(7);
    const back = read(8), start = read(9);
    const up = read(12), down = read(13), left = read(14), right = read(15);

    const next = {
      a: a.down, b: b.down, x: x.down, y: y.down,
      lb: lb.down, rb: rb.down,
      lt: lt.value > this.triggerThreshold, rt: rt.value > this.triggerThreshold,
      ltValue: lt.value, rtValue: rt.value,
      back: back.down, start: start.down,
      up: up.down, down: down.down, left: left.down, right: right.down,
    };
    for (const [name, value] of Object.entries(next)) {
      if (typeof value === 'boolean' && value && !this._gpPrev[name]) this.gpPressed.add(name);
    }
    this._gpPrev = next;
    gp.buttons = next;

    if (this.gpPressed.has('start')) {
      this.gpPressed.delete('start');
      this.onPause?.();
    }
    if (!wasConnected || gp.id !== prevId) this.onGamepadChange?.(gp);
    return true;
  }

  down(code) { return this.keys.has(code); }
  pressed(code) { return this.pressedKeys.has(code); }

  resetTouch() {
    this._resetStick?.();
    this.gpPressed.clear();
    Object.assign(this.touch, {
      moveX: 0, moveY: 0, lookX: 0, lookY: 0, sprint: false, attack: false,
      jumpPressed: false, interactPressed: false, attackPressed: false,
      weaponPressed: false, medkitPressed: false,
    });
    for (const el of document.querySelectorAll('#touch-buttons .tbtn')) el.classList.remove('pressed', 'active');
  }

  // combined axes: x right, y forward
  moveAxis() {
    let x = 0, y = 0;
    if (this.down('KeyW') || this.down('ArrowUp')) y += 1;
    if (this.down('KeyS') || this.down('ArrowDown')) y -= 1;
    if (this.down('KeyD') || this.down('ArrowRight')) x += 1;
    if (this.down('KeyA') || this.down('ArrowLeft')) x -= 1;
    if (this.isTouch) { x += this.touch.moveX; y -= this.touch.moveY; }
    if (this.gamepad.connected) { x += this.gamepad.axes.x; y -= this.gamepad.axes.y; }
    const len = Math.hypot(x, y);
    if (len > 1) { x /= len; y /= len; }
    return { x, y };
  }

  sprint() {
    return this.down('ShiftLeft') || this.down('ShiftRight') || this.touch.sprint
      || (this.gamepad.connected && this.gamepad.buttons.y);
  }

  aimHeld() { return this.mouse.right || (this.gamepad.connected && this.gamepad.buttons.lt); }

  consumeLook() {
    const s = 0.0022 * this.sensitivity;
    const pad = this.gamepad.connected ? this.gamepadLookSpeed : 0;
    const dx = this.mouse.dx * s + this.touch.lookX * 0.004 * this.sensitivity + this.gamepad.axes.lookX * pad;
    const dy = (this.mouse.dy * s + this.touch.lookY * 0.004 * this.sensitivity + this.gamepad.axes.lookY * pad)
      * (this.invertY ? -1 : 1);
    this.mouse.dx = this.mouse.dy = 0;
    this.touch.lookX = this.touch.lookY = 0;
    return { dx, dy };
  }

  attackPressed() {
    const p = this.mouse.leftPressed || this.touch.attackPressed || this.pressed('KeyJ') || this.gpPressed.has('rt');
    this.mouse.leftPressed = false;
    this.touch.attackPressed = false;
    this.gpPressed.delete('rt');
    return p;
  }
  attackHeld() {
    return this.mouse.left || this.touch.attack || this.down('KeyJ') || (this.gamepad.connected && this.gamepad.buttons.rt);
  }

  interactPressed() {
    const p = this.pressed('KeyE') || this.touch.interactPressed || this.pressed('Enter') || this.gpPressed.has('b');
    this.touch.interactPressed = false;
    this.gpPressed.delete('b');
    return p;
  }
  weaponDirection() {
    let dir = 0;
    if (this.gpPressed.has('rb')) { this.gpPressed.delete('rb'); dir = 1; }
    if (this.gpPressed.has('lb')) { this.gpPressed.delete('lb'); dir = -1; }
    if (this.touch.weaponPressed) { this.touch.weaponPressed = false; dir = dir || 1; }
    return dir;
  }
  weaponPressed() { return this.weaponDirection() !== 0; }
  medkitPressed() {
    const p = this.touch.medkitPressed || this.gpPressed.has('back');
    this.touch.medkitPressed = false;
    this.gpPressed.delete('back');
    return p;
  }
  enterExitPressed() {
    const p = this.pressed('KeyF') || this.gpPressed.has('x');
    this.gpPressed.delete('x');
    return p;
  }
  jumpPressed() {
    const p = this.pressed('Space') || this.touch.jumpPressed || this.gpPressed.has('a');
    this.touch.jumpPressed = false;
    this.gpPressed.delete('a');
    return p;
  }
  dialogAdvancePressed() {
    let p = false;
    for (const name of ['up', 'down', 'left', 'right', 'a']) {
      if (this.gpPressed.has(name)) { this.gpPressed.delete(name); p = true; }
    }
    return p;
  }

  endFrame() {
    this.pressedKeys.clear();
    this.mouse.leftPressed = false;
    this.touch.jumpPressed = false;
    this.touch.interactPressed = false;
    this.touch.attackPressed = false;
    this.touch.weaponPressed = false;
    this.touch.medkitPressed = false;
    this.gpPressed.clear();
  }
}
