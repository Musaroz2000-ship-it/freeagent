# Mobile app starter (Expo / React Native)

Free development path: run on your phone with the free Expo Go app.

## Fastest start (recommended)
```bash
npx create-expo-app@latest my-app --template blank-typescript
cd my-app
# replace App.tsx with the one from this template
npx expo start
```
Scan the QR code with Expo Go (iOS/Android). Press `w` for a web preview.

## Using this folder directly
The `package.json` here is a reference. Align versions with your SDK:
```bash
npm install
npx expo install --fix
npx expo start
```

## Zero-cost notes
- Development and previews via Expo Go are free.
- Store binaries normally need EAS Build (limited free tier, may need an
  account) or local Android Studio / Xcode builds. Never pay automatically.
- `npx expo export` produces a web build you can host on a free static host.

## Quality
Type-check with `npx tsc --noEmit`.
