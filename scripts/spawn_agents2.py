#!/usr/bin/env python3
"""Second wave of parallel OpenHands Cloud conversations for NEON CITY."""
import json
import os
import sys
import urllib.request

BASE = "https://app.all-hands.dev"
KEY = os.environ["OPENHANDS_API_KEY"]
REPO = "Musaroz2000-ship-it/freeagent"
BRANCH = "neon-city"

COMMON = """You are working on NEON CITY, a browser open-world crime game built with Three.js.
Repository: {repo}, branch: {branch} (already contains two story chapters, taxi and courier jobs, mobile touch controls and a road-graph police pursuit). The game is at the repository root.

Key files:
- index.html, styles.css, src/main.js, src/game.js
- src/core/input.js, src/core/state.js, src/core/audio.js
- src/world/city.js, src/world/env.js
- src/entities/player.js, vehicle.js, npc.js
- src/systems/missions.js, src/ui/hud.js, src/ui/menus.js
- tests/gameplay.mjs (35 checks), tests/deep.mjs (32), tests/mobile.mjs (41), all headless Chromium via puppeteer-core and /usr/bin/chromium

Rules:
- Work only on branch `{agent_branch}` (create it from `{branch}`). Never push to master.
- Run all three suites before pushing: `npm install`, `python3 -m http.server 12000 &`, then `node tests/gameplay.mjs`, `node tests/deep.mjs`, `node tests/mobile.mjs`. Keep them passing (raise the CDP protocolTimeout if a suite needs longer).
- No new runtime dependencies besides three (vendored at vendor/three.module.js).
- Keep the neon low-poly visual style.
- Commit with clear messages and push your branch when done.
- Final answer: a short report of what changed, test results, and anything the maintainer must merge carefully.

Your task:
{task}
"""

TASKS = [
    (
        "agent/gamepad",
        "Gamepad support",
        """Add full gamepad support (Xbox/PlayStation layouts) through the Gamepad API.
1. Poll `navigator.getGamepads()` in the input layer with a dead zone on both sticks; map left stick to movement, right stick to camera, RT/LT to shoot/aim, A to jump, X to enter/exit vehicle, B to interact, Y to sprint, LB/RB to cycle weapons, Start to pause, D-pad to advance dialogue.
2. Show a short on-screen hint when a controller is connected, and update the pause menu/settings to list controller bindings.
3. Make sure keyboard and mouse keep working and that the touch layout is unaffected.
4. Add `tests/gamepad.mjs` that installs a fake `navigator.getGamepads` implementation in the page (via evaluateOnNewDocument), then verifies movement, camera, shooting and pause react to simulated pad input.
5. Update README and docs/GUIDE.md controls tables.""",
    ),
    (
        "agent/audio",
        "Radio stations and audio mix",
        """Upgrade the audio layer in src/core/audio.js.
1. Add three radio stations (synthwave, dark techno, chillwave) with distinct tempo, chord progressions and instrument mixes, cycled with the `R` key and a touch button in the pause menu; show the station name in a HUD toast and persist the choice in settings.
2. Add footstep sounds tied to the player's walk cycle, tyre screech on hard braking, a city ambience bed (low traffic rumble plus distant sirens) and a subtle UI hover tick.
3. Duck the music by ~6 dB while dialogue is open and during mission-complete jingles; ramp it back smoothly.
4. Add a master/music/SFX volume split in the settings menu, persisted in localStorage with the existing settings object.
5. Verify with a headless test that the AudioContext graph builds without errors, that station switching works, and that the existing suites still pass.""",
    ),
    (
        "agent/balance",
        "Balance, onboarding and softlock guards",
        """Make the game fair and impossible to softlock.
1. Audit the economy: starting cash, shop prices, mission and job payouts, hospital fees and repair costs. Retune constants so a new player can afford armor and a pistol after one taxi fare, and so both chapters are completable without grinding more than a couple of jobs.
2. Add a first-run tutorial overlay (dismissible, also reachable from the pause menu) that explains movement, camera, vehicles, shooting, the wanted system and saving.
3. Remove softlocks: guarantee the mission car respawns if destroyed during any delivery stage, guarantee the client-protection stage cannot become unwinnable, ensure a player with zero cash and zero ammo can still earn money, and ensure dying during a timed job cancels the job cleanly.
4. Add tests to tests/deep.mjs (or a new tests/balance.mjs) that reproduce each softlock scenario and prove the guard works.
5. Document the new numbers in docs/GUIDE.md.""",
    ),
    (
        "agent/traffic",
        "Traffic AI and intersections",
        """Make traffic feel alive and lawful.
1. Keep cars in the right-hand lane: offset the AI target by roughly half a lane from the road centreline based on travel direction.
2. Add stop lines and traffic-light logic at intersections (two-phase alternating lights, visible signal heads with emissive red/amber/green). Cars brake for red lights and for vehicles ahead within a short range, and resume on green.
3. Add honking when blocked, occasional lane changes and a simple yield rule so cars do not pile into each other.
4. Keep performance reasonable: no per-car raycasts, use cheap distance checks and the road graph.
5. Add tests that a car stops at a red light and that traffic does not deadlock for 60 simulated seconds, and keep the three existing suites passing.""",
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
            print(branch, "->", res.get("id"), res.get("status"))
        except Exception as exc:  # noqa: BLE001
            print(branch, "FAILED", exc)


if __name__ == "__main__":
    main()
