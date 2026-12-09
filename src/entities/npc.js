import * as THREE from 'three';
import { Vehicle, VEHICLE_TYPES } from './vehicle.js';
import { isOnRoad, CITY } from '../world/city.js';

const SKIN_TONES = [0xc98f6a, 0x8d5a3b, 0xe0b090, 0x6b4327, 0xf0c8a8];
const SHIRT_COLORS = [0x2e5a8b, 0x8b2e3a, 0x2e8b5a, 0x8b7a2e, 0x5a2e8b, 0xcfcfd8, 0x2a2f3a, 0xd86a2a];
const PANTS_COLOR = 0x23262e;
const PED_CAPACITY = 64;

// One InstancedMesh per body part: every pedestrian in the city renders in six
// draw calls total. Animation is applied by rebuilding per-instance matrices.
const PED_PARTS = [
  { key: 'torso', color: 'shirt', geometry: new THREE.BoxGeometry(0.56, 0.7, 0.3), offset: [0, 1.12, 0] },
  { key: 'head', color: 'skin', geometry: new THREE.SphereGeometry(0.18, 10, 8), offset: [0, 1.62, 0] },
  { key: 'legL', color: 'pants', geometry: new THREE.BoxGeometry(0.18, 0.68, 0.2), pivot: [-0.14, 0.72, 0], offset: [0, -0.34, 0], swing: 1 },
  { key: 'legR', color: 'pants', geometry: new THREE.BoxGeometry(0.18, 0.68, 0.2), pivot: [0.14, 0.72, 0], offset: [0, -0.34, 0], swing: -1 },
  { key: 'armL', color: 'shirt', geometry: new THREE.BoxGeometry(0.14, 0.56, 0.15), pivot: [-0.36, 1.4, 0], offset: [0, -0.28, 0], swing: -1 },
  { key: 'armR', color: 'shirt', geometry: new THREE.BoxGeometry(0.14, 0.56, 0.15), pivot: [0.36, 1.4, 0], offset: [0, -0.28, 0], swing: 1 },
];

const PED_MAT = new THREE.MeshStandardMaterial({ roughness: 0.85 });
const PROXY_GEO = new THREE.BoxGeometry(0.62, 1.8, 0.5);
const PANTS = new THREE.Color(PANTS_COLOR);
const WHITE = new THREE.Color(0xffffff);

const _root = new THREE.Matrix4();
const _local = new THREE.Matrix4();
const _out = new THREE.Matrix4();
const _rot = new THREE.Matrix4();
const _pos = new THREE.Vector3();
const _quat = new THREE.Quaternion();
const _euler = new THREE.Euler();
const _one = new THREE.Vector3(1, 1, 1);

class PedRenderer {
  constructor(scene) {
    this.parts = PED_PARTS.map((def) => {
      const mesh = new THREE.InstancedMesh(def.geometry, PED_MAT, PED_CAPACITY);
      mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
      mesh.frustumCulled = false;
      mesh.castShadow = def.key === 'torso' || def.key === 'head';
      mesh.count = 0;
      mesh.name = `peds-${def.key}`;
      mesh.setColorAt(0, WHITE);
      mesh.instanceColor.setUsage(THREE.DynamicDrawUsage);
      scene.add(mesh);
      const pivot = new THREE.Matrix4();
      if (def.pivot) pivot.makeTranslation(def.pivot[0], def.pivot[1], def.pivot[2]);
      const offset = new THREE.Matrix4().makeTranslation(def.offset[0], def.offset[1], def.offset[2]);
      return { ...def, mesh, pivot, offset };
    });
  }

  update(peds) {
    const n = Math.min(peds.length, PED_CAPACITY);
    for (const part of this.parts) part.mesh.count = n;
    for (let i = 0; i < n; i++) {
      const ped = peds[i];
      _euler.set(0, ped.yaw, ped.deathTilt, 'XYZ');
      _quat.setFromEuler(_euler);
      _root.compose(_pos.set(ped.pos.x, 0, ped.pos.z), _quat, _one);
      for (const part of this.parts) {
        if (part.pivot) {
          _local.copy(part.pivot);
          if (part.swing) {
            _rot.makeRotationX(part.swing * ped.swing);
            _local.multiply(_rot);
          }
          _local.multiply(part.offset);
        } else {
          _local.copy(part.offset);
        }
        _out.multiplyMatrices(_root, _local);
        part.mesh.setMatrixAt(i, _out);
        part.mesh.setColorAt(i, part.color === 'skin' ? ped.skinColor : part.color === 'shirt' ? ped.shirtColor : PANTS);
      }
    }
    for (const part of this.parts) {
      part.mesh.instanceMatrix.needsUpdate = true;
      part.mesh.instanceColor.needsUpdate = true;
    }
  }
}

class Pedestrian {
  constructor(scene, city, x, z) {
    this.scene = scene;
    this.city = city;
    this.pos = new THREE.Vector3(x, 0, z);
    this.yaw = Math.random() * Math.PI * 2;
    this.speed = 1.2 + Math.random() * 0.8;
    this.state = 'walk';
    this.health = 40;
    this.dead = false;
    this.phase = Math.random() * 10;
    this.fleeTimer = 0;
    this.target = new THREE.Vector3();
    this.swing = 0;
    this.deathTilt = 0;
    const skin = SKIN_TONES[(Math.random() * SKIN_TONES.length) | 0];
    const shirt = SHIRT_COLORS[(Math.random() * SHIRT_COLORS.length) | 0];
    this.skinColor = new THREE.Color(skin);
    this.shirtColor = new THREE.Color(shirt);
    this.group = new THREE.Group();
    this.group.userData.ped = this;
    // Invisible hit proxy: still raycastable, but costs no draw call.
    this.proxy = new THREE.Mesh(PROXY_GEO, PED_MAT);
    this.proxy.position.y = 0.9;
    this.proxy.visible = false;
    this.group.add(this.proxy);
    scene.add(this.group);
    this._pickTarget();
    this.sync();
  }

  _pickTarget() {
    // pick a sidewalk point on a nearby block edge
    const bx = Math.round((this.pos.x + CITY.half) / CITY.block);
    const bz = Math.round((this.pos.z + CITY.half) / CITY.block);
    const cx = -CITY.half + bx * CITY.block;
    const cz = -CITY.half + bz * CITY.block;
    const r = CITY.roadHalf + 4;
    const side = (Math.random() * 4) | 0;
    let x = cx, z = cz;
    if (side === 0) x += r; else if (side === 1) x -= r; else if (side === 2) z += r; else z -= r;
    x += (Math.random() - 0.5) * CITY.block * 0.7;
    z += (Math.random() - 0.5) * CITY.block * 0.7;
    this.target.set(x, 0, z);
  }

  sync() {
    this.group.position.copy(this.pos);
    this.group.rotation.y = this.yaw;
  }

  update(dt, player, game) {
    if (this.dead) {
      this.deathTilt = Math.min(Math.PI / 2, this.deathTilt + dt * 3);
      return;
    }
    const dxp = this.pos.x - player.pos.x;
    const dzp = this.pos.z - player.pos.z;
    const distPlayer = Math.hypot(dxp, dzp);

    if (game.wanted > 0 && distPlayer < 22) { this.state = 'flee'; this.fleeTimer = 4; }
    else if (this.state === 'flee') { this.fleeTimer -= dt; if (this.fleeTimer <= 0) this.state = 'walk'; }

    let vx = 0, vz = 0, spd = this.speed;
    if (this.state === 'flee') {
      const d = Math.hypot(dxp, dzp) || 1;
      vx = (dxp / d) * 6.2;
      vz = (dzp / d) * 6.2;
      spd = 6.2;
      if (distPlayer > 40) { this.state = 'walk'; this._pickTarget(); }
    } else {
      const tx = this.target.x - this.pos.x, tz = this.target.z - this.pos.z;
      const d = Math.hypot(tx, tz);
      if (d < 2) this._pickTarget();
      else { vx = (tx / d) * spd; vz = (tz / d) * spd; }
    }

    this.pos.x += vx * dt;
    this.pos.z += vz * dt;
    if (vx !== 0 || vz !== 0) {
      const targetYaw = Math.atan2(vx, vz);
      let d = targetYaw - this.yaw;
      while (d > Math.PI) d -= Math.PI * 2;
      while (d < -Math.PI) d += Math.PI * 2;
      this.yaw += d * Math.min(1, dt * 8);
    }
    // stay out of buildings
    for (const h of this.city.circleCollide(this.pos, 0.35)) {
      this.pos.x += h.nx * h.depth;
      this.pos.z += h.nz * h.depth;
    }
    this.pos.x = Math.max(-780, Math.min(780, this.pos.x));
    this.pos.z = Math.max(-780, Math.min(780, this.pos.z));

    this.phase += spd * dt * 3.2;
    this.swing = Math.sin(this.phase) * 0.65;
    this.sync();
  }

  kill() {
    if (this.dead) return;
    this.dead = true;
    this.health = 0;
  }
}

export class NPCManager {
  constructor(scene, city, game) {
    this.scene = scene;
    this.city = city;
    this.game = game;
    this.peds = [];
    this.traffic = [];
    this.police = [];
    this.maxPeds = 34;
    this.maxTraffic = 14;
    this.pedSpawnTimer = 0;
    this.trafficTimer = 0;
    this._pedHitboxes = [];
    this.pedRenderer = new PedRenderer(scene);
  }

  reset() {
    for (const p of this.peds) this.scene.remove(p.group);
    for (const v of this.traffic) v.dispose();
    for (const v of this.police) v.dispose();
    this.peds = []; this.traffic = []; this.police = [];
    this.pedRenderer.update(this.peds);
  }

  _spawnPedNear(player) {
    for (let t = 0; t < 12; t++) {
      const a = Math.random() * Math.PI * 2;
      const r = 40 + Math.random() * 110;
      const x = player.pos.x + Math.cos(a) * r;
      const z = player.pos.z + Math.sin(a) * r;
      if (Math.abs(x) > 770 || Math.abs(z) > 770) continue;
      if (isOnRoad(x, z)) continue;
      if (this.city.circleCollide({ x, z }, 1.2).length) continue;
      this.peds.push(new Pedestrian(this.scene, this.city, x, z));
      return;
    }
  }

  _spawnTrafficNear(player) {
    const node = this.city.randomRoadNode(80, player.pos, 260);
    const type = Math.random() < 0.12 ? 'taxi' : Math.random() < 0.08 ? 'van' : Math.random() < 0.15 ? 'sports' : 'sedan';
    const v = new Vehicle(this.scene, this.city, type);
    const yaw = Math.random() * Math.PI * 2;
    v.place(node.x + (Math.random() - 0.5) * 10, node.z + (Math.random() - 0.5) * 10, yaw);
    v.isTraffic = true;
    this.traffic.push(v);
  }

  spawnPoliceNear(player, wanted) {
    const node = this.city.randomRoadNode(90, player.pos, 200);
    const v = new Vehicle(this.scene, this.city, 'police');
    v.place(node.x, node.z, Math.random() * Math.PI * 2);
    v.isPolice = true;
    v.sirenOn = true;
    v.ai = { node: this.city.nearestNode(node.x, node.z), next: null, stuck: 0 };
    this.police.push(v);
  }

  populate(player, pedCount = 26, trafficCount = 12) {
    for (let i = 0; i < pedCount; i++) this._spawnPedNear(player);
    for (let i = 0; i < trafficCount; i++) this._spawnTrafficNear(player);
  }

  update(dt, player, game) {
    this.pedSpawnTimer -= dt;
    if (this.pedSpawnTimer <= 0 && this.peds.length < this.maxPeds) {
      this.pedSpawnTimer = 0.4;
      this._spawnPedNear(player);
    }
    this.trafficTimer -= dt;
    if (this.trafficTimer <= 0 && this.traffic.length < this.maxTraffic) {
      this.trafficTimer = 0.8;
      this._spawnTrafficNear(player);
    }

    this._pedHitboxes.length = 0;
    for (const p of this.peds) {
      p.update(dt, player, game);
      if (!p.dead) this._pedHitboxes.push(p);
    }

    // recycle distant peds
    for (let i = this.peds.length - 1; i >= 0; i--) {
      const p = this.peds[i];
      if (Math.hypot(p.pos.x - player.pos.x, p.pos.z - player.pos.z) > 220 || (p.dead && p.deathTilt > 1.4 && Math.random() < dt * 0.1)) {
        this.scene.remove(p.group);
        this.peds.splice(i, 1);
      }
    }
    this.pedRenderer.update(this.peds);

    for (const v of this.traffic) {
      if (!v.ai) v.ai = { node: this.city.nearestNode(v.pos.x, v.pos.z), next: null, stuck: 0 };
      const target = v.ai.next || this.city.randomRoadNode(0, v.pos, 400);
      v.updateAI(dt, target, this.city, game);
      if (Math.hypot(v.pos.x - player.pos.x, v.pos.z - player.pos.z) > 420) {
        const node = this.city.randomRoadNode(120, player.pos, 280);
        v.place(node.x, node.z, Math.random() * Math.PI * 2);
        v.ai = null;
      }
      v.setLOD(Math.hypot(v.pos.x - player.pos.x, v.pos.z - player.pos.z));
    }

    // police pursuit
    for (const v of this.police) {
      v.sirenOn = true;
      v.updateAI(dt, player.pos, this.city, game);
      const d = Math.hypot(v.pos.x - player.pos.x, v.pos.z - player.pos.z);
      if (d < 9 && !player.inVehicle) game.onBusted();
      else if (d < 16 && player.inVehicle && Math.abs(player.inVehicle.speed) < 4) game.onBusted();
      else if (d < 30) {
        // police gunfire pressure
        v.shootTimer = (v.shootTimer || 0) - dt;
        if (v.shootTimer <= 0) {
          v.shootTimer = 0.9;
          game.onPoliceShoot(v, d);
        }
      }
      if (d > 320) {
        const node = this.city.randomRoadNode(140, player.pos, 240);
        v.place(node.x, node.z, 0);
        v.ai = null;
      }
      v.setLOD(d);
    }

    // vehicle vs pedestrian collisions
    const allCars = [player.inVehicle, ...this.traffic, ...this.police].filter(Boolean);
    for (const car of allCars) {
      if (Math.abs(car.speed) < 4) continue;
      for (const p of this.peds) {
        if (p.dead) continue;
        if (Math.abs(p.pos.x - car.pos.x) > 4 || Math.abs(p.pos.z - car.pos.z) > 5) continue;
        if (Math.hypot(p.pos.x - car.pos.x, p.pos.z - car.pos.z) < car.spec.width * 0.6 + 0.5) {
          p.kill();
          if (car === player.inVehicle) game.onPedKilledByPlayer();
        }
      }
    }
  }

  nearestPed(pos, maxDist = 3) {
    let best = null, bd = maxDist;
    for (const p of this.peds) {
      if (p.dead) continue;
      const d = Math.hypot(p.pos.x - pos.x, p.pos.z - pos.z);
      if (d < bd) { bd = d; best = p; }
    }
    return best;
  }

  pedTargets() {
    return this.peds.filter((p) => !p.dead);
  }

  clearWanted() {
    for (const v of this.police) v.dispose();
    this.police = [];
  }
}
