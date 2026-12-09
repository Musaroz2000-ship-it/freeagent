const clamp01 = (v) => Math.max(0, Math.min(1, Number.isFinite(v) ? v : 0));

// -6 dB keeps dialogue readable over the soundtrack without killing the groove.
const DUCK_GAIN = Math.pow(10, -6 / 20);

// Each station is a 4-bar loop. Masks are 16 characters (one bar of 16th
// notes); "." is a rest and digits select a chord tone for the arpeggiator.
export const STATIONS = [
  {
    id: 'synthwave',
    name: 'Synthwave FM',
    short: 'SYNTHWAVE',
    bpm: 96,
    chords: [
      [220, 261.63, 329.63],   // Am
      [174.61, 220, 261.63],   // F
      [196, 261.63, 329.63],   // C
      [196, 246.94, 293.66],   // G
    ],
    bassRoots: [55, 43.65, 65.41, 49],
    pad: { type: 'sawtooth', gain: 0.045, dur: 1.9, filter: { freq: 1200, q: 0.7 }, detunes: [-6, 6] },
    bass: { type: 'sawtooth', gain: 0.16, oct: 0.5, dur: 0.22, filter: { freq: 420, q: 6 }, mask: 'x.x.x.x.x.x.x.x.' },
    arp: { type: 'square', gain: 0.035, dur: 0.09, oct: 2, filter: { freq: 2600 }, mask: '.1.2.0.1.2.1.0..' },
    kick: { gain: 0.35, mask: 'x.......x.......' },
    snare: { gain: 0.16, mask: '....x.......x...', freq: 3200, freqEnd: 900 },
    hat: { gain: 0.05, mask: '.x.x.x.x.x.x.x.x' },
  },
  {
    id: 'dark-techno',
    name: 'Dark Techno 131',
    short: 'DARK TECHNO',
    bpm: 131,
    chords: [
      [146.83, 174.61, 220],    // Dm
      [116.54, 146.83, 174.61], // Bb
      [98, 116.54, 146.83],     // Gm
      [110, 138.59, 164.81],    // A
    ],
    bassRoots: [36.71, 29.14, 24.5, 27.5],
    // Short, dark pad stab; no arpeggio, the rolling bass carries the hook.
    pad: { type: 'sawtooth', gain: 0.03, dur: 0.45, filter: { freq: 700, q: 1.4 }, detunes: [-9, 9] },
    bass: { type: 'sawtooth', gain: 0.13, oct: 1, dur: 0.11, filter: { freq: 520, q: 9 }, mask: 'xxxxxxxxxxxxxxxx', altOct: true },
    stab: { type: 'square', gain: 0.05, dur: 0.12, filter: { freq: 1400, q: 4 }, mask: '..x...x...x...x.' },
    kick: { gain: 0.4, mask: 'x...x...x...x...' },
    snare: { gain: 0.12, mask: '....x.......x...', freq: 4800, freqEnd: 1400, type: 'bandpass' },
    hat: { gain: 0.08, mask: '..x...x...x...x.' },
  },
  {
    id: 'chillwave',
    name: 'Chillwave Sunset',
    short: 'CHILLWAVE',
    bpm: 78,
    chords: [
      [130.81, 164.81, 196, 246.94], // Cmaj7
      [110, 130.81, 164.81, 196],    // Am7
      [87.31, 110, 130.81, 164.81],  // Fmaj7
      [98, 123.47, 146.83, 196],     // G7
    ],
    bassRoots: [65.41, 55, 43.65, 49],
    pad: { type: 'triangle', gain: 0.05, dur: 2.6, filter: { freq: 900, q: 0.5 } },
    bass: { type: 'sine', gain: 0.16, oct: 0.5, dur: 0.9, filter: { freq: 300, q: 1 }, mask: 'x.......x.......' },
    arp: { type: 'triangle', gain: 0.028, dur: 0.5, oct: 2, filter: { freq: 2200 }, mask: '....2.......1...' },
    kick: { gain: 0.18, mask: 'x.........x.....' },
    snare: { gain: 0.05, mask: '............x...', freq: 2200, freqEnd: 700, type: 'bandpass' },
    hat: { gain: 0.02, mask: '......x.......x.' },
  },
];

export class AudioSystem {
  constructor(options = {}) {
    const opts = typeof options === 'number' ? { volume: options * 100 } : (options || {});
    this.volume = clamp01((opts.volume ?? 70) / 100);
    this.musicVolume = clamp01((opts.musicVolume ?? 70) / 100);
    this.sfxVolume = clamp01((opts.sfxVolume ?? 85) / 100);
    const stationIndex = STATIONS.findIndex((s) => s.id === opts.radioStation);
    this.stationIndex = stationIndex >= 0 ? stationIndex : 0;

    this.ctx = null;
    this.ready = false;
    this.musicOn = true;
    this._musicTimer = null;
    this._step = 0;
    this._nextNoteTime = 0;

    this.musicDuckTarget = 1;
    this.dialogueDucked = false;
    this.jingleDucked = false;
    this._jingleTimer = null;

    this._engine = null;
    this._rain = null;
    this._siren = null;
    this._tyre = null;
    this._ambience = null;
    this._ambienceWanted = false;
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
    this.musicBus.gain.value = this.musicVolume;
    this.sfxBus = ctx.createGain();
    this.sfxBus.gain.value = this.sfxVolume;
    this.duckGain = ctx.createGain();
    this.duckGain.gain.value = this.musicDuckTarget;
    this.musicBus.connect(this.duckGain);
    this.duckGain.connect(this.comp);
    this.sfxBus.connect(this.comp);
    this.comp.connect(this.master);
    this.master.connect(ctx.destination);
    this.noiseBuf = this._makeNoise(2);
    this.ready = true;
    this._buildAmbience();
    if (this._ambienceWanted) this.startAmbience();
    this.startMusic();
  }

  resume() { if (this.ctx?.state === 'suspended') this.ctx.resume(); }

  // ---- mixing ----
  setVolumes({ master, music, sfx } = {}) {
    if (typeof master === 'number') this.volume = clamp01(master);
    if (typeof music === 'number') this.musicVolume = clamp01(music);
    if (typeof sfx === 'number') this.sfxVolume = clamp01(sfx);
    if (this.master) this.master.gain.value = this.volume;
    if (this.musicBus) this.musicBus.gain.value = this.musicVolume;
    if (this.sfxBus) this.sfxBus.gain.value = this.sfxVolume;
  }

  setVolume(v) { this.setVolumes({ master: v }); }

  setDialogueDucking(on) {
    this.dialogueDucked = !!on;
    this._refreshDucking();
  }

  duckMusic(on = true) { this.setDialogueDucking(on); }

  _duckForJingle(seconds = 2.6) {
    this.jingleDucked = true;
    clearTimeout(this._jingleTimer);
    this._jingleTimer = setTimeout(() => {
      this.jingleDucked = false;
      this._refreshDucking();
    }, seconds * 1000);
    this._refreshDucking();
  }

  _refreshDucking() {
    this.musicDuckTarget = (this.dialogueDucked || this.jingleDucked) ? DUCK_GAIN : 1;
    if (!this.duckGain || !this.ctx) return;
    const now = this.ctx.currentTime;
    this.duckGain.gain.cancelScheduledValues(now);
    this.duckGain.gain.setTargetAtTime(this.musicDuckTarget, now, 0.25);
  }

  getGraphInfo() {
    if (!this.ready) return { ready: false, stations: STATIONS.map((s) => s.id) };
    return {
      ready: true,
      state: this.ctx.state,
      sampleRate: this.ctx.sampleRate,
      nodes: {
        master: !!this.master,
        compressor: !!this.comp,
        musicBus: !!this.musicBus,
        sfxBus: !!this.sfxBus,
        duck: !!this.duckGain,
        ambience: !!this._ambience,
      },
      gains: {
        master: this.master.gain.value,
        music: this.musicBus.gain.value,
        sfx: this.sfxBus.gain.value,
        duck: this.duckGain.gain.value,
      },
      stations: STATIONS.map((s) => ({ id: s.id, name: s.name, bpm: s.bpm })),
      current: this.station.id,
      duckTarget: this.musicDuckTarget,
    };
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
    if (!Number.isFinite(freq) || !Number.isFinite(t0)) return;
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

  _noise({ dur = 0.2, gain = 0.2, freq = 1200, freqEnd = null, type = 'lowpass', t = 0, bus = null, q = 0.8 }) {
    if (!this.ready) return;
    const ctx = this.ctx;
    const t0 = ctx.currentTime + t;
    if (!Number.isFinite(freq) || !Number.isFinite(t0)) return;
    const src = ctx.createBufferSource();
    src.buffer = this.noiseBuf;
    src.loop = true;
    const f = ctx.createBiquadFilter();
    f.type = type; f.frequency.setValueAtTime(freq, t0); f.Q.value = q;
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
        this.footstep();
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
      case 'uiHover':
        this._tone({ type: 'sine', freq: 1480, dur: 0.025, gain: 0.022 });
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
        this._duckForJingle(2.6);
        break;
      case 'wasted':
        this._tone({ type: 'sawtooth', freq: 220, freqEnd: 55, dur: 1.4, gain: 0.25, filter: { freq: 900 } });
        break;
      default: break;
    }
  }

  footstep({ intensity = 1, sprint = false } = {}) {
    if (!this.ready) return;
    const k = clamp01(intensity);
    const scuff = (sprint ? 1120 : 860) * (0.92 + Math.random() * 0.16);
    this._noise({ dur: 0.045, gain: 0.04 + k * 0.04, freq: scuff, freqEnd: 260 });
    this._tone({ type: 'sine', freq: 96, freqEnd: 52, dur: 0.07, gain: 0.03 + k * 0.035 });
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

  setTyreScreech(level = 0) {
    const k = clamp01(level);
    this._tyreLevel = k;
    if (!this.ready) return;
    if (!this._tyre) {
      if (k <= 0) return;
      const ctx = this.ctx;
      const src = ctx.createBufferSource(); src.buffer = this.noiseBuf; src.loop = true;
      const f = ctx.createBiquadFilter(); f.type = 'bandpass'; f.frequency.value = 2100; f.Q.value = 4.5;
      const g = ctx.createGain(); g.gain.value = 0.0001;
      src.connect(f); f.connect(g); g.connect(this.sfxBus); src.start();
      this._tyre = { g, f };
    }
    const t = this.ctx.currentTime;
    this._tyre.g.gain.setTargetAtTime(k > 0 ? 0.03 + k * 0.11 : 0.0001, t, 0.05);
    this._tyre.f.frequency.setTargetAtTime(1700 + k * 1300, t, 0.08);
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

  // ---- city ambience bed ----
  _buildAmbience() {
    if (!this.ready || this._ambience) return;
    const ctx = this.ctx;
    const src = ctx.createBufferSource(); src.buffer = this.noiseBuf; src.loop = true;
    const lp = ctx.createBiquadFilter(); lp.type = 'lowpass'; lp.frequency.value = 150; lp.Q.value = 0.7;
    const g = ctx.createGain(); g.gain.value = 0.0001;
    const lfo = ctx.createOscillator(); lfo.type = 'sine'; lfo.frequency.value = 0.07;
    const lfoGain = ctx.createGain(); lfoGain.gain.value = 0.01;
    lfo.connect(lfoGain); lfoGain.connect(g.gain);
    src.connect(lp); lp.connect(g); g.connect(this.sfxBus);
    src.start(); lfo.start();
    this._ambience = { g, src, lfo, level: 0 };
    this._ambience.timer = setInterval(() => this._distantSiren(), 11000);
  }

  startAmbience() {
    this._ambienceWanted = true;
    if (!this.ready) return;
    this._buildAmbience();
    if (!this._ambience) return;
    this._ambience.level = 1;
    this._ambience.g.gain.setTargetAtTime(0.05, this.ctx.currentTime, 0.9);
    if (!this._ambience.timer) this._ambience.timer = setInterval(() => this._distantSiren(), 11000);
    if (!this._ambience.introTimer) {
      this._ambience.introTimer = setTimeout(() => {
        this._ambience.introTimer = null;
        this._distantSiren();
      }, 2200);
    }
  }

  stopAmbience() {
    this._ambienceWanted = false;
    if (!this._ambience || !this.ready) return;
    this._ambience.level = 0;
    this._ambience.g.gain.setTargetAtTime(0.0001, this.ctx.currentTime, 0.6);
    clearInterval(this._ambience.timer);
    clearTimeout(this._ambience.introTimer);
    this._ambience.timer = null;
    this._ambience.introTimer = null;
  }

  _distantSiren() {
    if (!this.ready || !this._ambience || this._ambience.level <= 0) return;
    const ctx = this.ctx;
    const now = ctx.currentTime;
    const osc = ctx.createOscillator(); osc.type = 'sine';
    osc.frequency.value = 620 + Math.random() * 180;
    const lfo = ctx.createOscillator(); lfo.type = 'sine';
    lfo.frequency.value = 0.55 + Math.random() * 0.3;
    const lfoGain = ctx.createGain(); lfoGain.gain.value = 90;
    lfo.connect(lfoGain); lfoGain.connect(osc.frequency);
    const f = ctx.createBiquadFilter(); f.type = 'lowpass'; f.frequency.value = 1100; f.Q.value = 0.6;
    const g = ctx.createGain();
    g.gain.setValueAtTime(0.0001, now);
    g.gain.exponentialRampToValueAtTime(0.022, now + 0.8);
    g.gain.exponentialRampToValueAtTime(0.0001, now + 3.2);
    let out = g;
    if (ctx.createStereoPanner) {
      const pan = ctx.createStereoPanner();
      pan.pan.value = Math.random() * 1.8 - 0.9;
      g.connect(pan); out = pan;
    }
    out.connect(this.sfxBus);
    osc.connect(f); f.connect(g);
    osc.start(now); lfo.start(now);
    osc.stop(now + 3.4); lfo.stop(now + 3.4);
  }

  // ---- radio stations ----
  get stations() { return STATIONS; }
  get station() { return STATIONS[this.stationIndex] || STATIONS[0]; }
  get stationName() { return this.station.name; }
  get stationShort() { return this.station.short; }

  setStation(value) {
    let index = typeof value === 'number'
      ? value
      : STATIONS.findIndex((s) => s.id === value || s.short === String(value).toUpperCase() || s.name === value);
    if (index < 0) index = 0;
    index = ((index % STATIONS.length) + STATIONS.length) % STATIONS.length;
    if (index === this.stationIndex) return this.station;
    this.stationIndex = index;
    this._step = 0;
    this._nextNoteTime = this.ready ? this.ctx.currentTime + 0.06 : 0;
    return this.station;
  }

  nextStation() { return this.setStation(this.stationIndex + 1); }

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
    const stepDur = 60 / this.station.bpm / 4; // 16th notes
    while (this._nextNoteTime < this.ctx.currentTime + 0.22) {
      this._playStep(this._step, this._nextNoteTime - this.ctx.currentTime);
      this._nextNoteTime += stepDur;
      this._step = (this._step + 1) % 64;
    }
  }

  _playStep(step, t) {
    const station = this.station;
    const bar = Math.floor(step / 16) % station.chords.length;
    const s16 = step % 16;
    const chord = station.chords[bar];
    const hit = (mask) => !!mask && /[x\d]/.test(mask[s16] || '');

    if (station.pad && s16 === 0) {
      const detunes = station.pad.detunes || [0];
      for (const freq of chord) {
        for (const detune of detunes) {
          this._tone({
            type: station.pad.type, freq, dur: station.pad.dur,
            gain: station.pad.gain / detunes.length, bus: this.musicBus, t, detune,
            filter: station.pad.filter,
          });
        }
      }
    }

    if (station.bass && hit(station.bass.mask)) {
      const bass = station.bass;
      let freq = station.bassRoots[bar] * (bass.oct ?? 0.5);
      if (bass.altOct && s16 % 2 === 1) freq *= 2;
      this._tone({ type: bass.type, freq, dur: bass.dur, gain: bass.gain, bus: this.musicBus, t, filter: bass.filter });
    }

    if (station.stab && hit(station.stab.mask)) {
      const freq = chord[(bar + s16) % chord.length] * 2;
      this._tone({ type: station.stab.type, freq, dur: station.stab.dur, gain: station.stab.gain, bus: this.musicBus, t, filter: station.stab.filter });
    }

    if (station.arp && hit(station.arp.mask)) {
      const arp = station.arp;
      const idx = Number(arp.mask[s16]);
      const freq = chord[idx % chord.length] * (arp.oct || 2);
      this._tone({ type: arp.type, freq, dur: arp.dur, gain: arp.gain, bus: this.musicBus, t, filter: arp.filter });
    }

    if (station.kick && hit(station.kick.mask)) {
      this._tone({ type: 'sine', freq: 120, freqEnd: 42, dur: 0.24, gain: station.kick.gain, bus: this.musicBus, t });
    }
    if (station.snare && hit(station.snare.mask)) {
      this._noise({
        dur: 0.14, gain: station.snare.gain, freq: station.snare.freq, freqEnd: station.snare.freqEnd,
        type: station.snare.type || 'highpass', bus: this.musicBus, t,
      });
    }
    if (station.hat && hit(station.hat.mask)) {
      this._noise({ dur: 0.03, gain: station.hat.gain, freq: 7000, type: 'highpass', bus: this.musicBus, t });
    }
  }
}
