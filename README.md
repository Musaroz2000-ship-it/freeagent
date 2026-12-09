# NEON CITY

An original open-world crime action game that runs entirely in the browser. No downloads, no plugins — open the link and play.

**Play now:**
- https://work-1-uydoghjrcknpniun.prod-runtime.all-hands.dev/
- https://work-2-uydoghjrcknpniun.prod-runtime.all-hands.dev/

**Source:** https://github.com/Musaroz2000-ship-it/freeagent/tree/neon-city

A neon-soaked city of six districts, drivable traffic, pedestrians with their own routines, a five-star police pursuit system, two story chapters, taxi and courier side jobs, shops, a safehouse, day/night, weather and full save support.

## Features at a glance

| Area | What you get |
| --- | --- |
| World | 1.6 km² procedural city, six districts, landmarks, day/night cycle and dynamic weather |
| Story | Two chapters (six missions) with dialogue, car chases, a stadium job, a docks heist and cash/XP rewards |
| Driving | Seven vehicle classes with distinct handling, traffic, crash damage and a speedometer |
| Police | Five-star wanted system, spawning cruisers, pursuit AI, busts and an escape timer |
| Economy | Weapon, clothing, food, vehicle and property shops, plus repeatable taxi and courier jobs |
| Progression | Cash, XP, levels, reputation and a safehouse you can buy or earn |
| Saving | Autosave plus manual save, with continue from the main menu |
| Platform | Desktop mouse/keyboard, touch controls and gamepad (Xbox / PlayStation), served as a static site |

## Documentation

- **[Player guide](docs/GUIDE.md)** — how to start, desktop and touch controls, the full story walkthrough, the taxi job, every shop, wanted levels, the safehouse, saving and tips.
- **[Architecture](docs/ARCHITECTURE.md)** — module layout, game loop, coordinate/grid system, collision, entity and mission systems, save format, rendering/lighting, and recipes for adding a mission, vehicle type or shop.

Screenshots: [day](docs/screenshot-day.jpg) · [dusk](docs/screenshot-dusk.jpg) · [night](docs/screenshot-night.jpg) · [driving](docs/screenshot-driving.jpg).

![NEON CITY at dusk](docs/screenshot-dusk.jpg)

## Controls

| Action | Desktop | Mobile | Gamepad (Xbox / PlayStation) |
| --- | --- | --- | --- |
| Move | `W A S D` / arrows | left joystick | left stick |
| Look / camera | mouse (click to lock pointer) | drag right side of screen | right stick |
| Sprint | `Shift` | `»` button | Y / Triangle |
| Jump | `Space` | `⤒` button | A / Cross |
| Attack / shoot | left mouse / `J` | `👊` button | RT / R2 |
| Aim (pistol or SMG) | hold right mouse | — | LT / L2 |
| Interact (shops, taxi, missions) | `E` | `E` button | B / Circle |
| Enter / exit vehicle | `F` | `E` button near / inside a car | X / Square |
| Weapons | `1` fists, `2` pistol, `3` SMG | `FST / PST / SMG` button cycles | LB / RB · L1 / R1 |
| Advance dialogue | `Space` / `Enter` | `👊` button | D-pad |
| Map | `M` | pause menu | — |
| Inventory | `I` | pause menu | — |
| Use medkit | `H` | `+` button | Back / Share |
| Pause | `Esc` | `☰` button | Start / Options |

A controller is detected automatically. When one connects, a short on-screen hint names the layout and summarises the bindings; the pause screen and the settings screen list the full controller mapping. Both analogue sticks have a dead zone, so resting thumbs do not drift. Keyboard, mouse and touch controls stay active while a pad is connected.

## What is implemented

**World**
- 1600×1600 m procedural city: downtown, northside, industrial, docks, beach, suburbs.
- Grid road network with lane markings, crosswalks, sidewalks, street lights with light pools at night.
- Landmarks: Neon Spire, stadium, ferris wheel, radio tower, port cranes, neon arch.
- Day/night cycle (12 real minutes per day), dynamic weather (clear, rain, fog, storm with lightning), stars, sun/moon lighting and shadows.
- Shops with neon signage: Ammu-Nation, Threads, Neon Autos, Byte Burger, hospital, safehouse, garage.

**Player**
- Third-person character with procedural walk/run/jump animation, health and armor, outfit switching, inventory, medkits.

**Vehicles**
- Seven vehicle classes: sedan, sports, muscle, van, taxi, police cruiser, motorcycle — each with its own acceleration, top speed and handling.
- Enter/exit, arcade physics, collision damage, destroyed vehicles, speedometer.

**AI**
- Pedestrians that wander, flee from gunfire and police heat.
- Traffic that navigates the road graph and recycles around the player.
- Police: wanted levels 1–5, spawning patrol units, road pursuit, gunfire, busting, escape timer.

**Gameplay**
- Three-mission story chapter: steal a car, collect packages, lose the cops; rewards money, XP and the safehouse.
- Repeatable taxi job with pickup and destination.
- Economy: cash, weapon shop, ammo, armor, clothing, vehicle dealership, property purchase, hospital.
- Progression: XP, levels, reputation.
- Save/load with autosave and manual save, continue from main menu.
- Combat: melee, pistol, SMG, tracers, muzzle flash, hit reactions.

**UI**
- Health/armor bars, money, wanted stars, weapon/ammo, minimap, speedometer, objective panel, dialogue box, notifications, pause menu, settings, city map, inventory, shop screens, game-over screens.
- Touch controls: dead-zoned joystick, sprint/jump/attack/interact, weapon cycle and medkit buttons, landscape and portrait layouts with notch-safe insets.
- Gamepad support (Xbox and PlayStation layouts): dead-zoned sticks, triggers, face buttons, bumpers, Start and D-pad, with a connection hint and binding lists in the pause and settings screens.

## Technology

- Three.js (WebGL) rendered in a single-page app.
- Vanilla ES modules — no build step, no bundler, no external services.
- Procedural everything: city, vehicles, characters, textures, neon signs and audio (WebAudio synthwave soundtrack and sound effects).
- Static hosting.

## Hosting

The game is a static site. It is served by `serve.sh`, which keeps `python3 -m http.server` alive on ports 12000 and 12001 (the two public runtime URLs above).

GitHub Pages is not enabled because the automation token cannot create repositories or Pages sites (`Resource not accessible by integration`). To publish on Pages manually: open the repository settings, enable Pages for the `neon-city` branch at `/`, and the game will be available at `https://musaroz2000-ship-it.github.io/freeagent/`.

## Run locally

```bash
python3 -m http.server 12000
# open http://localhost:12000
```

## Tests

Headless Chromium tests (Puppeteer) cover walking, jumping, vehicle entry/driving, combat, wanted levels, police spawns, shop purchases, the full mission chain, taxi job, save/continue and the mobile layout. A dedicated suite installs a fake `navigator.getGamepads()` and checks gamepad movement, camera, shooting, pause and the binding UI:

```bash
npm install
node tests/gameplay.mjs
node tests/deep.mjs
node tests/mobile.mjs
node tests/gamepad.mjs
```

## Known limitations

- The world is procedurally generated and stylised; buildings are not enterable (shops and services are street-front counters).
- Traffic and pedestrian AI are lightweight; they avoid buildings but do not plan full routes around obstacles.
- Audio is synthesised in code; there is no licensed music or voice acting.
- Tested in Chromium; Safari/iOS WebGL performance may vary.
- The touch layout covers movement, look, combat and interaction, but vehicle entry, weapon switching, the map, the inventory and medkits are keyboard-bound in this build.
- Saving during the car-delivery stage restores the garage marker but not the mission car, so save before starting the delivery run.

## License

MIT — see `LICENSE`.
