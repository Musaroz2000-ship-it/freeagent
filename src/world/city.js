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

// Mission / service points that must stay walkable so the player can trigger them.
const PLAZA_KEEPOUT = [
  { x: 75, z: 120, r: 12 },   // Rex meeting spot at the Spire
  { x: -225, z: -225, r: 26 }, // garage delivery pad
  { x: -525, z: -525, r: 10 }, // stadium package
];

// Blocks are 150 wide; the road + sidewalk eat 16 on every side, so keep props 18 in.
const PLAZA_INSET = 18;
const PLAZA_HALF = CITY.block / 2 - PLAZA_INSET;

function hash2(a, b) {
  let h = (a * 374761393 + b * 668265263) | 0;
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  return (h ^ (h >>> 16)) >>> 0;
}

function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function reservedBlockAt(x, z) {
  const i = Math.floor((x + CITY.half) / CITY.block);
  const j = Math.floor((z + CITY.half) / CITY.block);
  return RESERVED_BLOCKS.has(`${i},${j}`);
}

// isOnRoad() treats block centres as road; this is the true roadway test used for props.
function isRoadway(x, z) {
  const gx = ((x + CITY.half) % CITY.block + CITY.block) % CITY.block;
  const gz = ((z + CITY.half) % CITY.block + CITY.block) % CITY.block;
  const edge = CITY.roadHalf + 2;
  return gx < edge || gx > CITY.block - edge || gz < edge || gz > CITY.block - edge;
}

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
        float sideMask = 1.0 - step(0.6, abs(vWNormal.y));
        float gh = vWPos.x + vWPos.z;
        float cw = floor(gh / 3.2);
        float rw = floor(vWPos.y / 3.8);
        vec2 f = vec2(fract(gh / 3.2), fract(vWPos.y / 3.8));
        float win = step(0.16, f.x) * step(f.x, 0.84) * step(0.22, f.y) * step(f.y, 0.78);
        float lit = step(0.42, fract(sin(cw * 12.9898 + rw * 78.233) * 43758.5453));
        vec3 warm = mix(vec3(1.0, 0.78, 0.45), vec3(0.55, 0.85, 1.0), step(0.82, fract(sin(cw * 4.13 + rw * 2.71) * 91.7)));
        totalEmissiveRadiance += sideMask * win * lit * uNight * warm * 1.35;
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
    this._buildShops();
    this._buildProps();
    this._buildPlazaDecals();
    this._buildWetReflections();
  }

  // ---------- ground ----------
  _buildGround() {
    const g = new THREE.PlaneGeometry(CITY.half * 2, CITY.half * 2);
    const m = new THREE.MeshStandardMaterial({ map: groundTexture(), roughness: 0.92, metalness: 0.05, emissive: 0x243052, emissiveIntensity: 0 });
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

  findPath(startId, goalId) {
    const nodes = this.roadGraph.nodes;
    if (startId === goalId) return [nodes[goalId]];
    const prev = new Map();
    const seen = new Set([startId]);
    const queue = [startId];
    while (queue.length) {
      const id = queue.shift();
      if (id === goalId) {
        const path = [];
        let cur = id;
        while (cur !== undefined) { path.push(nodes[cur]); cur = prev.get(cur); }
        return path.reverse();
      }
      for (const nb of nodes[id].neighbors) {
        if (seen.has(nb)) continue;
        seen.add(nb);
        prev.set(nb, id);
        queue.push(nb);
      }
    }
    return [nodes[goalId]];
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
  addCollider(minX, maxX, minZ, maxZ, height, tag = 'building') {
    const c = { minX, maxX, minZ, maxZ, height, tag };
    this.colliders.push(c);
    const cs = this.cellSize;
    for (let x = Math.floor(minX / cs); x <= Math.floor(maxX / cs); x++) {
      for (let z = Math.floor(minZ / cs); z <= Math.floor(maxZ / cs); z++) {
        const k = `${x},${z}`;
        if (!this.colliderGrid.has(k)) this.colliderGrid.set(k, []);
        this.colliderGrid.get(k).push(c);
      }
    }
    return c;
  }

  nearbyColliders(x, z, r = 20) {
    const cs = this.cellSize;
    const out = new Set();
    for (let cx = Math.floor((x - r) / cs); cx <= Math.floor((x + r) / cs); cx++) {
      for (let cz = Math.floor((z - r) / cs); cz <= Math.floor((z + r) / cs); cz++) {
        const arr = this.colliderGrid.get(`${cx},${cz}`);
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
      new THREE.MeshStandardMaterial({ color: 0x39445f, roughness: 0.45, metalness: 0.5 }));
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

    // glowing base so the tower reads as the plaza centrepiece at night
    const baseRing = new THREE.Mesh(new THREE.TorusGeometry(20, 0.45, 6, 56),
      new THREE.MeshBasicMaterial({ color: 0x25f4ee }));
    baseRing.rotation.x = Math.PI / 2; baseRing.position.y = 4.2; spire.add(baseRing);
    const baseRing2 = new THREE.Mesh(new THREE.TorusGeometry(17, 0.3, 6, 56),
      new THREE.MeshBasicMaterial({ color: 0xff2e88 }));
    baseRing2.rotation.x = Math.PI / 2; baseRing2.position.y = 1.6; spire.add(baseRing2);
    const stripGeo = new THREE.BoxGeometry(0.55, 30, 0.55);
    const stripMat = new THREE.MeshBasicMaterial({ color: 0xffffff });
    const strips = new THREE.InstancedMesh(stripGeo, stripMat, 8);
    const sm4 = new THREE.Matrix4();
    const scol = new THREE.Color();
    for (let k = 0; k < 8; k++) {
      const a = (k / 8) * Math.PI * 2;
      sm4.makeTranslation(Math.cos(a) * 16.4, 15, Math.sin(a) * 16.4);
      strips.setMatrixAt(k, sm4);
      scol.setHex(k % 2 ? 0xff2e88 : 0x25f4ee);
      strips.setColorAt(k, scol);
    }
    strips.instanceMatrix.needsUpdate = true;
    spire.add(strips);

    // horizontal neon bands break up the dark tower mass day and night
    for (const [y, col] of [[45, 0x25f4ee], [75, 0xff2e88], [105, 0x8b5cf6]]) {
      const band = new THREE.Mesh(new THREE.TorusGeometry(16 - y / 30 + 0.45, 0.3, 6, 48),
        new THREE.MeshBasicMaterial({ color: col }));
      band.rotation.x = Math.PI / 2; band.position.y = y; spire.add(band);
    }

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
  _plazaKeepout() {
    const keep = PLAZA_KEEPOUT.map((k) => ({ ...k }));
    for (const s of this.shops) keep.push({ x: s.x, z: s.z + 9, r: 7 });
    return keep;
  }

  _spotFree(x, z, r, keep) {
    if (isRoadway(x, z)) return false;
    for (const k of keep) if (Math.hypot(x - k.x, z - k.z) < k.r + r) return false;
    for (const c of this.nearbyColliders(x, z, r + 4)) {
      const nx = Math.max(c.minX, Math.min(x, c.maxX));
      const nz = Math.max(c.minZ, Math.min(z, c.maxZ));
      if (Math.hypot(x - nx, z - nz) < r + 1.5) return false;
    }
    return true;
  }

  _addPropCollider(x, z, w, d, height) {
    this.addCollider(x - w / 2, x + w / 2, z - d / 2, z + d / 2, height, 'prop');
  }

  _planPlazaProps() {
    const keep = this._plazaKeepout();
    const out = { lamps: [], trees: [], benches: [], planters: [], bins: [], bollards: [] };

    const addLamp = (x, z) => {
      if (!this._spotFree(x, z, 0.7, keep)) return false;
      out.lamps.push({ x, z });
      this._addPropCollider(x, z, 0.7, 0.7, 9);
      return true;
    };
    const addTree = (x, z, s = 1) => {
      if (!this._spotFree(x, z, 0.8, keep)) return false;
      out.trees.push({ x, z, s });
      this._addPropCollider(x, z, 1.3, 1.3, 6);
      return true;
    };
    const addPlanter = (x, z, s = 1) => {
      if (!this._spotFree(x, z, 1.8 * s, keep)) return false;
      out.planters.push({ x, z, s });
      this._addPropCollider(x, z, 3.1 * s, 3.1 * s, 1.4);
      return true;
    };
    const addBench = (x, z, rot) => {
      const along = Math.abs(Math.sin(rot)) > 0.5;
      if (!this._spotFree(x, z, 1.2, keep)) return false;
      out.benches.push({ x, z, rot });
      this._addPropCollider(x, z, along ? 1.0 : 2.7, along ? 2.7 : 1.0, 1.0);
      return true;
    };
    const addBin = (x, z) => {
      if (!this._spotFree(x, z, 0.6, keep)) return false;
      out.bins.push({ x, z });
      this._addPropCollider(x, z, 1.0, 1.0, 1.2);
      return true;
    };
    const addBollard = (x, z) => {
      if (!this._spotFree(x, z, 0.3, keep)) return false;
      out.bollards.push({ x, z });
      this._addPropCollider(x, z, 0.45, 0.45, 1.1);
      return true;
    };

    const corners = [[1, 1], [1, -1], [-1, 1], [-1, -1]];
    for (const key of RESERVED_BLOCKS) {
      const [i, j] = key.split(',').map(Number);
      const cx = roadCoord(i), cz = roadCoord(j);
      const rng = mulberry32(hash2(i + 3, j + 7));

      for (const [sx, sz] of corners) addLamp(cx + sx * PLAZA_HALF, cz + sz * PLAZA_HALF);

      for (let t = -PLAZA_HALF + 5; t <= PLAZA_HALF - 5; t += 17) {
        const edge = [
          [cx + t, cz - PLAZA_HALF, 0],
          [cx + t, cz + PLAZA_HALF, Math.PI],
          [cx - PLAZA_HALF, cz + t, Math.PI / 2],
          [cx + PLAZA_HALF, cz + t, -Math.PI / 2],
        ];
        for (const [x, z, rot] of edge) {
          const roll = rng();
          if (roll < 0.16) addTree(x, z, 0.7 + rng() * 0.35);
          else if (roll < 0.4) addPlanter(x, z);
          else if (roll < 0.56) addBench(x, z, rot);
          else if (roll < 0.7) addBin(x, z);
          else if (roll < 0.78) addLamp(x, z);
          else if (roll < 0.9) addTree(x, z, 0.6 + rng() * 0.3);
        }
      }

      // lamps framing the courtyard so the plaza is lit at night
      for (const [sx, sz] of corners) addLamp(cx + sx * 30, cz + sz * 30);

      // inner courtyard ring gives the plaza a second, quieter layer of furniture
      for (let t = -32; t <= 32; t += 32) {
        const inner = [
          [cx + t, cz - 32, 0],
          [cx + t, cz + 32, Math.PI],
          [cx - 32, cz + t, Math.PI / 2],
          [cx + 32, cz + t, -Math.PI / 2],
        ];
        for (const [x, z, rot] of inner) {
          const roll = rng();
          if (roll < 0.34) addTree(x, z, 0.65 + rng() * 0.3);
          else if (roll < 0.62) addPlanter(x, z, 0.9);
          else if (roll < 0.82) addBench(x, z, rot);
          else if (roll < 0.92) addBin(x, z);
        }
      }

      if (this._spotFree(cx, cz, 5, keep)) {
        addPlanter(cx, cz, 1.5);
        addTree(cx - 7, cz, 0.9);
        addTree(cx + 7, cz, 0.9);
        addBench(cx, cz - 8, Math.PI);
        addBench(cx, cz + 8, 0);
        addBin(cx - 5, cz - 6);
        addBin(cx + 5, cz + 6);
      }

      // loose clusters in the open plaza so the block does not read as a bare slab
      for (let k = 0; k < 10; k++) {
        const x = cx + (rng() - 0.5) * 92;
        const z = cz + (rng() - 0.5) * 92;
        const roll = rng();
        if (roll < 0.4) addTree(x, z, 0.6 + rng() * 0.3);
        else if (roll < 0.7) addPlanter(x, z, 0.85);
        else if (roll < 0.86) addBench(x, z, rng() < 0.5 ? 0 : Math.PI);
        else addBin(x, z);
      }
    }

    // Spire plaza: bollard ring around the tower, planters and benches on the open side.
    const spire = { x: 75, z: 75 };
    for (let k = 0; k < 12; k++) {
      const a = (k / 12) * Math.PI * 2;
      addBollard(spire.x + Math.cos(a) * 20, spire.z + Math.sin(a) * 20);
    }
    for (const a of [Math.PI * 0.75, Math.PI, Math.PI * 1.25, Math.PI * 1.5]) {
      addPlanter(spire.x + Math.cos(a) * 27, spire.z + Math.sin(a) * 27, 0.9);
    }
    addBench(spire.x - 30, spire.z + 7, Math.PI / 2);
    addBench(spire.x - 30, spire.z - 7, Math.PI / 2);

    // Stadium block: tree-lined approach rows plus benches for the crowd.
    const sx0 = roadCoord(2), sz0 = roadCoord(2);
    for (let k = -2; k <= 2; k++) {
      addTree(sx0 + k * 11, sz0 - 40, 0.85);
      addTree(sx0 + k * 11, sz0 - 30, 0.75);
    }
    addBench(sx0 - 20, sz0 - 35, Math.PI / 2);
    addBench(sx0 + 20, sz0 - 35, -Math.PI / 2);

    return out;
  }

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
          benchPositions.push({ x: x + 16, z: z + 16, rot: 0 });
        }
      }
    }
    for (let k = 0; k < 260; k++) {
      const x = (Math.random() - 0.5) * 1500;
      const z = (Math.random() - 0.5) * 1500;
      if (isOnRoad(x, z)) continue;
      if (Math.abs(x) < 320 && Math.abs(z) < 320) continue;
      if (reservedBlockAt(x, z)) continue;
      treePositions.push({ x, z, s: 0.8 + Math.random() * 0.7 });
    }
    for (let k = 0; k < 90; k++) {
      const bx = Math.random() < 0.5 ? 525 : 675;
      const bz = Math.random() < 0.5 ? 525 : 675;
      containerPositions.push([bx + (Math.random() - 0.5) * 60, bz + (Math.random() - 0.5) * 60]);
    }

    const plaza = this._planPlazaProps();
    lampPositions.push(...plaza.lamps.map((p) => [p.x, p.z]));
    treePositions.push(...plaza.trees);
    benchPositions.push(...plaza.benches);

    const m4 = new THREE.Matrix4();
    const dummy = new THREE.Object3D();
    const col = new THREE.Color();
    const neon = ['#25f4ee', '#ff2e88', '#8b5cf6', '#ffd166'];

    const lampMat = new THREE.MeshStandardMaterial({ color: 0x2a2f3a, metalness: 0.7, roughness: 0.5 });
    const lampGlow = new THREE.MeshStandardMaterial({ color: 0xfff0c0, emissive: 0xffe0a0, emissiveIntensity: 0.25 });
    this._nightMats.push(lampGlow);
    const poleGeo = new THREE.CylinderGeometry(0.18, 0.26, 9, 6);
    const headGeo = new THREE.BoxGeometry(2.4, 0.35, 0.9);
    const poles = new THREE.InstancedMesh(poleGeo, lampMat, lampPositions.length);
    const heads = new THREE.InstancedMesh(headGeo, lampGlow, lampPositions.length);
    lampPositions.forEach(([x, z], k) => {
      m4.makeTranslation(x, 4.5, z); poles.setMatrixAt(k, m4);
      m4.makeTranslation(x, 9, z); heads.setMatrixAt(k, m4);
    });
    poles.instanceMatrix.needsUpdate = true; heads.instanceMatrix.needsUpdate = true;
    poles.castShadow = true;
    this.group.add(poles, heads);

    const poolTex = (() => {
      const c = document.createElement('canvas'); c.width = c.height = 128;
      const ctx = c.getContext('2d');
      const g = ctx.createRadialGradient(64, 64, 4, 64, 64, 62);
      g.addColorStop(0, 'rgba(255,206,132,0.95)');
      g.addColorStop(0.35, 'rgba(255,170,82,0.55)');
      g.addColorStop(1, 'rgba(255,150,60,0)');
      ctx.fillStyle = g; ctx.fillRect(0, 0, 128, 128);
      return new THREE.CanvasTexture(c);
    })();
    const poolMat = new THREE.MeshBasicMaterial({ map: poolTex, transparent: true, opacity: 0, depthWrite: false, blending: THREE.AdditiveBlending, toneMapped: false });
    const poolGeo = new THREE.PlaneGeometry(24, 24);
    const pools = new THREE.InstancedMesh(poolGeo, poolMat, lampPositions.length);
    lampPositions.forEach(([x, z], k) => {
      m4.makeRotationX(-Math.PI / 2);
      m4.setPosition(x, 0.06, z);
      pools.setMatrixAt(k, m4);
    });
    pools.instanceMatrix.needsUpdate = true;
    pools.renderOrder = 2;
    this.group.add(pools);
    this.lightPools = poolMat;

    const trunkGeo = new THREE.CylinderGeometry(0.35, 0.5, 4.5, 6);
    const leafGeo = new THREE.ConeGeometry(3.2, 7, 7);
    const trunkMat = new THREE.MeshStandardMaterial({ color: 0x4a3524, roughness: 1 });
    const leafMat = new THREE.MeshStandardMaterial({ color: 0x2f5d3a, roughness: 1 });
    const trunks = new THREE.InstancedMesh(trunkGeo, trunkMat, treePositions.length);
    const leaves = new THREE.InstancedMesh(leafGeo, leafMat, treePositions.length);
    treePositions.forEach(({ x, z, s }, k) => {
      m4.makeScale(s, s, s); m4.setPosition(x, 2.2 * s, z); trunks.setMatrixAt(k, m4);
      m4.makeScale(s, s, s); m4.setPosition(x, 6.4 * s, z); leaves.setMatrixAt(k, m4);
    });
    trunks.instanceMatrix.needsUpdate = true; leaves.instanceMatrix.needsUpdate = true;
    trunks.castShadow = true; leaves.castShadow = true;
    this.group.add(trunks, leaves);

    const benchWood = new THREE.MeshStandardMaterial({ color: 0x6b5138, roughness: 0.9 });
    const benchMetal = new THREE.MeshStandardMaterial({ color: 0x2a2f3a, metalness: 0.6, roughness: 0.5 });
    const seatGeo = new THREE.BoxGeometry(2.6, 0.16, 0.78);
    const backGeo = new THREE.BoxGeometry(2.6, 0.62, 0.12);
    const legGeo = new THREE.BoxGeometry(0.14, 0.55, 0.7);
    const seats = new THREE.InstancedMesh(seatGeo, benchWood, benchPositions.length);
    const backs = new THREE.InstancedMesh(backGeo, benchWood, benchPositions.length);
    const legs = new THREE.InstancedMesh(legGeo, benchMetal, benchPositions.length * 2);
    const parent = new THREE.Object3D();
    const child = new THREE.Object3D();
    benchPositions.forEach(({ x, z, rot }, k) => {
      parent.position.set(x, 0, z); parent.rotation.set(0, rot, 0); parent.updateMatrix();
      child.position.set(0, 0.58, 0); child.updateMatrix();
      m4.multiplyMatrices(parent.matrix, child.matrix); seats.setMatrixAt(k, m4);
      child.position.set(0, 0.9, -0.33); child.updateMatrix();
      m4.multiplyMatrices(parent.matrix, child.matrix); backs.setMatrixAt(k, m4);
      for (let l = 0; l < 2; l++) {
        child.position.set(l === 0 ? -1.05 : 1.05, 0.28, 0); child.updateMatrix();
        m4.multiplyMatrices(parent.matrix, child.matrix); legs.setMatrixAt(k * 2 + l, m4);
      }
    });
    seats.instanceMatrix.needsUpdate = true; backs.instanceMatrix.needsUpdate = true; legs.instanceMatrix.needsUpdate = true;
    seats.castShadow = true;
    this.group.add(seats, backs, legs);

    if (plaza.planters.length) {
      const potGeo = new THREE.BoxGeometry(3.0, 0.8, 3.0);
      const rimGeo = new THREE.BoxGeometry(3.16, 0.12, 3.16);
      const shrubGeo = new THREE.IcosahedronGeometry(1.42, 0);
      const potMat = new THREE.MeshStandardMaterial({ color: 0x4b5364, roughness: 0.9 });
      const shrubMat = new THREE.MeshStandardMaterial({ color: 0x3d7d4d, roughness: 1 });
      const rimMat = new THREE.MeshBasicMaterial({ color: 0xffffff });
      const pots = new THREE.InstancedMesh(potGeo, potMat, plaza.planters.length);
      const rims = new THREE.InstancedMesh(rimGeo, rimMat, plaza.planters.length);
      const shrubs = new THREE.InstancedMesh(shrubGeo, shrubMat, plaza.planters.length);
      plaza.planters.forEach(({ x, z, s }, k) => {
        dummy.position.set(x, 0.4 * s, z); dummy.rotation.set(0, 0, 0); dummy.scale.set(s, s, s); dummy.updateMatrix();
        pots.setMatrixAt(k, dummy.matrix);
        dummy.position.set(x, 0.8 * s, z); dummy.scale.set(s, 1, s); dummy.updateMatrix();
        rims.setMatrixAt(k, dummy.matrix);
        dummy.position.set(x, 1.35 * s, z); dummy.scale.set(s, s * 0.85, s); dummy.updateMatrix();
        shrubs.setMatrixAt(k, dummy.matrix);
        col.set(neon[k % neon.length]); rims.setColorAt(k, col);
        col.setHex(0x2f6b40).offsetHSL(0, 0, (k % 3) * 0.04); shrubs.setColorAt(k, col);
      });
      pots.instanceMatrix.needsUpdate = true; rims.instanceMatrix.needsUpdate = true; shrubs.instanceMatrix.needsUpdate = true;
      pots.castShadow = true; shrubs.castShadow = true;
      this.group.add(pots, rims, shrubs);
    }

    if (plaza.bins.length) {
      const binGeo = new THREE.CylinderGeometry(0.36, 0.3, 1.0, 8);
      const lidGeo = new THREE.CylinderGeometry(0.4, 0.4, 0.1, 8);
      const binMat = new THREE.MeshStandardMaterial({ color: 0x2b313c, metalness: 0.5, roughness: 0.6 });
      const lidMat = new THREE.MeshBasicMaterial({ color: 0xffffff });
      const bins = new THREE.InstancedMesh(binGeo, binMat, plaza.bins.length);
      const lids = new THREE.InstancedMesh(lidGeo, lidMat, plaza.bins.length);
      plaza.bins.forEach(({ x, z }, k) => {
        dummy.position.set(x, 0.5, z); dummy.rotation.set(0, 0, 0); dummy.scale.set(1, 1, 1); dummy.updateMatrix();
        bins.setMatrixAt(k, dummy.matrix);
        dummy.position.set(x, 1.03, z); dummy.updateMatrix();
        lids.setMatrixAt(k, dummy.matrix);
        col.set(neon[(k + 2) % neon.length]); lids.setColorAt(k, col);
      });
      bins.instanceMatrix.needsUpdate = true; lids.instanceMatrix.needsUpdate = true;
      bins.castShadow = true;
      this.group.add(bins, lids);
    }

    if (plaza.bollards.length) {
      const bolGeo = new THREE.CylinderGeometry(0.15, 0.19, 1.0, 6);
      const capGeo = new THREE.SphereGeometry(0.17, 8, 6);
      const bolMat = new THREE.MeshStandardMaterial({ color: 0x242a34, metalness: 0.6, roughness: 0.45 });
      const capMat = new THREE.MeshBasicMaterial({ color: 0xffffff });
      const bols = new THREE.InstancedMesh(bolGeo, bolMat, plaza.bollards.length);
      const caps = new THREE.InstancedMesh(capGeo, capMat, plaza.bollards.length);
      plaza.bollards.forEach(({ x, z }, k) => {
        dummy.position.set(x, 0.5, z); dummy.rotation.set(0, 0, 0); dummy.scale.set(1, 1, 1); dummy.updateMatrix();
        bols.setMatrixAt(k, dummy.matrix);
        dummy.position.set(x, 1.02, z); dummy.updateMatrix();
        caps.setMatrixAt(k, dummy.matrix);
        col.set(neon[k % neon.length]); caps.setColorAt(k, col);
      });
      bols.instanceMatrix.needsUpdate = true; caps.instanceMatrix.needsUpdate = true;
      bols.castShadow = true;
      this.group.add(bols, caps);
    }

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

    // traffic lights at downtown intersections
    const tlGeo = new THREE.BoxGeometry(0.5, 5.5, 0.5);
    const tlMat = new THREE.MeshStandardMaterial({ color: 0x1d222c });
    const tlLight = new THREE.MeshStandardMaterial({ color: 0x33ff77, emissive: 0x33ff77, emissiveIntensity: 0.8 });
    this._nightMats.push(tlLight);
    for (let i = 1; i < CITY.gridN; i += 2) {
      for (let j = 1; j < CITY.gridN; j += 2) {
        const x = -CITY.half + i * CITY.block + CITY.roadHalf + 1.5;
        const z = -CITY.half + j * CITY.block + CITY.roadHalf + 1.5;
        const pole = new THREE.Mesh(tlGeo, tlMat); pole.position.set(x, 2.75, z); this.group.add(pole);
        const light = new THREE.Mesh(new THREE.SphereGeometry(0.3, 8, 8), tlLight);
        light.position.set(x, 5.2, z); this.group.add(light);
      }
    }
  }

  // ---------- plaza paving decals ----------
  _buildPlazaDecals() {
    const neon = [0x25f4ee, 0xff2e88, 0x8b5cf6, 0xffd166];
    const discs = [];
    const rings = [];
    [...RESERVED_BLOCKS].forEach((key, k) => {
      const [i, j] = key.split(',').map(Number);
      const cx = roadCoord(i), cz = roadCoord(j);
      discs.push({ x: cx, z: cz, s: 11 });
      rings.push({ x: cx, z: cz, s: 10.6, color: neon[k % neon.length] });
    });
    discs.push({ x: 75, z: 75, s: 24 });
    rings.push({ x: 75, z: 75, s: 23.2, color: 0x25f4ee });

    const dummy = new THREE.Object3D();
    const col = new THREE.Color();

    const discMesh = new THREE.InstancedMesh(
      new THREE.CircleGeometry(1, 32),
      new THREE.MeshStandardMaterial({ color: 0x47526b, roughness: 0.85, metalness: 0.08 }),
      discs.length
    );
    discs.forEach((d, k) => {
      dummy.position.set(d.x, 0.035, d.z);
      dummy.rotation.set(-Math.PI / 2, 0, 0);
      dummy.scale.set(d.s, d.s, 1);
      dummy.updateMatrix();
      discMesh.setMatrixAt(k, dummy.matrix);
    });
    discMesh.instanceMatrix.needsUpdate = true;
    discMesh.receiveShadow = true;
    discMesh.renderOrder = 1;
    this.group.add(discMesh);

    const ringMat = new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.55 });
    const ringMesh = new THREE.InstancedMesh(new THREE.TorusGeometry(1, 0.012, 6, 64), ringMat, rings.length);
    rings.forEach((r, k) => {
      dummy.position.set(r.x, 0.05, r.z);
      dummy.rotation.set(-Math.PI / 2, 0, 0);
      dummy.scale.set(r.s, r.s, r.s);
      dummy.updateMatrix();
      ringMesh.setMatrixAt(k, dummy.matrix);
      col.setHex(r.color);
      ringMesh.setColorAt(k, col);
    });
    ringMesh.instanceMatrix.needsUpdate = true;
    ringMesh.renderOrder = 1;
    this.group.add(ringMesh);
  }

  // ---------- wet neon reflections ----------
  _buildWetReflections() {
    const spots = [];
    const add = (x, z, w, h, color, rot = 0) => spots.push({ x, z, w, h, color, rot });
    for (const s of this.shops) {
      add(s.x, s.z + 12, 13, 16, s.color);
      add(s.x, s.z - 12, 9, 12, s.color, Math.PI);
    }
    add(75, 104, 30, 26, '#25f4ee');
    add(75, 44, 16, 14, '#25f4ee', Math.PI);
    add(0, -150, 30, 18, '#ff2e88');
    add(-225, 96, 14, 14, '#25a9f4');
    add(225, 96, 12, 14, '#25f4ee');
    add(-75, -54, 12, 12, '#ffd166');
    add(75, -54, 12, 12, '#8dffb0');

    const tex = (() => {
      const c = document.createElement('canvas');
      c.width = 128; c.height = 256;
      const ctx = c.getContext('2d');
      const grad = ctx.createLinearGradient(0, 0, 0, 256);
      grad.addColorStop(0, 'rgba(255,255,255,0.95)');
      grad.addColorStop(0.4, 'rgba(255,255,255,0.4)');
      grad.addColorStop(1, 'rgba(255,255,255,0)');
      ctx.fillStyle = grad; ctx.fillRect(0, 0, 128, 256);
      for (let k = 0; k < 30; k++) {
        const x = Math.random() * 128;
        ctx.fillStyle = `rgba(255,255,255,${0.06 + Math.random() * 0.18})`;
        ctx.fillRect(x, 0, 1 + Math.random() * 2, 256);
      }
      ctx.globalCompositeOperation = 'destination-in';
      const side = ctx.createLinearGradient(0, 0, 128, 0);
      side.addColorStop(0, 'rgba(255,255,255,0)');
      side.addColorStop(0.22, 'rgba(255,255,255,0.85)');
      side.addColorStop(0.5, 'rgba(255,255,255,1)');
      side.addColorStop(0.78, 'rgba(255,255,255,0.85)');
      side.addColorStop(1, 'rgba(255,255,255,0)');
      ctx.fillStyle = side; ctx.fillRect(0, 0, 128, 256);
      ctx.globalCompositeOperation = 'source-over';
      return new THREE.CanvasTexture(c);
    })();
    tex.colorSpace = THREE.SRGBColorSpace;

    const mat = new THREE.MeshBasicMaterial({
      map: tex, transparent: true, opacity: 0, depthWrite: false,
      blending: THREE.AdditiveBlending, toneMapped: false,
    });
    const mesh = new THREE.InstancedMesh(new THREE.PlaneGeometry(1, 1), mat, spots.length);
    const dummy = new THREE.Object3D();
    const col = new THREE.Color();
    spots.forEach((s, k) => {
      dummy.position.set(s.x, 0.075, s.z);
      dummy.rotation.set(-Math.PI / 2, 0, s.rot);
      dummy.scale.set(s.w, s.h, 1);
      dummy.updateMatrix();
      mesh.setMatrixAt(k, dummy.matrix);
      col.set(s.color);
      mesh.setColorAt(k, col);
    });
    mesh.instanceMatrix.needsUpdate = true;
    mesh.renderOrder = 3;
    mesh.frustumCulled = false;
    this.group.add(mesh);
    this.wetMat = mat;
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
    for (const d of defs) {
      const g = new THREE.Group();
      const body = new THREE.Mesh(new THREE.BoxGeometry(16, 7, 12),
        new THREE.MeshStandardMaterial({ color: 0x262c38, roughness: 0.6, metalness: 0.3 }));
      body.position.y = 3.5; body.castShadow = true; g.add(body);
      const roof = new THREE.Mesh(new THREE.BoxGeometry(17.5, 0.6, 13.5),
        new THREE.MeshStandardMaterial({ color: 0x1a1f29 }));
      roof.position.y = 7.2; g.add(roof);
      const sign = new THREE.Mesh(new THREE.PlaneGeometry(14, 3.5),
        new THREE.MeshBasicMaterial({ map: makeNeonSign(d.name, d.color), transparent: true }));
      sign.position.set(0, 6.1, 6.05); g.add(sign);
      const sign2 = sign.clone(); sign2.rotation.y = Math.PI; sign2.position.z = -6.05; g.add(sign2);
      g.position.set(d.x, 0, d.z);
      this.group.add(g);
      this.addCollider(d.x - 8, d.x + 8, d.z - 6, d.z + 6, 7, 'shop');
      const marker = new THREE.Mesh(new THREE.CylinderGeometry(1.6, 1.6, 0.4, 16),
        new THREE.MeshBasicMaterial({ color: d.color, transparent: true, opacity: 0.55 }));
      marker.position.set(d.x, 0.25, d.z + 9);
      this.group.add(marker);
      this.shops.push({ ...d, marker, group: g });
    }
  }

  shopAt(x, z) {
    for (const s of this.shops) {
      if (Math.hypot(s.x - x, s.z - z) < 11) return s;
    }
    return null;
  }

  update(dt, nightFactor, rain = 0) {
    this.time += dt;
    for (const m of this._nightMats) {
      if (m.userData?.shader) { m.userData.shader.uniforms.uNight.value = nightFactor; continue; }
      if (m.emissiveIntensity === undefined) continue;
      if (m.userData.baseEmissive === undefined) m.userData.baseEmissive = m.emissiveIntensity;
      m.emissiveIntensity = m.userData.baseEmissive * (0.3 + nightFactor * 1.7);
    }
    if (this.windowMat.userData.shader) this.windowMat.userData.shader.uniforms.uNight.value = nightFactor;
    if (this.lightPools) this.lightPools.opacity = Math.min(1, Math.max(0, nightFactor - 0.05));
    if (this.wetMat) this.wetMat.opacity = Math.min(1, Math.max(0, rain) * (0.16 + nightFactor * 0.9));
    if (this.groundMat) this.groundMat.emissiveIntensity = Math.max(0, nightFactor - 0.05) * 0.74;
    if (this.wheel) this.wheel.rotation.z += dt * 0.12;
  }
}
