export class AudioSystem {
  constructor(volume = 0.7) {
    this.volume = volume;
    this.ctx = null;
    this.ready = false;
    this.musicOn = true;
    this._musicTimer = null;
    this._step = 0;
    this._nextNoteTime = 0;
    this._bpm = 92;
    this._engine = null;
    this._rain = null;
    this._siren = null;
    this._sirenLevel = 0;
  }

  init() {
    if (this.ready) return;
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    this.ctx = new AC();
    const ctx = this.ctx;
    this.master = ctx.createGain();
    this.master.gain.value = this.volume;
    this.comp = ctx.createDynamicsCompressor();
    this.comp.threshold.value = -18;
    this.comp.ratio.value = 6;
    this.musicBus = ctx.createGain();
    this.musicBus.gain.value = 0.5;
    this.sfxBus = ctx.createGain();
    this.sfxBus.gain.value = 0.85;
    this.musicBus.connect(this.comp);
    this.sfxBus.connect(this.comp);
    this.comp.connect(this.master);
    this.master.connect(ctx.destination);
    this.noiseBuf = this._makeNoise(2);
    this.ready = true;
    this.startMusic();
  }

  resume() { if (this.ctx?.state === 'suspended') this.ctx.resume(); }

  setVolume(v) {
    this.volume = Math.max(0, Math.min(1, v));
    if (this.master) this.master.gain.value = this.volume;
  }

  _makeNoise(seconds) {
    const ctx = this.ctx;
    const buf = ctx.createBuffer(1, ctx.sampleRate * seconds, ctx.sampleRate);
    const d = buf.getChannelData(0);
    for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
    return buf;
  }

  _env(gain, t0, a, d, peak = 1) {
    gain.gain.setValueAtTime(0.0001, t0);
    gain.gain.exponentialRampToValueAtTime(Math.max(0.0002, peak), t0 + a);
    gain.gain.exponentialRampToValueAtTime(0.0001, t0 + a + d);
  }

  _tone({ type = 'sine', freq = 440, freqEnd = null, dur = 0.2, gain = 0.2, bus = null, detune = 0, t = 0, filter = null }) {
    if (!this.ready) return;
    const ctx = this.ctx;
    const t0 = ctx.currentTime + t;
    const osc = ctx.createOscillator();
    osc.type = type;
    osc.frequency.setValueAtTime(freq, t0);
    if (freqEnd) osc.frequency.exponentialRampToValueAtTime(Math.max(20, freqEnd), t0 + dur);
    osc.detune.value = detune;
    const g = ctx.createGain();
    this._env(g, t0, 0.01, dur, gain);
    let node = osc;
    if (filter) {
      const f = ctx.createBiquadFilter();
      f.type = filter.type || 'lowpass';
      f.frequency.value = filter.freq || 1200;
      f.Q.value = filter.q || 0.8;
      node.connect(f); node = f;
    }
    node.connect(g); g.connect(bus || this.sfxBus);
    osc.start(t0); osc.stop(t0 + dur + 0.05);
  }

  _noise({ dur = 0.2, gain = 0.2, freq = 1200, freqEnd = null, type = 'lowpass', t = 0, bus = null }) {
    if (!this.ready) return;
    const ctx = this.ctx;
    const t0 = ctx.currentTime + t;
    const src = ctx.createBufferSource();
    src.buffer = this.noiseBuf;
    src.loop = true;
    const f = ctx.createBiquadFilter();
    f.type = type; f.frequency.setValueAtTime(freq, t0);
    if (freqEnd) f.frequency.exponentialRampToValueAtTime(Math.max(40, freqEnd), t0 + dur);
    const g = ctx.createGain();
    this._env(g, t0, 0.005, dur, gain);
    src.connect(f); f.connect(g); g.connect(bus || this.sfxBus);
    src.start(t0); src.stop(t0 + dur + 0.05);
  }

  sfx(name) {
    if (!this.ready) return;
    switch (name) {
      case 'gunshot':
        this._noise({ dur: 0.16, gain: 0.5, freq: 5200, freqEnd: 300 });
        this._tone({ type: 'sine', freq: 150, freqEnd: 45, dur: 0.18, gain: 0.4 });
        break;
      case 'smg':
        this._noise({ dur: 0.08, gain: 0.35, freq: 4200, freqEnd: 500 });
        this._tone({ type: 'square', freq: 220, freqEnd: 80, dur: 0.07, gain: 0.12 });
        break;
      case 'punch':
        this._noise({ dur: 0.09, gain: 0.3, freq: 700, freqEnd: 120 });
        this._tone({ type: 'sine', freq: 110, freqEnd: 50, dur: 0.12, gain: 0.25 });
        break;
      case 'footstep':
        this._noise({ dur: 0.05, gain: 0.06, freq: 900, freqEnd: 300 });
        break;
      case 'cash':
        this._tone({ type: 'triangle', freq: 880, dur: 0.1, gain: 0.18 });
        this._tone({ type: 'triangle', freq: 1320, dur: 0.16, gain: 0.16, t: 0.08 });
        break;
      case 'pickup':
        this._tone({ type: 'sine', freq: 520, freqEnd: 1040, dur: 0.18, gain: 0.2 });
        break;
      case 'ui':
        this._tone({ type: 'square', freq: 660, dur: 0.05, gain: 0.08 });
        break;
      case 'hurt':
        this._tone({ type: 'sawtooth', freq: 220, freqEnd: 90, dur: 0.25, gain: 0.2 });
        break;
      case 'crash':
        this._noise({ dur: 0.35, gain: 0.5, freq: 2400, freqEnd: 120 });
        this._tone({ type: 'sine', freq: 90, freqEnd: 40, dur: 0.4, gain: 0.35 });
        break;
      case 'horn':
        this._tone({ type: 'square', freq: 330, dur: 0.28, gain: 0.12 });
        this._tone({ type: 'square', freq: 415, dur: 0.28, gain: 0.1 });
        break;
      case 'levelup':
        [523, 659, 784, 1047].forEach((f, i) => this._tone({ type: 'triangle', freq: f, dur: 0.25, gain: 0.16, t: i * 0.11 }));
        break;
      case 'mission':
        [392, 523, 659].forEach((f, i) => this._tone({ type: 'sawtooth', freq: f, dur: 0.4, gain: 0.1, t: i * 0.15, filter: { freq: 1800 } }));
        break;
      case 'wasted':
        this._tone({ type: 'sawtooth', freq: 220, freqEnd: 55, dur: 1.4, gain: 0.25, filter: { freq: 900 } });
        break;
      default: break;
    }
  }

  // ---- ambient loops ----
  updateEngine(active, speedRatio = 0) {
    if (!this.ready) return;
    if (!this._engine && active) {
      const ctx = this.ctx;
      const osc = ctx.createOscillator(); osc.type = 'sawtooth'; osc.frequency.value = 70;
      const osc2 = ctx.createOscillator(); osc2.type = 'square'; osc2.frequency.value = 35;
      const f = ctx.createBiquadFilter(); f.type = 'lowpass'; f.frequency.value = 500; f.Q.value = 2;
      const g = ctx.createGain(); g.gain.value = 0.0001;
      osc.connect(f); osc2.connect(f); f.connect(g); g.connect(this.sfxBus);
      osc.start(); osc2.start();
      this._engine = { osc, osc2, f, g };
    }
    if (!this._engine) return;
    const t = this.ctx.currentTime;
    const target = active ? 0.06 + speedRatio * 0.10 : 0.0001;
    this._engine.g.gain.setTargetAtTime(target, t, 0.12);
    this._engine.osc.frequency.setTargetAtTime(60 + speedRatio * 210, t, 0.1);
    this._engine.osc2.frequency.setTargetAtTime(30 + speedRatio * 95, t, 0.1);
    this._engine.f.frequency.setTargetAtTime(350 + speedRatio * 2200, t, 0.1);
  }

  setRain(intensity) {
    if (!this.ready) return;
    if (!this._rain) {
      const ctx = this.ctx;
      const src = ctx.createBufferSource(); src.buffer = this.noiseBuf; src.loop = true;
      const f = ctx.createBiquadFilter(); f.type = 'bandpass'; f.frequency.value = 1600; f.Q.value = 0.5;
      const g = ctx.createGain(); g.gain.value = 0.0001;
      src.connect(f); f.connect(g); g.connect(this.sfxBus); src.start();
      this._rain = { g, f };
    }
    this._rain.g.gain.setTargetAtTime(Math.max(0.0001, intensity * 0.14), this.ctx.currentTime, 0.5);
    this._rain.f.frequency.setTargetAtTime(900 + intensity * 1600, this.ctx.currentTime, 0.5);
  }

  setSiren(level) {
    if (!this.ready) return;
    if (!this._siren) {
      const ctx = this.ctx;
      const osc = ctx.createOscillator(); osc.type = 'square'; osc.frequency.value = 700;
      const lfo = ctx.createOscillator(); lfo.type = 'square'; lfo.frequency.value = 1.6;
      const lfoGain = ctx.createGain(); lfoGain.gain.value = 260;
      const g = ctx.createGain(); g.gain.value = 0.0001;
      lfo.connect(lfoGain); lfoGain.connect(osc.frequency);
      const f = ctx.createBiquadFilter(); f.type = 'lowpass'; f.frequency.value = 2200;
      osc.connect(f); f.connect(g); g.connect(this.sfxBus);
      osc.start(); lfo.start();
      this._siren = { g };
    }
    this._siren.g.gain.setTargetAtTime(level > 0 ? 0.02 + level * 0.012 : 0.0001, this.ctx.currentTime, 0.3);
  }

  // ---- music ----
  startMusic() {
    if (!this.ready || this._musicTimer) return;
    this._nextNoteTime = this.ctx.currentTime + 0.1;
    this._step = 0;
    this._musicTimer = setInterval(() => this._schedule(), 30);
  }

  stopMusic() {
    if (this._musicTimer) { clearInterval(this._musicTimer); this._musicTimer = null; }
  }

  _schedule() {
    if (!this.ctx || this.ctx.state !== 'running') return;
    const stepDur = 60 / this._bpm / 4; // 16th notes
    while (this._nextNoteTime < this.ctx.currentTime + 0.2) {
      this._playStep(this._step, this._nextNoteTime - this.ctx.currentTime);
      this._nextNoteTime += stepDur;
      this._step = (this._step + 1) % 64;
    }
  }

  _playStep(step, t) {
    const bassNotes = [55, 55, 65.41, 65.41, 49, 49, 58.27, 58.27]; // A F C G roots
    const chordSets = [[220, 261.63, 329.63], [174.61, 220, 261.63], [196, 261.63, 329.63], [196, 246.94, 293.66]];
    const bar = Math.floor(step / 16) % 4;
    const s16 = step % 16;

    // bass: eighth notes
    if (s16 % 2 === 0) {
      const f = bassNotes[(bar * 2) + ((s16 / 2) % 2)] / 2;
      this._tone({ type: 'sawtooth', freq: f, dur: 0.22, gain: 0.16, bus: this.musicBus, t, filter: { freq: 420, q: 6 } });
    }
    // pad chord at bar start
    if (s16 === 0) {
      for (const f of chordSets[bar]) {
        this._tone({ type: 'sawtooth', freq: f, dur: 1.9, gain: 0.045, bus: this.musicBus, t, detune: -6, filter: { freq: 1200, q: 0.7 } });
        this._tone({ type: 'sawtooth', freq: f, dur: 1.9, gain: 0.04, bus: this.musicBus, t, detune: 6, filter: { freq: 1100, q: 0.7 } });
      }
    }
    // arp
    if (s16 % 2 === 1) {
      const notes = chordSets[bar];
      const f = notes[(s16 >> 1) % 3] * 2;
      this._tone({ type: 'square', freq: f, dur: 0.09, gain: 0.035, bus: this.musicBus, t, filter: { freq: 2600 } });
    }
    // drums
    if (s16 === 0 || s16 === 8) {
      this._tone({ type: 'sine', freq: 120, freqEnd: 42, dur: 0.24, gain: 0.35, bus: this.musicBus, t });
    }
    if (s16 === 4 || s16 === 12) {
      this._noise({ dur: 0.16, gain: 0.16, freq: 3200, freqEnd: 900, type: 'highpass', bus: this.musicBus, t });
    }
    if (s16 % 2 === 0) {
      this._noise({ dur: 0.03, gain: 0.05, freq: 7000, type: 'highpass', bus: this.musicBus, t });
    }
  }
}
