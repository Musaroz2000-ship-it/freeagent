import * as THREE from 'three';

export const CITY = {
  half: 800,
  block: 150,
  roadHalf: 11,
  sidewalk: 5,
  gridN: 10,
  roadY: 0.02,
};

export function roadCoord(i) { return -CITY.half + i * CITY.block + CITY.block / 2; }

export function districtAt(x, z) {
  if (x < -620) return 'BEACH';
  if (z < -380 && Math.abs(x) < 520) return 'NORTHSIDE';
  if (x > 380 && z < 250) return 'INDUSTRIAL';
  if (z > 330) return 'DOCKS';
  if (Math.abs(x) < 330 && Math.abs(z) < 330) return 'DOWNTOWN';
  return 'SUBURBS';
}

export function isOnRoad(x, z) {
  const gx = ((x + CITY.half) % CITY.block + CITY.block) % CITY.block;
  const gz = ((z + CITY.half) % CITY.block + CITY.block) % CITY.block;
  const d = CITY.block / 2;
  return Math.abs(gx - d) < CITY.roadHalf + 1 || Math.abs(gz - d) < CITY.roadHalf + 1;
}

const RESERVED_BLOCKS = new Set([
  '5,5', // Neon Spire
  '5,6', // Ammu-Nation
  '6,5', // Threads
  '4,4', // Neon Autos
  '5,4', // Byte Burger
  '3,5', // Hospital
  '6,3', // Safehouse
  '3,3', // Garage
  '2,2', // Stadium
  '9,0', // Radio tower
]);

const BUILDING_COLORS = {
  DOWNTOWN: [0x5d6880, 0x67728c, 0x566074, 0x727c94, 0x616b84],
  NORTHSIDE: [0x7a6a72, 0x83727a, 0x6e6674, 0x8a7b7e, 0x766c7c],
  INDUSTRIAL: [0x6d727c, 0x7a7f88, 0x63686f, 0x827d72],
  DOCKS: [0x68737d, 0x747f89, 0x5d666f],
  SUBURBS: [0x7c7482, 0x877f7c, 0x737a86, 0x8b8188],
  BEACH: [0x8b8f99, 0x968f8a, 0x7f8792],
};

function makeWindowMaterial() {
  const mat = new THREE.MeshStandardMaterial({
    color: 0xffffff, roughness: 0.72, metalness: 0.18, vertexColors: false,
  });
  mat.onBeforeCompile = (shader) => {
    shader.uniforms.uNight = { value: 0 };
    shader.vertexShader = shader.vertexShader
      .replace('#include <common>', '#include <common>\nvarying vec3 vWPos;\nvarying vec3 vWNormal;')
      .replace('#include <project_vertex>', `#include <project_vertex>
        vec4 wp = vec4(transformed, 1.0);
        vec3 wn = objectNormal;
        #ifdef USE_INSTANCING
          wp = instanceMatrix * wp;
          wn = mat3(instanceMatrix) * wn;
        #endif
        vWPos = (modelMatrix * wp).xyz;
        vWNormal = normalize(mat3(modelMatrix) * wn);`);
    shader.fragmentShader = shader.fragmentShader
      .replace('#include <common>', '#include <common>\nvarying vec3 vWPos;\nvarying vec3 vWNormal;\nuniform float uNight;')
      .replace('#include <emissivemap_fragment>', `#include <emissivemap_fragment>
        if (uNight > 0.01) {
          float sideMask = 1.0 - step(0.6, abs(vWNormal.y));
          float gh = vWPos.x + vWPos.z;
          float cw = floor(gh / 3.2);
          float rw = floor(vWPos.y / 3.8);
          vec2 f = vec2(fract(gh / 3.2), fract(vWPos.y / 3.8));
          float win = step(0.16, f.x) * step(f.x, 0.84) * step(0.22, f.y) * step(f.y, 0.78);
          float lit = step(0.42, fract(sin(cw * 12.9898 + rw * 78.233) * 43758.5453));
          vec3 warm = mix(vec3(1.0, 0.78, 0.45), vec3(0.55, 0.85, 1.0), step(0.82, fract(sin(cw * 4.13 + rw * 2.71) * 91.7)));
          totalEmissiveRadiance += sideMask * win * lit * uNight * warm * 1.35;
        }
      `);
    mat.userData.shader = shader;
  };
  return mat;
}

function makeNeonSign(text, color = '#25f4ee', bg = '#120a20') {
  const c = document.createElement('canvas');
  c.width = 512; c.height = 128;
  const ctx = c.getContext('2d');
  ctx.fillStyle = bg; ctx.fillRect(0, 0, c.width, c.height);
  let fontSize = 74;
  ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  ctx.font = `bold ${fontSize}px Arial, sans-serif`;
  const maxW = c.width * 0.9;
  while (ctx.measureText(text).width > maxW && fontSize > 18) {
    fontSize -= 2;
    ctx.font = `bold ${fontSize}px Arial, sans-serif`;
  }
  ctx.shadowColor = color; ctx.shadowBlur = 26;
  ctx.fillStyle = color;
  ctx.fillText(text, c.width / 2, c.height / 2 + 4);
  ctx.shadowBlur = 10; ctx.fillStyle = '#ffffff';
  ctx.fillText(text, c.width / 2, c.height / 2 + 4);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

function groundTexture() {
  const size = 2048;
  const c = document.createElement('canvas');
  c.width = c.height = size;
  const ctx = c.getContext('2d');
  const scale = size / (CITY.half * 2);
  ctx.fillStyle = '#3f4654'; ctx.fillRect(0, 0, size, size);
  // sidewalks inside each block
  for (let i = 0; i < CITY.gridN; i++) {
    for (let j = 0; j < CITY.gridN; j++) {
      const cx = roadCoord(i), cz = roadCoord(j);
      const bx = (cx + CITY.half - (CITY.block - CITY.roadHalf * 2) / 2) * scale;
      const bz = (cz + CITY.half - (CITY.block - CITY.roadHalf * 2) / 2) * scale;
      const bw = (CITY.block - CITY.roadHalf * 2) * scale;
      ctx.fillStyle = '#616b80';
      ctx.fillRect(bx, bz, bw, bw);
      ctx.fillStyle = '#4f586a';
      ctx.fillRect(bx + 4, bz + 4, bw - 8, bw - 8);
    }
  }
  // roads
  ctx.strokeStyle = '#23262e'; ctx.lineWidth = CITY.roadHalf * 2 * scale;
  for (let i = 0; i <= CITY.gridN; i++) {
    const p = (roadCoord(i) - CITY.block / 2 + CITY.half) * scale;
    ctx.beginPath(); ctx.moveTo(p, 0); ctx.lineTo(p, size); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(0, p); ctx.lineTo(size, p); ctx.stroke();
  }
  // lane markings
  ctx.strokeStyle = 'rgba(230,220,140,.55)'; ctx.lineWidth = 1.6; ctx.setLineDash([14, 16]);
  for (let i = 0; i <= CITY.gridN; i++) {
    const p = (roadCoord(i) - CITY.block / 2 + CITY.half) * scale;
    ctx.beginPath(); ctx.moveTo(p, 0); ctx.lineTo(p, size); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(0, p); ctx.lineTo(size, p); ctx.stroke();
  }
  ctx.setLineDash([]);
  // crosswalks
  ctx.fillStyle = 'rgba(225,225,230,.5)';
  for (let i = 0; i <= CITY.gridN; i++) {
    for (let j = 0; j <= CITY.gridN; j++) {
      const x = (roadCoord(i) - CITY.block / 2 + CITY.half) * scale;
      const z = (roadCoord(j) - CITY.block / 2 + CITY.half) * scale;
      const r = CITY.roadHalf * scale;
      for (let k = -4; k <= 4; k++) {
        const off = k * 2.2 * scale;
        ctx.fillRect(x - r, z + off - 1, r * 2, 2 * scale * 0.8);
        ctx.fillRect(x + off - 1, z - r, 2 * scale * 0.8, r * 2);
      }
    }
  }
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 8;
  return tex;
}

export class City {
  constructor(scene, quality = 'high') {
    this.scene = scene;
    this.quality = quality;
    this.group = new THREE.Group();
    this.group.name = 'city';
    scene.add(this.group);
    this.colliders = [];
    this.colliderGrid = new Map();
    this._nearScratch = new Set();
    this.cellSize = 40;
    this.buildings = [];
    this.shops = [];
    this.props = [];
    this.landmarks = [];
    this.time = 0;
    this._nightMats = [];
    this.roadGraph = { nodes: [], edges: [] };
    this._buildGround();
    this._buildRoadGraph();
    this._buildBuildings();
    this._buildLandmarks();
    this._buildProps();
    this._buildShops();
  }

  // ---------- ground ----------
  _buildGround() {
    const g = new THREE.PlaneGeometry(CITY.half * 2, CITY.half * 2);
    const m = new THREE.MeshStandardMaterial({ map: groundTexture(), roughness: 0.92, metalness: 0.05, emissive: 0x1c2740, emissiveIntensity: 0 });
    this.groundMat = m;
    const mesh = new THREE.Mesh(g, m);
    mesh.rotation.x = -Math.PI / 2;
    mesh.receiveShadow = true;
    this.group.add(mesh);

    const water = new THREE.Mesh(
      new THREE.PlaneGeometry(4000, 4000),
      new THREE.MeshStandardMaterial({ color: 0x081a2c, roughness: 0.18, metalness: 0.75 })
    );
    water.rotation.x = -Math.PI / 2;
    water.position.y = -1.4;
    this.group.add(water);
    this.water = water;

    const sand = new THREE.Mesh(
      new THREE.PlaneGeometry(240, CITY.half * 2 + 400),
      new THREE.MeshStandardMaterial({ color: 0x9a8358, roughness: 1 })
    );
    sand.rotation.x = -Math.PI / 2;
    sand.position.set(-CITY.half - 120, -0.05, 0);
    sand.receiveShadow = true;
    this.group.add(sand);
  }

  // ---------- road graph ----------
  _buildRoadGraph() {
    const nodes = [];
    const idx = (i, j) => i * (CITY.gridN + 1) + j;
    for (let i = 0; i <= CITY.gridN; i++) {
      for (let j = 0; j <= CITY.gridN; j++) {
        nodes.push({ id: idx(i, j), i, j, x: -CITY.half + i * CITY.block, z: -CITY.half + j * CITY.block, neighbors: [] });
      }
    }
    for (let i = 0; i <= CITY.gridN; i++) {
      for (let j = 0; j <= CITY.gridN; j++) {
        const n = nodes[idx(i, j)];
        if (i < CITY.gridN) { const m = nodes[idx(i + 1, j)]; n.neighbors.push(m.id); m.neighbors.push(n.id); }
        if (j < CITY.gridN) { const m = nodes[idx(i, j + 1)]; n.neighbors.push(m.id); m.neighbors.push(n.id); }
      }
    }
    this.roadGraph = { nodes, idx };
  }

  nearestNode(x, z) {
    const i = Math.max(0, Math.min(CITY.gridN, Math.round((x + CITY.half) / CITY.block)));
    const j = Math.max(0, Math.min(CITY.gridN, Math.round((z + CITY.half) / CITY.block)));
    return this.roadGraph.nodes[this.roadGraph.idx(i, j)];
  }

  randomRoadNode(minDist = 0, from = null, maxDist = 1e9) {
    const nodes = this.roadGraph.nodes;
    for (let t = 0; t < 60; t++) {
      const n = nodes[(Math.random() * nodes.length) | 0];
      if (!from) return n;
      const d = Math.hypot(n.x - from.x, n.z - from.z);
      if (d >= minDist && d <= maxDist) return n;
    }
    return nodes[(Math.random() * nodes.length) | 0];
  }

  // ---------- collision ----------
  _cellKey(cx, cz) { return (cx + 1024) * 4096 + (cz + 1024); }

  addCollider(minX, maxX, minZ, maxZ, height, tag = 'building') {
    const c = { minX, maxX, minZ, maxZ, height, tag };
    this.colliders.push(c);
    const cs = this.cellSize;
    for (let x = Math.floor(minX / cs); x <= Math.floor(maxX / cs); x++) {
      for (let z = Math.floor(minZ / cs); z <= Math.floor(maxZ / cs); z++) {
        const k = this._cellKey(x, z);
        if (!this.colliderGrid.has(k)) this.colliderGrid.set(k, []);
        this.colliderGrid.get(k).push(c);
      }
    }
    return c;
  }

  nearbyColliders(x, z, r = 20) {
    const cs = this.cellSize;
    const out = this._nearScratch;
    out.clear();
    for (let cx = Math.floor((x - r) / cs); cx <= Math.floor((x + r) / cs); cx++) {
      for (let cz = Math.floor((z - r) / cs); cz <= Math.floor((z + r) / cs); cz++) {
        const arr = this.colliderGrid.get(this._cellKey(cx, cz));
        if (arr) for (const c of arr) out.add(c);
      }
    }
    return out;
  }

  circleCollide(pos, radius) {
    const hits = [];
    for (const c of this.nearbyColliders(pos.x, pos.z, radius + 4)) {
      const nx = Math.max(c.minX, Math.min(pos.x, c.maxX));
      const nz = Math.max(c.minZ, Math.min(pos.z, c.maxZ));
      const dx = pos.x - nx, dz = pos.z - nz;
      const d2 = dx * dx + dz * dz;
      if (d2 < radius * radius) {
        const d = Math.sqrt(d2) || 0.0001;
        hits.push({ collider: c, nx: dx / d, nz: dz / d, depth: radius - d });
      }
    }
    return hits;
  }

  // ---------- buildings ----------
  _buildBuildings() {
    const mat = makeWindowMaterial();
    this.windowMat = mat;
    this._nightMats.push(mat);
    const boxes = [];
    const geoms = { box: new THREE.BoxGeometry(1, 1, 1) };
    const counts = {};
    const addBuilding = (cx, cz, w, d, h, color, tag = 'building') => {
      boxes.push({ x: cx, y: h / 2, z: cz, w, h, d, color });
      this.addCollider(cx - w / 2, cx + w / 2, cz - d / 2, cz + d / 2, h, tag);
      this.buildings.push({ x: cx, z: cz, w, d, h });
    };

    for (let i = 0; i < CITY.gridN; i++) {
      for (let j = 0; j < CITY.gridN; j++) {
        const cx = roadCoord(i), cz = roadCoord(j);
        if (RESERVED_BLOCKS.has(`${i},${j}`)) continue;
        const district = districtAt(cx, cz);
        const colors = BUILDING_COLORS[district] || BUILDING_COLORS.SUBURBS;
        const inner = CITY.block - CITY.roadHalf * 2 - CITY.sidewalk * 2 - 8;
        if (district === 'DOWNTOWN') {
          const n = 1 + ((i * 7 + j * 3) % 3);
          for (let k = 0; k < n; k++) {
            const w = 26 + Math.random() * 26, d = 26 + Math.random() * 26;
            const h = 40 + Math.random() * 95;
            const ox = (Math.random() - 0.5) * (inner - w);
            const oz = (Math.random() - 0.5) * (inner - d);
            addBuilding(cx + ox, cz + oz, w, d, h, colors[(Math.random() * colors.length) | 0]);
          }
        } else if (district === 'INDUSTRIAL' || district === 'DOCKS') {
          const w = 55 + Math.random() * 40, d = 55 + Math.random() * 40;
          const h = 8 + Math.random() * 12;
          addBuilding(cx, cz, Math.min(w, inner), Math.min(d, inner), h, colors[(Math.random() * colors.length) | 0]);
          if (district === 'DOCKS' && Math.random() < 0.5) {
            addBuilding(cx + inner / 3, cz - inner / 3, 10, 10, 22, 0x2c3238);
          }
        } else {
          const n = district === 'NORTHSIDE' || district === 'SUBURBS' ? 3 : 2;
          for (let k = 0; k < n; k++) {
            const w = 16 + Math.random() * 14, d = 16 + Math.random() * 14;
            const h = 7 + Math.random() * 10;
            const ox = (Math.random() - 0.5) * (inner - w);
            const oz = (Math.random() - 0.5) * (inner - d);
            addBuilding(cx + ox, cz + oz, w, d, h, colors[(Math.random() * colors.length) | 0]);
          }
        }
      }
    }
    counts.box = boxes.length;
    const inst = new THREE.InstancedMesh(geoms.box, mat, boxes.length);
    const m4 = new THREE.Matrix4();
    const col = new THREE.Color();
    boxes.forEach((b, i) => {
      m4.makeScale(b.w, b.h, b.d);
      m4.setPosition(b.x, b.y, b.z);
      inst.setMatrixAt(i, m4);
      col.setHex(b.color);
      inst.setColorAt(i, col);
    });
    inst.instanceMatrix.needsUpdate = true;
    inst.castShadow = true;
    inst.receiveShadow = true;
    this.group.add(inst);
    this.buildingMesh = inst;

    // neon edge strips on downtown towers
    const tall = boxes.filter((b) => b.h > 55 && Math.abs(b.x) < 340 && Math.abs(b.z) < 340);
    if (tall.length) {
      const stripGeo = new THREE.BoxGeometry(0.35, 1, 0.35);
      const stripMat = new THREE.MeshBasicMaterial({ color: 0x25f4ee });
      const strips = new THREE.InstancedMesh(stripGeo, stripMat, tall.length * 4);
      const sc = new THREE.Color();
      let k = 0;
      for (const b of tall) {
        const col = Math.random() < 0.5 ? 0x25f4ee : 0xff2e88;
        for (const [sx, sz] of [[-1, -1], [-1, 1], [1, -1], [1, 1]]) {
          m4.makeScale(1, b.h * 0.92, 1);
          m4.setPosition(b.x + sx * (b.w / 2 + 0.2), b.h * 0.46, b.z + sz * (b.d / 2 + 0.2));
          strips.setMatrixAt(k, m4);
          sc.setHex(col);
          strips.setColorAt(k, sc);
          k++;
        }
      }
      strips.instanceMatrix.needsUpdate = true;
      this.group.add(strips);
      this._nightMats.push(stripMat);
    }

    // rooftop antennas
    const towers = boxes.filter((b) => b.h > 45);
    if (towers.length) {
      const antGeo = new THREE.CylinderGeometry(0.12, 0.2, 6, 4);
      const antMat = new THREE.MeshStandardMaterial({ color: 0x2a2f3a, metalness: 0.6, roughness: 0.5 });
      const ants = new THREE.InstancedMesh(antGeo, antMat, towers.length);
      towers.forEach((b, idx) => {
        m4.makeTranslation(b.x, b.h + 3, b.z);
        ants.setMatrixAt(idx, m4);
      });
      ants.instanceMatrix.needsUpdate = true;
      this.group.add(ants);
    }

    // rooftop billboards
    const ads = ['NEON FM', 'VICE COLA', 'SYNTH', '24/7', 'HOTEL', 'ARCADE', 'NOODLES'];
    const adCols = ['#25f4ee', '#ff2e88', '#ffd166', '#8b5cf6', '#8dffb0'];
    towers.slice(0, 14).forEach((b, idx) => {
      const tex = makeNeonSign(ads[idx % ads.length], adCols[idx % adCols.length], '#0a0614');
      const plane = new THREE.Mesh(new THREE.PlaneGeometry(16, 4),
        new THREE.MeshBasicMaterial({ map: tex, transparent: true, side: THREE.DoubleSide }));
      plane.position.set(b.x, b.h + 6, b.z);
      plane.rotation.y = Math.random() < 0.5 ? 0 : Math.PI / 2;
      this.group.add(plane);
    });
  }

  // ---------- landmarks ----------
  _buildLandmarks() {
    const add = (mesh, x, z, y = 0) => {
      mesh.position.set(x, y, z);
      this.group.add(mesh);
      return mesh;
    };
    // Neon Spire
    const spire = new THREE.Group();
    const tower = new THREE.Mesh(new THREE.CylinderGeometry(11, 16, 150, 8),
      new THREE.MeshStandardMaterial({ color: 0x2a3348, roughness: 0.4, metalness: 0.6 }));
    tower.position.y = 75; tower.castShadow = true;
    spire.add(tower);
    const crown = new THREE.Mesh(new THREE.CylinderGeometry(2, 9, 26, 8),
      new THREE.MeshStandardMaterial({ color: 0x354060, roughness: 0.3, metalness: 0.7, emissive: 0x25f4ee, emissiveIntensity: 0.6 }));
    crown.position.y = 163; spire.add(crown);
    const ring = new THREE.Mesh(new THREE.TorusGeometry(18, 0.8, 8, 48),
      new THREE.MeshStandardMaterial({ color: 0x25f4ee, emissive: 0x25f4ee, emissiveIntensity: 1.6 }));
    ring.rotation.x = Math.PI / 2; ring.position.y = 120; spire.add(ring);
    this._nightMats.push(crown.material);
    add(spire, 75, 75);
    this.addCollider(59, 91, 59, 91, 150, 'landmark');
    this.landmarks.push({ name: 'NEON SPIRE', x: 75, z: 75 });

    const sign = new THREE.Mesh(new THREE.PlaneGeometry(60, 15),
      new THREE.MeshBasicMaterial({ map: makeNeonSign('NEON CITY', '#25f4ee'), transparent: true, side: THREE.DoubleSide }));
    sign.position.set(0, 108, 17.5);
    spire.add(sign);

    // Ferris wheel (beach)
    const wheel = new THREE.Group();
    const rim = new THREE.Mesh(new THREE.TorusGeometry(34, 1.1, 8, 64),
      new THREE.MeshStandardMaterial({ color: 0xff2e88, emissive: 0xff2e88, emissiveIntensity: 1.2, metalness: 0.5, roughness: 0.4 }));
    wheel.add(rim);
    for (let k = 0; k < 12; k++) {
      const spoke = new THREE.Mesh(new THREE.BoxGeometry(0.6, 68, 0.6),
        new THREE.MeshStandardMaterial({ color: 0x8b5cf6, emissive: 0x8b5cf6, emissiveIntensity: 0.8 }));
      spoke.rotation.z = (k / 12) * Math.PI * 2;
      wheel.add(spoke);
    }
    wheel.position.set(-740, 38, 240);
    wheel.rotation.y = Math.PI / 2;
    this.group.add(wheel);
    this.wheel = wheel;
    this._nightMats.push(rim.material);
    const base = new THREE.Mesh(new THREE.BoxGeometry(8, 40, 8),
      new THREE.MeshStandardMaterial({ color: 0x333a48 }));
    base.position.set(-740, 20, 240); this.group.add(base);
    this.addCollider(-748, -732, 232, 248, 40, 'landmark');

    // Radio tower
    const radio = new THREE.Group();
    const mast = new THREE.Mesh(new THREE.CylinderGeometry(0.8, 3, 120, 6),
      new THREE.MeshStandardMaterial({ color: 0x555c66, metalness: 0.8, roughness: 0.4 }));
    mast.position.y = 60; radio.add(mast);
    const beacon = new THREE.Mesh(new THREE.SphereGeometry(2.2, 12, 12),
      new THREE.MeshStandardMaterial({ color: 0xff2244, emissive: 0xff2244, emissiveIntensity: 2 }));
    beacon.position.y = 122; radio.add(beacon);
    this._nightMats.push(beacon.material);
    add(radio, 675, -675);
    this.addCollider(669, 681, -681, -669, 120, 'landmark');

    // Stadium
    const stadium = new THREE.Mesh(new THREE.CylinderGeometry(52, 58, 22, 24, 1, true),
      new THREE.MeshStandardMaterial({ color: 0x3d4353, side: THREE.DoubleSide, roughness: 0.8 }));
    stadium.position.set(-525, 11, -525);
    stadium.castShadow = true;
    this.group.add(stadium);
    this.addCollider(-583, -467, -583, -467, 22, 'landmark');

    // Port cranes
    for (let k = 0; k < 2; k++) {
      const crane = new THREE.Group();
      const beam = new THREE.Mesh(new THREE.BoxGeometry(3, 44, 3),
        new THREE.MeshStandardMaterial({ color: 0xd8a018, roughness: 0.6 }));
      beam.position.y = 22; crane.add(beam);
      const arm = new THREE.Mesh(new THREE.BoxGeometry(48, 2.4, 2.4),
        new THREE.MeshStandardMaterial({ color: 0xd8a018, roughness: 0.6 }));
      arm.position.set(16, 44, 0); crane.add(arm);
      crane.position.set(560 + k * 90, 0, 690);
      this.group.add(crane);
      this.addCollider(556 + k * 90, 564 + k * 90, 686, 694, 44, 'landmark');
    }

    // Neon arch over the main street
    const arch = new THREE.Group();
    const postMat = new THREE.MeshStandardMaterial({ color: 0x222836, metalness: 0.6, roughness: 0.5 });
    for (const sx of [-13, 13]) {
      const post = new THREE.Mesh(new THREE.BoxGeometry(1.6, 18, 1.6), postMat);
      post.position.set(sx, 9, 0); arch.add(post);
    }
    const top = new THREE.Mesh(new THREE.BoxGeometry(28, 1.4, 1.4), postMat);
    top.position.y = 18; arch.add(top);
    const archSign = new THREE.Mesh(new THREE.PlaneGeometry(26, 6.5),
      new THREE.MeshBasicMaterial({ map: makeNeonSign('DOWNTOWN', '#ff2e88', '#0c0614'), transparent: true, side: THREE.DoubleSide }));
    archSign.position.set(0, 14, 0.5); arch.add(archSign);
    arch.position.set(0, 0, -150);
    this.group.add(arch);
  }

  // ---------- props ----------
  _buildProps() {
    const lampPositions = [];
    const treePositions = [];
    const benchPositions = [];
    const containerPositions = [];

    for (let i = 0; i <= CITY.gridN; i++) {
      for (let j = 0; j <= CITY.gridN; j++) {
        const x = -CITY.half + i * CITY.block;
        const z = -CITY.half + j * CITY.block;
        for (const [ox, oz] of [[-CITY.roadHalf - 3, -CITY.roadHalf - 3], [CITY.roadHalf + 3, CITY.roadHalf + 3]]) {
          if (Math.random() < 0.75) lampPositions.push([x + ox, z + oz]);
        }
        if (i < CITY.gridN && j < CITY.gridN) {
          const bx = x + CITY.block / 2, bz = z + CITY.block / 2;
          lampPositions.push([bx, z + CITY.roadHalf + 3]);
          lampPositions.push([x + CITY.roadHalf + 3, bz]);
        }
        if (districtAt(x, z) === 'DOWNTOWN' && Math.random() < 0.4) {
          benchPositions.push([x + 16, z + 16]);
        }
      }
    }
    for (let k = 0; k < 260; k++) {
      const x = (Math.random() - 0.5) * 1500;
      const z = (Math.random() - 0.5) * 1500;
      if (isOnRoad(x, z)) continue;
      if (Math.abs(x) < 320 && Math.abs(z) < 320) continue;
      treePositions.push([x, z]);
    }
    for (let k = 0; k < 90; k++) {
      const bx = Math.random() < 0.5 ? 525 : 675;
      const bz = Math.random() < 0.5 ? 525 : 675;
      containerPositions.push([bx + (Math.random() - 0.5) * 60, bz + (Math.random() - 0.5) * 60]);
    }

    const lampMat = new THREE.MeshStandardMaterial({ color: 0x2a2f3a, metalness: 0.7, roughness: 0.5 });
    const lampGlow = new THREE.MeshStandardMaterial({ color: 0xfff0c0, emissive: 0xffe0a0, emissiveIntensity: 0.25 });
    this._nightMats.push(lampGlow);
    const poleGeo = new THREE.CylinderGeometry(0.18, 0.26, 9, 6);
    const headGeo = new THREE.BoxGeometry(2.4, 0.35, 0.9);
    const poles = new THREE.InstancedMesh(poleGeo, lampMat, lampPositions.length);
    const heads = new THREE.InstancedMesh(headGeo, lampGlow, lampPositions.length);
    const m4 = new THREE.Matrix4();
    lampPositions.forEach(([x, z], k) => {
      m4.makeTranslation(x, 4.5, z); poles.setMatrixAt(k, m4);
      m4.makeTranslation(x, 9, z); heads.setMatrixAt(k, m4);
    });
    poles.instanceMatrix.needsUpdate = true; heads.instanceMatrix.needsUpdate = true;
    poles.castShadow = false; // thin props are not worth a shadow pass
    this.group.add(poles, heads);

    const poolTex = (() => {
      const c = document.createElement('canvas'); c.width = c.height = 128;
      const ctx = c.getContext('2d');
      const g = ctx.createRadialGradient(64, 64, 4, 64, 64, 62);
      g.addColorStop(0, 'rgba(255,220,150,0.85)');
      g.addColorStop(0.5, 'rgba(255,190,110,0.28)');
      g.addColorStop(1, 'rgba(255,180,90,0)');
      ctx.fillStyle = g; ctx.fillRect(0, 0, 128, 128);
      return new THREE.CanvasTexture(c);
    })();
    const poolMat = new THREE.MeshBasicMaterial({ map: poolTex, transparent: true, opacity: 0, depthWrite: false, blending: THREE.AdditiveBlending });
    const poolGeo = new THREE.PlaneGeometry(12, 12);
    const pools = new THREE.InstancedMesh(poolGeo, poolMat, lampPositions.length);
    lampPositions.forEach(([x, z], k) => {
      m4.makeRotationX(-Math.PI / 2);
      m4.setPosition(x, 0.06, z);
      pools.setMatrixAt(k, m4);
    });
    pools.instanceMatrix.needsUpdate = true;
    pools.renderOrder = 2;
    pools.visible = false; // only drawn at night
    this.group.add(pools);
    this.lightPools = poolMat;
    this.lightPoolMesh = pools;

    const trunkGeo = new THREE.CylinderGeometry(0.35, 0.5, 4.5, 6);
    const leafGeo = new THREE.ConeGeometry(3.2, 7, 7);
    const trunkMat = new THREE.MeshStandardMaterial({ color: 0x4a3524, roughness: 1 });
    const leafMat = new THREE.MeshStandardMaterial({ color: 0x2f5d3a, roughness: 1 });
    const trunks = new THREE.InstancedMesh(trunkGeo, trunkMat, treePositions.length);
    const leaves = new THREE.InstancedMesh(leafGeo, leafMat, treePositions.length);
    treePositions.forEach(([x, z], k) => {
      const s = 0.8 + Math.random() * 0.7;
      m4.makeScale(s, s, s); m4.setPosition(x, 2.2 * s, z); trunks.setMatrixAt(k, m4);
      m4.makeScale(s, s, s); m4.setPosition(x, 6.4 * s, z); leaves.setMatrixAt(k, m4);
    });
    trunks.instanceMatrix.needsUpdate = true; leaves.instanceMatrix.needsUpdate = true;
    trunks.castShadow = false; leaves.castShadow = true;
    this.group.add(trunks, leaves);

    const benchMat = new THREE.MeshStandardMaterial({ color: 0x5a4630, roughness: 0.9 });
    const benchGeo = new THREE.BoxGeometry(2.6, 0.5, 0.8);
    const benches = new THREE.InstancedMesh(benchGeo, benchMat, benchPositions.length);
    benchPositions.forEach(([x, z], k) => { m4.makeTranslation(x, 0.6, z); benches.setMatrixAt(k, m4); });
    benches.instanceMatrix.needsUpdate = true;
    this.group.add(benches);

    const contGeo = new THREE.BoxGeometry(12, 5.5, 5);
    const contMat = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.8 });
    const containers = new THREE.InstancedMesh(contGeo, contMat, containerPositions.length);
    const ccol = new THREE.Color();
    const palette = [0x2e6f8e, 0x8e3b2e, 0x2e8e5a, 0x8e7a2e, 0x5a2e8e];
    containerPositions.forEach(([x, z], k) => {
      m4.makeRotationY(Math.random() * Math.PI);
      m4.setPosition(x, 2.75 + (k % 2) * 0.2, z);
      containers.setMatrixAt(k, m4);
      ccol.setHex(palette[k % palette.length]);
      containers.setColorAt(k, ccol);
      this.addCollider(x - 6, x + 6, z - 3, z + 3, 5.5, 'prop');
    });
    containers.instanceMatrix.needsUpdate = true;
    this.group.add(containers);

    // palm trees along the beach
    const palmTrunk = new THREE.CylinderGeometry(0.35, 0.55, 9, 5);
    const palmLeaf = new THREE.ConeGeometry(4.2, 2.2, 6);
    const palmMat = new THREE.MeshStandardMaterial({ color: 0x3c6b3f, roughness: 1 });
    const palms = new THREE.InstancedMesh(palmTrunk, palmMat, 40);
    const palmCrowns = new THREE.InstancedMesh(palmLeaf, palmMat, 40);
    for (let k = 0; k < 40; k++) {
      const x = -CITY.half - 30 - Math.random() * 180;
      const z = -700 + Math.random() * 1400;
      m4.makeTranslation(x, 4.5, z); palms.setMatrixAt(k, m4);
      m4.makeTranslation(x, 9.6, z); palmCrowns.setMatrixAt(k, m4);
    }
    palms.instanceMatrix.needsUpdate = true; palmCrowns.instanceMatrix.needsUpdate = true;
    this.group.add(palms, palmCrowns);

    // traffic lights at downtown intersections (instanced: 2 draw calls total)
    const tlGeo = new THREE.BoxGeometry(0.5, 5.5, 0.5);
    const tlMat = new THREE.MeshStandardMaterial({ color: 0x1d222c });
    const tlLight = new THREE.MeshStandardMaterial({ color: 0x33ff77, emissive: 0x33ff77, emissiveIntensity: 0.8 });
    this._nightMats.push(tlLight);
    const tlPositions = [];
    for (let i = 1; i < CITY.gridN; i += 2) {
      for (let j = 1; j < CITY.gridN; j += 2) {
        tlPositions.push([-CITY.half + i * CITY.block + CITY.roadHalf + 1.5, -CITY.half + j * CITY.block + CITY.roadHalf + 1.5]);
      }
    }
    const tlPoles = new THREE.InstancedMesh(tlGeo, tlMat, tlPositions.length);
    const tlLights = new THREE.InstancedMesh(new THREE.SphereGeometry(0.3, 8, 8), tlLight, tlPositions.length);
    tlPositions.forEach(([x, z], k) => {
      m4.makeTranslation(x, 2.75, z); tlPoles.setMatrixAt(k, m4);
      m4.makeTranslation(x, 5.2, z); tlLights.setMatrixAt(k, m4);
    });
    tlPoles.instanceMatrix.needsUpdate = true; tlLights.instanceMatrix.needsUpdate = true;
    this.group.add(tlPoles, tlLights);
  }

  // ---------- shops / services ----------
  _buildShops() {
    const defs = [
      { id: 'ammunation', name: 'AMMU-NATION', x: 75, z: 225, type: 'weapon', color: '#ff2e88', desc: 'Weapons & ammo' },
      { id: 'threads', name: 'THREADS', x: 225, z: 75, type: 'clothes', color: '#25f4ee', desc: 'Clothing' },
      { id: 'autos', name: 'NEON AUTOS', x: -75, z: -75, type: 'cars', color: '#ffd166', desc: 'Vehicle dealership' },
      { id: 'burger', name: 'BYTE BURGER', x: 75, z: -75, type: 'food', color: '#8dffb0', desc: 'Food & medkits' },
      { id: 'hospital', name: 'ST. NEON HOSPITAL', x: -225, z: 75, type: 'hospital', color: '#25a9f4', desc: 'Healing' },
      { id: 'safehouse', name: 'SAFEHOUSE', x: 225, z: -225, type: 'safehouse', color: '#8b5cf6', desc: 'Your property' },
      { id: 'garage', name: 'GARAGE', x: -225, z: -225, type: 'garage', color: '#ff7a5c', desc: 'Mission drop-off' },
    ];
    const n = defs.length;
    const m4 = new THREE.Matrix4();
    const col = new THREE.Color();
    const bodyMat = new THREE.MeshStandardMaterial({ color: 0x262c38, roughness: 0.6, metalness: 0.3 });
    const bodies = new THREE.InstancedMesh(new THREE.BoxGeometry(16, 7, 12), bodyMat, n);
    const roofs = new THREE.InstancedMesh(new THREE.BoxGeometry(17.5, 0.6, 13.5),
      new THREE.MeshStandardMaterial({ color: 0x1a1f29 }), n);
    const markers = new THREE.InstancedMesh(new THREE.CylinderGeometry(1.6, 1.6, 0.4, 16),
      new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.55 }), n);
    bodies.castShadow = true;

    defs.forEach((d, i) => {
      m4.makeTranslation(d.x, 3.5, d.z); bodies.setMatrixAt(i, m4);
      m4.makeTranslation(d.x, 7.2, d.z); roofs.setMatrixAt(i, m4);
      m4.makeTranslation(d.x, 0.25, d.z + 9); markers.setMatrixAt(i, m4);
      markers.setColorAt(i, col.set(d.color));
      this.addCollider(d.x - 8, d.x + 8, d.z - 6, d.z + 6, 7, 'shop');
      const signMat = new THREE.MeshBasicMaterial({ map: makeNeonSign(d.name, d.color), transparent: true });
      const sign = new THREE.Mesh(new THREE.PlaneGeometry(14, 3.5), signMat);
      sign.position.set(d.x, 6.1, d.z + 6.05);
      const sign2 = sign.clone();
      sign2.rotation.y = Math.PI;
      sign2.position.z = d.z - 6.05;
      this.group.add(sign, sign2);
      this.shops.push({ ...d });
    });
    bodies.instanceMatrix.needsUpdate = true;
    roofs.instanceMatrix.needsUpdate = true;
    markers.instanceMatrix.needsUpdate = true;
    markers.instanceColor.needsUpdate = true;
    this.group.add(bodies, roofs, markers);
  }

  shopAt(x, z) {
    for (const s of this.shops) {
      if (Math.hypot(s.x - x, s.z - z) < 11) return s;
    }
    return null;
  }

  update(dt, nightFactor) {
    this.time += dt;
    // Emissive levels change slowly with the 12 minute day cycle; only refresh
    // materials when the night factor has moved meaningfully.
    if (Math.abs(nightFactor - (this._nightCached ?? -1)) > 0.01) {
      this._nightCached = nightFactor;
      for (const m of this._nightMats) {
        if (m.userData?.shader) { m.userData.shader.uniforms.uNight.value = nightFactor; continue; }
        if (m.emissiveIntensity === undefined) continue;
        if (m.userData.baseEmissive === undefined) m.userData.baseEmissive = m.emissiveIntensity;
        m.emissiveIntensity = m.userData.baseEmissive * (0.3 + nightFactor * 1.7);
      }
      if (this.windowMat.userData.shader) this.windowMat.userData.shader.uniforms.uNight.value = nightFactor;
      if (this.lightPools) this.lightPools.opacity = Math.min(1, Math.max(0, nightFactor - 0.15)) * 0.55;
      if (this.lightPoolMesh) this.lightPoolMesh.visible = nightFactor > 0.08;
      if (this.groundMat) this.groundMat.emissiveIntensity = Math.max(0, nightFactor - 0.1) * 0.55;
    }
    if (this.wheel) this.wheel.rotation.z += dt * 0.12;
  }
}
