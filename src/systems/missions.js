import * as THREE from 'three';
import { Vehicle } from '../entities/vehicle.js';

const GARAGE = { x: -225, z: -225 };
const SPIRE = { x: 75, z: 120 };
const CAR_SPOT = { x: 450, z: 640 };
const PACKAGES = [
  { x: 525, z: 675, name: 'Docks package' },
  { x: -675, z: 525, name: 'Beach package' },
  { x: -525, z: -525, name: 'Stadium package' },
];

export class MissionSystem {
  constructor(game) {
    this.game = game;
    this.stage = 0;
    this.marker = null;
    this.markerRing = null;
    this.missionCar = null;
    this.packages = [];
    this.taxi = null;
    this.taxiTimer = 0;
    this.started = false;
    this.completed = false;
  }

  // ---------- marker helpers ----------
  createMarker(x, z, color = 0xffd166) {
    this.removeMarker();
    const g = new THREE.Group();
    const ring = new THREE.Mesh(
      new THREE.TorusGeometry(3.2, 0.22, 8, 40),
      new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.9 })
    );
    ring.rotation.x = Math.PI / 2;
    ring.position.y = 0.3;
    g.add(ring);
    const beam = new THREE.Mesh(
      new THREE.CylinderGeometry(2.4, 2.4, 26, 20, 1, true),
      new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.16, side: THREE.DoubleSide, depthWrite: false })
    );
    beam.position.y = 13;
    g.add(beam);
    const diamond = new THREE.Mesh(
      new THREE.OctahedronGeometry(1.1),
      new THREE.MeshStandardMaterial({ color, emissive: color, emissiveIntensity: 1.6 })
    );
    diamond.position.y = 6;
    g.add(diamond);
    g.position.set(x, 0, z);
    this.game.scene.add(g);
    this.marker = g;
    this.markerRing = diamond;
    this.activeMarker = g;
    return g;
  }

  removeMarker() {
    if (this.marker) this.game.scene.remove(this.marker);
    this.marker = null;
    this.markerRing = null;
    this.activeMarker = null;
  }

  moveMarker(x, z) { if (this.marker) this.marker.position.set(x, 0, z); }

  objective(text) { this.game.hud.setObjective(text); }

  // ---------- story chain ----------
  start() {
    if (this.started) return;
    this.started = true;
    this.stage = 0;
    this.setStage(0);
    setTimeout(() => {
      if (this.game.state.missionStage > 0) return;
      this.game.showDialogue('REX', [
        "So you're the new face in Neon City. Good — I need someone with nothing to lose.",
        "Meet me at the Neon Spire plaza. We'll talk business.",
      ], () => {});
    }, 1500);
  }

  setStage(stage) {
    this.stage = stage;
    this.game.state.missionStage = stage;
    switch (stage) {
      case 0:
        this.objective('Meet Rex at the Neon Spire plaza');
        this.createMarker(SPIRE.x, SPIRE.z);
        break;
      case 1:
        this.objective('Steal the Vortex GT parked at the docks');
        this.spawnMissionCar();
        break;
      case 2:
        this.objective('Deliver the Vortex GT to the garage');
        this.createMarker(GARAGE.x, GARAGE.z);
        break;
      case 3:
        this.objective('Collect the 3 packages');
        this.packages = PACKAGES.map((p) => ({ ...p, collected: false }));
        this.createMarker(PACKAGES[0].x, PACKAGES[0].z);
        break;
      case 4:
        this.objective('Deliver the packages to the garage');
        this.createMarker(GARAGE.x, GARAGE.z);
        break;
      case 5:
        this.objective('Lose the police pursuit');
        this.removeMarker();
        this.game.setWanted(2);
        break;
      case 6:
        this.completed = true;
        this.removeMarker();
        this.objective(null);
        this.game.state.property = true;
        this.game.state.missionsDone = ['neon_heist'];
        this.game.hud.banner('CHAPTER ONE COMPLETE', 'NEON CITY is yours — free roam unlocked');
        this.game.showDialogue('REX', [
          "You lost them. Nice work.",
          "The safehouse is yours. Lay low, spend your cash, and keep your phone close — there's more work coming.",
        ], () => {});
        this.game.audio?.sfx('mission');
        break;
      default:
        this.removeMarker();
        this.objective(null);
        break;
    }
  }

  spawnMissionCar() {
    if (this.missionCar) {
      const idx = this.game.vehicles.indexOf(this.missionCar);
      if (idx >= 0) this.game.vehicles.splice(idx, 1);
      this.missionCar.dispose();
      this.missionCar = null;
    }
    const v = new Vehicle(this.game.scene, this.game.city, 'sports', 0xff2e88);
    v.place(CAR_SPOT.x, CAR_SPOT.z, Math.PI);
    v.isMissionCar = true;
    this.missionCar = v;
    this.game.vehicles.push(v);
    this.createMarker(CAR_SPOT.x, CAR_SPOT.z, 0xff2e88);
  }

  completeMission(reward, xp) {
    const g = this.game;
    g.addMoney(reward);
    g.addXp(xp);
    g.hud.toast(`Mission complete +$${reward}`, 'money');
    g.audio?.sfx('mission');
  }

  update(dt) {
    const g = this.game;
    const p = g.player;
    if (this.markerRing) {
      this.markerRing.rotation.y += dt * 2;
      this.markerRing.position.y = 6 + Math.sin(performance.now() * 0.003) * 0.4;
    }
    if (this.taxi) this.updateTaxi(dt);
    if (!this.started) return;

    const near = (x, z, r) => Math.hypot(p.pos.x - x, p.pos.z - z) < r;

    switch (this.stage) {
      case 0:
        if (near(SPIRE.x, SPIRE.z, 7)) {
          this.game.showDialogue('REX', [
            "There he is. Listen: the Vipers are moving a Vortex GT through the docks tonight.",
            "Boost it and bring it to my garage. Do that, and the next job pays real money.",
          ], () => this.setStage(1));
        }
        break;
      case 1: {
        if (this.missionCar) {
          this.moveMarker(this.missionCar.pos.x, this.missionCar.pos.z);
          if (p.inVehicle === this.missionCar) {
            this.game.hud.toast('Vortex GT acquired — get it to the garage', 'good');
            this.setStage(2);
          }
          if (this.missionCar.health <= 0) {
            this.game.hud.toast('The car is wrecked. A replacement is waiting at the docks.', 'bad');
            this.spawnMissionCar();
          }
        }
        break;
      }
      case 2:
        if (p.inVehicle === this.missionCar && near(GARAGE.x, GARAGE.z, 16)) {
          this.missionCar.dispose();
          const idx = this.game.vehicles.indexOf(this.missionCar);
          if (idx >= 0) this.game.vehicles.splice(idx, 1);
          this.missionCar = null;
          if (p.inVehicle) p.inVehicle = null;
          p.pos.set(GARAGE.x, 0, GARAGE.z + 14);
          this.completeMission(600, 80);
          this.setStage(3);
          this.game.showDialogue('REX', [
            "Clean ride. The Vipers will be furious — perfect.",
            "Now I need three packages stashed around the city. Docks, beach, stadium. Bring them here.",
          ], () => {});
        }
        break;
      case 3: {
        const pkg = this.packages.find((x) => !x.collected);
        if (!pkg) { this.setStage(4); break; }
        this.moveMarker(pkg.x, pkg.z);
        if (near(pkg.x, pkg.z, 5)) {
          pkg.collected = true;
          g.audio?.sfx('pickup');
          g.hud.toast(`Package collected (${this.packages.filter((x) => x.collected).length}/3)`, 'good');
          const next = this.packages.find((x) => !x.collected);
          if (next) this.createMarker(next.x, next.z);
          else this.setStage(4);
        }
        break;
      }
      case 4:
        if (near(GARAGE.x, GARAGE.z, 12)) {
          this.completeMission(900, 120);
          this.setStage(5);
          this.game.showDialogue('REX', [
            "Packages are clean. But the Vipers tracked the car — cops are already moving.",
            "Lose them. Don't come back until the heat is gone.",
          ], () => {});
        }
        break;
      case 5:
        if (g.wanted === 0) {
          this.completeMission(1500, 200);
          this.setStage(6);
        }
        break;
      default:
        break;
    }
  }

  // ---------- taxi side job ----------
  taxiAvailable() {
    return !this.taxi && !this.game.player.inVehicle;
  }

  startTaxi(taxiVehicle) {
    const city = this.game.city;
    const pickup = city.randomRoadNode(150, this.game.player.pos, 400);
    this.taxi = { vehicle: taxiVehicle, phase: 'pickup', pickup, destination: null, timer: 90 };
    taxiVehicle.isTaxiJob = true;
    this.createMarker(pickup.x, pickup.z, 0x25f4ee);
    this.objective('Taxi job: pick up the passenger');
    this.game.hud.toast('Taxi job started — reach the passenger', 'good');
  }

  updateTaxi(dt) {
    const g = this.game;
    const t = this.taxi;
    t.timer -= dt;
    if (t.timer <= 0) {
      g.hud.toast('Taxi job failed — passenger gave up', 'bad');
      this.removeMarker();
      this.taxi = null;
      this.objective(this.stage < 6 && this.started ? null : null);
      return;
    }
    const p = g.player;
    if (t.phase === 'pickup') {
      this.moveMarker(t.pickup.x, t.pickup.z);
      if (Math.hypot(p.pos.x - t.pickup.x, p.pos.z - t.pickup.z) < 8) {
        t.phase = 'drive';
        const dest = g.city.randomRoadNode(180, { x: t.pickup.x, z: t.pickup.z }, 500);
        t.destination = dest;
        t.timer = 120;
        this.createMarker(dest.x, dest.z, 0x25f4ee);
        this.objective('Taxi job: drive the passenger to the destination');
        g.hud.toast('Passenger on board', 'good');
      }
    } else if (t.phase === 'drive') {
      this.moveMarker(t.destination.x, t.destination.z);
      if (Math.hypot(p.pos.x - t.destination.x, p.pos.z - t.destination.z) < 12) {
        const fare = 220 + Math.floor(Math.random() * 120);
        g.addMoney(fare);
        g.addXp(25);
        g.hud.toast(`Fare delivered +$${fare}`, 'money');
        g.audio?.sfx('cash');
        this.removeMarker();
        this.taxi = null;
        this.objective(this.stage < 6 ? null : null);
        g.hud.setObjective(null);
      }
    }
  }

  getSaveState() {
    return { stage: this.stage, completed: this.completed, started: this.started };
  }

  loadSaveState(s) {
    if (!s) return;
    this.started = !!s.started;
    this.completed = !!s.completed;
    this.stage = s.stage || 0;
    if (this.started && this.stage < 6) this.setStage(this.stage);
  }
}
