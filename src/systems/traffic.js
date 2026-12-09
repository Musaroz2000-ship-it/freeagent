import * as THREE from 'three';
import { CITY } from '../world/city.js';

// Two lanes per direction: 11-unit half-road / 2 = 5.5-wide lanes.
const LANE_W = CITY.roadHalf / 2;

export const TRAFFIC = {
  laneWidth: LANE_W,
  laneOffsets: [LANE_W / 2, LANE_W * 1.5],
  greenTime: 6.0,
  amberTime: 1.6,
  stopLine: CITY.roadHalf + 2,
  approachRange: 26,
  blockRange: 18,
  laneHalfWidth: 2.9,
  yieldRadius: 24,
};

const AXIS_X = 'x';
const AXIS_Z = 'z';
const LAMP_COLORS = { red: 0xff2233, amber: 0xffb020, green: 0x33ff77 };
const OFF_COLORS = { red: 0x2a0d12, amber: 0x2a2008, green: 0x0a2a16 };

// Road-graph traffic: right-hand lanes, stop lines, alternating signals,
// car-following, lane changes and intersection yielding. Everything uses
// cheap distance checks against the traffic array; no raycasts per car.
export class TrafficSystem {
  constructor(scene, city) {
    this.scene = scene;
    this.city = city;
    this.time = 0;
    this.cycle = 2 * (TRAFFIC.greenTime + TRAFFIC.amberTime);
    this.override = null;
    this.phase = { x: null, z: null };
    this._cars = [];
    this.group = new THREE.Group();
    this.group.name = 'traffic-signals';
    scene.add(this.group);
    this._build();
    this._applySignalVisuals(true);
  }

  laneOffset(lane) {
    const offsets = TRAFFIC.laneOffsets;
    return offsets[lane % offsets.length];
  }

  signalForAxis(axis) {
    if (this.override) return this.override[axis] || 'green';
    const t = this.time % this.cycle;
    const half = TRAFFIC.greenTime + TRAFFIC.amberTime;
    if (t < TRAFFIC.greenTime) return axis === AXIS_X ? 'green' : 'red';
    if (t < half) return axis === AXIS_X ? 'amber' : 'red';
    if (t < half + TRAFFIC.greenTime) return axis === AXIS_X ? 'red' : 'green';
    return axis === AXIS_X ? 'red' : 'amber';
  }

  // Test / debug hooks.
  setPhase(greenAxis) {
    this.time = greenAxis === AXIS_X ? 0 : TRAFFIC.greenTime + TRAFFIC.amberTime;
    this.override = null;
    this._applySignalVisuals(true);
  }

  setOverride(states) {
    this.override = { ...states };
    this._applySignalVisuals(true);
  }

  clearOverride() {
    this.override = null;
    this._applySignalVisuals(true);
  }

  // ---------- signal geometry ----------
  _build() {
    const nodes = this.city.roadGraph.nodes;
    const idx = this.city.roadGraph.idx;
    const r = CITY.roadHalf + 2.4;
    const heads = [];
    const lines = [];

    for (let i = 1; i < CITY.gridN; i++) {
      for (let j = 1; j < CITY.gridN; j++) {
        const n = nodes[idx(i, j)];
        // One head per approach, mounted on the right-hand far corner.
        heads.push({ x: n.x + r, z: n.z - r, axis: AXIS_X, toX: -r, toZ: r });
        heads.push({ x: n.x - r, z: n.z + r, axis: AXIS_X, toX: r, toZ: -r });
        heads.push({ x: n.x + r, z: n.z + r, axis: AXIS_Z, toX: -r, toZ: -r });
        heads.push({ x: n.x - r, z: n.z - r, axis: AXIS_Z, toX: r, toZ: r });

        const d = TRAFFIC.stopLine;
        const h = CITY.roadHalf / 2;
        lines.push({ x: n.x - d, z: n.z - h, sx: 0.55, sz: CITY.roadHalf }); // +X approach
        lines.push({ x: n.x + d, z: n.z + h, sx: 0.55, sz: CITY.roadHalf }); // -X approach
        lines.push({ x: n.x + h, z: n.z - d, sx: CITY.roadHalf, sz: 0.55 }); // +Z approach
        lines.push({ x: n.x - h, z: n.z + d, sx: CITY.roadHalf, sz: 0.55 }); // -Z approach
      }
    }
    this.heads = heads;

    const dummy = new THREE.Object3D();

    const poleGeo = new THREE.CylinderGeometry(0.08, 0.12, 5.0, 6);
    const poleMat = new THREE.MeshStandardMaterial({ color: 0x232a36, metalness: 0.6, roughness: 0.5 });
    const housingGeo = new THREE.BoxGeometry(0.72, 2.0, 0.42);
    const housingMat = new THREE.MeshStandardMaterial({ color: 0x161b24, metalness: 0.4, roughness: 0.6 });
    const lampGeo = new THREE.SphereGeometry(0.17, 6, 4);

    const poles = new THREE.InstancedMesh(poleGeo, poleMat, heads.length);
    const housings = new THREE.InstancedMesh(housingGeo, housingMat, heads.length);
    poles.frustumCulled = false;
    housings.frustumCulled = false;
    heads.forEach((h, k) => {
      const len = Math.hypot(h.toX, h.toZ) || 1;
      h.ox = (h.toX / len) * 0.32;
      h.oz = (h.toZ / len) * 0.32;
      dummy.position.set(h.x, 2.5, h.z);
      dummy.rotation.set(0, 0, 0);
      dummy.scale.set(1, 1, 1);
      dummy.updateMatrix();
      poles.setMatrixAt(k, dummy.matrix);

      dummy.position.set(h.x + h.ox * 0.5, 4.4, h.z + h.oz * 0.5);
      dummy.rotation.set(0, Math.atan2(h.toX, h.toZ), 0);
      dummy.updateMatrix();
      housings.setMatrixAt(k, dummy.matrix);
    });
    poles.instanceMatrix.needsUpdate = true;
    housings.instanceMatrix.needsUpdate = true;
    this.group.add(poles, housings);

    // Lamp instances are grouped by axis + colour so a phase change only
    // touches six shared materials.
    this.lampMats = { x: {}, z: {} };
    this.lampMeshes = { x: {}, z: {} };
    for (const axis of [AXIS_X, AXIS_Z]) {
      const axisHeads = heads.filter((h) => h.axis === axis);
      for (const color of ['red', 'amber', 'green']) {
        const mat = new THREE.MeshStandardMaterial({
          color: OFF_COLORS[color],
          emissive: LAMP_COLORS[color],
          emissiveIntensity: 0.06,
          roughness: 0.45,
          metalness: 0.1,
        });
        const mesh = new THREE.InstancedMesh(lampGeo, mat, axisHeads.length);
        mesh.frustumCulled = false;
        const y = color === 'red' ? 5.1 : color === 'amber' ? 4.4 : 3.7;
        axisHeads.forEach((h, k) => {
          dummy.position.set(h.x + h.ox, y, h.z + h.oz);
          dummy.rotation.set(0, 0, 0);
          dummy.scale.set(1, 1, 1);
          dummy.updateMatrix();
          mesh.setMatrixAt(k, dummy.matrix);
        });
        mesh.instanceMatrix.needsUpdate = true;
        this.group.add(mesh);
        this.lampMats[axis][color] = mat;
        this.lampMeshes[axis][color] = mesh;
      }
    }

    const lineGeo = new THREE.BoxGeometry(1, 0.04, 1);
    const lineMat = new THREE.MeshBasicMaterial({ color: 0xd8dee8 });
    const stopLines = new THREE.InstancedMesh(lineGeo, lineMat, lines.length);
    stopLines.frustumCulled = false;
    lines.forEach((l, k) => {
      dummy.position.set(l.x, 0.06, l.z);
      dummy.rotation.set(0, 0, 0);
      dummy.scale.set(l.sx, 1, l.sz);
      dummy.updateMatrix();
      stopLines.setMatrixAt(k, dummy.matrix);
    });
    stopLines.instanceMatrix.needsUpdate = true;
    this.group.add(stopLines);
  }

  _applySignalVisuals(force = false) {
    const sx = this.signalForAxis(AXIS_X);
    const sz = this.signalForAxis(AXIS_Z);
    if (!force && sx === this.phase.x && sz === this.phase.z) return;
    this.phase = { x: sx, z: sz };
    for (const axis of [AXIS_X, AXIS_Z]) {
      const state = axis === AXIS_X ? sx : sz;
      for (const color of ['red', 'amber', 'green']) {
        const on = state === color;
        const mat = this.lampMats[axis][color];
        mat.color.setHex(on ? LAMP_COLORS[color] : OFF_COLORS[color]);
        mat.emissiveIntensity = on ? 2.6 : 0.06;
      }
    }
  }

  // ---------- per-frame traffic brain ----------
  update(dt, traffic, player, game, police = []) {
    this.time += dt;
    this._applySignalVisuals();
    if (!traffic.length) return;

    const cars = this._cars;
    cars.length = 0;
    for (const v of traffic) cars.push(v);
    if (player?.inVehicle) cars.push(player.inVehicle);
    for (const v of police) cars.push(v);

    for (const v of traffic) this._drive(v, dt, cars, player, game);
  }

  _pickNext(node, prevId) {
    if (!node) return null;
    const nodes = this.city.roadGraph.nodes;
    const options = node.neighbors.filter((id) => id !== prevId);
    const pool = options.length ? options : node.neighbors;
    if (!pool.length) return node;
    return nodes[pool[(Math.random() * pool.length) | 0]];
  }

  _drive(v, dt, cars, player, game) {
    const ai = v.ai;
    if (!ai) return;
    if (ai.lane == null) ai.lane = 0;
    if (ai.laneOffset == null) ai.laneOffset = this.laneOffset(ai.lane);
    if (ai.laneTimer == null) ai.laneTimer = 7 + Math.random() * 10;
    if (ai.stuck == null) ai.stuck = 0;

    let next = ai.next;
    if (!next) {
      ai.node = this.city.nearestNode(v.pos.x, v.pos.z);
      next = this._pickNext(ai.node, ai.prevId);
      ai.next = next;
    }
    if (!next) return;

    let distNode = Math.hypot(next.x - v.pos.x, next.z - v.pos.z);
    if (distNode < 11) {
      ai.prevId = ai.node?.id;
      ai.node = this.city.nearestNode(v.pos.x, v.pos.z);
      ai.next = this._pickNext(ai.node, ai.prevId);
      next = ai.next;
      if (!next) return;
      distNode = Math.hypot(next.x - v.pos.x, next.z - v.pos.z);
    }

    v.honkCooldown = Math.max(0, (v.honkCooldown || 0) - dt);

    // Lane changes: occasional, and forced when blocked for a while.
    ai.laneTimer -= dt;
    if (ai.laneTimer <= 0) {
      ai.laneTimer = 7 + Math.random() * 12;
      if (distNode > 28 && Math.abs(v.speed) > 3 && Math.random() < 0.55) {
        this._tryLaneChange(v, cars, 1 - ai.lane);
      }
    }

    // Keep the AI target a half-lane to the right of the road centreline.
    const targetOffset = this.laneOffset(ai.lane);
    ai.laneOffset += (targetOffset - ai.laneOffset) * Math.min(1, dt * 2.2);

    const dx = next.x - v.pos.x;
    const dz = next.z - v.pos.z;
    const axis = Math.abs(dx) >= Math.abs(dz) ? AXIS_X : AXIS_Z;

    const stopCenter = TRAFFIC.stopLine + v.spec.length / 2;
    let signal = 'green';
    let signalHold = false;
    if (distNode < stopCenter + TRAFFIC.approachRange) {
      signal = this.signalForAxis(axis);
      if (signal !== 'green' && distNode > stopCenter - 2) signalHold = true;
    }

    const obstacle = this._findObstacle(v, cars);
    const yieldTo = distNode < TRAFFIC.yieldRadius && this._shouldYield(v, cars, next, distNode);

    const blocked = signalHold || (obstacle && obstacle.gap < 8) || yieldTo;
    if (blocked && Math.abs(v.speed) < 1.2) {
      v.blockedTime = (v.blockedTime || 0) + dt;
      if (v.blockedTime > 1.2 && v.honkCooldown <= 0) {
        v.honkCooldown = 2.5 + Math.random() * 2.5;
        if (player && Math.hypot(v.pos.x - player.pos.x, v.pos.z - player.pos.z) < 90) {
          game?.audio?.sfx?.('horn');
        }
      }
    } else {
      v.blockedTime = 0;
    }

    if (v.blockedTime > 2.0 && Math.abs(v.speed) < 1.2) {
      if (this._tryLaneChange(v, cars, 1 - ai.lane)) {
        v.blockedTime = 0;
        ai.laneTimer = 8 + Math.random() * 8;
      }
    }

    v.updateAI(dt, next, this.city, game, false, {
      laneOffset: ai.laneOffset,
      signal,
      stopDistance: stopCenter,
      obstacle,
      yieldTo,
      signalHold,
    });
  }

  _tryLaneChange(v, cars, lane) {
    const ai = v.ai;
    if (!ai || lane === ai.lane) return false;
    const candidate = this.laneOffset(lane);
    const shift = candidate - ai.laneOffset;
    const fx = Math.sin(v.yaw);
    const fz = Math.cos(v.yaw);
    const rx = fz;
    const rz = -fx;
    for (const o of cars) {
      if (o === v) continue;
      const relx = o.pos.x - v.pos.x;
      const relz = o.pos.z - v.pos.z;
      if (Math.abs(relx) > 20 || Math.abs(relz) > 20) continue;
      const long = relx * fx + relz * fz;
      const lat = relx * rx + relz * rz;
      if (Math.abs(long) < 14 && Math.abs(lat - shift) < 3.4) return false;
    }
    ai.lane = lane;
    return true;
  }

  _findObstacle(v, cars) {
    const fx = Math.sin(v.yaw);
    const fz = Math.cos(v.yaw);
    const rx = fz;
    const rz = -fx;
    let best = null;
    for (const o of cars) {
      if (o === v) continue;
      const relx = o.pos.x - v.pos.x;
      const relz = o.pos.z - v.pos.z;
      if (Math.abs(relx) > 22 || Math.abs(relz) > 22) continue;
      const long = relx * fx + relz * fz;
      if (long <= 0 || long > TRAFFIC.blockRange + 4) continue;
      const lat = relx * rx + relz * rz;
      if (Math.abs(lat) > TRAFFIC.laneHalfWidth) continue;
      const gap = long - (v.spec.length + (o.spec?.length || 4)) / 2;
      if (!best || gap < best.gap) best = { gap, speed: o.speed, car: o };
    }
    return best;
  }

  _shouldYield(v, cars, node, myDist) {
    for (const o of cars) {
      if (o === v || !o.isTraffic) continue;
      const od = Math.hypot(o.pos.x - node.x, o.pos.z - node.z);
      if (od > TRAFFIC.yieldRadius) continue;
      const closer = od < myDist - 0.8;
      const tie = Math.abs(od - myDist) <= 0.8 && o.id < v.id;
      if ((closer || tie) && (o.speed > 1 || od < TRAFFIC.stopLine)) return true;
    }
    return false;
  }
}
