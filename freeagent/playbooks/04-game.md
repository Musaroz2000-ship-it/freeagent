# Playbook: games

## Stack
- Browser game: HTML5 Canvas + JavaScript, or Phaser (MIT, free).
  Single-file `index.html` is great for a small game and GitHub Pages.
- Desktop game: Python + pygame (free) if the user prefers Python.

## Structure
- Fixed-timestep loop with `requestAnimationFrame` and delta time.
- Separate update, render, and input. Keep state in one object.
- Support keyboard AND touch. Pause on tab blur.
- Store high scores in `localStorage` (free, no backend).

## Quality
- Cap delta time to avoid tunneling after tab switches.
- Simple, readable collision and scoring code.
- Sound via free assets (CC0) or WebAudio beeps; no paid assets.

## Verify and deploy
- Test in a browser; check on a phone-sized viewport.
- Deploy to GitHub Pages (static) for free.
