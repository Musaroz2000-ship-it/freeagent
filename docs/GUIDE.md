# NEON CITY — Player Guide

NEON CITY is a browser open-world crime game. You arrive in a rain-slicked city with $300, no reputation and one name to look up: Rex. Everything else — cars, guns, clothes, property — you take, buy or earn.

This guide covers how to start, the controls, the two story chapters, the taxi and courier jobs, shops, the wanted system, the safehouse, saving and a few things that are easy to miss.

![Downtown at midday](screenshot-day.jpg)

## Quick start

1. Serve the repository root over HTTP (ES modules and the import map do not work from `file://`):
   ```bash
   python3 -m http.server 12000
   ```
2. Open <http://localhost:12000>.
3. Wait for the loading bar, then choose **NEW GAME**. **CONTINUE** is enabled once a save exists.
4. On your first run a **HOW TO PLAY** overlay explains movement, the camera, vehicles, shooting, the wanted system and saving. Read it and press **GOT IT**, or reopen it from the pause menu at any time.
5. Click the game view once to lock the mouse, then follow the yellow objective beacon.

The first objective is a short walk: Rex is waiting at the Neon Spire plaza, a few metres north of your spawn point.

## Controls

### Desktop

| Action | Input |
| --- | --- |
| Move | `W` `A` `S` `D` or arrow keys |
| Look / orbit camera | Mouse (click the view to lock the pointer) |
| Sprint | `Shift` |
| Jump | `Space` |
| Attack / shoot | Left mouse or `J` |
| Aim (with pistol or SMG) | Hold right mouse |
| Interact — shops, jobs, missions | `E` or `Enter` |
| Advance dialogue | `Space` or `Enter` |
| Enter / exit vehicle | `F` |
| Brake while driving | `Space` |
| Weapons | `1` fists · `2` pistol · `3` SMG |
| City map | `M` |
| Inventory | `I` |
| Use medkit | `H` |
| Pause | `Esc` |

The pointer locks when you click the view. Press `Esc` to release it and open the pause menu.

### Tutorial and help

The first new game shows a dismissible **HOW TO PLAY** overlay. It is also available later from the pause menu (`Esc` → **HOW TO PLAY**). Closing it from the pause menu returns you to the pause menu; closing it during the first run resumes play. The tutorial is stored per browser in `neoncity_tutorial_v1`, so starting another save does not repeat it.

### Touch / mobile

The game detects coarse pointers and shows a touch layout automatically.

| Action | Input |
| --- | --- |
| Move | Left on-screen joystick |
| Look / orbit camera | Drag on the right side of the screen |
| Sprint | `»` button |
| Jump | `⤒` button |
| Attack / shoot | `👊` button |
| Interact — shops, jobs, missions | `E` button |
| Enter / exit vehicle | `E` button near or inside a car |
| Cycle weapon | `FST / PST / SMG` button |
| Use medkit | `+` button |
| Map, inventory | pause menu (`☰`) |
| Pause | `☰` button |

Tap the `👊` button (or press `Space` / `Enter` on a keyboard) to advance dialogue. The joystick has a small dead zone, so a light touch does not move the player.

> **Touch build caveats.** This build exposes the main movement and combat buttons, but a few actions still have keyboard-only bindings: entering/exiting vehicles (`F`), switching weapons (`1`/`2`/`3`), the map (`M`), the inventory (`I`) and medkits (`H`). The pause menu offers save, settings and quit. A hybrid device with a keyboard, or a future touch binding, is needed for those actions.

## HUD at a glance

| Element | Meaning |
| --- | --- |
| Red bar (top left) | Health. At zero you are **WASTED**. |
| Blue bar | Armor. Absorbs 70% of incoming damage until it runs out. |
| `$` counter | Cash. |
| Stars | Wanted level, 1–5. Empty means the police are not looking for you. |
| Circular minimap | Roads, buildings, shops, mission marker, police and traffic. The arrow is you. |
| Clock / weather | In-game time and current weather (clear, rain, fog, storm). |
| District name | The district you are standing in. |
| Objective panel (bottom left) | Current mission step. Hidden during free roam. |
| Weapon / ammo (bottom right) | Equipped weapon and remaining rounds. |
| Speedometer | Appears while driving, in km/h, with `D` or `R` gear. |
| Context prompt | Shows the key and action available nearby. |

## The story chapters

The story runs as two chapters of three missions each, followed by free roam. Chapter two starts automatically after the first chapter's closing dialogue. A yellow ring, light beam and floating diamond mark the current objective. Walk into the ring (or drive into it, where noted) to advance. If you open the map with `M`, the objective is the yellow dot.

| Stage | Objective | Where | What to do | Reward |
| --- | --- | --- | --- | --- |
| 1 | Meet Rex | Neon Spire plaza — marker at the south side of the spire | Walk into the marker. Rex talks, then sends you to the docks. | — |
| 2 | Steal the Vortex GT | Docks, south-east of downtown | The pink sports car is parked at the marker. Press `F` next to it. | — |
| 3 | Deliver the car | Garage, north-west downtown | Drive the Vortex GT into the garage marker. You must still be in the mission car. | **+$800**, +100 XP |
| 4 | Collect 3 packages | Docks, beach and stadium | Visit each marker in turn. Get within about 5 m; the marker moves to the next package. | — |
| 5 | Deliver the packages | Garage | Reach the garage marker with the packages. | **+$1,000**, +150 XP |
| 6 | Lose the police | Anywhere | The job sets you to a 2-star wanted level. Break line of sight and get more than 70 m from every police unit until the stars clear. | **+$1,800**, +250 XP |

Finishing stage 6 makes the safehouse yours and starts chapter two.

### Chapter two: "Viper Vendetta"

| Stage | Objective | Where | What to do | Reward |
| --- | --- | --- | --- | --- |
| 7 | Meet the client | Stadium, east side | Walk into the cyan marker. The client briefs you, then the ambush starts. | — |
| 7 | Protect the client | Stadium junction | Stay within 60 m of the client for 45 seconds at a 3-star wanted level. Leaving the ring warns you; after 8 seconds away the clock resumes at half speed. | **+$1,500**, +200 XP |
| 8 | Steal the armored van | Docks | The van sits at the docks marker. Get in, then drive it to the garage. A wrecked van is replaced at the docks. | — |
| 8 | Deliver the van | Garage | Arrive inside the van. | **+$2,000**, +220 XP |
| 9 | Lose the final pursuit | Anywhere | A 4-star pursuit starts. Clear all stars to finish the chapter. | **+$3,000**, +350 XP |
| 10 | Free roam | — | Both chapters are done. Keep playing, buy property, run jobs. | — |

### Stage-by-stage notes

**Meeting Rex.** The marker is at the plaza on the south side of the Neon Spire, not at the tower door. Your new-game spawn is about 20 m south of it, so walking north for a few seconds is enough. Advance dialogue with `Space` / `Enter`, or the `👊` button on touch; the mission only moves on when you finish the last line.

**The Vortex GT.** The car is a pink `sports` class vehicle parked at the docks. It handles well and is fast, which helps on the delivery. While you are still stealing it (the first driving stage), wrecking it spawns a replacement back at the docks and the objective marker returns there.

**The delivery.** The garage is the orange **GARAGE** storefront in the north-west. The check is generous (about 16 m) but you must arrive *inside the mission car*. On arrival the car is removed, you are placed outside and the next stage starts.

**The three packages.** In order: docks, beach, stadium. The marker moves each time you collect one. You can drive between them, but the collection radius is small, so park and step onto the marker. The objective panel tracks the count.

**The heat.** Delivering the packages triggers a 2-star wanted level. Police cruisers spawn on the road graph and chase you. The reliable escape is distance: keep driving and put more than 70 m between you and every cruiser for 10 seconds. Each 10-second gap removes one star; when the last star goes, the mission pays out and the chapter completes.

> **Wrecking a mission vehicle is safe.** If the Vortex GT or the armored van is destroyed during any stage, a replacement appears at its original spawn point (the docks) and the marker points you back to it. Dying while it is parked also keeps the car in the world; the marker switches to `Get back in the …` until you are driving again.

## The courier job

Walk up to a **van** on foot and press `E` when the courier prompt appears. The job is a two-leg run with a timer per leg: pick up the package at the cyan marker, then drop it at the next marker. The pickup leg gives **70 seconds** and the drop-off gives **85 seconds**, so driving fast matters. The base pay is **$260–$340** plus a speed bonus of up to **$160**, and **40 XP**. Dying or being busted cancels the job cleanly and restores your story marker.

The courier job is independent of the story and repeatable. Payouts scale with your level and reputation, so it is the quickest way to rebuild cash after buying a vehicle.

## The taxi job

A repeatable side job for early cash. Taxis are yellow cars in traffic; the game spawns them among ordinary vehicles.

1. Approach a taxi **on foot**. A prompt appears: `E Taxi job — earn cash driving fares`.
2. Press `E`. A cyan marker appears at a nearby road intersection: pick up the passenger.
3. Reach the pickup on foot or by car within **100 seconds**. The passenger gets in and a new cyan marker appears.
4. Drive to the destination within **130 seconds**. You can get into the taxi after starting the job and drive it yourself.
5. The fare pays **$200–$300** and **30 XP**.

The job fails if either timer expires. You can start another one from any taxi. The taxi job is independent of the story, so it is a good way to fund armor and a pistol before the package run.

**Broke and unarmed?** If you have less than **$60** and no ammo, the game keeps a taxi within about 90 m of you so the fare job is never unreachable. Dying or being busted during a timed job cancels it cleanly, restores your story marker and leaves no stale timer behind.

## Shops and services

Every shop is a street-front counter with a neon sign and a coloured pad in front. Stand within about 11 m and press `E`. Shops pause the game while the menu is open.

| Shop | District / position | Sells | Prices |
| --- | --- | --- | --- |
| **AMMU-NATION** | Downtown, south of the spire (75, 225) | Pistol, SMG, ammo, body armor | Pistol $150 · pistol ammo ×30 $40 · SMG $900 · SMG ammo ×60 $90 · armor $120 |
| **THREADS** | Downtown, south-east (225, 75) | Six outfits | Free |
| **NEON AUTOS** | Downtown, north-west (-75, -75) | Vehicles delivered nearby, repairs | Sedan $1,500 · Thunder V8 $3,500 · Neon Blade $3,000 · Vortex GT $5,200 · repairs $3 per missing health point (min $40, max $400) |
| **BYTE BURGER** | Downtown, north-east (75, -75) | Food and medkits | Burger $25 (+25 health) · Medkit $100 (+60 health) |
| **ST. NEON HOSPITAL** | Downtown, south-west (-225, 75) | Full treatment | $75 (restores all health) |
| **SAFEHOUSE** | Downtown, north-east (225, -225) | Property, rest, save | $1,500 to buy · rest and save free once owned |
| **GARAGE** | Downtown, north-west (-225, -225) | Mission drop-off | — |

Buying a vehicle through Neon Autos spawns it at a nearby road node, not inside the showroom. Bought vehicles are added to your current session; they are not permanently stored in the save.

**Repairs.** Drive into the Neon Autos forecourt and press `E` while still in the car. The shop adds a **Repair vehicle** row priced at **$3 per missing health point**, with a **$40 minimum** and a **$400 maximum**. A full-health car shows `FULL` and cannot be charged. Repairs are optional: destroyed mission cars are replaced automatically at the docks.

**Hospital treatment.** A full heal at St. Neon Hospital costs **$75**. Dying also bills you 10% of your cash, capped at **$500**, and respawns you at the hospital with full health for free if you have no cash.

Outfits can also be changed for free from the inventory screen (`I`). Clothing is cosmetic.

## Wanted levels and the police

The police react to what you do. The wanted meter has five stars; the HUD shows filled and empty stars.

| Action | Heat |
| --- | --- |
| Punch or kill a pedestrian in melee | +1 star |
| Hit or kill a pedestrian with a firearm | +2 stars |
| Shoot a police cruiser | +2 stars |
| Steal a traffic or police car | +1 star |
| Run over and kill a pedestrian | +2 stars |
| Story stage 6 | Set to 2 stars |

How the pursuit works:

- Up to `min(4, wanted)` police cruisers are kept in the world, spawning on roads near you.
- Cruisers follow the road graph toward you, ram, and fire when within about 30 m. Their shots damage health and armor.
- **Escaping:** when no cruiser is within 70 m for 10 seconds, you lose one star. Repeat until clear. Putting blocks and side streets between you and the cruisers helps, because police drive the road grid rather than cutting across plazas.
- **Busted:** a cruiser within 9 m while you are on foot, or within 16 m while you are in a car moving slower than 4 m/s, busts you. A bust costs 10% of your cash (capped at $500), halves your pistol ammo and clears the wanted level.
- **Wasted:** health reaching zero costs 10% of your cash (capped at $500), clears the wanted level and respawns you at St. Neon Hospital with full health.

Police gunfire is the main threat in a long chase. Armor is worth buying before you deliberately raise heat.

## The safehouse

The safehouse is a purple storefront in the north-east. It becomes yours when you finish the story chapter, or you can buy it earlier for **$1,500**.

Once owned, the safehouse menu offers:

- **Rest until morning** — sets the clock to 08:00 and restores health to 100.
- **Save game** — a manual save in addition to the autosave.

The safehouse does not store vehicles in this build. It is a heal-and-save point.

## Saving and continuing

- **Autosave** runs every 60 seconds while you are playing. Purchases, property, resting and respawning also save immediately; mission checkpoints are picked up by the next autosave.
- **Manual save** is in the pause menu (`Esc` → SAVE GAME) and at an owned safehouse.
- **Continue** on the main menu loads the single save slot.
- Saves live in browser `localStorage` under `neoncity_save_v1`; settings use `neoncity_settings_v1`.
- There is one slot and no cloud sync. Clearing site data deletes the save. Private browsing may block storage.
- Loading a save mid-chapter restarts the current story stage at its checkpoint (the objective and marker are recreated). Progress in money, weapons, property and level is kept.
- Loading a save mid-delivery recreates the mission car at its spawn point (the docks) if it is missing, and the marker points you back to it. You no longer need to restart a chapter because a car was lost.

## Money, XP and progression

- **Cash** comes from missions, taxi and courier fares, and the starting $300. It is spent in shops.
- **One taxi fare is enough for a pistol, 30 rounds and body armor.** The starting $300 plus the $200 minimum fare covers the $310 kit with cash left over. The two story chapters pay **$10,100** in total, so no job grind is required between missions.
- **XP** comes from mission payouts, taxi and courier fares. The level curve is `floor(120 × level^1.45)`: level 1→2 needs 120 XP, 2→3 about 327 XP, 3→4 about 590 XP, and so on.
- Each level grants +1 reputation. Reputation and level are shown in the inventory.
- Weapons persist in the save. Ammo is per weapon. Armor persists until it absorbs damage.
- Story rewards total **$10,100** and **1,270 XP** across both chapters.

## Tips

- **Do the taxi job first.** One fare pays for a pistol, ammo and body armor before the story's package run.
- **Buy armor, not just guns.** Armor absorbs 70% of damage and makes police gunfire survivable.
- **Sprint is free.** `Shift` raises your speed from 4.4 to 8.2 m/s and does not drain stamina.
- **Use the minimap arrow.** It points where your character faces, while the map is north-up; the mission marker turns into an edge arrow when it is off-screen.
- **Drive to lose heat.** Police follow the road graph. Long straight roads and distance are more reliable than hiding behind one building.
- **Pistol is precise, SMG is automatic.** Hold attack with the SMG; the pistol fires one round per click. Aiming with right mouse tightens the camera but does not change damage.
- **Melee is a 2.7 m cone.** You must be close and roughly facing the pedestrian.
- **Cars take damage.** Hard impacts hurt the car and you. There is no vehicle health bar, so treat repeated crashes as a warning and swap cars before the current one is destroyed.
- **Packages need proximity, not speed.** Park and walk onto the marker; driving past at speed may miss the 5 m radius.
- **Save before a fight.** Pause → SAVE GAME is instant and free. Autosave only runs every minute. Pause → HOW TO PLAY reopens the tutorial if you forget a control.
- **Watch the clock.** A full day is 12 real minutes. Night is atmospheric but does not change police behaviour; headlights and street lights are cosmetic.
- **Weather is cosmetic too.** Rain, fog and storms change visibility and mood, not handling or damage.

## Performance and display

Open **SETTINGS** from the main menu or pause screen:

- **Graphics quality** — `High` (pixel ratio up to 2, shadows), `Medium` (1.25, shadows), `Low` (0.85, no shadows, denser fog).
- **Shadows** — turn off for integrated GPUs.
- **Master volume** — music, engine, rain, sirens and effects are synthesised with WebAudio.
- **Mouse sensitivity** and **invert Y**.
- **Show FPS** — adds a frame counter.

The game targets desktop Chromium. Mobile Safari and older integrated GPUs may struggle with high quality; try `Low` and disable shadows.

## Known limitations

- Buildings are solid blocks; there are no enterable interiors. Shops and services are street-front counters.
- Traffic and pedestrians avoid buildings but do not plan long routes.
- The taxi job, courier job and two story chapters are the only scripted activities; the rest of the city is free roam.
- Touch controls cover movement, combat and interaction, but not vehicle entry, weapon switching, map or inventory (see the caveat above).
- Audio is generated in code: no licensed music or voice acting.
- One save slot, stored locally in the browser.

For how the code works and how to extend it, see [ARCHITECTURE.md](ARCHITECTURE.md).
