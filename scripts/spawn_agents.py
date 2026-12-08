#!/usr/bin/env python3
"""Spawn parallel OpenHands Cloud conversations for NEON CITY work."""
import json
import os
import sys
import urllib.request

BASE = "https://app.all-hands.dev"
KEY = os.environ["OPENHANDS_API_KEY"]
REPO = "Musaroz2000-ship-it/freeagent"
BRANCH = "neon-city"

COMMON = """You are working on NEON CITY, a browser open-world crime game built with Three.js.
Repository: {repo}, branch: {branch}. The game is at the repository root.

Key files:
- index.html, styles.css, src/main.js, src/game.js (game loop, combat, police, economy)
- src/core/input.js (keyboard/mouse/touch), src/core/state.js (save/settings), src/core/audio.js
- src/world/city.js (procedural city, shops, colliders), src/world/env.js (sky, weather, lighting)
- src/entities/player.js, vehicle.js, npc.js (pedestrians, traffic, police)
- src/systems/missions.js, src/ui/hud.js, src/ui/menus.js
- tests/gameplay.mjs (22 headless Chromium checks, uses puppeteer-core and /usr/bin/chromium)

Rules:
- Work only on branch `{agent_branch}` (create it from `{branch}`). Never push to master.
- Keep the existing gameplay tests passing: `npm install`, `python3 -m http.server 12000 &`, then `node tests/gameplay.mjs`.
- No new runtime dependencies besides three (already vendored at vendor/three.module.js).
- Keep the visual style: neon, stylised low-poly.
- Commit with clear messages and push your branch when done.
- Final answer: a short report of what changed, test results, and anything the maintainer must merge carefully.

Your task:
{task}
"""

TASKS = [
    (
        "agent/qa-browser",
        "Deep browser QA suite",
        """Create `tests/deep.mjs`, a Puppeteer suite that goes beyond tests/gameplay.mjs. Cover at least:
1. Police chase: raise wanted level, verify units spawn and pursue, verify BUSTED triggers when a police car is next to the player and game-over screen appears; verify respawn resets wanted/health.
2. Vehicle destruction: damage a vehicle to zero and verify it is removed from the scene and lists.
3. UI flows: pause menu opens/closes, map screen opens and closes, inventory opens, settings quality change applies, shop screen buy button purchases an item and deducts money.
4. Weather: force each weather state via the environment API and verify no errors and fog/sky update.
5. Mission restart: verify save/continue keeps the mission stage.
Use the same low-quality setting and manual `game.update/render` stepping technique as tests/gameplay.mjs so it runs on software WebGL. Fix any real bugs the tests reveal (in game code) if the fix is small and safe; otherwise report them. Make sure `node tests/deep.mjs` exits 0.""",
    ),
    (
        "agent/perf",
        "Rendering performance pass",
        """Profile and optimise rendering for mid-range GPUs. Measure `renderer.info.render.calls`, triangles and frame time at low/medium/high quality. Targets: under ~120 draw calls in gameplay, stable 60 fps on integrated graphics at medium, no visual regression.
Ideas: merge static prop meshes, instance repeated props (trees, bins, benches), reduce shadow map cost (single cascade, tighter shadow camera), skip shadows on small props, avoid per-frame material updates, cache vectors, reduce pedestrian/vehicle mesh counts when far away, cap pixel ratio. Add an adaptive quality step if frame time is consistently high.
Keep all gameplay tests passing and document measured before/after numbers in your report.""",
    ),
    (
        "agent/visual",
        "Plaza dressing and night lighting",
        """Improve the look of the reserved blocks (Neon Spire plaza, stadium, hospital, safehouse, garage, shops). They are currently empty concrete squares.
1. Add street furniture inside reserved blocks: planters, benches, trees, trash bins, bollards and additional lamps around the Spire plaza; keep colliders correct so the player cannot walk through solid props.
2. Add wet-road neon reflections during rain (cheap: additive coloured planes under neon signs) and stronger light pools at night.
3. Tune night ambient so the ground is readable without washing out the neon.
Verify with screenshots at day, dusk and night (you can write a temporary screenshot script, do not commit large PNGs). Keep all gameplay tests passing.""",
    ),
    (
        "agent/mobile",
        "Mobile and touch UX",
        """Make the game comfortable on phones.
1. Review src/core/input.js touch handling and the #mobile-controls markup/CSS. Add a dead zone and clamping to the joystick, larger touch targets, and press feedback.
2. Support landscape and portrait layouts, safe-area insets (notches), and prevent page scroll/zoom gestures on the canvas.
3. Make the HUD compact on small screens (health/money/minimap scale, objective panel, dialogue box).
4. Add a touch-friendly way to switch weapons and use a medkit.
Test at 390x844 and 844x390 viewports with touch emulation, verify the game boots and the joystick moves the player, and keep all gameplay tests passing.""",
    ),
    (
        "agent/content",
        "Second mission chapter and side jobs",
        """Extend the mission system with more content, using the existing MissionSystem patterns in src/systems/missions.js and the hooks in src/game.js.
1. Add a second story chapter of 3 missions after the current chapter completes (stage 6): e.g. a protection job at the stadium, a vehicle theft from the docks, and a final chase. Reuse markers, dialogues, wanted levels, rewards, and the save/load stage field.
2. Add one repeatable side job besides taxi: a courier/delivery job with pickup and drop-off timers and cash rewards.
3. Show the new objectives in the HUD objective panel and keep the mission marker logic consistent.
4. Persist progress in the save file and make `continue` restore it.
Keep all existing gameplay tests passing and add checks for the new content where practical.""",
    ),
    (
        "agent/docs",
        "Player guide and architecture docs",
        """Write documentation for the project.
1. `docs/GUIDE.md`: a player guide — how to start, controls (desktop and mobile), the story chapter walkthrough, taxi job, shops, wanted levels, safehouse, saving, tips.
2. `docs/ARCHITECTURE.md`: how the code is organised, the game loop, coordinate/grid system, collision approach, entity systems, mission system, save format, rendering/lighting approach, and how to add a new mission, vehicle type or shop.
3. Update the root README with a short feature table and links to the new docs.
4. Include 3-4 gameplay screenshots in docs/ (capture them with Puppeteer at day, dusk, night and while driving; keep each under ~400 KB).
Do not change game code. Verify links and that the screenshots are committed.""",
    ),
]


def post(path, payload):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {KEY}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        return json.load(resp)


def main():
    only = sys.argv[1:] or None
    started = []
    for branch, title, task in TASKS:
        if only and branch not in only:
            continue
        payload = {
            "title": f"NEON CITY — {title}",
            "selected_repository": REPO,
            "selected_branch": BRANCH,
            "initial_message": {
                "content": [
                    {
                        "type": "text",
                        "text": COMMON.format(repo=REPO, branch=BRANCH, agent_branch=branch, task=task),
                    }
                ]
            },
        }
        try:
            res = post("/api/v1/app-conversations", payload)
            started.append((branch, res.get("id"), res.get("app_conversation_id"), res.get("status")))
            print(branch, "->", res.get("id"), res.get("app_conversation_id"), res.get("status"))
        except Exception as exc:  # noqa: BLE001
            print(branch, "FAILED", exc)
    print(json.dumps(started))


if __name__ == "__main__":
    main()
