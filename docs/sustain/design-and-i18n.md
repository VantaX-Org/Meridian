# Design and languages

This page is a short guide for support and for engineers who change the interface. The source of truth is [frontend/DESIGN.md](../../frontend/DESIGN.md). Read it before you change a screen.

## Design system in brief

- **Tokens.** Every colour, shadow and motion value lives in `frontend/ui/tokens.css` as a `--mx-*` variable. No other file may hold raw values. `npm run lint:tokens` enforces this.
- **Kit.** Screens use the shared component kit in `frontend/ui/kit/` (shell, tables, tabs, sheets, chips, charts, the Aletheia chat). The kit's own `README.md` lists each part. There is one kit and one interface.
- **Screens.** One folder per area in `frontend/ui/screens/`. Pages in `frontend/app/(app)/` are thin wrappers.
- **Type.** IBM Plex Sans for the interface and numbers, IBM Plex Mono for SAP identifiers only. The fonts are served from the app; no external font host.
- **Direction.** The Home board is the Flowboard: every object as a card in one of six clean-cycle columns (Pull, Export to Excel, Fix, Import, Re-score, Load). The object page shows the score with the 70 and 85 gates, the failing rules and one main action. Light is the default theme; dark follows the user's choice or the system.
- **Four states.** Every screen that loads data shows `Skeleton` while loading, `EmptyState` with a fixing action when empty, `ErrorState` with a retry when a call fails, and the content when done. A user report of "a blank screen" is therefore a defect.
- **Status words.** A status is always an icon, a word and a tone. `statusBadge()` in `frontend/lib/v2/status-vocab.ts` maps every status the api returns. A status the api adds later shows as its plain label in a neutral tone until mapped.
- **Codes show their text.** Every code in a table (rule, field, value, plant) shows its description beside it.
- **Demo mode.** `?fixture=1` answers every read from `frontend/lib/api/v2/fixtures`. Tests, help videos and end-to-end specs use it.
- **Help.** The in-app help chapters are in `frontend/docs/guide`. `npm run help:index` builds the index. Every route must map to a chapter; a test checks this.

## Languages

The interface is in English, German and Japanese.

- The catalogues are `frontend/lib/v2/i18n/en.ts`, `de.ts` and `ja.ts`.
- Every user-visible string goes through `t`, `tn` or `lc` from `frontend/lib/v2/i18n`.
- The gate is `node scripts/i18n-extract.mjs`, run in `frontend/`. In report mode it exits with code 1 on any untranslated string, missing key or gap. It must report 0, 0 and 0. Other modes: `--json`, `--keys` and `--write`.
- A literal that must not be translated (for example a SAP table name) carries an `i18n-ignore` comment.
- The extractor has its own test: `frontend/lib/v2/i18n/__tests__/extract.test.ts`.

### Adding or changing a string

1. Add the key to all three catalogues in the same change.
2. Run `node scripts/i18n-extract.mjs` and `npm run typecheck`.
3. If two pull requests add keys at the same place, resolve the conflict by keeping both sides and removing duplicate keys. The same applies to sections added to `DESIGN.md`.

### Translation quality

German and Japanese texts are maintained in the repository by vendor engineering. A customer review of the translations is to confirm.

## Checks that guard the interface

| Command (in `frontend/`) | What it checks |
|---|---|
| `npm run typecheck` | TypeScript strict |
| `npm run lint` | ESLint with zero warnings |
| `npm run lint:tokens` | No raw colours, gradients, blur, ad hoc shadows or motion values outside the tokens |
| `npm run i18n:extract` | English, German and Japanese complete |
| `npm run check:contrast` | Colour contrast |
| `npm test` | Unit and component tests (Vitest) |
| `npm run e2e` | Playwright end-to-end tests against the production build, in demo mode |

The CI workflow `aurora-e2e.yml` runs all of them; see [development-guide.md](development-guide.md#ci-workflows).
