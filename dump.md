# Sentry — website project tracking

Sentry: https://statiq-sentry.statiq.co.in/organizations/statiq/issues/?project=website
Snapshot taken: 2026-12-11 (≈100 unresolved issues)

---

## 1. Fixed in code — mark **Resolved** once deployed to production

Status: **NOT DEPLOYED** — all on branch `WEB-352`.
Do not mark these resolved in Sentry until the build is live, otherwise new
events immediately reopen them as regressions.

| Sentry issue | Error | Events / users | Fix | Where |
|---|---|---|---|---|
| WEBSITE-5F | `Cannot read properties of undefined (reading 'longitude')` | 1127 / 625 | Removed station (API returns `data: {}`) now 404s; map falls back to default location | commit `ed3b11a` — `app/ev-station-detail/page.tsx`, `app/ev-charging-station/useMap.tsx` |
| WEBSITE-R | same as 5F (older group) | 250 / 189 | same | commit `ed3b11a` |
| WEBSITE-61 | `can't access property "longitude", e is undefined` (Firefox) | 23 / 14 | same | commit `ed3b11a` |
| WEBSITE-C | `ChunkLoadError: Failed to load chunk …` | 378 / 332 | Reload once on stale-deploy chunk error, skip reporting | `app/utilities/chunkReload.ts`, `app/error.tsx`, `app/global-error.tsx` (uncommitted) |
| WEBSITE-5Z | `Should not already be working.` | 18 / 18 | Bot user agents dropped in `beforeSend` (all events were Storebot/crawlers) | `instrumentation-client.ts` (uncommitted) |
| WEBSITE-11 | `Should not already be working.` (older group) | 3 / 3 | same | `instrumentation-client.ts` |
| WEBSITE-5Y | `Maximum update depth exceeded` | 12 / 11 | same (Storebot only) | `instrumentation-client.ts` |
| WEBSITE-7S | `React expected a <body> element …` | 1 / 1 | same (SEBot) | `instrumentation-client.ts` |
| WEBSITE-G | `UnknownError: Database deleted by request of the user` | 25 / 25 | Ignored — iOS storage eviction, third-party SDK, site never uses IndexedDB | `instrumentation-client.ts` |

Supporting change (no issue to resolve): `widenClientFileUpload: true` in
`next.config.ts` so every client chunk's source map is uploaded and stack
traces stop showing minified frames (`lp`, `lf` in `0p_5gtu5jixdk.js`).

### After deploy — checklist
- [ ] Mark every issue in the table above **Resolved** (in next release)
- [ ] Watch WEBSITE-C for a week: should drop sharply (a few remain from tabs that fail twice in a row)
- [ ] Open a new event on any issue and confirm frames show real file names (source maps working)

---

## 2. Real bugs still to fix

Ordered by users affected. These are our code or affect real users.

| # | Sentry issue(s) | Error | Events / users | Pages | Notes / plan |
|---|---|---|---|---|---|
| 1 | WEBSITE-H | `<unknown>` (no message) | 113 / 103 | `/` | Needs investigation — no message or stack; check replay / breadcrumbs once source maps work |
| 2 | WEBSITE-5N, 5V (+ D, M older) | `Failed to initialize WebGL.` | 98 / 54 (+64 / 39) | station detail, `/ev-charging-station`, city pages | Older Chrome/Edge or GPU disabled. `new mapboxgl.Map()` throws and takes the whole page to the error screen. Wrap map creation in try/catch and show a "map unavailable" fallback — `useMap.tsx:1366`, `useRouteJourney.ts:132` |
| 3 | WEBSITE-5X, 1H, 62, 63, 5W, 1C | `reading 'listImages'` / `'imageManager'` / `'appendChild'` / `getCanvasContainer()` | ~60 / ~20 | `/ev-charging-station`, station detail, `/route-planner` | Mapbox calls running after the map was removed (unmount / navigation race). Guard callbacks that touch the map after cleanup |
| 4 | WEBSITE-22, 23, 4Q, 4R | `reading 'M_ID'` | ~250 / ~17 | `/privacy-policy-page`, `/surat-ev-charging-station`, `/` | `M_ID` doesn't appear in our source — minified/third-party. Needs readable stack trace after source-map deploy |
| 5 | WEBSITE-6Z, 4N | `reading 'encrypted_object'` | 22 / 18 | `/shop/nectar-home-ev-charger`, station detail | Not in our source — likely an SDK response handled without a null check. Investigate with readable traces |
| 6 | WEBSITE-4J | `InvariantError: Expected RSC response, got text/plain` | 259 / 45 | `POST /page` | Last seen 2026-11-16 — may already be gone. Resolve; reopen if it returns |
| 7 | WEBSITE-5P | `Clipboard writeText: Write permission denied` | 10 / 2 | `/ev-charging-station` | Share/copy button — catch the rejected promise and show a fallback message |
| 8 | WEBSITE-74 | `reading 'replace'` | 3 / 3 | `/` | Small; look after source maps |
| 9 | WEBSITE-6D | `reading 'fields'` | 8 / 1 | `/shop/flow-portable-ev-charger` | Small; look after source maps |
| 10 | Filter bug | LinkedIn `Failed to fetch (px.ads.linkedin.com)` still arriving (69, 5J, 77, 5H, 76, 68) | — | — | `ads.linkedin.com` is already in `THIRD_PARTY_SCRIPTS` but events still get through — the `beforeSend` match needs fixing |

---

## 3. Noise — filter in `instrumentation-client.ts`, then resolve (not done yet)

| Group | Sentry issues | Why it's noise |
|---|---|---|
| Injected automation script | `tagName` of null: 5K, 35, 1Q, 1N, 5M, 6J, 6K, 6H, 5C, 4T, 5D, 5E | Breadcrumbs show a `[jshost]` scraper/sandbox hooking `addEventListener` (`addEL_hook`) — not our code |
| IndexedDB (third-party SDKs) | Q, 8, N, E, 1K, 5Q | Site never uses IndexedDB |
| Ad scripts | DoubleClick: 72, 5G, 7C, 75, 6X · LinkedIn (see bug #10) · 5A (collent.detik.com) | Blocked or failed third-party requests |
| postMessage clone errors | 7G, 7F, 7M, 7H, 7J, 7K, 7E | Third-party iframe on `/ev-charging-station-franchise` |
| Browser extensions / in-app webviews | 2X (MetaMask), 6B (`window.ethereum`), 24 (`runtime.sendMessage`), 6Y, 6W, 60 (app bridges), 29, 59 | Not our code |
| Non-Error promise rejections | 9, J, Y, Z | Already ignored — stopped after 2026-11-20 |

## 4. Archive / resolve as-is

| Group | Sentry issues |
|---|---|
| Transient network drops | 13, 16, 6C, F, 6N, 6S, W, 1R, 6A, B, 7R, 64, 73 |
| Stale — not seen since before 2026-11-26 | 18 (UBO size, 3 users), 4X, 4D, 4Z, 1D, V, X, 5R, 5S |
