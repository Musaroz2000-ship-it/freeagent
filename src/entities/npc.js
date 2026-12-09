import * as THREE from 'three';
import { Vehicle, VEHICLE_TYPES } from './vehicle.js';
import { isOnRoad, CITY } from '../world/city.js';
import { TrafficSystem } from '../systems/traffic.js';

const SKIN_TONES = [0xc98f6a, 0x8d5a3b, 0xe0b090, 0x6b4327, 0xf0c8a8];
const SHIRT_COLORS = [0x2e5a8b, 0x8b2e3a, 0x2e8b5a, 0x8b7a2e, 0x5a2e8b, 0xcfcfd8, 0x2a2f3a, 0xd86a2a];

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
    this.group = new THREE.Group();
    this.group.userData.ped = this;
    this._build();
    scene.add(this.group);
    this._pickTarget();
    this.sync();
  }

  _build() {
    const skin = SKIN_TONES[(Math.random() * SKIN_TONES.length) | 0];
    const shirt = SHIRT_COLORS[(Math.random() * SHIRT_COLORS.length) | 0];
    const skinMat = new THREE.MeshStandardMaterial({ color: skin, roughness: 0.85 });
    const shirtMat = new THREE.MeshStandardMaterial({ color: shirt, roughness: 0.85 });
    const pantsMat = new THREE.MeshStandardMaterial({ color: 0x23262e, roughness: 0.9 });
    const mk = (g, m, x, y, z) => { const o = new THREE.Mesh(g, m); o.position.set(x, y, z); o.castShadow = true; return o; };
    this.torso = mk(new THREE.BoxGeometry(0.56, 0.7, 0.3), shirtMat, 0, 1.12, 0);
    this.group.add(this.torso);
    this.head = mk(new THREE.SphereGeometry(0.18, 10, 8), skinMat, 0, 1.62, 0);
    this.group.add(this.head);
    this.legL = new THREE.Group(); this.legL.position.set(-0.14, 0.72, 0);
    this.legL.add(mk(new THREE.BoxGeometry(0.18, 0.68, 0.2), pantsMat, 0, -0.34, 0));
    this.group.add(this.legL);
    this.legR = new THREE.Group(); this.legR.position.set(0.14, 0.72, 0);
    this.legR.add(mk(new THREE.BoxGeometry(0.18, 0.68, 0.2), pantsMat, 0, -0.34, 0));
    this.group.add(this.legR);
    this.armL = new THREE.Group(); this.armL.position.set(-0.36, 1.4, 0);
    this.armL.add(mk(new THREE.BoxGeometry(0.14, 0.56, 0.15), shirtMat, 0, -0.28, 0));
    this.group.add(this.armL);
    this.armR = new THREE.Group(); this.armR.position.set(0.36, 1.4, 0);
    this.armR.add(mk(new THREE.BoxGeometry(0.14, 0.56, 0.15), shirtMat, 0, -0.28, 0));
    this.group.add(this.armR);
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

  populate(player, pedCount = 26, trafficCount = 12) {
    for (let i = 0; i < pedCount; i++) this._spawnPedNear(player);
    for (let i = 0; i < trafficCount; i++) this._spawnTrafficNear(player);
  }

  update(dt, player, game) {
    if (this.dead) {
      this.group.rotation.z = Math.min(Math.PI / 2, this.group.rotation.z + dt * 3);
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
    const sw = Math.sin(this.phase) * 0.65;
    this.legL.rotation.x = sw; this.legR.rotation.x = -sw;
    this.armL.rotation.x = -sw; this.armR.rotation.x = sw;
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
    this.trafficSystem = new TrafficSystem(scene, city);
    this.maxPeds = 34;
    this.maxTraffic = 14;
    this.pedSpawnTimer = 0;
    this.trafficTimer = 0;
    this._pedHitboxes = [];
  }

  reset() {
    for (const p of this.peds) this.scene.remove(p.group);
    for (const v of this.traffic) this.scene.remove(v.group);
    for (const v of this.police) this.scene.remove(v.group);
    this.peds = []; this.traffic = []; this.police = [];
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

  _placeTraffic(v, player) {
    const nodes = this.city.roadGraph.nodes;
    for (let t = 0; t < 8; t++) {
      const node = this.city.randomRoadNode(80, player.pos, 280);
      if (!node.neighbors.length) continue;
      const next = nodes[node.neighbors[(Math.random() * node.neighbors.length) | 0]];
      const dx = next.x - node.x;
      const dz = next.z - node.z;
      const len = Math.hypot(dx, dz) || 1;
      const dirX = dx / len;
      const dirZ = dz / len;
      const lane = Math.random() < 0.35 ? 1 : 0;
      const off = this.trafficSystem.laneOffset(lane);
      const along = 20 + Math.random() * Math.max(20, len - 40);
      const x = node.x + dirX * along + dirZ * off;
      const z = node.z + dirZ * along - dirX * off;
      let clear = true;
      for (const o of this.traffic) {
        if (o === v) continue;
        if (Math.hypot(o.pos.x - x, o.pos.z - z) < 12) { clear = false; break; }
      }
      if (!clear) continue;
      v.place(x, z, Math.atan2(dirX, dirZ));
      v.isTraffic = true;
      v.lane = lane;
      v.laneOffset = off;
      v.blockedTime = 0;
      v.honkCooldown = 0;
      v.ai = { node, next, prevId: node.id, lane, laneOffset: off, laneTimer: 7 + Math.random() * 10, stuck: 0 };
      return;
    }
    const node = this.city.randomRoadNode(80, player.pos, 280);
    const next = node.neighbors.length ? nodes[node.neighbors[0]] : null;
    const dirX = next ? (next.x - node.x) / 150 : 1;
    const dirZ = next ? (next.z - node.z) / 150 : 0;
    const off = this.trafficSystem.laneOffset(0);
    v.place(node.x + dirX * 30 + dirZ * off, node.z + dirZ * 30 - dirX * off, Math.atan2(dirX, dirZ));
    v.isTraffic = true;
    v.lane = 0;
    v.laneOffset = off;
    v.ai = { node, next, prevId: node.id, lane: 0, laneOffset: off, laneTimer: 7, stuck: 0 };
  }

  _spawnTrafficNear(player) {
    const type = Math.random() < 0.12 ? 'taxi' : Math.random() < 0.08 ? 'van' : Math.random() < 0.15 ? 'sports' : 'sedan';
    const v = new Vehicle(this.scene, this.city, type);
    this._placeTraffic(v, player);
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
      if (Math.hypot(p.pos.x - player.pos.x, p.pos.z - player.pos.z) > 220 || (p.dead && p.group.rotation.z > 1.4 && Math.random() < dt * 0.1)) {
        this.scene.remove(p.group);
        this.peds.splice(i, 1);
      }
    }

    this.trafficSystem.update(dt, this.traffic, player, game, this.police);
    for (const v of this.traffic) {
      if (Math.hypot(v.pos.x - player.pos.x, v.pos.z - player.pos.z) > 420) this._placeTraffic(v, player);
    }

    // police pursuit
    for (const v of this.police) {
      v.sirenOn = true;
      v._updateSiren(dt);
      v.updateAI(dt, player.pos, this.city, game, true);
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
    for (const v of this.police) this.scene.remove(v.group);
    this.police = [];
  }
}
