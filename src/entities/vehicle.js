import * as THREE from 'three';
import { mergeParts, boxPart } from '../core/merge.js';

export const VEHICLE_TYPES = {
  sedan: { name: 'Sedan', maxSpeed: 33, accel: 9.5, handling: 0.95, length: 4.4, width: 1.9, height: 1.5, price: 1800 },
  sports: { name: 'Vortex GT', maxSpeed: 54, accel: 15, handling: 1.15, length: 4.5, width: 1.95, height: 1.15, price: 6200 },
  muscle: { name: 'Thunder V8', maxSpeed: 46, accel: 12.5, handling: 0.85, length: 4.8, width: 2.0, height: 1.35, price: 4200 },
  van: { name: 'Boxer Van', maxSpeed: 27, accel: 7, handling: 0.7, length: 5.6, width: 2.2, height: 2.4, price: 2400 },
  taxi: { name: 'Taxi', maxSpeed: 34, accel: 10, handling: 0.95, length: 4.4, width: 1.9, height: 1.5, price: 0 },
  police: { name: 'Police Cruiser', maxSpeed: 44, accel: 13, handling: 1.05, length: 4.6, width: 1.95, height: 1.5, price: 0 },
  motorcycle: { name: 'Neon Blade', maxSpeed: 58, accel: 19, handling: 1.35, length: 2.4, width: 0.7, height: 1.1, price: 3600 },
};

const CAR_COLORS = [0xd8d8e0, 0x1b1e28, 0x8b1e2e, 0x1e5a8b, 0x2e8b57, 0xd8a018, 0x6a1e8b, 0xc0c0c8, 0x2a2f3a, 0x9a3a2a];

// Shared across every vehicle: one material means one shader program and cheap
// state changes, while per-vertex colours keep body/trim variation.
const BODY_MAT = new THREE.MeshStandardMaterial({ vertexColors: true, metalness: 0.45, roughness: 0.42 });
const LIGHT_MAT = new THREE.MeshBasicMaterial({ vertexColors: true, toneMapped: false });
const SIREN_GEO = new THREE.BoxGeometry(0.4, 0.18, 0.25);
const SIREN_RED = new THREE.MeshBasicMaterial({ color: 0xff2233, toneMapped: false });
const SIREN_BLUE = new THREE.MeshBasicMaterial({ color: 0x2255ff, toneMapped: false });
const GLASS_COLOR = 0x0b1622;
const WHEEL_COLOR = 0x14161c;
const LOD_NEAR = 130;

let vehicleId = 0;

// All wheels live in a single InstancedMesh, so the whole city traffic fleet
// costs one draw call instead of four per car.
const wheelPools = new WeakMap();
const MAX_WHEELS = 320;
const _wheelMatrix = new THREE.Matrix4();
const _rootMatrix = new THREE.Matrix4();
const _localMatrix = new THREE.Matrix4();
const _wheelEuler = new THREE.Euler();

class WheelPool {
  constructor(scene) {
    this.scene = scene;
    const geometry = new THREE.CylinderGeometry(0.42, 0.42, 0.3, 12);
    geometry.rotateZ(Math.PI / 2);
    this.mesh = new THREE.InstancedMesh(geometry, new THREE.MeshStandardMaterial({ color: WHEEL_COLOR, roughness: 0.6 }), MAX_WHEELS);
    this.mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    this.mesh.frustumCulled = false;
    this.mesh.castShadow = true;
    this.mesh.count = 0;
    this.mesh.name = 'vehicle-wheels';
    scene.add(this.mesh);
    this.entries = [];
  }

  register(vehicle) {
    if (!this.entries.includes(vehicle)) this.entries.push(vehicle);
  }

  unregister(vehicle) {
    const i = this.entries.indexOf(vehicle);
    if (i >= 0) this.entries.splice(i, 1);
  }

  update() {
    let k = 0;
    for (const v of this.entries) {
      _rootMatrix.makeRotationY(v.yaw);
      _rootMatrix.setPosition(v.pos.x, 0, v.pos.z);
      for (const w of v.wheelSpecs) {
        if (k >= MAX_WHEELS) break;
        const steer = w.steer ? v.steer * 0.5 : 0;
        _wheelEuler.set(w.spin, steer, 0);
        _localMatrix.makeRotationFromEuler(_wheelEuler);
        _localMatrix.setPosition(w.x, 0.42, w.z);
        _wheelMatrix.multiplyMatrices(_rootMatrix, _localMatrix);
        this.mesh.setMatrixAt(k++, _wheelMatrix);
      }
    }
    this.mesh.count = k;
    this.mesh.instanceMatrix.needsUpdate = true;
  }
}

function wheelPoolFor(scene) {
  let pool = wheelPools.get(scene);
  if (!pool) { pool = new WheelPool(scene); wheelPools.set(scene, pool); }
  return pool;
}

export function updateWheels(scene) {
  wheelPools.get(scene)?.update();
}

export function setVehicleLightLevel(level) {
  LIGHT_MAT.color.setScalar(level);
}

export class Vehicle {
  constructor(scene, city, type = 'sedan', color = null) {
    this.scene = scene;
    this.city = city;
    this.type = type;
    this.spec = VEHICLE_TYPES[type] || VEHICLE_TYPES.sedan;
    this.id = ++vehicleId;
    this.color = color ?? (type === 'taxi' ? 0xffc21a : type === 'police' ? 0xf0f4f8 : CAR_COLORS[(Math.random() * CAR_COLORS.length) | 0]);
    this.pos = new THREE.Vector3();
    this.yaw = 0;
    this.speed = 0;
    this.steer = 0;
    this.driver = null;
    this.isPolice = type === 'police';
    this.isTaxi = type === 'taxi';
    this.health = 100;
    this.ai = null;
    this.wheelSpecs = [];
    this.group = new THREE.Group();
    this.group.name = `vehicle-${type}`;
    this.group.userData.vehicle = this;
    scene.add(this.group);
    this._buildMesh();
    this.group.position.copy(this.pos);
    wheelPoolFor(scene).register(this);
  }

  _buildMesh() {
    const s = this.spec;
    const L = s.length, W = s.width, H = s.height;
    const bodyY = 0.62 + H * 0.12;
    const parts = [];
    const lights = [];

    if (this.type === 'motorcycle') {
      parts.push(boxPart(W * 0.75, H * 0.55 * 0.9, L, 0, bodyY, 0, this.color));
      parts.push(boxPart(0.5, 0.18, 1.1, 0, 0.95, -0.15, WHEEL_COLOR));
      parts.push(boxPart(0.42, 0.32, 0.8, 0, 0.98, 0.35, this.color));
      parts.push(boxPart(0.7, 0.07, 0.07, 0, 1.12, 0.72, WHEEL_COLOR));
    } else {
      parts.push(boxPart(W, H * 0.55, L, 0, bodyY, 0, this.color));
      parts.push(boxPart(W * 0.86, H * 0.5, L * 0.5, 0, 0.62 + H * 0.52, -L * 0.06, GLASS_COLOR));
      parts.push(boxPart(W * 0.82, 0.12, L * 0.44, 0, 0.62 + H * 0.76, -L * 0.06, this.color));
    }

    if (this.isPolice) {
      parts.push(boxPart(W * 1.01, 0.22, L * 0.5, 0, 0.62 + H * 0.2, 0, 0x11151d));
      this.sirenL = new THREE.Mesh(SIREN_GEO, SIREN_RED);
      this.sirenL.position.set(-0.28, 0.62 + H * 0.85, -L * 0.02);
      this.sirenR = new THREE.Mesh(SIREN_GEO, SIREN_BLUE);
      this.sirenR.position.set(0.28, 0.62 + H * 0.85, -L * 0.02);
      this.group.add(this.sirenL, this.sirenR);
    }

    const lightGeo = [0.3, 0.16, 0.08];
    for (const x of [-W * 0.32, W * 0.32]) {
      lights.push(boxPart(...lightGeo, x, 0.72, L / 2 + 0.01, 0xfff4d0));
      lights.push(boxPart(...lightGeo, x, 0.72, -L / 2 - 0.01, 0xff2233));
    }
    if (this.isTaxi) lights.push(boxPart(0.7, 0.25, 0.35, 0, 0.62 + H * 0.9, 0, 0xffe9a0));

    const body = new THREE.Mesh(mergeParts(parts), BODY_MAT);
    body.castShadow = true;
    this.body = body;
    this.group.add(body);

    this.lightsMesh = new THREE.Mesh(mergeParts(lights), LIGHT_MAT);
    this.group.add(this.lightsMesh);

    const zOff = this.type === 'motorcycle' ? [L * 0.34, -L * 0.34] : [L * 0.31, -L * 0.31];
    const xOff = this.type === 'motorcycle' ? [0] : [-W * 0.47, W * 0.47];
    for (const z of zOff) {
      for (const x of xOff) this.wheelSpecs.push({ x, z, spin: 0, steer: z > 0 });
    }
  }

  get forward() { return new THREE.Vector3(Math.sin(this.yaw), 0, Math.cos(this.yaw)); }

  place(x, z, yaw = 0) {
    this.pos.set(x, 0, z);
    this.yaw = yaw;
    this.speed = 0;
    this.sync();
  }

  sync() {
    this.group.position.copy(this.pos);
    this.group.rotation.y = this.yaw;
  }

  // Distance based detail: small/far vehicles skip their light mesh and shadow.
  setLOD(dist) {
    const near = dist < LOD_NEAR;
    if (this.lightsMesh && this.lightsMesh.visible !== near) this.lightsMesh.visible = near;
    if (this.body && this.body.castShadow !== near) this.body.castShadow = near;
    if (this.sirenL && !near) {
      if (this.sirenL.visible) this.sirenL.visible = false;
      if (this.sirenR.visible) this.sirenR.visible = false;
    }
  }

  dispose() {
    if (this._disposed) return;
    this._disposed = true;
    this.scene.remove(this.group);
    wheelPoolFor(this.scene).unregister(this);
    this.body?.geometry.dispose();
    this.lightsMesh?.geometry.dispose();
  }

  // controls: { throttle: -1..1, steer: -1..1, brake: 0..1 }
  update(dt, controls, game) {
    const s = this.spec;
    const throttle = controls.throttle || 0;
    const steerInput = controls.steer || 0;
    const brake = controls.brake || 0;

    const max = s.maxSpeed;
    const accel = s.accel * (this.driver ? 1 : 0.7);
    if (throttle > 0) this.speed += throttle * accel * dt;
    else if (throttle < 0) this.speed += throttle * accel * 1.2 * dt;
    if (brake > 0) this.speed -= Math.sign(this.speed) * brake * 18 * dt;
    this.speed -= this.speed * 0.55 * dt;
    this.speed = Math.max(-max * 0.4, Math.min(max, this.speed));

    const grip = 1 - Math.min(1, Math.abs(this.speed) / max) * 0.5;
    const targetSteer = steerInput * s.handling * grip;
    this.steer += (targetSteer - this.steer) * Math.min(1, dt * 8);

    if (Math.abs(this.speed) > 0.15) {
      this.yaw += this.steer * Math.sign(this.speed) * Math.min(1, Math.abs(this.speed) / 14) * 2.2 * dt;
    }
    const fwdX = Math.sin(this.yaw), fwdZ = Math.cos(this.yaw);
    const nx = this.pos.x + fwdX * this.speed * dt;
    const nz = this.pos.z + fwdZ * this.speed * dt;

    // building collision at 4 corners
    const halfL = s.length / 2, halfW = s.width / 2;
    const rightX = Math.cos(this.yaw), rightZ = -Math.sin(this.yaw);
    let collided = false;
    for (const [l, w] of [[halfL, halfW], [halfL, -halfW], [-halfL, halfW], [-halfL, -halfW]]) {
      const px = nx + fwdX * l + rightX * w;
      const pz = nz + fwdZ * l + rightZ * w;
      for (const c of this.city.nearbyColliders(px, pz, 3)) {
        if (px > c.minX && px < c.maxX && pz > c.minZ && pz < c.maxZ) {
          collided = true;
          const cx = (c.minX + c.maxX) / 2, cz = (c.minZ + c.maxZ) / 2;
          const dx = nx - cx, dz = nz - cz;
          const d = Math.hypot(dx, dz) || 1;
          this.pos.x += (dx / d) * 0.6;
          this.pos.z += (dz / d) * 0.6;
          if (Math.abs(this.speed) > 6) game?.onVehicleCrash?.(this, Math.abs(this.speed));
          this.speed *= -0.18;
          this.health -= Math.abs(this.speed) * 0.4;
          break;
        }
      }
      if (collided) break;
    }
    if (!collided) { this.pos.x = nx; this.pos.z = nz; }

    const bound = 860;
    this.pos.x = Math.max(-bound, Math.min(bound, this.pos.x));
    this.pos.z = Math.max(-bound, Math.min(bound, this.pos.z));

    this.sync();
    for (const w of this.wheelSpecs) w.spin += this.speed * dt * 2.2;
    if (this.sirenL) {
      const on = this.sirenOn && Math.sin(performance.now() * 0.012) > 0;
      this.sirenL.visible = on && this.lightsMesh.visible;
      this.sirenR.visible = !on && this.lightsMesh.visible;
    }
  }

  updateAI(dt, target, city, game) {
    // road-graph navigation toward target
    if (!this.ai) this.ai = { node: city.nearestNode(this.pos.x, this.pos.z), next: null, stuck: 0 };
    const ai = this.ai;
    if (!ai.next || Math.hypot(ai.next.x - this.pos.x, ai.next.z - this.pos.z) < 14) {
      ai.node = city.nearestNode(this.pos.x, this.pos.z);
      const nodes = city.roadGraph.nodes;
      let best = null, bestD = Infinity;
      for (const nid of ai.node.neighbors) {
        const n = nodes[nid];
        const d = Math.hypot(n.x - target.x, n.z - target.z);
        if (d < bestD) { bestD = d; best = n; }
      }
      ai.next = best || ai.node;
    }
    const dx = ai.next.x - this.pos.x, dz = ai.next.z - this.pos.z;
    const desired = Math.atan2(dx, dz);
    let diff = desired - this.yaw;
    while (diff > Math.PI) diff -= Math.PI * 2;
    while (diff < -Math.PI) diff += Math.PI * 2;
    const dist = Math.hypot(dx, dz);
    const steer = Math.max(-1, Math.min(1, diff * 2));
    const throttle = dist > 30 ? 1 : 0.35;
    this.update(dt, { throttle, steer, brake: 0 }, game);

    // stuck recovery
    if (Math.abs(this.speed) < 1.5) ai.stuck += dt; else ai.stuck = 0;
    if (ai.stuck > 2.5) {
      this.pos.x += (Math.random() - 0.5) * 6;
      this.pos.z += (Math.random() - 0.5) * 6;
      this.yaw += Math.PI * (Math.random() - 0.5);
      ai.stuck = 0;
      ai.next = null;
    }
  }
}

export function spawnVehicle(scene, city, type, x, z, yaw = 0) {
  const v = new Vehicle(scene, city, type);
  v.place(x, z, yaw);
  return v;
}
