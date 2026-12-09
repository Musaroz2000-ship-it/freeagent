import * as THREE from 'three';
import { Vehicle } from '../entities/vehicle.js';
import { PAYOUTS, JOB_TIMERS } from '../core/economy.js';

const GARAGE = { x: -225, z: -225 };
const SPIRE = { x: 75, z: 120 };
const CAR_SPOT = { x: 450, z: 640 };
// Road junction just outside the stadium's collision box.
const STADIUM = { x: -650, z: -500 };
const DOCK_CAR = { x: 600, z: 690 };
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
    this.courier = null;
    this.chapterCar = null;
    this.chapterCarStolen = false;
    this.protect = null;
    this.protectStarted = false;
    this._protectSecs = -1;
    this._courierSecs = -1;
    this._incomeTimer = 0;
    this._objectiveText = undefined;
    this.chapter = 1;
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

  objective(text) {
    if (text === this._objectiveText) return;
    this._objectiveText = text;
    this.game.hud.setObjective(text);
  }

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

  setStage(stage, restore = false) {
    this._clearTimedJobs();
    this.stage = stage;
    this.chapter = stage >= 7 ? 2 : 1;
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
        if (!this.missionCar || this.missionCar.health <= 0) this.spawnMissionCar();
        if (this.missionCar && this.game.player.inVehicle === this.missionCar) {
          this.objective('Deliver the Vortex GT to the garage');
          this.createMarker(GARAGE.x, GARAGE.z);
        } else if (this.missionCar) {
          this.objective('Get back in the Vortex GT');
          this.createMarker(this.missionCar.pos.x, this.missionCar.pos.z);
        }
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
        this.removeMarker();
        this.objective(null);
        this.game.state.property = true;
        this.addMissionDone('neon_heist');
        if (!restore) {
          this.game.hud.banner('CHAPTER ONE COMPLETE', 'NEON CITY is yours — free roam unlocked');
          this.game.showDialogue('REX', [
            "You lost them. Nice work.",
            "The safehouse is yours. Lay low, spend your cash, and keep your phone close — there's more work coming.",
          ], () => this.startChapterTwo());
          this.game.audio?.sfx('mission');
        }
        break;
      case 7:
        this.protect = null;
        this.protectStarted = false;
        this._protectSecs = -1;
        this.objective('Meet the client outside the stadium');
        this.createMarker(STADIUM.x, STADIUM.z, 0x25f4ee);
        break;
      case 8:
        this.chapterCarStolen = false;
        if (!this.chapterCar || this.chapterCar.health <= 0) this.spawnChapterCar();
        else this.refreshStageVisuals();
        break;
      case 9:
        this.objective('Lose the final Viper pursuit');
        this.removeMarker();
        this.game.setWanted(4);
        break;
      case 10:
        this.completed = true;
        this.removeMarker();
        this.objective(null);
        this.addMissionDone('chapter_two');
        if (!restore) {
          this.game.hud.banner('CHAPTER TWO COMPLETE', 'NEON CITY has a new legend — free roam continues');
          this.game.showDialogue('REX', [
            "You just outran the whole Viper fleet. Word is the boss wants a meeting.",
            "For now, enjoy the city. Side jobs are always open if you need cash.",
          ], () => {});
          this.game.audio?.sfx('mission');
        }
        break;
      default:
        this.removeMarker();
        this.objective(null);
        break;
    }
  }

  addMissionDone(id) {
    const done = new Set(this.game.state.missionsDone || []);
    done.add(id);
    this.game.state.missionsDone = [...done];
  }

  startChapterTwo() {
    if (this.stage >= 7) return;
    this.setStage(7);
    this.game.showDialogue('REX', [
      "That phone I told you to keep? It's ringing.",
      "A client at the stadium needs muscle for one night. Keep them breathing and the Vipers lose face.",
    ], () => {});
  }

  spawnMissionCar() {
    if (this.missionCar) {
      this.game.scene.remove(this.missionCar.group);
      const idx = this.game.vehicles.indexOf(this.missionCar);
      if (idx >= 0) this.game.vehicles.splice(idx, 1);
      if (this.game.player.inVehicle === this.missionCar) {
        this.game.player.inVehicle = null;
        this.game.player.group.visible = true;
      }
      this.missionCar = null;
    }
    const v = new Vehicle(this.game.scene, this.game.city, 'sports', 0xff2e88);
    v.place(CAR_SPOT.x, CAR_SPOT.z, Math.PI);
    v.isMissionCar = true;
    this.missionCar = v;
    this.game.vehicles.push(v);
    this.createMarker(CAR_SPOT.x, CAR_SPOT.z, 0xff2e88);
    this.objective(this.stage === 2 ? 'Get back in the Vortex GT' : 'Steal the Vortex GT parked at the docks');
  }

  spawnChapterCar() {
    this.removeChapterCar();
    const v = new Vehicle(this.game.scene, this.game.city, 'van', 0x8dffb0);
    v.place(DOCK_CAR.x, DOCK_CAR.z, Math.PI * 0.5);
    v.isMissionCar = true;
    this.chapterCar = v;
    this.chapterCarStolen = false;
    this.game.vehicles.push(v);
    this.createMarker(DOCK_CAR.x, DOCK_CAR.z, 0x8dffb0);
    this.objective('Steal the armored van from the docks');
  }

  removeChapterCar() {
    if (!this.chapterCar) return;
    this.game.scene.remove(this.chapterCar.group);
    const idx = this.game.vehicles.indexOf(this.chapterCar);
    if (idx >= 0) this.game.vehicles.splice(idx, 1);
    if (this.game.player.inVehicle === this.chapterCar) {
      this.game.player.inVehicle = null;
      this.game.player.group.visible = true;
    }
    this.chapterCar = null;
  }

  handleVehicleDestroyed(v) {
    if (v === this.missionCar && (this.stage === 1 || this.stage === 2)) {
      this.game.hud.toast('The Vortex GT is wrecked — a replacement is waiting at the docks.', 'bad');
      this.spawnMissionCar();
    } else if (v === this.chapterCar && this.stage === 8) {
      this.game.hud.toast('The armored van is wrecked — another one is waiting at the docks.', 'bad');
      this.spawnChapterCar();
    }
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
    if (this.courier) this.updateCourier(dt);
    this._incomeCheck(dt);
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
        if (!this.missionCar || this.missionCar.health <= 0) {
          this.spawnMissionCar();
          break;
        }
        this.moveMarker(this.missionCar.pos.x, this.missionCar.pos.z);
        if (p.inVehicle === this.missionCar) {
          this.game.hud.toast('Vortex GT acquired — get it to the garage', 'good');
          this.setStage(2);
        }
        break;
      }
      case 2: {
        if (!this.missionCar || this.missionCar.health <= 0) {
          this.spawnMissionCar();
          break;
        }
        if (p.inVehicle === this.missionCar) {
          this.moveMarker(GARAGE.x, GARAGE.z);
          this.objective('Deliver the Vortex GT to the garage');
          if (near(GARAGE.x, GARAGE.z, 16)) {
            this.game.scene.remove(this.missionCar.group);
            const idx = this.game.vehicles.indexOf(this.missionCar);
            if (idx >= 0) this.game.vehicles.splice(idx, 1);
            this.missionCar = null;
            p.inVehicle = null;
            p.group.visible = true;
            p.pos.set(GARAGE.x, 0, GARAGE.z + 14);
            this.completeMission(PAYOUTS.story.carDelivery, PAYOUTS.storyXp.carDelivery);
            this.setStage(3);
            this.game.showDialogue('REX', [
              "Clean ride. The Vipers will be furious — perfect.",
              "Now I need three packages stashed around the city. Docks, beach, stadium. Bring them here.",
            ], () => {});
          }
        } else {
          this.moveMarker(this.missionCar.pos.x, this.missionCar.pos.z);
          this.objective('Get back in the Vortex GT');
        }
        break;
      }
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
          this.completeMission(PAYOUTS.story.packages, PAYOUTS.storyXp.packages);
          this.setStage(5);
          this.game.showDialogue('REX', [
            "Packages are clean. But the Vipers tracked the car — cops are already moving.",
            "Lose them. Don't come back until the heat is gone.",
          ], () => {});
        }
        break;
      case 5:
        if (g.wanted === 0) {
          this.completeMission(PAYOUTS.story.escape, PAYOUTS.storyXp.escape);
          this.setStage(6);
        }
        break;
      case 7: {
        if (!this.protectStarted) {
          if (near(STADIUM.x, STADIUM.z, 9)) this.startProtect();
          break;
        }
        // A save/load or scripted reset can drop the protection state; rebuild
        // it rather than leaving the chapter stuck with no way forward.
        if (!this.protect) { this.startProtect(true); break; }
        const pr = this.protect;
        if (near(pr.x, pr.z, pr.radius)) {
          pr.timer -= dt;
          pr.warn = 0;
          pr.outTime = 0;
        } else {
          pr.outTime = (pr.outTime || 0) + dt;
          // Stay reachable: after a grace period the clock keeps moving at half
          // speed, so a player who is knocked far away can never stall the job.
          if (pr.outTime > 8) pr.timer -= dt * 0.5;
          pr.warn += dt;
          if (pr.warn > 2.5) {
            pr.warn = 0;
            g.hud.toast('Return to the client!', 'bad');
          }
        }
        {
          const secs = Math.max(0, Math.ceil(pr.timer));
          if (secs !== this._protectSecs) {
            this._protectSecs = secs;
            this.objective(`Protect the client — ${secs}s`);
          }
        }
        if (pr.timer <= 0) {
          this.protect = null;
          this.protectStarted = false;
          this.game.setWanted(0);
          this.completeMission(PAYOUTS.story.protect, PAYOUTS.storyXp.protect);
          this.setStage(8);
          this.game.showDialogue('REX', [
            "Client walked out without a scratch. They paid double.",
            "Now hit the docks — a Viper armored van is sitting there unguarded.",
          ], () => {});
        }
        break;
      }
      case 8: {
        if (!this.chapterCar || this.chapterCar.health <= 0) {
          this.spawnChapterCar();
          break;
        }
        if (!this.chapterCarStolen) {
          this.moveMarker(this.chapterCar.pos.x, this.chapterCar.pos.z);
          if (p.inVehicle === this.chapterCar) {
            this.chapterCarStolen = true;
            this.createMarker(GARAGE.x, GARAGE.z, 0x8dffb0);
            this.objective('Deliver the armored van to the garage');
            g.hud.toast('Armored van acquired — get it to the garage', 'good');
          }
        } else if (p.inVehicle === this.chapterCar) {
          this.moveMarker(GARAGE.x, GARAGE.z);
          this.objective('Deliver the armored van to the garage');
          if (near(GARAGE.x, GARAGE.z, 16)) {
            this.removeChapterCar();
            p.inVehicle = null;
            p.group.visible = true;
            p.pos.set(GARAGE.x, 0, GARAGE.z + 14);
            this.completeMission(PAYOUTS.story.vanDelivery, PAYOUTS.storyXp.vanDelivery);
            this.setStage(9);
            this.game.showDialogue('REX', [
              "Van's in the garage and the Vipers are out for blood.",
              "They're sending everything they have. Lose the final pursuit and this city is yours.",
            ], () => {});
          }
        } else {
          this.moveMarker(this.chapterCar.pos.x, this.chapterCar.pos.z);
          this.objective('Get back in the armored van');
        }
        break;
      }
      case 9:
        if (g.wanted === 0) {
          this.completeMission(PAYOUTS.story.finalEscape, PAYOUTS.storyXp.finalEscape);
          this.setStage(10);
        }
        break;
      default:
        break;
    }
  }

  // ---------- recovery helpers ----------
  startProtect(rearm = false) {
    this.protect = { timer: 45, x: STADIUM.x, z: STADIUM.z, radius: 60, warn: 0, outTime: 0 };
    this.protectStarted = true;
    this._protectSecs = -1;
    this.game.setWanted(3);
    this.objective('Protect the client — survive the ambush');
    this.game.audio?.sfx('pickup');
    if (rearm) {
      this.game.hud.toast('The client is still waiting at the junction!', 'bad');
      return;
    }
    this.game.showDialogue('CLIENT', [
      "The Vipers want me dead. Keep them off me for one minute.",
      "Hold the junction — don't let them push you out.",
    ], () => {});
  }

  _clearTimedJobs() {
    if (this.taxi?.vehicle) this.taxi.vehicle.isTaxiJob = false;
    if (this.courier?.vehicle) this.courier.vehicle.isCourierVan = false;
    this.taxi = null;
    this.courier = null;
    this._courierSecs = -1;
  }

  cancelTimedJobs(reason = 'cancelled') {
    const hadJob = !!(this.taxi || this.courier);
    this._clearTimedJobs();
    if (!hadJob) return;
    this.game.hud.toast(`Job cancelled — ${reason}`, 'bad');
    this.refreshStageVisuals();
  }

  // Rebuild the marker and objective for the current story stage without
  // changing progress. Used after a side job ends or is cancelled.
  refreshStageVisuals() {
    if (!this.started) {
      this.removeMarker();
      this.objective(null);
      return;
    }
    const p = this.game.player;
    switch (this.stage) {
      case 0:
        this.objective('Meet Rex at the Neon Spire plaza');
        this.createMarker(SPIRE.x, SPIRE.z);
        break;
      case 1:
        this.objective('Steal the Vortex GT parked at the docks');
        if (this.missionCar) this.createMarker(this.missionCar.pos.x, this.missionCar.pos.z, 0xff2e88);
        break;
      case 2:
        if (this.missionCar) {
          if (p.inVehicle === this.missionCar) {
            this.objective('Deliver the Vortex GT to the garage');
            this.createMarker(GARAGE.x, GARAGE.z);
          } else {
            this.objective('Get back in the Vortex GT');
            this.createMarker(this.missionCar.pos.x, this.missionCar.pos.z, 0xff2e88);
          }
        }
        break;
      case 3: {
        const pkg = this.packages.find((x) => !x.collected);
        this.objective('Collect the 3 packages');
        if (pkg) this.createMarker(pkg.x, pkg.z);
        break;
      }
      case 4:
        this.objective('Deliver the packages to the garage');
        this.createMarker(GARAGE.x, GARAGE.z);
        break;
      case 5:
        this.removeMarker();
        this.objective('Lose the police pursuit');
        break;
      case 6:
        this.removeMarker();
        this.objective(null);
        break;
      case 7:
        if (this.protectStarted) {
          this.removeMarker();
          this.objective(`Protect the client — ${Math.max(0, Math.ceil(this.protect?.timer || 0))}s`);
        } else {
          this.objective('Meet the client outside the stadium');
          this.createMarker(STADIUM.x, STADIUM.z, 0x25f4ee);
        }
        break;
      case 8:
        if (this.chapterCar) {
          if (this.chapterCarStolen) {
            if (p.inVehicle === this.chapterCar) {
              this.objective('Deliver the armored van to the garage');
              this.createMarker(GARAGE.x, GARAGE.z, 0x8dffb0);
            } else {
              this.objective('Get back in the armored van');
              this.createMarker(this.chapterCar.pos.x, this.chapterCar.pos.z, 0x8dffb0);
            }
          } else {
            this.objective('Steal the armored van from the docks');
            this.createMarker(this.chapterCar.pos.x, this.chapterCar.pos.z, 0x8dffb0);
          }
        }
        break;
      case 9:
        this.removeMarker();
        this.objective('Lose the final Viper pursuit');
        break;
      default:
        this.removeMarker();
        this.objective(null);
        break;
    }
  }

  // A player with no cash and no ammo must always have a way to earn money.
  // Keep a taxi near them so the repeatable fare job is never unreachable.
  _incomeCheck(dt) {
    this._incomeTimer = (this._incomeTimer || 0) - dt;
    if (this._incomeTimer > 0) return;
    this._incomeTimer = 1;
    const g = this.game;
    if (!g.state || g.dialogOpen || g.player.inVehicle || this.taxi || this.courier) return;
    const ammo = (g.state.ammo?.pistol || 0) + (g.state.ammo?.smg || 0);
    if (g.state.money >= 60 || ammo > 0) return;
    const nearTaxi = [...g.vehicles, ...g.npcs.traffic].some((v) => v.type === 'taxi'
      && Math.hypot(v.pos.x - g.player.pos.x, v.pos.z - g.player.pos.z) < 120);
    if (nearTaxi) return;
    // nearestNode is deterministic and never farther than half a block diagonal
    // (~106 m), so the safety taxi is always reachable on foot.
    const node = g.city.nearestNode(g.player.pos.x, g.player.pos.z);
    if (this._brokeTaxi && g.vehicles.includes(this._brokeTaxi)) {
      this._brokeTaxi.place(node.x, node.z, Math.random() * Math.PI * 2);
      this._brokeTaxi.health = 100;
      return;
    }
    const taxi = new Vehicle(g.scene, g.city, 'taxi');
    taxi.place(node.x, node.z, Math.random() * Math.PI * 2);
    this._brokeTaxi = taxi;
    g.vehicles.push(taxi);
    g.hud.toast('Broke and out of ammo? A taxi is waiting nearby — press E for a paid fare.', 'good');
  }

  // ---------- taxi side job ----------
  taxiAvailable() {
    return !this.taxi && !this.courier && !this.game.player.inVehicle;
  }

  startTaxi(taxiVehicle) {
    const city = this.game.city;
    const pickup = city.randomRoadNode(100, this.game.player.pos, 320);
    this.taxi = { vehicle: taxiVehicle, phase: 'pickup', pickup, destination: null, timer: JOB_TIMERS.taxiPickup };
    if (taxiVehicle) taxiVehicle.isTaxiJob = true;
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
      this._clearTimedJobs();
      this.refreshStageVisuals();
      return;
    }
    const p = g.player;
    if (t.phase === 'pickup') {
      this.moveMarker(t.pickup.x, t.pickup.z);
      if (Math.hypot(p.pos.x - t.pickup.x, p.pos.z - t.pickup.z) < 8) {
        t.phase = 'drive';
        const dest = g.city.randomRoadNode(140, { x: t.pickup.x, z: t.pickup.z }, 460);
        t.destination = dest;
        t.timer = JOB_TIMERS.taxiDrive;
        this.createMarker(dest.x, dest.z, 0x25f4ee);
        this.objective('Taxi job: drive the passenger to the destination');
        g.hud.toast('Passenger on board', 'good');
      }
    } else if (t.phase === 'drive') {
      this.moveMarker(t.destination.x, t.destination.z);
      if (Math.hypot(p.pos.x - t.destination.x, p.pos.z - t.destination.z) < 12) {
        const spread = PAYOUTS.taxi.max - PAYOUTS.taxi.min + 1;
        const fare = PAYOUTS.taxi.min + Math.floor(Math.random() * spread);
        g.addMoney(fare);
        g.addXp(PAYOUTS.taxi.xp);
        g.hud.toast(`Fare delivered +$${fare}`, 'money');
        g.audio?.sfx('cash');
        this._clearTimedJobs();
        this.refreshStageVisuals();
      }
    }
  }

  // ---------- courier side job ----------
  courierAvailable() {
    return !this.courier && !this.taxi && !this.game.player.inVehicle;
  }

  startCourier(vanVehicle = null) {
    const city = this.game.city;
    const pickup = city.randomRoadNode(120, this.game.player.pos, 380);
    const spread = PAYOUTS.courier.baseMax - PAYOUTS.courier.baseMin + 1;
    this.courier = {
      vehicle: vanVehicle || null,
      phase: 'pickup',
      pickup,
      destination: null,
      timer: JOB_TIMERS.courierPickup,
      baseReward: PAYOUTS.courier.baseMin + Math.floor(Math.random() * spread),
    };
    if (vanVehicle) vanVehicle.isCourierVan = true;
    this._courierSecs = -1;
    this.createMarker(pickup.x, pickup.z, 0x8dffb0);
    this.objective('Courier job: collect the package');
    this.game.hud.toast('Courier job started — reach the pickup', 'good');
  }

  updateCourier(dt) {
    const g = this.game;
    const c = this.courier;
    c.timer -= dt;
    const secs = Math.max(0, Math.ceil(c.timer));
    if (secs !== this._courierSecs) {
      this._courierSecs = secs;
      const label = c.phase === 'pickup' ? 'collect the package' : 'deliver the package';
      this.objective(`Courier job: ${label} — ${secs}s`);
    }
    if (c.timer <= 0) {
      g.hud.toast('Courier job failed — the package went stale', 'bad');
      this._clearTimedJobs();
      this.refreshStageVisuals();
      return;
    }
    const p = g.player;
    if (c.phase === 'pickup') {
      this.moveMarker(c.pickup.x, c.pickup.z);
      if (Math.hypot(p.pos.x - c.pickup.x, p.pos.z - c.pickup.z) < 8) {
        c.phase = 'deliver';
        c.destination = g.city.randomRoadNode(160, c.pickup, 500);
        c.timer = JOB_TIMERS.courierDeliver;
        this._courierSecs = -1;
        this.createMarker(c.destination.x, c.destination.z, 0x8dffb0);
        this.objective('Courier job: deliver the package');
        g.hud.toast('Package collected — hit the drop-off', 'good');
        g.audio?.sfx('pickup');
      }
    } else if (c.destination) {
      this.moveMarker(c.destination.x, c.destination.z);
      if (Math.hypot(p.pos.x - c.destination.x, p.pos.z - c.destination.z) < 11) {
        const bonus = Math.round(Math.min(PAYOUTS.courier.bonusCap, c.timer * 2));
        const pay = c.baseReward + bonus;
        g.addMoney(pay);
        g.addXp(PAYOUTS.courier.xp);
        g.state.courierRuns = (g.state.courierRuns || 0) + 1;
        g.hud.toast(`Delivery complete +$${pay}`, 'money');
        g.audio?.sfx('cash');
        this._clearTimedJobs();
        this.refreshStageVisuals();
      }
    }
  }

  getCourierSaveState() {
    if (!this.courier) return null;
    const c = this.courier;
    return {
      phase: c.phase,
      pickup: c.pickup,
      destination: c.destination,
      timer: c.timer,
      baseReward: c.baseReward,
    };
  }

  restoreCourier(s) {
    if (!s || !s.pickup) return;
    this.courier = {
      vehicle: null,
      phase: s.phase === 'deliver' ? 'deliver' : 'pickup',
      pickup: s.pickup,
      destination: s.destination || null,
      timer: s.timer > 0 ? s.timer : JOB_TIMERS.courierPickup,
      baseReward: s.baseReward || PAYOUTS.courier.baseMin,
    };
    this._courierSecs = -1;
    if (this.courier.phase === 'deliver' && this.courier.destination) {
      this.createMarker(this.courier.destination.x, this.courier.destination.z, 0x8dffb0);
      this.objective('Courier job: deliver the package');
    } else {
      this.createMarker(this.courier.pickup.x, this.courier.pickup.z, 0x8dffb0);
      this.objective('Courier job: collect the package');
    }
  }

  getSaveState() {
    return {
      stage: this.stage,
      chapter: this.chapter,
      completed: this.completed,
      started: this.started,
      courierRuns: this.game.state.courierRuns || 0,
    };
  }

  loadSaveState(s) {
    if (!s) return;
    this.started = !!s.started;
    this.stage = s.stage || 0;
    this.completed = this.stage >= 10;
    if (!this.started) return;
    this.setStage(this.stage, true);
    // Stage 6 only advances through the chapter-one outro dialogue; restart it
    // on load so a save made right after the finale cannot strand the story.
    if (this.stage === 6) this.startChapterTwo();
  }
}
