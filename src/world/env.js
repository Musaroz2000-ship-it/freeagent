import * as THREE from 'three';

const SKY_KEYS = [
  { h: 0, top: 0x04050e, hor: 0x0a1024, amb: 0x1a2440, sun: 0x334466, sunI: 0.12, night: 1 },
  { h: 4.5, top: 0x05060f, hor: 0x14102c, amb: 0x1c2440, sun: 0x445577, sunI: 0.12, night: 0.9 },
  { h: 6, top: 0x2a2350, hor: 0xff7a5c, amb: 0x4a3a55, sun: 0xffa070, sunI: 0.7, night: 0.45 },
  { h: 8, top: 0x3a7bd5, hor: 0xbcd8f0, amb: 0x8fa8c8, sun: 0xfff2d8, sunI: 1.5, night: 0 },
  { h: 12, top: 0x2f6fd0, hor: 0xa8c8ee, amb: 0x9db8d8, sun: 0xffffff, sunI: 1.9, night: 0 },
  { h: 16.5, top: 0x3b5a9a, hor: 0xf0b080, amb: 0x9a8a90, sun: 0xffd9a0, sunI: 1.4, night: 0 },
  { h: 18.5, top: 0x2a1f55, hor: 0xff6a6a, amb: 0x5a3a5a, sun: 0xff8866, sunI: 0.65, night: 0.25 },
  { h: 20, top: 0x120e2a, hor: 0x7a1a52, amb: 0x2c2244, sun: 0x775588, sunI: 0.2, night: 0.75 },
  { h: 22, top: 0x06071a, hor: 0x14102c, amb: 0x1c2440, sun: 0x334466, sunI: 0.12, night: 1 },
  { h: 24, top: 0x04050e, hor: 0x0a1024, amb: 0x1a2440, sun: 0x334466, sunI: 0.12, night: 1 },
];

const _sky = {
  top: new THREE.Color(), hor: new THREE.Color(), amb: new THREE.Color(), sun: new THREE.Color(), tmp: new THREE.Color(),
};
const WHITE = new THREE.Color(0xffffff);

function skyState(hour) {
  let a = SKY_KEYS[0], b = SKY_KEYS[SKY_KEYS.length - 1];
  for (let i = 0; i < SKY_KEYS.length - 1; i++) {
    if (hour >= SKY_KEYS[i].h && hour <= SKY_KEYS[i + 1].h) { a = SKY_KEYS[i]; b = SKY_KEYS[i + 1]; break; }
  }
  const t = b.h === a.h ? 0 : (hour - a.h) / (b.h - a.h);
  return {
    top: _sky.top.set(a.top).lerp(_sky.tmp.set(b.top), t),
    hor: _sky.hor.set(a.hor).lerp(_sky.tmp.set(b.hor), t),
    amb: _sky.amb.set(a.amb).lerp(_sky.tmp.set(b.amb), t),
    sun: _sky.sun.set(a.sun).lerp(_sky.tmp.set(b.sun), t),
    sunI: THREE.MathUtils.lerp(a.sunI, b.sunI, t),
    night: THREE.MathUtils.lerp(a.night, b.night, t),
  };
}

export class Environment {
  constructor(scene, quality = 'high') {
    this.scene = scene;
    this.quality = quality;
    this.weather = 'clear';
    this.weatherTimer = 90 + Math.random() * 120;
    this.rainIntensity = 0;

    this.skyMat = new THREE.ShaderMaterial({
      side: THREE.BackSide,
      depthWrite: false,
      uniforms: {
        topColor: { value: new THREE.Color(0x04050e) },
        bottomColor: { value: new THREE.Color(0x0a1024) },
        offset: { value: 20 },
        exponent: { value: 0.7 },
      },
      vertexShader: `varying vec3 vWorldPosition;
        void main(){ vec4 wp = modelMatrix * vec4(position,1.0); vWorldPosition = wp.xyz;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.0); }`,
      fragmentShader: `uniform vec3 topColor; uniform vec3 bottomColor; uniform float offset; uniform float exponent;
        varying vec3 vWorldPosition;
        void main(){ float h = normalize(vWorldPosition + vec3(0.0,offset,0.0)).y;
        gl_FragColor = vec4(mix(bottomColor, topColor, max(pow(max(h,0.0), exponent), 0.0)), 1.0); }`,
    });
    this.sky = new THREE.Mesh(new THREE.SphereGeometry(1800, 32, 20), this.skyMat);
    scene.add(this.sky);

    // stars
    const starGeo = new THREE.BufferGeometry();
    const starPos = new Float32Array(1400 * 3);
    for (let i = 0; i < 1400; i++) {
      const r = 1500, th = Math.random() * Math.PI * 2, ph = Math.acos(Math.random() * 0.9 + 0.05);
      starPos[i * 3] = r * Math.sin(ph) * Math.cos(th);
      starPos[i * 3 + 1] = r * Math.cos(ph) + 100;
      starPos[i * 3 + 2] = r * Math.sin(ph) * Math.sin(th);
    }
    starGeo.setAttribute('position', new THREE.BufferAttribute(starPos, 3));
    this.starMat = new THREE.PointsMaterial({ color: 0xcfe8ff, size: 2.2, sizeAttenuation: false, transparent: true, opacity: 0 });
    this.stars = new THREE.Points(starGeo, this.starMat);
    scene.add(this.stars);

    this.hemi = new THREE.HemisphereLight(0x9db8d8, 0x2a2a34, 1.0);
    scene.add(this.hemi);
    this.ambient = new THREE.AmbientLight(0x5a6a8a, 0.35);
    scene.add(this.ambient);

    this.sun = new THREE.DirectionalLight(0xffffff, 1.6);
    this.sun.castShadow = quality !== 'low';
    this.sun.shadow.bias = -0.0006;
    scene.add(this.sun);
    scene.add(this.sun.target);

    this.fogColor = new THREE.Color(0x8fa8c8);
    this.baseFogDensity = 0.0016;
    scene.fog = new THREE.FogExp2(this.fogColor.getHex(), this.baseFogDensity);

    this.rain = this._makeRain();
    scene.add(this.rain);

    this.lightning = 0;
    this.time = 0;
    this.applyQuality(quality);
  }

  // Single cascade with a tight camera around the player. Shrinking the
  // shadow map / frustum is the cheapest way to cut GPU cost on mid-range cards.
  applyQuality(quality) {
    this.quality = quality;
    const high = quality === 'high';
    const size = high ? 1536 : 1024;
    const area = high ? 100 : 80;
    const shadow = this.sun.shadow;
    if (shadow.mapSize.x !== size) {
      shadow.mapSize.set(size, size);
      shadow.map?.dispose();
      shadow.map = null;
    }
    const cam = shadow.camera;
    cam.left = -area; cam.right = area; cam.top = area; cam.bottom = -area;
    cam.near = 1; cam.far = 260;
    cam.updateProjectionMatrix();
    this.baseFogDensity = quality === 'low' ? 0.006 : 0.0016;
    this._applyFog();
  }

  setShadows(enabled) {
    this.sun.castShadow = enabled;
  }

  _applyFog() {
    const density = this.weather === 'fog' ? 0.012 : this.weather === 'rain' ? 0.004 : this.baseFogDensity;
    this.scene.fog.density = density;
  }

  _makeRain() {
    const count = 2600;
    const geo = new THREE.BufferGeometry();
    const pos = new Float32Array(count * 3);
    for (let i = 0; i < count; i++) {
      pos[i * 3] = (Math.random() - 0.5) * 120;
      pos[i * 3 + 1] = Math.random() * 60;
      pos[i * 3 + 2] = (Math.random() - 0.5) * 120;
    }
    geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    const mat = new THREE.PointsMaterial({ color: 0x9fd4ff, size: 0.35, transparent: true, opacity: 0.6 });
    const points = new THREE.Points(geo, mat);
    points.visible = false;
    points.frustumCulled = false;
    return points;
  }

  setWeather(type) {
    this.weather = type;
    this.rain.visible = type === 'rain' || type === 'storm';
    this.rainIntensity = type === 'rain' ? 1 : type === 'storm' ? 1.4 : 0;
    this._applyFog();
  }

  update(dt, hour, camera, playerPos) {
    this.time += dt;
    const st = skyState(hour);
    this.nightFactor = st.night;
    this.skyMat.uniforms.topColor.value.copy(st.top);
    this.skyMat.uniforms.bottomColor.value.copy(st.hor);
    this.hemi.color.copy(st.amb);
    this.hemi.intensity = 0.55 + (1 - st.night) * 0.8;
    this.ambient.intensity = 0.28 + st.night * 0.3;
    this.sun.color.copy(st.sun);
    this.sun.intensity = st.sunI;
    this.starMat.opacity = Math.max(0, st.night - 0.35) * 0.9;

    const az = ((hour - 6) / 12) * Math.PI + 0.55;
    const sunDist = 170;
    this.sun.position.set(
      (playerPos?.x || 0) + Math.cos(az) * sunDist,
      95 + Math.max(0, Math.sin(((hour - 6) / 12) * Math.PI)) * 70,
      (playerPos?.z || 0) + Math.sin(az) * sunDist
    );
    this.sun.target.position.set(playerPos?.x || 0, 0, playerPos?.z || 0);
    this.sun.target.updateMatrixWorld();

    this.sky.position.copy(camera.position);
    this.stars.position.copy(camera.position);

    // fog tint follows horizon
    this.scene.fog.color.copy(st.hor).lerp(WHITE, 0.15);

    // weather cycling
    this.weatherTimer -= dt;
    if (this.weatherTimer <= 0) {
      const roll = Math.random();
      const next = roll < 0.55 ? 'clear' : roll < 0.82 ? 'rain' : roll < 0.93 ? 'fog' : 'storm';
      this.setWeather(next);
      this.weatherTimer = 80 + Math.random() * 140;
    }

    if (this.rain.visible) {
      const arr = this.rain.geometry.attributes.position.array;
      const speed = this.weather === 'storm' ? 55 : 34;
      for (let i = 0; i < arr.length; i += 3) {
        arr[i + 1] -= speed * dt;
        if (arr[i + 1] < 0) {
          arr[i + 1] = 55 + Math.random() * 10;
          arr[i] = (Math.random() - 0.5) * 120;
          arr[i + 2] = (Math.random() - 0.5) * 120;
        }
      }
      this.rain.geometry.attributes.position.needsUpdate = true;
      this.rain.position.set(camera.position.x, 0, camera.position.z);
      this.rain.material.opacity = this.weather === 'storm' ? 0.8 : 0.55;
    }

    // occasional lightning in a storm
    if (this.weather === 'storm') {
      if (Math.random() < dt * 0.08) this.lightning = 1;
    }
    if (this.lightning > 0) {
      this.lightning = Math.max(0, this.lightning - dt * 3);
      this.hemi.intensity += this.lightning * 1.6;
    }

    return { nightFactor: st.night, weather: this.weather };
  }
}
