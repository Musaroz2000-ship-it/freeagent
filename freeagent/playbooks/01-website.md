# Playbook: websites

## Choose the lightest stack that fits
- Static site (landing page, docs, portfolio): plain HTML + CSS + a little JS.
  One `index.html` is easiest to host and review.
- Interactive app: Vite + React (or Svelte). `npm create vite@latest`.
- Never add a paid backend. Use free static hosting and, if data is needed,
  free tiers such as Cloudflare Workers/KV or GitHub-backed JSON.

## Build for quality
- Mobile-first, responsive layout. Use CSS variables and system fonts.
- Accessible: semantic landmarks, alt text, labels, keyboard focus, contrast.
- No secrets or API keys in client code.

## Verify locally
- Static: `python3 -m http.server 8000` or `npx serve`.
- Vite: `npm run dev`, then `npm run build` and confirm the build passes.

## Deploy for free
- GitHub Pages: push to a repo and add `.github/workflows/pages.yml`, or
  enable Pages in repo settings. Best for static sites.
- Cloudflare Pages / Netlify / Vercel Hobby: connect the repo, zero cost.
- Never enable a paid plan or add billing details.
