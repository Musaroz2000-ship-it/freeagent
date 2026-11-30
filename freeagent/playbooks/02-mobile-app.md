# Playbook: mobile apps

## Stack
- Use Expo (React Native) — free, cross-platform iOS + Android, no Mac needed
  for development with Expo Go on a phone.
- `npx create-expo-app@latest my-app --template blank-typescript`
- Prefer Expo SDK packages over native modules so Expo Go can run it.

## Develop and test for free
- `npx expo start` and scan the QR code with the Expo Go app.
- Web preview: press `w`. Great for quick checks without a device.
- Type-check: `npx tsc --noEmit`.

## Build without paying
- Store-ready binaries normally need EAS Build, which has a limited free tier
  and may require an account. For zero cost, prefer:
  - Development/preview through Expo Go.
  - `npx expo export` for a web build hosted on a free static host.
  - Local builds with Android Studio / Xcode if available.
- State clearly if a store submission (Apple/Google developer accounts) is the
  only paid step, and never pay it automatically.

## Quality
- Handle safe areas, loading and error states, and offline gracefully.
- Keep API keys server-side; mobile bundles are public.
