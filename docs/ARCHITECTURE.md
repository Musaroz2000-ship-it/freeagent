# NEON CITY — Architecture

This document explains how the game is put together: the module layout, the frame loop, the city grid and coordinate system, collision, entity and mission systems, the save format, and the rendering/lighting model. It ends with recipes for adding a mission, a vehicle type and a shop.

The short version: it is a static site made of vanilla ES modules. There is no bundler, no framework and no asset pipeline. Three.js is vendored at `vendor/three.module.js` and mapped by an import map in `index.html`. Everything else — city, cars, characters, signs, textures and audio — is generated at runtime.

## Repository layout

```
index.html            DOM shell: canvas, HUD, screens, mobile controls, import map
styles.css            HUD, menus, touch layout, neon styling
src/main.js           boot: Store + Game, exposes window.__game
src/game.js           Game class: renderer, loop, camera, combat, police, economy, save
src/core/
  input.js            keyboard, mouse, pointer lock, touch joystick and buttons
  state.js            default save/settings, localStorage Store, XP curve, outfits
  audio.js            WebAudio synth music, engine, rain, siren, sound effects
src/world/
  city.js             city grid, road graph, buildings, landmarks, props, shops, colliders
  env.js              sky shader, sun/hemi/ambient lights, fog, stars, rain, weather
src/entities/
  player.js           third-person character, movement, animation, health/armor
  vehicle.js          vehicle specs, mesh, arcade physics, road-graph AI
  npc.js              pedestrians, traffic, police pursuit, spawn/recycle
src/systems/
  missions.js         story stage machine, markers, taxi job
src/ui/
  hud.js              health/money/stars, minimap, big map, prompts, toasts
  menus.js            main/pause/settings/map/inventory/shop/game-over screens
tests/gameplay.mjs    22 headless Chromium checks
vendor/three.module.js vendored Three.js
```

## Boot sequence

`src/main.js` is deliberately small:

1. Create a `Store` (`src/core/state.js`), which reads `localStorage`.
2. Create `new Game(canvas, store)` and assign `window.__game = game` for debugging and tests.
3. `await game.init(progress)` builds the world and shows the loading bar.
4. Hide the loading screen and open the main menu.

`Game.init()` (`src/game.js`) builds, in order:

- `WebGLRenderer` (antialias, pixel ratio, shadows, ACES tone mapping, sRGB output) and a `PerspectiveCamera` (62° FOV, near 0.1, far 2600).
- `AudioSystem`, `Input`.
- `City` — ground, road graph, buildings, landmarks, props and shops.
- `Environment` — sky, stars, lights, fog, rain.
- `Player`, `NPCManager`, `MissionSystem`, `HUD`, `Menus`.
- `applySettings()`, window bindings, resize handling.

Until a game starts, `_renderIdle()` runs a small `requestAnimationFrame` loop that orbits the camera over the city behind the menu. It stops once `inGame` becomes true.

`startGame(isNew)` resets the session: it hides menus, restores position/health/armor/clothes/weapon/time from the save state, clears NPCs and vehicles, creates a fresh `MissionSystem`, repopulates pedestrians and traffic, restores the wanted level and starts the main loop. A new game spawns at `(75, 140)` and starts the story; a continued game restores the current mission stage.

## The game loop

`Game._loop()` (`src/game.js`) is a single `requestAnimationFrame` loop:

```js
const dt = Math.min(0.05, this.clock.getDelta());
if (!this.paused && !this.dialogOpen) this.update(dt);
else if (this.dialogOpen) this.updateDialog(dt);
this.render(dt);
```

- `dt` is clamped to 50 ms, so a tab switch or a slow frame cannot teleport entities through walls.
- When paused, gameplay is frozen but the scene is still rendered (the pause menu sits over it).
- When dialogue is open, `updateDialog()` advances lines on `Space` / `Enter` / the touch attack button and still updates the city and environment, so neon and weather keep moving behind the dialogue box.

`update(dt)` runs roughly in this order:

1. Tick busted/wasted cooldowns and playtime; advance the clock (`24 h` per 12 real minutes).
2. Consume mouse/touch look deltas and update camera yaw/pitch.
3. `env.update()` → `nightFactor`; `city.update(dt, nightFactor, rainIntensity)` → night emissives, light pools, wet-road reflections, ferris wheel.
4. Audio rain and siren levels.
5. Player-on-foot or vehicle branch:
   - On foot: `player.update()`, interactions (shop/taxi prompts), `F` to enter a vehicle.
   - Driving: read throttle/steer/brake from input, `vehicle.update()`, sync player position to the car, auto-follow camera, speedometer, `F` to exit.
6. `npcs.update()` — peds, traffic, police, car-vs-ped collisions.
7. `missions.update()`.
8. `_updateWanted()` — escape timer and police spawning.
9. `_combat()` — melee/firearm attacks.
10. District label, HUD refresh, autosave every 60 s, death check, FPS counter.
11. `input.endFrame()` — clears one-frame key presses.

`render(dt)` computes a third-person camera target 1.55 m above the player, with distance 6.2 m on foot, 9.5 m in a vehicle and 3.6 m while aiming. It samples six points from the desired camera position toward the target and pulls the camera in if a building AABB blocks it, then applies any screen shake and lerps the camera for smoothing.

## Coordinates and the city grid

The world is a flat 1600 × 1600 m square. Y is up; X and Z form the ground plane. The city constants live at the top of `src/world/city.js`:

```js
export const CITY = {
  half: 800,       // world spans -800..800 on X and Z
  block: 150,      // one block + one road
  roadHalf: 11,    // half width of a road
  sidewalk: 5,
  gridN: 10,       // 10 blocks per axis, 11 roads per axis
  roadY: 0.02,
};
```

Roads run along `x = -800 + i * 150` and `z = -800 + j * 150` for `i, j = 0..10`. A block *centre* is `roadCoord(i) = -800 + i * 150 + 75`, so block centres range from `-725` to `625`.

`districtAt(x, z)` classifies a point by simple half-plane tests, in order:

| District | Test |
| --- | --- |
| BEACH | `x < -620` |
| NORTHSIDE | `z < -380 && abs(x) < 520` |
| INDUSTRIAL | `x > 380 && z < 250` |
| DOCKS | `z > 330` |
| DOWNTOWN | `abs(x) < 330 && abs(z) < 330` |
| SUBURBS | everything else |

`isOnRoad(x, z)` folds a coordinate into the 150 m grid and checks whether it lies within `roadHalf + 1` of a road centre line.

### Road graph

`City._buildRoadGraph()` creates one node per road intersection (`11 × 11 = 121` nodes) with four-way neighbour links. Nodes are indexed `i * (gridN + 1) + j`. The graph is used by:

- traffic and police AI (`nearestNode`, then pick the neighbour closest to the target),
- taxi pickup/destination selection (`randomRoadNode(minDist, from, maxDist)`),
- vehicle spawning.

`randomRoadNode` samples up to 60 random nodes until it finds one inside the distance window, then falls back to a random node.

### Reserved blocks and shops

`RESERVED_BLOCKS` keeps certain block coordinates free of procedural buildings so landmarks and shops have room. The shop definitions are also the source of truth for shop positions, signs, colliders and map markers.

## Collision

There is no physics engine. Collision is AABB-based and split into two queries.

### Static colliders

`City.addCollider(minX, maxX, minZ, maxZ, height, tag)` stores a box in `city.colliders` and inserts it into every cell of a 40 m spatial hash (`city.colliderGrid`). `nearbyColliders(x, z, r)` collects the unique boxes in the cells overlapping a square of radius `r`, so queries only test local geometry.

### Circle vs AABB (player and pedestrians)

`city.circleCollide(pos, radius)` finds the closest point on each nearby AABB, and if it is closer than `radius`, returns a push-out normal and penetration depth. `Player.update()` and `Pedestrian.update()` apply `pos += normal * depth` and remove the inward velocity component. The player radius is 0.45 m; pedestrians use 0.35 m.

### Vehicle collision

Vehicles test four corners (front/rear × left/right) against nearby AABBs. A hit pushes the car out by 0.6 m, reverses speed by a factor of `-0.18`, damages the car, and calls `game.onVehicleCrash()` for camera shake and player damage above 6 m/s. There is no swept collision, so very high speeds can tunnel through thin props; the city's colliders are thick enough that this is rare in practice.

### Bounds

The player is clamped to ±790 m and vehicles to ±860 m. Falling is limited to the ground plane at `y = 0`; there are no pits or multi-level surfaces. Jumping is a simple vertical velocity with 19 m/s² gravity.

### Camera avoidance

`Game.render()` tests candidate camera positions against nearby colliders and pulls the camera toward the player if the point is inside a box and below its height + 1 m. This prevents the camera clipping into buildings.

## Entity systems

The game uses plain classes and arrays, not an ECS.

### Player (`src/entities/player.js`)

- A `THREE.Group` containing torso, hips, head, hair, nose, two arm groups (with a pistol prop and muzzle light) and two leg groups, plus a rim light.
- Movement maps the input axes into a camera-relative wish vector, lerps velocity toward it (acceleration 34 on the ground, 9 in the air), applies gravity, jumps at 6.4 m/s, then resolves collisions.
- The character turns smoothly toward velocity; aiming (`right mouse`) forces yaw to the camera direction and raises the arms.
- `_animate()` is procedural: leg/arm swing scaled by speed, a jump pose, and an aim pose. No animation clips.
- Damage: armor absorbs 70% of incoming damage until depleted; health is clamped at 0 and sets `dead`.
- Clothes are material colour swaps from the `CLOTHES` table in `src/core/state.js`.

### Vehicles (`src/entities/vehicle.js`)

- `VEHICLE_TYPES` is the tuning table: `name`, `maxSpeed`, `accel`, `handling`, `length`, `width`, `height`, `price`.
- The mesh is built procedurally from boxes and cylinders; the `motorcycle` type takes a different body branch, police cars get sirens and a stripe, taxis get a roof sign.
- Arcade physics: throttle accelerates, drag removes 55% of speed per second, speed is clamped to `[-0.4 × max, max]`, grip reduces steering authority at speed, steering lerps toward input, and yaw rate scales with speed.
- `updateAI()` drives along the road graph: pick the neighbour closest to the target, steer toward it, throttle 1 when far and 0.35 when close, and nudge the car after 2.5 s of being stuck.
- Vehicle health is 100; hard impacts and gunfire reduce it. At 0, `Game.onVehicleDestroyed()` removes the car and ejects/damages the player if they were driving.

### NPCs (`src/entities/npc.js`)

`NPCManager` owns three arrays: `peds`, `traffic`, `police`.

- Pedestrians spawn 40–150 m from the player on non-road, non-colliding ground, walk to random sidewalk points, and flee for 4 s when the player is within 22 m while wanted. Gunfire raises the wanted level, which triggers the same reaction. They fall over when killed.
- Peds are recycled beyond 220 m; traffic beyond 420 m. Caps are 34 peds and 14 traffic vehicles, with spawn timers of 0.4 s and 0.8 s.
- Traffic uses `Vehicle.updateAI()` toward random road nodes and is recycled when far away.
- Police spawn 90–200 m away on the road graph. Each cruiser drives toward the player, busts on contact (9 m on foot, 16 m in a slow car), and fires every 0.9 s within 30 m. They are recycled beyond 320 m.

### Combat and wanted

`Game._combat()` (`src/game.js`):

- Fists: 0.42 s cooldown, 2.7 m range, forward dot > 0.35, kills a pedestrian and adds 1 star.
- Firearms: consume ammo, raycast from chest height along the camera yaw against pedestrian and vehicle groups, draw a tracer line for 70 ms, kill peds or damage vehicles by 18. Shots add 2 stars. The SMG can be held; the pistol is one shot per press.
- `setWanted(n)` clamps to 0–5, clears police at 0 and resets spawn timers otherwise.
- `_updateWanted()` decrements one star after 10 s with no cruiser within 70 m, and keeps up to `min(4, wanted)` cruisers alive with a 3 s spawn timer.
- `onBusted()` and `onWasted()` both deduct 10% cash and clear heat; busted also halves pistol ammo. `respawn()` returns the player to St. Neon Hospital.

## Mission system

`src/systems/missions.js` implements both chapters as one integer stage machine (`stage 0..10`). Stages 0-6 are chapter one, 7-10 chapter two; `chapter` is derived from the stage. Each stage sets an objective string and a marker:

- `createMarker(x, z, color)` builds a torus ring, a translucent beam and a floating octahedron, and stores it as `activeMarker` for the HUD/map.
- `setStage(n)` writes `game.state.missionStage`, updates the objective, and creates/removes markers and the mission car.
- `update(dt)` runs proximity checks for the current stage and advances when the player is close enough. Rewards call `completeMission(reward, xp)`, which adds money and XP and fires a toast.
- `getSaveState()` / `loadSaveState()` persist only the stage and flags. Loading mid-chapter calls `setStage(stage)`, which recreates that stage's marker, mission car or package list. Package collection progress inside stage 3 is not persisted.

Chapter two adds two extra state objects: `protect = { timer, x, z, radius }` for the stadium defence (the timer only counts while the player is inside the radius) and `chapterCar` for the armored-van stage, which respawns at the docks if it is wrecked.

Side jobs are sub-state machines inside the same class. The taxi job uses `taxi = { vehicle, phase, pickup, destination, timer }` with phase `pickup` → `drive`. The courier job uses `courier = { vehicle, phase, pickup, destination, timer, runs }`, saved through `state.courierJob` and restored by `restoreCourier()`. Both run even when the story has not started and pay out with level/reputation multipliers.

## Save format

`src/core/state.js` defines two `localStorage` keys:

| Key | Contents |
| --- | --- |
| `neoncity_save_v1` | The single game save. |
| `neoncity_settings_v1` | Graphics, audio and input settings. |

`freshState()` returns:

```js
{
  version: 1,
  money: 350,
  health: 100,
  armor: 0,
  wanted: 0,
  weapons: { fists: true, pistol: false, smg: false },
  ammo: { pistol: 0, smg: 0 },
  weapon: 'fists',
  inventory: { medkit: 1, burger: 0 },
  clothes: 'teal',
  ownedVehicles: [],
  property: false,
  missionStage: 0,
  missionsDone: [],
  xp: 0,
  level: 1,
  reputation: 0,
  playtime: 0,
  position: { x: 0, y: 0, z: 60 },
  timeOfDay: 17.5,
  taxiJob: null,
}
```

`Store.load()` merges the saved object over a fresh state, and merges the nested `weapons`, `ammo` and `inventory` objects separately so older saves gain new fields. `Game.saveGame()` writes the live position, health, armor, time of day and mission stage before calling `Store.save()`.

Autosave runs every 60 seconds. Purchases, property, resting and respawning save immediately. `continueGame()` loads the save or falls back to a new game.

Because there is one slot and no schema migration beyond the nested merges, adding a new persisted field means adding it to `freshState()` (and to `saveGame()` if it is live state, not state mutated directly).

## Rendering and lighting

### Renderer and camera

- `WebGLRenderer` with antialiasing, ACES Filmic tone mapping (exposure 1.18) and sRGB output.
- `PerspectiveCamera` 62°, far plane 2600 m.
- Pixel ratio and shadows are quality-controlled in `applySettings()`: high = up to 2× DPR with shadows, medium = 1.25× with shadows, low = 0.85× without shadows.

### City rendering

- Ground is one 1600 × 1600 plane with a 2048² canvas texture containing sidewalks, roads, lane markings and crosswalks. A large water plane sits below it and a sand strip runs along the beach edge.
- Buildings are a single `InstancedMesh` of unit boxes with per-instance colour. A custom `onBeforeCompile` window shader adds emissive windows at night using a `uNight` uniform, procedural window grids and a hash for which windows are lit.
- Neon edge strips, antennas, street lamps, trees, benches, containers and palms use `InstancedMesh`; rooftop billboards and traffic lights are individual meshes because each has its own texture or placement.
- Neon signs and billboards are canvas textures generated by `makeNeonSign()`.
- Street-light pools are additive-blended textured planes whose opacity follows `nightFactor`.

### Environment and time of day

`src/world/env.js`:

- Sky is a back-side sphere with a custom gradient `ShaderMaterial` (`topColor` / `bottomColor`).
- 1400 star points fade in as night rises.
- `HemisphereLight`, `AmbientLight` and a shadow-casting `DirectionalLight` are keyed to a `SKY_KEYS` table (hour → sky top, horizon, ambient, sun colour/intensity, night factor). Values are interpolated between keys.
- Fog is `FogExp2`, tinted toward the horizon colour each frame.
- Weather cycles on a timer (clear, rain, fog, storm). Rain is 2600 points recycled around the camera; storms add lightning by briefly raising hemisphere intensity. `setWeather()` also changes fog density.
- `nightFactor` (0 day → 1 night) is returned to the game and drives window emissives, neon strips, light pools, ground emissive and headlight intensity.

### Audio

`src/core/audio.js` is entirely synthesised with WebAudio. Three radio stations (Synthwave FM, Dark Techno 131 and Chillwave Sunset) share a 16-step scheduler but differ in tempo, chord progression and instrument mix; `R` or the pause-menu radio button cycles them. Engine tone, tyre screech, rain noise, police proximity siren, a city ambience bed (low traffic rumble plus distant sirens), footsteps tied to the walk cycle and one-shot effects (punch, gunshot, SMG, crash, pickup, cash, level-up, wasted, UI, UI hover) all run through master, music and SFX buses. Dialogue and mission-complete jingles duck the music by 6 dB with a smooth ramp. There are no audio files.

## UI layer

- `src/ui/hud.js` updates DOM elements for health, armor, money, wanted stars, weapon/ammo, clock/weather, district, objective, prompts and toasts. It draws the circular minimap on a 360² canvas every 0.08 s (190 m view) and the full city map on a 720² canvas.
- `src/ui/menus.js` binds every screen button and owns shop stock (`SHOP_STOCK`), inventory rendering, settings sync and game-over screens. Screens are plain DOM sections toggled with a `hidden` class; the game pauses behind them.

## Extending the game

### Add a story mission

The chapter is a `switch` on `stage` in `src/systems/missions.js`. There are two sensible approaches.

**A. Extend the chapter (stages 7+).** Stage 6 is the current finale, so you need to change the terminal condition too:

1. Add constants for the new location(s) near the top of `missions.js`.
2. Add a `case 7:` to `setStage()` that sets the objective and calls `createMarker(x, z)`.
3. Add a `case 7:` to `update(dt)` that checks `near(x, z, radius)` and calls `completeMission(reward, xp)` and `setStage(8)`.
4. Change `loadSaveState()` so stages above 6 are restored (`if (this.started && this.stage < 8)` or similar).
5. If the mission should survive a reload at a checkpoint, persist any extra state (for example package flags) in `getSaveState()` and restore it in `loadSaveState()`.

A minimal stage looks like:

```js
// in setStage()
case 7:
  this.objective('Collect the briefcase at the radio tower');
  this.createMarker(675, -675, 0xffd166);
  break;

// in update()
case 7:
  if (near(675, -675, 6)) {
    this.completeMission(750, 90);
    this.setStage(8);
    this.game.showDialogue('REX', ['Good. Now get out of sight.'], () => {});
  }
  break;
```

**B. Add a standalone side mission.** Create a small class in `src/systems/` with `start()`, `update(dt)`, `getSaveState()` and `loadSaveState()`, instantiate it in `Game.startGame()`, and call `update(dt)` from `Game.update()`. Build your own marker mesh, or call `game.missions.createMarker(x, z, color)` / `removeMarker()` and accept that it shares the story's `activeMarker` slot. This avoids touching the story stage machine.

Either way, the HUD objective, minimap marker and big map marker all read from `missions.activeMarker`, so a marker created through the mission system is drawn automatically.

### Add a vehicle type

1. Add an entry to `VEHICLE_TYPES` in `src/entities/vehicle.js`:

   ```js
   coupe: { name: 'Neon Coupe', maxSpeed: 48, accel: 13.5, handling: 1.05, length: 4.3, width: 1.9, height: 1.25, price: 5200 },
   ```

2. The generic box body, cabin, roof, wheels and lights are built from the spec, so a new four-wheeled type works without mesh changes. Add a branch in `_buildMesh()` only if you need a special silhouette (see `motorcycle`).
3. If it should be purchasable, add it to `SHOP_STOCK.cars` in `src/ui/menus.js` with `kind: 'car'` and the matching `type`.
4. Optionally make it appear in traffic by extending the random type roll in `NPCManager._spawnTrafficNear()`.
5. Spawn it with `spawnVehicle(scene, city, 'coupe', x, z, yaw)` or `new Vehicle(scene, city, 'coupe')`.

Collision, AI and HUD use `spec.length`, `spec.width` and `spec.maxSpeed`, so no other registration is required. The speedometer converts m/s to km/h.

### Add a shop

1. Add a definition to the `defs` array in `City._buildShops()`:

   ```js
   { id: 'pawnshop', name: 'PAWN SHOP', x: 375, z: -75, type: 'pawn', color: '#ffd166', desc: 'Trade and upgrades' },
   ```

   This automatically creates the storefront box, neon sign (front and back), collider, coloured pad, minimap dot and big-map dot. Place it on a free block, not inside a building.

2. Add stock to `SHOP_STOCK` in `src/ui/menus.js` keyed by the new `type`:

   ```js
   pawn: [
     { id: 'vest', name: 'Kevlar vest', desc: 'Light armor', price: 400, kind: 'armor' },
   ],
   ```

   Existing `kind` values are `weapon`, `ammo`, `armor`, `heal` and `car`; each is handled in `Game.purchase()`. Add a new branch there for a new kind.

3. If the shop needs custom UI (like the safehouse or clothes), add a branch in `Menus.openShop()` before the generic `SHOP_STOCK` fallback.

The interaction radius is 11 m (`City.shopAt`), and the game pauses while a shop screen is open.

## Testing and debugging

`window.__game` is the live `Game` instance. The headless tests use it to drive the simulation deterministically:

```js
window.step = (n, dt = 1/60) => {
  g.paused = true;
  for (let i = 0; i < n; i++) { g.update(dt); g.render(dt); }
};
```

Run the suite with:

```bash
npm install
python3 -m http.server 12000 &
node tests/gameplay.mjs
```

Four suites run against `http://127.0.0.1:12000`:

| Suite | Checks | Covers |
| --- | --- | --- |
| `tests/gameplay.mjs` | 35 | boot, movement, jump, vehicles, speedometer, shooting, wanted levels, police spawning, shops, both story chapters, taxi and courier jobs, save/continue, mobile layout |
| `tests/deep.mjs` | 32 | police chase and BUSTED, respawn, vehicle destruction, menu/map/inventory/settings flows, shop purchases, weather states, day/night lighting, save of stage and jobs |
| `tests/mobile.mjs` | 41 | touch joystick dead zone and clamping, button sizes, safe areas, portrait and landscape layouts, no page scroll |
| `tests/audio.mjs` | 21 | AudioContext graph and bus wiring, station definitions and pattern scheduling, `R` and pause-button station cycling, volume split persistence, dialogue/jingle ducking, footsteps, tyre screech, ambience and reload persistence |

The first three force low quality, no shadows and muted audio through `neoncity_settings_v1` to keep headless Chromium fast; `tests/audio.mjs` deliberately runs the context at full speed.

For manual debugging, `window.__game` exposes `player`, `city`, `npcs`, `missions`, `hud`, `env`, `state`, `setWanted()`, `addMoney()`, `saveGame()` and the rest of the public methods used above.
