import * as THREE from 'three';
import { CITY } from '../world/city.js';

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

let vehicleId = 0;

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
    this.lane = 0;
    this.laneOffset = 0;
    this.blockedTime = 0;
    this.honkCooldown = 0;
    this.group = new THREE.Group();
    this.group.name = `vehicle-${type}`;
    this.group.userData.vehicle = this;
    scene.add(this.group);
    this._buildMesh();
    this.group.position.copy(this.pos);
  }

  _buildMesh() {
    const s = this.spec;
    const bodyMat = new THREE.MeshStandardMaterial({ color: this.color, metalness: 0.55, roughness: 0.35 });
    const darkMat = new THREE.MeshStandardMaterial({ color: 0x14161c, roughness: 0.6 });
    const glassMat = new THREE.MeshStandardMaterial({ color: 0x0b1622, metalness: 0.9, roughness: 0.15, transparent: true, opacity: 0.85 });
    this.bodyMat = bodyMat;

    const L = s.length, W = s.width, H = s.height;
    const body = new THREE.Mesh(new THREE.BoxGeometry(W, H * 0.55, L), bodyMat);
    body.position.y = 0.62 + H * 0.12;
    body.castShadow = true;
    this.group.add(body);

    if (this.type === 'motorcycle') {
      body.scale.set(0.75, 0.9, 1);
      const seat = new THREE.Mesh(new THREE.BoxGeometry(0.5, 0.18, 1.1), darkMat);
      seat.position.set(0, 0.95, -0.15); this.group.add(seat);
      const tank = new THREE.Mesh(new THREE.BoxGeometry(0.42, 0.32, 0.8), bodyMat);
      tank.position.set(0, 0.98, 0.35); this.group.add(tank);
      const bar = new THREE.Mesh(new THREE.BoxGeometry(0.7, 0.07, 0.07), darkMat);
      bar.position.set(0, 1.12, 0.72); this.group.add(bar);
    } else {
      const cabin = new THREE.Mesh(new THREE.BoxGeometry(W * 0.86, H * 0.5, L * 0.5), glassMat);
      cabin.position.set(0, 0.62 + H * 0.52, -L * 0.06);
      this.group.add(cabin);
      const roof = new THREE.Mesh(new THREE.BoxGeometry(W * 0.82, 0.12, L * 0.44), bodyMat);
      roof.position.set(0, 0.62 + H * 0.76, -L * 0.06);
      this.group.add(roof);
    }

    // wheels
    const wheelGeo = new THREE.CylinderGeometry(0.42, 0.42, 0.3, 12);
    wheelGeo.rotateZ(Math.PI / 2);
    const wheels = [];
    const zOff = this.type === 'motorcycle' ? [L * 0.34, -L * 0.34] : [L * 0.31, -L * 0.31];
    const xOff = this.type === 'motorcycle' ? 0 : W * 0.47;
    for (const z of zOff) {
      for (const x of (this.type === 'motorcycle' ? [0] : [-xOff, xOff])) {
        const w = new THREE.Mesh(wheelGeo, darkMat);
        w.position.set(x, 0.42, z);
        w.castShadow = true;
        this.group.add(w);
        wheels.push(w);
      }
    }
    this.wheels = wheels;

    // lights
    const headMat = new THREE.MeshStandardMaterial({ color: 0xfff4d0, emissive: 0xfff0c0, emissiveIntensity: 1.2 });
    const tailMat = new THREE.MeshStandardMaterial({ color: 0xff2233, emissive: 0xff2233, emissiveIntensity: 1.1 });
    this.headMat = headMat;
    const lightGeo = new THREE.BoxGeometry(0.3, 0.16, 0.08);
    for (const x of [-W * 0.32, W * 0.32]) {
      const hl = new THREE.Mesh(lightGeo, headMat);
      hl.position.set(x, 0.72, L / 2 + 0.01); this.group.add(hl);
      const tl = new THREE.Mesh(lightGeo, tailMat);
      tl.position.set(x, 0.72, -L / 2 - 0.01); this.group.add(tl);
    }

    if (this.isPolice) {
      this.sirenL = new THREE.Mesh(new THREE.BoxGeometry(0.4, 0.18, 0.25),
        new THREE.MeshStandardMaterial({ color: 0xff2233, emissive: 0xff2233, emissiveIntensity: 1.5 }));
      this.sirenL.position.set(-0.28, 0.62 + H * 0.85, -L * 0.02); this.group.add(this.sirenL);
      this.sirenR = new THREE.Mesh(new THREE.BoxGeometry(0.4, 0.18, 0.25),
        new THREE.MeshStandardMaterial({ color: 0x2255ff, emissive: 0x2255ff, emissiveIntensity: 1.5 }));
      this.sirenR.position.set(0.28, 0.62 + H * 0.85, -L * 0.02); this.group.add(this.sirenR);
      const stripe = new THREE.Mesh(new THREE.BoxGeometry(W * 1.01, 0.22, L * 0.5),
        new THREE.MeshStandardMaterial({ color: 0x11151d, roughness: 0.7 }));
      stripe.position.set(0, 0.62 + H * 0.2, 0); this.group.add(stripe);
    }
    const spot = new THREE.SpotLight(0xfff0c0, 0, 42, 0.5, 0.55, 1.1);
    spot.position.set(0, 0.95, L / 2 - 0.2);
    spot.target.position.set(0, -0.2, L / 2 + 18);
    this.group.add(spot, spot.target);
    this.headSpot = spot;

    if (this.isTaxi) {
      const sign = new THREE.Mesh(new THREE.BoxGeometry(0.7, 0.25, 0.35),
        new THREE.MeshStandardMaterial({ color: 0xffe9a0, emissive: 0xffd166, emissiveIntensity: 0.9 }));
      sign.position.set(0, 0.62 + H * 0.9, 0); this.group.add(sign);
    }
  }

  get forward() { return new THREE.Vector3(Math.sin(this.yaw), 0, Math.cos(this.yaw)); }

  setHeadlights(on) {
    if (this.headSpot) this.headSpot.intensity = on ? 3.2 : 0;
  }

  _updateSiren(dt) {
    if (!this.isPolice || !this.sirenL) return;
    this.blink = (this.blink || 0) + dt * 7;
    const on = Math.sin(this.blink) > 0;
    this.sirenL.material.emissiveIntensity = on ? 2.6 : 0.2;
    this.sirenR.material.emissiveIntensity = on ? 0.2 : 2.6;
  }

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
    const fwd = this.forward;
    const nx = this.pos.x + fwd.x * this.speed * dt;
    const nz = this.pos.z + fwd.z * this.speed * dt;

    // building collision at 4 corners
    const halfL = s.length / 2, halfW = s.width / 2;
    const right = new THREE.Vector3(Math.cos(this.yaw), 0, -Math.sin(this.yaw));
    let collided = false;
    for (const [l, w] of [[halfL, halfW], [halfL, -halfW], [-halfL, halfW], [-halfL, -halfW]]) {
      const px = nx + fwd.x * l + right.x * w;
      const pz = nz + fwd.z * l + right.z * w;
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
    for (const w of this.wheels) w.rotation.x += this.speed * dt * 2.2;
    if (this.wheels.length >= 4) {
      this.wheels[0].rotation.y = this.steer * 0.5;
      this.wheels[1].rotation.y = this.steer * 0.5;
    }
    if (this.sirenL) {
      const on = this.sirenOn ? (Math.sin(performance.now() * 0.012) > 0) : false;
      this.sirenL.material.emissiveIntensity = on ? 2.4 : 0.2;
      this.sirenR.material.emissiveIntensity = on ? 0.2 : 2.4;
    }
    this.headMat.emissiveIntensity = game?.nightFactor > 0.4 ? 1.6 : 0.5;
  }

  updateAI(dt, target, city, game, pathfind = false, opts = null) {
    // road-graph navigation toward target
    if (!this.ai) this.ai = { node: city.nearestNode(this.pos.x, this.pos.z), next: null, stuck: 0 };
    const ai = this.ai;
    if (pathfind) {
      ai.repath = (ai.repath ?? 0) - dt;
      if (!ai.path || ai.repath <= 0) {
        const start = city.nearestNode(this.pos.x, this.pos.z);
        const goal = city.nearestNode(target.x, target.z);
        ai.path = city.findPath(start.id, goal.id).slice(1);
        ai.repath = 1.4;
      }
      while (ai.path.length && Math.hypot(ai.path[0].x - this.pos.x, ai.path[0].z - this.pos.z) < 15) ai.path.shift();
      ai.next = ai.path[0] || city.nearestNode(target.x, target.z);
      const playerDist = Math.hypot(target.x - this.pos.x, target.z - this.pos.z);
      const nodeDist = Math.hypot(ai.next.x - this.pos.x, ai.next.z - this.pos.z);
      if (playerDist < 45 || (!ai.path.length && nodeDist < 20)) ai.next = target;
    } else if (!opts && (!ai.next || Math.hypot(ai.next.x - this.pos.x, ai.next.z - this.pos.z) < 14)) {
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
    if (!ai.next) return;

    // Lane target: shift the node target sideways, half a lane to the right.
    let dirX = ai.next.x - this.pos.x;
    let dirZ = ai.next.z - this.pos.z;
    const distNode = Math.hypot(dirX, dirZ) || 1;
    dirX /= distNode;
    dirZ /= distNode;
    let tx = ai.next.x;
    let tz = ai.next.z;
    if (opts?.laneOffset) {
      tx += dirZ * opts.laneOffset;
      tz += -dirX * opts.laneOffset;
    }

    const dx = tx - this.pos.x, dz = tz - this.pos.z;
    const desired = Math.atan2(dx, dz);
    let diff = desired - this.yaw;
    while (diff > Math.PI) diff -= Math.PI * 2;
    while (diff < -Math.PI) diff += Math.PI * 2;
    const dist = Math.hypot(dx, dz);
    const steer = Math.max(-1, Math.min(1, diff * 2.2));
    const arrived = !opts && Math.hypot(target.x - this.pos.x, target.z - this.pos.z) < 7;
    let throttle = arrived ? 0 : dist > 30 ? (Math.abs(diff) > 1.2 ? 0.45 : 1) : 0.35;
    let brake = arrived ? 1 : 0;

    if (opts) {
      const stopDist = opts.stopDistance ?? (CITY.roadHalf + 2 + this.spec.length / 2);
      const toStop = distNode - stopDist;

      // Brake for red/amber; once past the line, clear the junction.
      if (opts.signal && opts.signal !== 'green' && toStop > -1.5 && toStop < 26) {
        const decel = 16;
        const safeSpeed = Math.sqrt(2 * decel * Math.max(0, toStop));
        if (this.speed > safeSpeed + 0.4) {
          throttle = 0;
          brake = Math.max(brake, Math.min(1, 0.4 + (this.speed - safeSpeed) / Math.max(3, this.speed)));
        }
        if (toStop <= 0.6) {
          throttle = 0;
          brake = 1;
          if (Math.abs(this.speed) < 0.5) this.speed = 0;
        }
      }

      // Cheap car-following: keep a gap to the vehicle ahead in this lane.
      if (opts.obstacle) {
        const o = opts.obstacle;
        if (o.gap < 3.5) { throttle = 0; brake = 1; }
        else if (o.gap < 14 && this.speed > o.speed + 0.5) {
          throttle = 0;
          brake = Math.max(brake, Math.min(1, (14 - o.gap) / 12));
        }
      }

      // Simple intersection yield: the car farther from the node waits.
      if (opts.yieldTo && toStop > -1 && toStop < 22) {
        throttle = 0;
        brake = Math.max(brake, toStop < 2 ? 1 : 0.65);
      }
    }

    this.update(dt, { throttle, steer, brake }, game);

    // Stuck recovery. A car waiting at a red light is not stuck.
    if (opts?.signalHold) ai.stuck = 0;
    else if (Math.abs(this.speed) < 1.5) ai.stuck += dt; else ai.stuck = 0;
    const stuckLimit = opts ? 7 : 2.5;
    if (ai.stuck > stuckLimit) {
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
