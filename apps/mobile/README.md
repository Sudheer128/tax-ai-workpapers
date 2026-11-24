# Tax Workpapers: mobile app (Expo, iOS + Android)

Expo SDK 54 · React Native 0.81 · expo-router 6 · TypeScript (strict). All versions are pinned exactly in `package.json`.
Every screen calls the real `/v1` API through the shared client in `packages/shared-ts` (see "API client" below). There is no
mock data.

## Run

```bash
cd apps/mobile
npm install
cp .env.example .env          # set EXPO_PUBLIC_API_URL
npx expo start                # press a (Android), i (iOS) or w (web smoke)
```

**API URL** comes from `EXPO_PUBLIC_API_URL` (default `http://localhost:8000`), which Expo inlines at build time:
- iOS simulator: `http://localhost:8000`
- Android emulator: `http://10.0.2.2:8000`
- Physical phone: `http://<your-LAN-IP>:8000`. Start the API with `--host 0.0.0.0`.

Checks:
```bash
npm run typecheck             # tsc --noEmit
npm test                      # pure-logic unit tests (money, dates, AI-09 quality heuristic, theme, API errors, 401 retry)
npm run doctor                # expo-doctor
npm run export:web            # web smoke build (writes dist/, which is gitignored)
API_URL=http://localhost:8000 npm run smoke   # live test of the client against a running API (creates a synthetic firm)
```

### Expo Go vs dev build
Most of the app runs in **Expo Go**. Share-sheet intake (`expo-share-intent`) needs native code, so in Expo Go and on web it is
disabled automatically. To test it, use a dev build:
```bash
npx expo prebuild --clean && npx expo run:android      # or run:ios (macOS + Xcode)
# or in the cloud: eas build --profile development --platform android
```
If `prebuild` fails with `withIosXcodeprojBaseMod: Cannot read properties of null (reading 'path')`, apply the `xcode` patch
described in the expo-share-intent README (patch-package postinstall).

## Features (tracker IDs)
| Area | Screens | IDs |
|---|---|---|
| Sign-in | `login`, `mfa` (TOTP verify, or enrol via setup/enable when the firm requires it), `unlock` (biometric) | F-051 |
| Remote logout | Any 401 that is not `mfa required` clears the token and returns to login with a notice | F-051 |
| Demo | `demo`: 3 steps, POST /demo/start → run-sample → download xlsx / open engagement | F-001, F-004 |
| Engagements | list (search, status) → detail (status, completeness, documents, role-based actions) | F-002, F-025 |
| Client | Requests tab (`/portal/requests`), checklist (missing/received/waived; waive needs a reason) | F-006, F-007 |
| Scan | multi-page camera capture, system crop, rotate, retake; on-device quality check with the reason shown; combine into one PDF; files from Files app | AI-09, F-003 |
| Upload | one request per file with a progress bar; failed files retry on their own, uploaded files are kept; `source="mobile"` | F-003, F-005 |
| Share intake | files shared from WhatsApp/email → choose engagement explicitly → upload with `source="share"` | F-008 |
| Exceptions | filter list, detail with both sides, candidates, AI explanation, resolve (disposition) / waive with a mandatory reason, reopen | F-024, F-032 |
| Evidence | page image with the bbox highlight and zoom-to-box; every amount/field value is tappable | F-011 |
| Comments | per ref (exception, workpaper, field, engagement, page) with @mentions from /firm/members | F-042 |
| Tasks | My tasks (overdue filter, overdue first) and per engagement; mark done | F-041 |
| Workpapers | submit / approve / reject (reason); maker-checker errors shown verbatim with reasons; share xlsx and PDF binder | F-039, F-023, F-027 |
| Ask | Q&A with tappable citations and explicit abstention | F-031 |
| AI coding | swipe right/left to accept/reject (buttons too), edit code, bulk accept, explicit Submit | F-035 |
| Outbox | approve AI-drafted client messages (no sending from mobile) | F-043 |
| Push | Expo push token → POST /devices; tapping a notification with `data.url` deep-links | (platform) |
| Branding | colours/logo from `/auth/me` firm.theme (validated hex / https only); firm switcher | F-056 |

All AI output (exception explanations, Ask answers, coding suggestions, AI-drafted outbox messages) carries an **AI draft**
label. Money is integer paise, formatted with the shared `formatINR` (Indian grouping, `₹1,23,456.78`, integer maths only).
The document language is detected on the server (`Document.language`); the API has no upload-time language hint, so the app
does not send one.

## AI-09 on-device quality heuristic (`src/lib/qualityCore.ts`)
The image is downscaled to 320 px wide and decoded in JS (jpeg-js). Then:
- **Resolution**: the short edge must be at least 900 px.
- **Blur**: variance of the 4-neighbour Laplacian on luma must be at least 150. Not judged on dark or blank pages.
- **Darkness**: mean luma must be at least 60. Washed out means mean luma above 235 with low spread.
- **Low contrast**: luma std-dev must be at least 18.

The thresholds are calibrated on synthetic pages and should be re-tuned on the AI-09 eval set. Users can still upload after a
warning, and the server runs its own quality stage.

## Security
- The bearer token lives only in expo-secure-store (Keychain / Keystore, `WHEN_UNLOCKED_THIS_DEVICE_ONLY`). There are no cookies (`credentials: "omit"`).
- Optional biometric unlock at start and after 60 s in the background.
- Documents are never cached on disk:
  - Evidence page images are fetched with the token and kept in memory as data URIs.
  - Captures, combined PDFs and exports are written only to `cache/taxai-tmp` (or the picker/manipulator caches) and deleted right after upload or share.
  - Android keeps a shared file for 60 s so the target app can read it.
  - `purgeTemp()` runs at startup and logout.
- Sensitive screens (`useSensitiveScreen`) block screenshots and recording (Android FLAG_SECURE).
- iOS blurs the app-switcher snapshot, and a branded cover hides the UI whenever the app is inactive.
- `android.allowBackup=false`. Microphone and storage permissions are blocked.

## EAS builds and store accounts
1. Accounts needed: an **Apple Developer Program** membership ($99/yr) for TestFlight and the App Store, and a **Google Play Console** account ($25 one-off). An Expo account is also needed for EAS.
2. Run `npm i -g eas-cli`, then `eas login`, then `eas init`. This writes `extra.eas.projectId` into app.json, and push tokens need it.
3. Set `EXPO_PUBLIC_API_URL` per profile in `eas.json`. The preview and production URLs there are placeholders.
4. Change `ios.bundleIdentifier` / `android.package` (placeholder `com.taxai.workpapers`) to the final IDs.
5. Build with `eas build --profile preview --platform all`, then submit with `eas submit -p ios|android`.
6. Push: for iOS, let EAS manage the APNs key. For Android, upload the FCM v1 service-account JSON (`eas credentials`).
7. expo-share-intent adds an iOS share-extension target. Keep `eas.json` and the `projectId` committed so EAS does not add a duplicate `appExtensions` entry.

## API client (packages/shared-ts)
The app does not define its own API shapes. It depends on `"@taxai/shared-ts": "file:../../packages/shared-ts"` (the same
way `apps/web` does), which provides:
- `models.ts`: request types generated from `docs/openapi.json`, response types verified against the live API;
- `client.ts`: `createApiClient({ baseUrl, auth: "bearer", getToken, onError })`, `ApiError` (`status`, `detail`, `reasons`,
  `needsMfa`), and XHR multipart uploads with progress that accept React Native `{uri, name, type}` files;
- `money.ts`: `formatINR` and friends.

Mobile-specific code is a thin layer on top:
- `src/api/types.ts` only re-exports the shared types. Fix shapes in `packages/shared-ts/src/models.ts`, not here.
- `src/api/client.ts` (`createMobileApi`) wraps `createApiClient` with bearer auth. The token comes from expo-secure-store
  (`tokenStore` in `src/lib/secure.ts`), and `onError` does the global 401 handling: `needsMfa` goes to the MFA screen,
  any other 401 signs out. It also adds `authHeaders()` for native downloads.
- `src/api/retryFetch.ts` retries an authenticated 401 once after 400 ms. The API commits in a FastAPI yield dependency,
  so a call fired right after login or MFA verify can briefly see the old session.
- `src/api/upload.ts` + `src/components/UploadQueue.tsx`: one request per file (`files`, `source=mobile|share`),
  progress, and retry of failed files without re-sending the ones already uploaded.

**Metro resolution** (`metro.config.js`): npm links `node_modules/@taxai/shared-ts` to `packages/shared-ts`, which is
outside the app folder. Metro only transpiles files inside its watch folders, so the config:
- adds `packages/shared-ts` to `watchFolders`;
- sets `resolver.nodeModulesPaths` to `apps/mobile/node_modules` only;
- sets `disableHierarchicalLookup`, so a stray `packages/*/node_modules` can never supply a second React;
- enables symlinks.

The package ships TypeScript sources (`main: src/index.ts`), and Metro/Babel transpile them like app code. `tsc` checks them as
part of `npm run typecheck`. Node's type stripping cannot follow the package index's extensionless re-exports, so the Node
tests import shared modules by file, e.g. `@taxai/shared-ts/src/money.ts`.

After changing `packages/shared-ts`, restart Metro with `npx expo start -c`.
