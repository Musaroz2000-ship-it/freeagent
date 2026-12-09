import * as THREE from 'three';
import { CLOTHES } from '../core/state.js';

export class Player {
  constructor(scene, city) {
    this.scene = scene;
    this.city = city;
    this.group = new THREE.Group();
    this.group.name = 'player';
    scene.add(this.group);

    this.pos = new THREE.Vector3(0, 0, 60);
    this.vel = new THREE.Vector3();
    this.yaw = Math.PI;
    this.radius = 0.45;
    this.onGround = true;
    this.health = 100;
    this.armor = 0;
    this.weapon = 'fists';
    this.aiming = false;
    this.sprinting = false;
    this.inVehicle = null;
    this.phase = 0;
    this.lastStep = 0;
    this.dead = false;
    this.skin = 0xc98f6a;
    this.hair = 0x1b1a22;
    this._buildBody();
    this.setClothes('teal');
    this.syncMesh();
  }

  _buildBody() {
    const mk = (geo, mat, x, y, z) => {
      const m = new THREE.Mesh(geo, mat);
      m.position.set(x, y, z);
      m.castShadow = true;
      return m;
    };
    this.clothesMat = new THREE.MeshStandardMaterial({ color: 0x18c8c8, roughness: 0.75 });
    this.pantsMat = new THREE.MeshStandardMaterial({ color: 0x232a3a, roughness: 0.9 });
    this.skinMat = new THREE.MeshStandardMaterial({ color: this.skin, roughness: 0.85 });
    this.shoeMat = new THREE.MeshStandardMaterial({ color: 0x14161c, roughness: 0.8 });
    this.hairMat = new THREE.MeshStandardMaterial({ color: this.hair, roughness: 0.9 });

    this.torso = mk(new THREE.BoxGeometry(0.62, 0.78, 0.34), this.clothesMat, 0, 1.16, 0);
    this.group.add(this.torso);
    const hips = mk(new THREE.BoxGeometry(0.56, 0.26, 0.32), this.pantsMat, 0, 0.76, 0);
    this.group.add(hips);
    this.head = mk(new THREE.SphereGeometry(0.2, 16, 14), this.skinMat, 0, 1.72, 0);
    this.group.add(this.head);
    const hair = mk(new THREE.SphereGeometry(0.21, 16, 12, 0, Math.PI * 2, 0, Math.PI * 0.55), this.hairMat, 0, 1.75, -0.01);
    this.group.add(hair);
    const nose = mk(new THREE.BoxGeometry(0.07, 0.09, 0.08), this.skinMat, 0, 1.7, 0.19);
    this.group.add(nose);

    const armGeo = new THREE.BoxGeometry(0.16, 0.6, 0.17);
    this.armL = new THREE.Group(); this.armL.position.set(-0.39, 1.48, 0);
    const armLMesh = mk(armGeo, this.clothesMat, 0, -0.3, 0); this.armL.add(armLMesh);
    const handL = mk(new THREE.SphereGeometry(0.09, 8, 8), this.skinMat, 0, -0.62, 0); this.armL.add(handL);
    this.group.add(this.armL);

    this.armR = new THREE.Group(); this.armR.position.set(0.39, 1.48, 0);
    const armRMesh = mk(armGeo, this.clothesMat, 0, -0.3, 0); this.armR.add(armRMesh);
    const handR = mk(new THREE.SphereGeometry(0.09, 8, 8), this.skinMat, 0, -0.62, 0); this.armR.add(handR);
    this.group.add(this.armR);

    const legGeo = new THREE.BoxGeometry(0.2, 0.68, 0.22);
    this.legL = new THREE.Group(); this.legL.position.set(-0.16, 0.74, 0);
    this.legL.add(mk(legGeo, this.pantsMat, 0, -0.34, 0));
    this.legL.add(mk(new THREE.BoxGeometry(0.21, 0.13, 0.3), this.shoeMat, 0, -0.68, 0.04));
    this.group.add(this.legL);

    this.legR = new THREE.Group(); this.legR.position.set(0.16, 0.74, 0);
    this.legR.add(mk(legGeo, this.pantsMat, 0, -0.34, 0));
    this.legR.add(mk(new THREE.BoxGeometry(0.21, 0.13, 0.3), this.shoeMat, 0, -0.68, 0.04));
    this.group.add(this.legR);

    // pistol prop
    this.pistol = new THREE.Group();
    const barrel = mk(new THREE.BoxGeometry(0.07, 0.09, 0.34), new THREE.MeshStandardMaterial({ color: 0x2a2e36, metalness: 0.8, roughness: 0.35 }), 0, 0, 0.16);
    const grip = mk(new THREE.BoxGeometry(0.07, 0.18, 0.08), new THREE.MeshStandardMaterial({ color: 0x181a20 }), 0, -0.12, 0.02);
    this.pistol.add(barrel, grip);
    this.pistol.position.set(0, -0.62, 0.02);
    this.pistol.visible = false;
    this.armR.add(this.pistol);

    this.muzzle = new THREE.Sprite(new THREE.SpriteMaterial({
      color: 0xffcc66, transparent: true, opacity: 0, depthWrite: false,
      blending: THREE.AdditiveBlending, toneMapped: false,
    }));
    this.muzzle.position.set(0, -0.62, 0.42);
    this.muzzle.scale.setScalar(0.55);
    this.muzzle.visible = false;
    this.muzzleTimer = 0;
    this.armR.add(this.muzzle);
  }

  flashMuzzle() {
    this.muzzleTimer = 0.07;
    this.muzzle.visible = true;
    this.muzzle.material.opacity = 1;
  }

  setClothes(id) {
    const c = CLOTHES.find((x) => x.id === id) || CLOTHES[0];
    this.clothesId = c.id;
    this.clothesMat.color.setHex(c.color);
    this.clothesMat.emissive.setHex(c.color);
    this.clothesMat.emissiveIntensity = 0.14;
  }

  setWeapon(w) {
    this.weapon = w;
    this.pistol.visible = w === 'pistol' || w === 'smg';
  }

  syncMesh() {
    this.group.position.copy(this.pos);
    this.group.rotation.y = this.yaw;
  }

  teleport(x, z, yaw = this.yaw) {
    this.pos.set(x, 0, z);
    this.vel.set(0, 0, 0);
    this.yaw = yaw;
    this.syncMesh();
  }

  update(dt, input, camYaw, game) {
    if (this.dead) return;
    if (this.inVehicle) { this._animate(0, dt, false); return; }

    const axis = input.moveAxis();
    this.sprinting = input.sprint() && (axis.x !== 0 || axis.y !== 0);
    const speed = this.sprinting ? 8.2 : 4.4;
    const sin = Math.sin(camYaw), cos = Math.cos(camYaw);
    const wishX = axis.x * cos - axis.y * sin;
    const wishZ = -axis.x * sin - axis.y * cos;

    const accel = this.onGround ? 34 : 9;
    this.vel.x += (wishX * speed - this.vel.x) * Math.min(1, accel * dt);
    this.vel.z += (wishZ * speed - this.vel.z) * Math.min(1, accel * dt);

    if (input.jumpPressed() && this.onGround) {
      this.vel.y = 6.4;
      this.onGround = false;
      game.audio?.sfx('footstep');
    }
    this.vel.y -= 19 * dt;

    this.pos.x += this.vel.x * dt;
    this.pos.z += this.vel.z * dt;
    this.pos.y += this.vel.y * dt;
    if (this.pos.y <= 0) { this.pos.y = 0; this.vel.y = 0; this.onGround = true; }

    // collide with world
    const hits = this.city.circleCollide(this.pos, this.radius);
    for (const h of hits) {
      this.pos.x += h.nx * h.depth;
      this.pos.z += h.nz * h.depth;
      const vn = this.vel.x * h.nx + this.vel.z * h.nz;
      if (vn < 0) { this.vel.x -= h.nx * vn; this.vel.z -= h.nz * vn; }
    }
    const bound = 790;
    this.pos.x = Math.max(-bound, Math.min(bound, this.pos.x));
    this.pos.z = Math.max(-bound, Math.min(bound, this.pos.z));

    const moving = Math.hypot(this.vel.x, this.vel.z);
    if (moving > 0.4) {
      const targetYaw = Math.atan2(this.vel.x, this.vel.z);
      let d = targetYaw - this.yaw;
      while (d > Math.PI) d -= Math.PI * 2;
      while (d < -Math.PI) d += Math.PI * 2;
      this.yaw += d * Math.min(1, dt * 12);
    }
    this.aiming = input.mouse.right && !this.sprinting;
    if (this.aiming) this.yaw = camYaw + Math.PI;

    this._animate(moving, dt, this.onGround);
    this.syncMesh();

    // footsteps
    this.phase += moving * dt * 2.2;
    if (moving > 1 && this.phase - this.lastStep > 2.6) {
      this.lastStep = this.phase;
      game.audio?.sfx('footstep');
    }
  }

  _animate(moving, dt, onGround) {
    const f = Math.min(1, moving / 8);
    const swing = Math.sin(this.phase * 2.6) * (0.15 + f * 0.85);
    if (onGround) {
      this.legL.rotation.x = swing * 0.9;
      this.legR.rotation.x = -swing * 0.9;
      this.armL.rotation.x = -swing * 0.7;
      this.armR.rotation.x = this.aiming ? -1.45 : swing * 0.7;
    } else {
      this.legL.rotation.x = -0.5;
      this.legR.rotation.x = 0.35;
      this.armL.rotation.x = -0.4;
      this.armR.rotation.x = this.aiming ? -1.45 : -0.4;
    }
    if (this.aiming) {
      this.armR.rotation.x = -1.5;
      this.armL.rotation.x = -1.35;
      this.armL.rotation.z = 0.25;
    } else {
      this.armL.rotation.z = 0;
    }
    this.torso.rotation.x = this.aiming ? 0.06 : f * 0.12;
    if (this.muzzleTimer > 0) {
      this.muzzleTimer = Math.max(0, this.muzzleTimer - dt);
      this.muzzle.material.opacity = this.muzzleTimer / 0.07;
      if (this.muzzleTimer === 0) this.muzzle.visible = false;
    }
  }

  takeDamage(amount) {
    if (this.dead) return;
    let dmg = amount;
    if (this.armor > 0) {
      const absorbed = Math.min(this.armor, dmg * 0.7);
      this.armor -= absorbed;
      dmg -= absorbed;
    }
    this.health = Math.max(0, this.health - dmg);
    if (this.health <= 0) this.dead = true;
  }

  heal(n) { this.health = Math.min(100, this.health + n); }
}
