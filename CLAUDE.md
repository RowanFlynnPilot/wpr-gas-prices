# CLAUDE.md — WPR Wisconsin Gas Prices Widget

Guidance for Claude Code when working in this repo.

## What this is

A zero-maintenance gas price widget for **Wausau Pilot & Review (WPR)**. A Python
scraper runs on a GitHub Actions cron, writes static JSON to `docs/`, GitHub Pages
serves it, and a WordPress page embeds the widget via `<iframe>`. No servers.

> **Note:** `README.md` is the plain-language operator guide and is current. This
> file is the engineering source of truth; when they disagree, the code wins.

## Where the update actually runs (read this first)

**CI is the primary runner again; local is standby.** This flipped twice. GasBuddy's
Cloudflare used to hard-403 the GitHub Actions IP, which is why the local runner
exists — but CI has scraped all 22 cities on every run since mid-August 2026, and
running both meant four full scrapes a day across two IPs. On 2026-09-17 GasBuddy
rate-limited the residential IP for exactly that reason (HTTP 429, `Retry-After: 441`,
4/22 cities). The local runner now **checks first and exits when the published data is
already fresh** (`$FreshHours = 10`, plus every metro non-stale):

| | Primary (GitHub Actions) | Standby (local) |
|---|---|---|
| What | `.github/workflows/update-gas-prices.yml` | `scripts/update-gas-prices.ps1` |
| When | 15:00 + 03:00 **UTC** (drifts hours — see below) | 7am + 7pm **Central** (Task Scheduler `WPRGasPrices-Update`) |
| Does | Full scrape: GasBuddy stations/metros, EIA, digest PNG — but **skips GasBuddy** (`SKIP_GASBUDDY=1`) when the published data is <2h old and complete | The same, but **only if** CI's data is >10h old or has stale metros |

Nothing needs switching if CI starts failing: `scraped_at` stops advancing (or cities
come back stale), the freshness gate opens, and the local run takes over by itself.

The two schedules are nominally ~2h clear of each other in either DST season, **but
that separation cannot be relied on**: GitHub's cron drifts by hours under load
(observed 6–12h in Aug 2026, when a drifted CI push collided with the local 7pm run,
left a rebase half-done, and silently killed every local run for two days). Both
runners therefore treat push races as normal events rather than anomalies:

- The **local script** aborts any leftover rebase at startup, pulls with `-X ours`
  (a stale unpushed data commit loses to origin), and retries a rejected push with
  `-X theirs` (the just-scraped commit wins). Only generated data files ever
  conflict — CI never edits source.
- **CI** retries a rejected push with `-X ours` (the local runner's data is fresher
  and richer, so origin wins).

The local script refuses to run off `main` (it publishes), warns when `EIA_API_KEY`
is unset, and reports the run's health from `docs/scrape_status.json`. A fatal exit
**or any run short of healthy** (degraded, GasBuddy unreachable, a stale source) files a
**"Local gas-price runner failing"** GitHub issue (best-effort, via `gh`),
auto-closed by the next healthy run — Task Scheduler swallows console output, so
this is the only way local failures surface. A degraded local run used to exit 0 in
silence, which is how 2026-09-17 went unnoticed until someone saw the window.

> **Keep `update-gas-prices.ps1` pure ASCII.** PowerShell 5.1 reads BOM-less scripts
> as ANSI, where a UTF-8 em-dash (`E2 80 94`) decodes to a smart quote and silently
> terminates a string mid-line. This bit us once already.

## Architecture (standard WPR widget pattern)

```
Python scraper  ──▶  GitHub Actions cron  ──▶  static JSON in /docs
                                                      │
                                              GitHub Pages (public URL)
                                                      │
                                          React/static widget (docs/index.html)
                                                      │
                                            WordPress <iframe> embed on wausaupilotandreview.com
```

## Data sources

1. **GasBuddy GraphQL** (`/graphql`) — per-city station prices and names. Uses
   `curl_cffi` browser impersonation to clear Cloudflare; **no proxy**.
   - Requires a CSRF token scraped from the homepage (`window.gbcsrf = "..."`).
     `establish_session()` retries up to 6× with backoff, rotating both the
     **impersonation profile** (`IMPERSONATE_PROFILES`) and the **entry URL**
     (`GASBUDDY_ENTRY_URLS`) with a fresh session each attempt — Cloudflare scores
     TLS fingerprints and routes independently. The session that clears the wall is
     reused for the GraphQL calls.
   - **Rotation cannot beat a pure IP-reputation block.** Cloudflare hard-403s the
     Actions datacenter IP for stretches at a time (it did so on every run from
     2026-07-28 to 08-01). When that happens the scrape aborts → GasBuddy data is
     carried forward, EIA still refreshes, and the run alerts.
   - Query: `LocationBySearchTerm` → `stations.results[]` (name, address, prices).
2. **WPR's own history** (`docs/gas_prices_history.json`) — every day/week/month
   comparison: the hero and per-metro deltas, the Statewide bars, the blurb's
   trend and the story nudge. Same source and sampling method as the figure it is
   compared with.
   - **AAA is retired (2026-12-11).** It used to supply the statewide trend and a
     neighboring-states strip. Its site went behind a Cloudflare browser challenge
     on 2026-12-04; the scraper no longer fetches it and no code reads `aaa` or
     `neighbors` (older `gas_prices.json` files carried those blocks —
     `refresh_summary()` drops them). Don't bring it back by defeating the challenge.
3. **EIA API** (`api.eia.gov/v2`) — weekly Midwest (PADD 2, `duoarea=R20`) trend
   series for the chart; `eia_context.json` holds the Midwest's latest week and
   same-week-last-year per fuel (the **year-ago** comparison), the U.S. average per
   fuel (`duoarea=NUS`) and WTI crude (`RWTC`). Requires `EIA_API_KEY`; **skipped silently if unset**.
4. **EIA heating fuels** (same key) — `fetch_eia_heating()` → `docs/eia_heating.json`
   for the **Home Heating** tab. `HEATING_SERIES`: Wisconsin residential **propane**
   (`petroleum/pri/wfr`, `EPLLPA`/`PRS`) and **heating oil** (`EPD2F`/`PRS`) from the
   State Heating Oil and Propane Program — a weekly dealer survey that runs
   **October–March only** — plus monthly residential **natural gas**
   (`natural-gas/pri/sum`, `PRS`, $/Mcf, ~3-month lag). Statewide only; there is no
   per-city or per-dealer equivalent of GasBuddy for these fuels, and the tab says so.
   Each series is independent (a failed one is absent, not fatal).

> **Source split:** GasBuddy = every Wisconsin price (stations, metros, the hero
> average, and through our history its trend); EIA = the Midwest and U.S.
> benchmarks, including the year-ago change. EIA figures are always labelled as the
> region's or the nation's, never as Wisconsin's.

## File map

| Path | Purpose | Edit? |
|------|---------|-------|
| `scrape_gas_prices.py` | The scraper — all logic lives here | Yes |
| `requirements.txt` | `requests`, `curl_cffi` (pinned) | Rarely |
| `requirements-dev.txt` | Adds `pytest` for the test suite | Rarely |
| `tests/test_scrape.py` | Unit tests for the pure (no-network) scraper logic | Yes — when changing logic |
| `.github/workflows/update-gas-prices.yml` | **Primary** twice-daily run (cron 15:00 + 03:00 UTC); the alert/nudge/verify logic lives in `scripts/*.sh` | To change timing |
| `scripts/alert.sh` | Decides whether the run needs a human and keeps one "Gas scraper needs attention" issue | Yes — with `tests/workflow-scripts.test.sh` |
| `scripts/nudge.sh` | The story nudge (one "Fuel Watch" issue, updated on a 5¢+ change of figure) | Yes — with `tests/workflow-scripts.test.sh` |
| `scripts/verify-live.sh` | After a push, polls the live JSON until Pages serves the committed `scraped_at`; sets `PUBLISH_FAILED` for alert.sh | Rarely |
| `tests/workflow-scripts.test.sh` | Every branch of alert.sh + nudge.sh against a stub `gh` — **refuses to run unless the stub is the gh on PATH** | Yes — when changing those scripts |
| `.github/workflows/tests.yml` | CI: runs pytest on push/PR | Rarely |
| `docs/index.html` | The widget UI, full 720px layout (reads the JSON) | Yes — design/colors |
| `docs/index-compact.html` | Compact 360px widget variant for narrow embeds (same JSON) | Yes — keep in sync with index.html |
| `docs/widget-logic.js` | Pure logic shared by both widgets (deltas, history ordering, station extremes, sorting, escaping, trend story, map bins) | Yes — with its tests; bump `?v=` in **all four** pages (index, compact, digest, social; now 30) |
| `docs/wi-outline.js` | Wisconsin outline path + projection constants for the Metro tab map | **Never by hand** — `scripts/build-wi-outline.py` generates it |
| `scripts/build-wi-outline.py` | One-off: Natural Earth 1:10m states (lakes clipped) → projected, simplified `docs/wi-outline.js` | Rarely |
| `tests/widget-logic.test.mjs` | Node tests for that file — evaluates the exact script the browser loads | Yes — when changing widget logic |
| `tests/data-contract.test.mjs` | The **data contract**: real `docs/*.json` must satisfy what the widgets read; gates the update workflow's commit | Yes — when the JSON schema changes |
| `docs/embed.js` | Host-side iframe autosize; unusable on WPR until Cloudflare allows `<script src>` in post saves | Rarely |
| `docs/digest.html` | Newsletter digest **card** (reads the JSON) — rendered to a PNG for email | Yes — design |
| `docs/social.html` | 1080×1080 social **card** (reads the JSON + `widget-logic.js`) — rendered to `docs/social.png` | Yes — design |
| `scripts/render-digest.mjs` | Playwright: screenshots a card page → PNG (`digest.html` → `digest.png` at 2×; `social.html` → `social.png` at 1080×1080, 1×; Central TZ) | Rarely |
| `scripts/update-gas-prices.ps1` | **Standby** local runner (Task Scheduler); scrapes only when CI's data is stale | Yes |
| `package.json` / `package-lock.json` | Node deps for the digest renderer (Playwright only) | Rarely |
| `docs/digest.png` | Baked newsletter image (twice-daily) at a stable Pages URL | **Never by hand** — CI owns it |
| `docs/digest-short.png` / `docs/digest.txt` | Short newsletter card / the card's facts as text (alt text, image-blocked email) | **Never by hand** — the runners own them |
| `docs/social.png` | Baked 1080×1080 social card (twice-daily) at a stable Pages URL | **Never by hand** — the runners own it |
| `docs/annotations.json` | Newsroom notes for the trend chart | **The newsroom**, by hand — format checked by `tests/annotations.test.mjs` |
| `docs/wpr-logo.jpg` | WPR logo asset used by the digest card | Rarely |
| `docs/gas_prices.json` | Main output | **Never by hand** — scraper owns it |
| `docs/gas_prices_history.json` | Daily history, capped at 400 days | **Never by hand** |
| `docs/station_history.json` | Each city's cheapest stations by day (regular), capped at 200 days; feeds the station track record | **Never by hand** |
| `docs/road-miles.js` | Road miles between every pair of tracked cities, for the trip-cost line | **Never by hand** — `scripts/build-road-miles.py` generates it |
| `scripts/build-road-miles.py` | One-off: OSRM (OpenStreetMap) distance table between the city centers → `docs/road-miles.js`; re-run when a city is added | Rarely |
| `docs/eia_weekly.json` | EIA weekly Midwest series (trends chart) | **Never by hand** |
| `docs/eia_context.json` | EIA Midwest (with year-ago) and U.S. averages for all four fuels + WTI crude | **Never by hand** |
| `docs/eia_heating.json` | EIA Wisconsin propane / heating oil (weekly, Oct–Mar) + natural gas (monthly) for the Home Heating tab | **Never by hand** |
| `docs/scrape_status.json` | Per-run heartbeat (gitignored) — read in-job for failure alerting | **Never** — scraper owns it |

## Key constants (top of `scrape_gas_prices.py`)

- `LOCAL_ONLY_CITIES` — Weston, Tomahawk, Medford, Minocqua, Shawano, Waupaca
  (added 2026-12-11). Listed, mapped and given their own history, but **left out
  of the statewide average**: it is a station-weighted pool of the cities scraped,
  and six northern towns would have lifted it about 3 cents overnight, a jump that
  never happened at the pump. Statewide low/high do include them. Must match
  `L.LOCAL_ONLY` in widget-logic.js (a pytest checks); the Metro tab says the
  average covers the 22 larger cities. New small towns go here too. Candidates
  were probed first: a town is worth adding only when most of its 20 nearest
  stations are its own (Abbotsford returned mostly Medford's and was dropped;
  Weston's list is about half Wausau and Rothschild).
- `CITIES` — 28 Wisconsin cities scraped (central/northern WI listed first for WPR's
  readership; the rest are the other major metros).
- `PRIORITY_METROS` — `["Wausau", "Eau Claire", "Green Bay", "Appleton", "Madison", "Milwaukee"]`
  (ordering shown first in the widget).
- `FUEL_MAP` — GasBuddy `fuelProduct` → internal keys: `regular`, `mid_grade`,
  `premium`, `diesel`.

## Output schema (`docs/gas_prices.json`)

```json
{
  "source": "GasBuddy",
  "source_url": "...",
  "state": "Wisconsin",
  "price_date": "mm/dd/yy",
  "scraped_at": "<ISO 8601 UTC>",
  "statewide": {
    "current_avg": { "regular": 0.0, "mid_grade": 0.0, "premium": 0.0, "diesel": 0.0 },
    "low": { ... }, "high": { ... }
    // No time comparisons here — those come from gas_prices_history.json.
  },
  "metros": {
    "Wausau": {
      "current_avg": { ... }, "low": { ... }, "high": { ... },
      "station_count": { "regular": 12, ... },
      "stations": [                              // up to 8 cheapest by regular (for the Metro tab)
        { "name": "Costco", "address": "423 N 17th Ave, Wausau",
          "prices": { "regular": 3.59, "diesel": 4.49 },
          "posted": { "regular": "2026-12-12T17:38:58Z" },   // when each price was reported; optional
          "record": { "low_days": 26, "days": 30 } }         // lowest regular price on 26 of 30 recorded days; optional
      ],
      "stale": true, "stale_from": "mm/dd/yy"   // only present if preserved from a prior run
    }
  },
  "priority_metros": [ ... ],
  "summary": {                                 // auto-generated newsroom blurb
    "as_of": "June 4, 2026",
    "headline": "Wisconsin gas averages $3.92/gal",
    "blurb": "As of June 4, 2026, regular unleaded in Wisconsin averages $3.92 ..."
  }
}
```

## Behaviors worth knowing before editing

- **Rate limiting is deliberate.** GasBuddy throttles to ~7 requests/min. The
  scraper runs cities in **batches of 7**: 60s wait before batch 1, 90s between
  batches, 5s between cities. Don't "optimize" these delays away — they're what make
  a run succeed. (28 cities ⇒ 4 full batches, ~8–10 min per run; a 29th city adds
  a fifth batch and 90 seconds.)
- **A 429 is obeyed, not fought.** GasBuddy's Cloudflare sends `Retry-After`
  (observed 441s). `retry_after_seconds()` prefers that header over the old fixed
  8/16/24s backoff, which retried *inside* the ban window every time — each retry
  failed and re-triggered the rolling window, turning a transient limit into a
  22-minute run that got 4/22 cities (2026-09-17). Waits longer than
  `RATE_LIMIT_MAX_WAIT` (120s) raise `RateLimited` instead, and `scrape_gasbuddy()`
  then **stops the whole run** — the limit is per-IP, so the remaining cities would
  only feed the window. Cities already scraped are kept, the rest are carried
  forward, and `run_health["rate_limited"]` says why.
- **City prices are in-town (PRICE_METHOD 2, from 2026-11-21).** Each search passes
  the city center from `CITY_CENTERS` (must match `CITY_COORDS` in widget-logic.js —
  a pytest checks), so GasBuddy returns the 20 stations **nearest** the center.
  Without lat/lng it returned the 20 *cheapest* in a 30+ mile area: none of the
  eight "cheapest in Wausau" stations was in Wausau, and 74 of 172 listed stations
  sat outside their city. `gas_prices.json["method"]` and every history day's
  `"method"` record how prices were sampled (missing = 1). **Nothing compares
  readings across methods**: `L.previousReading()`, `L.fillUp()`, the metro-row
  sparklines, `history_extreme_note()` and `quarantine_implausible()` are
  method-aware, and the statewide/trend stories use `sameMethod()` series (from
  `L.methodSince()`), while charts draw the full line with an "in-town prices from
  here" marker. For 14 days after a change (`methodIsNew()`) the Statewide and
  Trends tabs state the level and explain the change instead of trend claims.
  Bump `PRICE_METHOD` if sampling ever changes again.
- **Nothing a reader sees depends on AAA (from 2026-12-11).** AAA put its site
  behind a Cloudflare browser challenge on 2026-12-04 (`cf-mitigated: challenge`;
  every `curl_cffi` profile gets the same 403 as plain `requests` — do not try to
  beat it), and for six days the Statewide bars, the neighbors line, the blurb and
  the digest went on quoting its frozen table as current. Now:
  - Day/week/month changes come from WPR's own same-method history —
    `L.changeLadder()` in the widgets and digest, `history_reading()` behind
    `build_summary()` and `detect_notable_move()` in the scraper.
  - The **year-ago** change is EIA's weekly Midwest average against the same week
    last year: `weekly_benchmark()` → `eia_context.json["midwest"][fuel]`
    (`price`, `as_of`, `year_ago`, `year_ago_as_of`; within ±10 days of 52 weeks
    back), read by `L.midwestYear()`. It is the region's figure, so every use is
    labelled "Midwest" (ladder row, calculator tile, blurb, digest). WPR's own
    year-ago needs a year of in-town readings (late November 2027).
  - The neighboring-states strip is now **"Wisconsin and the region"**:
    `L.regionCompare()` sets WPR's statewide average beside
    `eia_context.json["midwest"]` and `["national"]` (all four fuels, one EIA
    request), EIA dots hollow and footnoted as a weekly survey. Gaps are computed
    from the displayed cents.
  - EIA figures more than 14 days older than `price_date` (`L.EIA_KEEP_DAYS`) are
    not shown; `source_problems()` alerts on that, and on a missing year-ago.
  - The AAA fetch, parser, `aaa`/`neighbors` blocks, `aaa_updated`/`aaa_only`
    status fields and the AAA fill-in rows were all removed on 2026-12-11. A
    period WPR's history can't reach yet simply has no row.
- **Alerts say a thing once.** alert.sh stamps each issue/comment with a hidden
  `<!-- state: kind|problems-without-digits -->` marker and comments on an open
  issue only when that state changes (#72 got a "still unhealthy" comment per run).
  The local runner sets `$script:AlertFiled` so its end-of-run "healthy" close
  cannot close the alert the same run just filed (#73, #74).
- **Records need depth.** `L.trendStory()` only says "highest/lowest since …" with
  60+ days of same-method readings (or a covered window), and the Trends tab's
  sharpest-week callout needs the same; three weeks after the method change the
  tab read "lowest since Nov 21", the day in-town tracking began.
- **Cheapest stations.** `extract_cheapest_stations()` keeps the 8 lowest-priced
  named stations per city (by regular) with their address + all fuel prices, stored
  under `metros[city].stations`. The Metro tab makes each city row expandable to show
  them. Excluded from `gas_prices_history.json` (only `current_avg` is recorded).
- **EIA calls retry, and a failed series keeps its previous values.** Every EIA
  request goes through `eia_get()` (45s timeout, retries after 5s and 15s), and
  each EIA writer runs `carry_forward_series()` against its previous file, so one
  series that still fails is last run's series rather than a gap. Before this, a
  single 30s timeout dropped a series, the data contract failed, and the whole run
  — fresh GasBuddy prices for all 22 cities included — was rolled back (five runs,
  2026-10-28 to 11-19, issues #64–#68). `source_problems()` still alerts when
  carried EIA data goes stale for days.
- **National + crude context.** `fetch_eia_context()` writes `docs/eia_context.json`
  (national regular avg via `duoarea=NUS`; WTI crude via the `RWTC` series). Best-effort
  and **independent per series** — if EIA renames a code, the other still lands. The
  widget shows a "U.S. avg / WTI crude" strip on the Statewide tab (WI-vs-US only for
  Regular, since the national series is regular gasoline).
- **Newsroom blurb.** `build_summary()` writes a quotable `summary` blurb into
  `gas_prices.json` each run; the Statewide tab shows it with a Copy button. Headline
  average is GasBuddy; the week/month trend is WPR's own history ("by WPR's daily
  tracking") and the year-ago sentence is the Midwest's, per EIA.
  `history_extreme_note()` appends a milestone clause ("— the highest since June 4")
  from our own history when today's figure is the most extreme reading in 30+ days;
  it stays quiet below 60 days of history or when the milestone is recent.
- **Story nudge on notable moves.** `detect_notable_move()` flags statewide regular
  moves past `NOTABLE_DAY_MOVE` (5¢ vs yesterday) or `NOTABLE_WEEK_MOVE` (10¢ vs a
  week ago), from WPR's own history, into `scrape_status.json` with a ready-to-quote sentence.
  Both runners keep one **"Fuel Watch: notable gas-price move"** issue (same title,
  so they dedup each other). Whether the thread already reports the current move is
  decided in one tested place — `scrape_gas_prices.py --nudge-check` (thread on
  stdin, move from `scrape_status.json`, answers `new` / `same` / `none`) —
  comparing **figures, not text**: `parse_nudge_text()` reads the last move sentence
  in the thread (mojibake- and "?"-tolerant), and `nudge_is_new()` says `new` only
  when the period differs or the figure has shifted by `NUDGE_MIN_CHANGE` (5¢).
  - **Open issue, `new`** → comment the current figure. The first design just
    skipped while an issue was open, so #52 (a 10¢ drop, opened Sep 1) silently
    swallowed a 33¢/gal jump two weeks later.
  - **Open issue, `same`** → stay quiet. Week-over-week figures drift a cent or two
    daily; the text-comparison design gave #53 a comment a day for a week.
  - **No open issue, and the most recent closed one is `same`** → stay quiet. A
    closed nudge means the newsroom is done with *that* move; #53 itself only
    existed because #52 was closed on 33¢ and the next day's 34¢ looked new.
  It is explicitly a story heads-up, not an error alert.
- **Home Heating tab.** Fourth tab; renders from `eia_heating.json`. Cards show the
  latest propane and heating-oil reading with week-over-week (same season only —
  October's first reading is never compared to March) and year-ago (nearest point
  within ±10 days of 52 weeks back) changes, plus a "filling the tank" cost
  (`fillCost()`: 400 gal for a 500-gal propane tank at the standard 80% fill, 275
  gal for heating oil). The chart overlays this winter on last on a
  days-since-1-October axis (`seasonPoints()`; seasons are named by start year with
  a July boundary). Off season — latest reading older than 21 days
  (`heatingSummary().inSeason`) — an amber banner says the survey resumes in
  October and the cards show last winter's final week. Natural gas is a dated
  footnote strip. All of that logic is in `widget-logic.js` with tests.
  Redesigned 2026-10-25: a headline from `L.heatingStory()` (the fuel with the
  bigger year-over-year move in percent leads, phrased for the time of season);
  each card leads with the **fill-up cost** and its year-ago change, with tank-size
  buttons from `L.HEATING_TANKS` (propane 250/500/1000 gal at an 80% fill, oil
  275/330) remembered in `localStorage` (`wpr-gas-tank-<fuel>`); prices in cents.
  The season chart is drawn at real pixel width (it was a fixed 600-wide drawing,
  ~5px text on phones), marks last winter's matching week (`L.sameWeekLastSeason()`,
  ±10 days) with a bracket and the gap, and mirrors its labels left late in the
  season. Natural gas gets a 13-month sparkline.
- **Trends tab leads with Wisconsin.** `getWIEntries()` reads the daily statewide
  series from `gas_prices_history.json`; it is the solid line, the tiles and the
  headline, and the EIA weekly Midwest series is a dashed benchmark with the gap
  shaded where Wisconsin runs above it. (The chart used to lead with the Midwest,
  and its loudest number, "−5.3%" in green, described the Midwest while Wisconsin
  sat at a six-month high.) The headline and dek come from `L.trendStory()` so the
  words can't contradict the line; it says "highest since Mar 18" rather than
  "12-month high" when our history doesn't cover the window. Falls back to
  Midwest-only if there's no Wisconsin history. The x-axis is **time-based, not
  index-based** (daily and weekly points must align). A crosshair reads both lines
  at any date (pointer, touch, or arrow keys on the focused chart).
  The gap is shaded **both ways** (warm above, cool below) and the dek adds
  `L.gapContext()` when today reverses the usual gap ("Wisconsin was below the
  Midwest on 155 of 163 days"). `L.sharpestWeek()` marks the window's biggest
  seven-day move (≥10¢) as a thick segment, labelled in place on desktop
  ("+43¢ in a week · biggest since …" via `L.lastMoveAsBig()` over the full
  history) and named in the legend on phones. The tiles add what the chart can't
  say — since-start change, sharpest week, days above the Midwest, range — rather
  than repeating the end labels. A hint under the chart says it can be read.
- **Every chart SVG is drawn at the pixel width it occupies** (`frameW()`), and
  re-rendered when the frame width changes. A fixed 680-wide drawing scaled onto a
  phone shrank its labels to ~8px; now chart text is 10–12px at every width.
  Canvases under 560px get shorter end labels.
- **Metro tab map + strip plot.** Above the city list: a Wisconsin map with a dot per
  metro colored by `L.priceBin()` against the statewide average for the active fuel
  (diverging teal / gray-within-5¢ / red), Wausau ringed with a callout, the central
  region ringed when it holds 4+ of the 6 priciest metros (`L.centralShare()`), and
  a strip plot of all metros on one price line. Dots are buttons that open that
  city's row. Labels are placed greedily with canvas-measured widths so they never
  overlap a dot or each other; a label that can't fit is dropped (the side list and
  dek still name the extremes). `L.CITY_COORDS` must cover every scraped city — the
  data contract test fails if `CITIES` gains one without coordinates.
- **Map time-lapse.** A play button and slider under the map replay the last 60
  history days (`L.mapFrames()`): each frame re-colors the dots and labelled prices
  against *that day's* statewide average. A metro missing from a day (stale cities
  aren't written to history) shows its reading from up to a week earlier, faded;
  older than that it is drawn hollow. Label positions stay from today's layout and
  the central-region ring hides on past frames (it describes today). Playback is
  ~6s, slower under `prefers-reduced-motion`, and ends on today.
- **Fill-up calculator (Metro tab, under the strip plot).** Vehicle (`L.VEHICLES`,
  typical 12/15/19/26-gal tanks) × the chosen city's average for the active fuel
  (`L.fillUp()`): today's cost, vs a week ago from the city's own history (omitted
  when there's no reading 7–10 days back), the cheapest listed station (shown only
  when it saves 50¢+), and the Midwest's year-over-year change (`L.midwestYear()`, labelled). Vehicle and city
  are remembered in `localStorage` (`wpr-gas-vehicle` / `wpr-gas-city`) behind
  try/catch; without storage it defaults to a sedan in Wausau.
- **Motion is entrance-only and opt-out.** `render()` sets `.wpr-enter` on the tab
  panel only when the tab, fuel, range or heating fuel changed (`lastView`), so a
  resize or a select never replays it. Lines with `.wpr-draw` (+ `pathLength="1"`)
  draw in, ladder bars grow from zero, end labels fade up; map dots fade from the
  previous fuel's colors (a timer, not rAF — background tabs never run rAF); the
  header price counts up from the previous reading on first load, with a timeout
  that guarantees the final figure lands. All of it is off under
  `prefers-reduced-motion` (CSS media query + `reduceMotion()`).
- **Newsroom notes on the trend chart.** `docs/annotations.json` is the one data
  file edited by people, not the scraper (`[{date: "YYYY-MM-DD", text ≤ 80 chars,
  fuels?: [...]}]`; README explains it to the newsroom). `L.notesInWindow()` keeps
  valid notes in the chart's range for the active fuel, drawn as numbered markers
  under the crosshair layer with a key below the chart. `L.validNote()` rejects bad
  formats and impossible dates; `tests/annotations.test.mjs` fails on any bad note
  so a typo surfaces on that commit's Tests run. It is deliberately **not** in the
  data contract: the update workflow runs the contract before each publish, and a
  newsroom typo must never block price updates. Never invent notes — it ships as `[]`.
- **The narrowest frames (≤360px) get a tighter header.** Smaller logo/title, a
  price block that can shrink (it had `min-width:130px` and ran off a 300px frame),
  and fuel buttons that may wrap. Both widgets first paint a loading placeholder in
  their own shape (`.wpr-skel-*`), and load `wpr-logo.jpg` rather than an inline copy.
- **Tabs follow the ARIA tabs pattern.** One tab stop (roving `tabindex`), arrow
  keys / Home / End select, `aria-controls`/`aria-labelledby` link tab and panel,
  and `render()` restores focus by element id after every redraw (the Trends tab
  redraws a second time when its data arrives). The crosshair wiring only touches
  `.wpr-tr-main` on the Trends tab: other charts reuse `.wpr-tr-svg`, and wiring
  the heating chart with a leftover `chartModel` once threw mid-`render()`, which
  silently skipped the tank buttons and the iframe height post.
- **One-city card (`?city=wausau`).** `L.matchCity()` resolves the value against the
  scraped cities (case-insensitive, `-`/`_` for spaces; anything else shows the
  normal widget) and `render()` then draws `renderCity()` instead of the tabs:
  title and header price become the city's, the headline is
  `L.statewideStory(series, fuel, name)` on the city's own same-method history,
  the dek is `L.cityStanding()` (gap to the state average, rank), then the
  30-day line (`buildStateSpark`, so `activeTab` is forced to `statewide` for its
  crosshair wiring) and up to 8 cheapest stations. The "all cities" link goes to
  `TRACKER_URL`. README embed: `clamp(900px, calc(1170px - 50vw), 1030px)`,
  measured 2026-12-10 for Wausau regular (8 stations): 984/906/877/856/856px at
  frame widths 288/343/468/600/720. Link previews of the page use `social.png`
  (`og:image`).
- **Statewide tab height (trimmed 2026-12-11).** With the holiday line showing
  (its tallest state) the tab is 921/915px at frame widths 600/720 and 949px at
  521px, against the 960px embed. The trim: the ladder's "A year ago  Midwest ·
  EIA" label sits on one line above 520px (it wrapped under a 92px column), the
  three cards have 10px padding, and the story dek's bottom margin is 6px. Phones:
  967/1090px at 343/288, inside the clamp.
- **Where prices are heading (from 2026-12-11).** `fetch_eia_context()` adds
  `eia_context.json["wholesale"]`: EIA's daily Gulf Coast spot price for gasoline
  and diesel as two averages, the last five trading days (`price`) and the five
  before (`prior`) (`spot_week_change()`; one request for both series; carried
  forward on failure). Averages since 2026-12-12: one day against one day put a
  one-day spike straight into the chip (diesel read -52 cents when the averages
  say -29). A block without `prior` (the old shape) is not shown.
  `L.wholesaleOutlook()` returns a line only when the week's move is 5 cents or
  more and the price is no more than 10 days behind `price_date`. Measured over
  five years on those averages: after such a move the Midwest pump average moved
  the same way the next week 127 times in 193 (gasoline, 66%) and 143 in 205
  (diesel, 70%) - the "about 2 times in 3" in the text (single days scored
  144/209 and 155/212, slightly better, but are not what a reader should be
  shown); re-measure before changing that wording, and never
  state a forecast amount (pass-through is only about 30 percent in a week). EIA
  has no Chicago series, so it is the Gulf Coast price and says so. Shown as a
  chip beside "Past week" on the Statewide tab (no height), in place of crude oil
  on the Trends hint line (which then wraps one line more: 963/905/867/790/752px
  at frame widths 288/343/468/600/720, inside that tab's embed clamp), and as a
  sentence on the digest and in `digest.txt`. Not on the compact widget or social card.
- **What's in a gallon (Price Trends tab, from 2026-12-11).** `L.gallonBreakdown()`
  splits today's statewide average for the active fuel into crude oil (WTI / 42),
  Wisconsin tax, federal tax and "refining, delivery and the station" (the
  remainder), in whole cents that sum to the displayed price; drawn as one stacked
  bar with a labelled key under the chart. The remainder is one part on purpose:
  EIA's wholesale prices are Gulf Coast, not Wisconsin terminals, so a
  refining-vs-retail split would be invented. Tax rates are constants
  (`L.FUEL_TAXES`: federal 18.4 gasoline / 24.4 diesel; Wisconsin 30.9 + 2.0
  inspection fee, checked 2026-12-11) - update them if a rate changes or a federal
  gas-tax holiday passes. Returns null (no block) when WTI is more than 14 days
  behind `price_date` or crude plus tax exceeds the pump price. The footnote is
  hidden at 560px and below to hold the height. Trends tab with it, worst case
  (wholesale line wrapping): 1116/1027/972/911/947/894/841px at frame widths
  288/343/468/521/561/600/720 - inside the main embed's clamp (tightest: 13px
  spare at 468 and 561), and the Trends-only embed code was raised to match.
  Pages that embedded the Trends-only code before this date need the new one.
- **Minnesota and Chicago on the region strip (from 2026-12-11).**
  `fetch_eia_context()` adds `eia_context.json["nearby"]` (`NEARBY_AREAS`:
  Minnesota `SMN`, Chicago `YORD`; regular, mid-grade and premium in one request -
  EIA has no diesel series for either, and no other neighbor: Iowa, Illinois and
  Michigan have no state series). `L.regionCompare()` appends them as `extra`
  points; the sentence in the strip's heading stays Midwest and U.S. only. The
  strip places Wisconsin and the two averages first, then the extras, in rows
  above and below the line, with a third row under 470px (phones have height to
  spare; the strip is then 14px taller) and no label when nothing is free - the
  dot keeps its tooltip. Chicago's tooltip says why it runs high (reformulated
  blend, local taxes). The digest line names them too. Statewide tab after this:
  924/952/937/984/1130px at frame widths 600/521/468/343/288, inside the clamp
  (8px spare at 521).
- **Shopping around (fill-up calculator, from 2026-12-11).**
  `L.shoppingSavings(metros, fuel, gallons)` turns each city's `low`/`high` into
  what the gap is worth on the chosen tank (cents from the displayed prices;
  cities with fewer than 5 reporting stations or carried forward as stale are
  left out), sorted widest first. The calculator shows a "Cheapest vs priciest"
  tile for the chosen city - always, because "75 cents" in Wausau is as useful as
  "$12.60" in Milwaukee - and one sentence from `L.shoppingStory()` naming up to
  three cities with a gap of 10 cents or more, or saying plainly that no city has
  one. The gap is among the stations GasBuddy returned nearest the city center
  that reported the fuel, and the calculator's note says so. The Metro tab scrolls
  inside the embed, so this needed no height change.
- **Holiday travel line.** `L.holidayLine()` returns a line only in the 14 days
  up to and including Memorial Day, July Fourth, Labor Day, Thanksgiving and
  Christmas: the countdown, a fill-up at Wisconsin's average for the active fuel,
  and the Midwest's year-over-year change (`L.midwestYear()`, labelled EIA; left
  out when EIA has no recent year-ago figure). The Statewide tab shows its short
  `parts` on one line between the change ladder and the region strip
  (`buildHolidayLine()`, tank = the calculator's vehicle); the digest shows the
  `text` sentence and adds it to `digest.txt`. Not on the compact widget or the
  social card (no room). **Height:** with the line the Statewide tab is
  921/915px at frame widths 600/720 (limit 960) and it must stay on ONE line at
  600px+ - the longest plausible wording measured 513px of 543 available. If the
  wording grows, re-measure; a wrap at 600px overflows the published embed.
- **"Save chart" exports a PNG.** The Statewide 30-day line, the one-city line and
  the Price Trends chart each carry a `↓ Save chart` button at the right end of
  the kicker row (`.wpr-tr-kickrow`, so it costs no height). `dlButton()` records
  the title, subtitle, source line and file name (`L.chartFileName()`, e.g.
  `wpr-wisconsin-regular-30-days-2026-12-11.png`) at render time; `saveChart()`
  clones the SVG, writes each element's computed style inline (an image can't see
  the page's stylesheet), drops the hover layers, wraps it with headline, source
  and "Wausau Pilot & Review · date", and rasterises through a canvas at 2x or
  1,200px wide, whichever is larger. Entrance animations are finished first
  (`getAnimations().finish()`): a save in the first second used to lose the
  end label mid-fade. Text falls back to system fonts (Georgia/Arial) because
  an SVG drawn as an image cannot load web fonts. Heights after adding it
  (2026-12-11): Statewide 932/1039 at 343/288; Trends 906/947; Wausau city card
  945/985, all inside the published embed heights.
- **Whose average: the state, Central Wisconsin or Wausau (from 2026-12-12).**
  A small picker in the header, in place of the plain "State Avg" label (it costs
  no height there), re-points the header price and its change, and on the
  Statewide tab the headline, the 30-day line, the station spread cards and the
  change ladder. `L.AREAS` defines the three; `L.areaSeries()` and `L.areaToday()`
  compute them. An area is the **plain mean of its cities' averages** (history
  holds no station counts; every city is 20 stations, so weights would be near
  equal). Central Wisconsin is `L.CENTRAL_WI`: Wausau, Mosinee, Merrill, Stevens
  Point, Wisconsin Rapids, Marshfield and Antigo - cities tracked the whole time
  and none of `LOCAL_ONLY`, so the line never jumps because a town joined. A
  member that missed a day lends its reading from up to 7 days back (same method
  only); a day still short of a member has no figure, and an area with a member
  missing the active fuel today falls back to the state (its option is disabled).
  The choice is remembered (`localStorage` `wpr-gas-area`); `?area=central|wausau|state`
  wins. The holiday line, the region strip and the newsroom blurb stay statewide.
  The one-city card keeps its plain "City Avg" label. At 360px and under the
  header drops "· Regular" to make room. Heights, Central Wisconsin (the longest
  wording), Statewide tab: 1118/996/962/950/922/922/915px at frame widths
  288/343/468/521/561/600/720 - inside the clamp (tightest: 10px spare at 521).
  The kicker must stay on one line at 521px ("7 Central Wis. cities"; the longer
  "average of 7..." wrapped and put the tab 3px over).
- **"vs. 5 Years" on Price Trends (from 2026-12-12).** A third range button
  (`trendRange === 0`, `?range=season`) swaps the Wisconsin chart for the
  Midwest's last twelve months against the same weeks of the five years before:
  a gray band for their range, a dashed line for their mean, the year's line on
  top (`L.seasonalNorm()` on `eia_weekly.json`, which already holds the series
  back to the 1990s; `L.seasonalStory()` for the headline, e.g. "Midwest regular
  gas is 21 cents above the usual for early December"). It is the **Midwest's**
  figure, labelled so everywhere: WPR's own record is far too short. Not adjusted
  for inflation, and the dek says so. The second tile reads "Pricier than N of 5"
  or "Cheaper than N of 5", whichever is the majority, so it never says "0 of 5".
  This view leaves out the "what's in a gallon" block (it is about Wisconsin's
  price today) and is shorter than the other two ranges at every width:
  1035/951/915/830/819/834/772px at 288/343/468/521/561/600/720. The range
  buttons use short labels ("6 Mo") at 360px and under so they stay on two rows;
  the other ranges' heights did not change.
- **Station history is being collected (from 2026-12-12); the track record reads it.**
  `update_station_history()` writes `docs/station_history.json` on every
  successful scrape: for each fresh city, the up-to-8 cheapest stations for
  regular that `gas_prices.json` lists, as `[station index, price]` against a
  `stations` list of `[name, address]`, with the day's `method`; capped at
  `STATION_HISTORY_DAYS` (200, about 600 KB). It exists so a later feature can
  say "cheapest in Wausau on 26 of the last 30 days" - a claim worth only as many
  days as have been kept. Regular only. Like the price history it refuses to
  overwrite a file it cannot parse (reported as a source problem), both runners
  commit it, and the data contract checks its shape.
- **City-by-day grid (Metro tab, from 2026-12-12).** Under the fill-up
  calculator: one square per city per day for the last 30 days, colored with the
  map's bins (`L.priceBin`) against THAT day's statewide average, today's price at
  the row's end. `L.heatGrid()` builds it from same-method history only; rows run
  priciest to cheapest by average gap, and a city read on fewer than four days in
  five (a town added last week) sorts after the rest and cannot lead the headline
  (`L.heatStory()`: "Mosinee has averaged 28 cents above the state over 22 days,
  Sheboygan 21 cents below"). A blank square is a day with no reading (stale
  cities are not written to history). A line under the grid reads the square
  under the pointer, a tap, or the arrow keys. Save chart kind `heat`. The Metro
  tab scrolls inside the embed, so it needed no height change (about 700px tall).
- **Diesel against regular (Price Trends, diesel only, from 2026-12-12).** With
  Diesel selected a fourth range button ("vs. Regular", `trendRange === -1`,
  `?tab=trends&range=gap`) draws EIA's weekly Midwest diesel and regular averages
  for five years with the gap shaded. `L.dieselGap()` gives the window's average
  and widest week and the widest in the whole record; `L.dieselGapStory()` writes
  the headline ("...costs $1.99 more than regular, more than twice the usual
  gap"), says "the most in EIA's weekly figures back to 1994" only when the
  window's widest week is the record, and adds Wisconsin's gap today from WPR's
  own averages. Gaps are computed from the displayed cents, so tile, bracket and
  tooltip agree. It is the Midwest's figure and labelled so. Another fuel falls
  back to 6 months. With four buttons the row wraps at every width (it was one
  row at 720px): diesel, 6 months / 5 years / gap:
  1116/1012/1005, 1041/950/973, 977/893/899, 912/830/837, 948/819/826,
  948/809/854, 893/809/834px at frame widths 288/343/468/521/561/600/720 - inside
  the main and Trends-only clamps (tightest: 468, where the live page measured
  981px the same hour, 4px spare; 12px at 561 and 600). On 360px frames and under the four use "6 Mo / 12 Mo / 5 Yrs / Gap" to
  stay on two rows.
- **The header drops the fuel name at 520px and under** (was 360px). Beside the
  area picker it wrapped to a line of its own and made the header 14px taller,
  which with diesel's longer lines put the Trends tab at 1,007px against a 985px
  limit at a 468px frame (found 2026-12-12). The "what's in a gallon" key also
  says "Refining, delivery, station" at 560px and under so it stays on one line.
- **Table and CSV behind every chart (from 2026-12-12).** `dlButton()` info may
  carry `table: () => ({ head, rows })`; it then renders a `Table` button beside
  Save chart. `showTable(kind)` opens the rows in a scrolling panel (240px, sticky
  header, focusable) directly under that chart, with `Download CSV`
  (`L.toCsv()`: RFC 4180, a UTF-8 BOM for Excel, and scraped text that starts
  with `= + - @` gets a leading apostrophe so it cannot run as a formula). Same
  file name as the PNG with `.csv`. Daily WPR tables carry a "Sampling" column
  when the rows span the method change. The panel is opened by the reader, so it
  may run past the embed's height (the frame scrolls); closed, no tab's height
  changed. `openTable` survives a re-render and is cleared when the view changes.
  At 560px and under the buttons read "Table" and "Save" so the kicker row does
  not wrap (it did at 521px: Statewide 963px against 960).
- **The Trends hint is one line at 560px and under when the wholesale sentence
  shows** (2026-12-12): the "Hover or tap" tail is dropped there. Diesel at a
  468px frame is 961px (was 981 against a 985 limit); 6 months / 5 years / gap
  for diesel now measure 1100/1012/1020, 1041/950/973, 961/906/899, 896/830/837,
  932/819/826, 948/809/854, 893/809/834px at 288/343/468/521/561/600/720.
- **Trip cost (fill-up calculator, from 2026-12-12).** A second select ("Driving
  to...") gives the fuel cost of the drive from the chosen city to another
  tracked city: `L.tripCost()` = road miles / the vehicle's typical mpg
  (`L.VEHICLES[].mpg`: 33/28/24/19) at the starting city's average, one way and
  there-and-back. It adds where to fill up only when the two cities' displayed
  averages are 5 cents or more apart and neither is carried forward as stale.
  Road miles come from `docs/road-miles.js` (`self.WprRoadMiles`, 378 pairs,
  whole miles, city center to city center), generated once by
  `scripts/build-road-miles.py` from the public OSRM router (OpenStreetMap) and
  read through `L.roadMiles()`. **Re-run that script when a city is added** - the
  data contract fails until every pair of scraped cities has a distance. Without
  the file the select is simply absent. Remembered in `localStorage`
  (`wpr-gas-trip`).
- **Station prices say when they were reported (from 2026-12-12).** The GraphQL
  query asks for `postedTime`; `extract_cheapest_stations()` keeps it per fuel as
  `stations[].posted` (`posted_time()`: UTC, to the second). The station lists
  show `L.priceAge()` under each price ("3h ago"; amber "reported 3 days ago"
  past 48 hours), measured from the reader's clock. The price column's
  line-height is 1.15 so rows keep their height: the one-city card is still
  979/915/874/885/853/853px at 288/343/468/521/600/720 (without that it was
  1025px against a 1010 limit at 288). **Cash prices were probed and do not
  exist here**: 0 of 20 Wausau stations posted one (2026-12-12), so there is no
  cash-vs-card figure and none should be invented.
- **Station track record (built 2026-12-12; first shows about 2027-01-01).**
  `station_records()` counts, per city, the days in the last 30 (same method) on
  which each station had the lowest regular price, alone or tied, in whole
  cents; `add_station_records()` writes `stations[].record = {low_days, days}`
  into `gas_prices.json` (so `update_station_history()` now runs before that file
  is written). Nothing is written with fewer than 21 recorded days, and
  `L.stationRecord()` shows the tag ("lowest 26 of 30 days", beside the name,
  regular only) only for a station that was lowest on at least half of them.
  Ties count for every station at the low price, so several stations in a city
  can carry the tag. No height change.
- **Best day of the week (built 2026-12-12; first shows about mid-February 2027).**
  `L.weekdayPattern()` compares each day's statewide average with the mean of
  the seven days centered on it (so a falling month is not mistaken for a
  weekday effect) and averages the gaps by weekday, same-method readings only.
  It returns nothing until every weekday has 12 such readings. A weekday is named
  only when its average gap shows as a cent or more AND it ran that way in two
  weeks of three; otherwise `L.weekdayStory()` says no day has been reliably
  cheaper. One sentence in the fill-up calculator, under the shopping line. Do
  not lower those thresholds to make it speak sooner.
- **Save chart also covers the metro map and the heating chart (2026-12-11).**
  `DL_TARGET` maps a button's kind to its SVG (`trends`, `spark`, `map`,
  `heating`). Those two charts keep their legends in HTML, which an exported
  image can't see, so `dlButton()` info may carry `legend: [{color, label, line?,
  dash?}]`, drawn as a key under the subtitle. The map is always saved as today:
  the time-lapse is stopped and reset first. Heating tab with the button:
  1392/1242/1150/1046/1031px at frame widths 288/343/468/600/720 (the kicker row
  wraps at 288), inside that tab's embed clamp.
- **Links open a specific view.** `applyViewFromUrl()` reads `?tab=`
  (statewide/metro/trends/heating), `fuel=`, `range=6|12` and `heat=` once at
  load; unknown values fall back silently. README gives embed codes for the
  Heating (`clamp(1150px, calc(1980px - 153vw), 1500px)`) and Trends
  (`clamp(960px, calc(1410px - 85vw), 1150px)`, re-measured 2026-12-11) tabs, measured 2026-10-25:
  Heating 1424/1301/1155/1075/1035px and Trends 1055/985/867/790/790px at frame
  widths 288/343/468/600/720 (frame ≈ viewport − 32px on phones).
- **Muted text passes 4.5:1.** `--ink-faint` is `#6a6a6a` (was `#999`, 2.7:1) in
  both widgets, and numbers use tabular lining figures so columns line up.
- **Every figure shows cents, in both widgets.** Prices use `fmtCents()` (the header's
  `fmtHero()` too) and day-over-day changes use `L.delta(..., { cents: true })`
  ("▲ 4¢"; a move that rounds to 0¢ is flat).
- **Statewide tab = headline, 30-day line, spread, change ladder.** The headline
  and dek come from `L.statewideStory()` on WPR's daily statewide series (the same
  source as the header): the week's move if it is 5¢+, else the month's, else
  "holding steady", plus "the highest since …" from our history. Below: today's
  cheapest/average/priciest station with the city compare, then the
  yesterday/week/month/year changes as bars titled "Change in the statewide
  average since…" (`L.changeLadder()`; the year row is tagged "Midwest · EIA"),
  `buildBorderStrip()` — Wisconsin beside the EIA Midwest and U.S. averages on one
  price line, EIA dots hollow and footnoted
  — and the newsroom blurb in a closed-by-default `<details>`. Today's
  price appears only in the header and the chart's end label; the middle card shows
  the station price spread until a city is picked (inline "Compare" picker on the
  range bar). WTI crude moved to the Price Trends hint line. The 30-day chart
  (`buildStateSpark()` + `wireStateSpark()`) has a round-number price scale, a
  tick each week counted back from today, the headline's period shaded (the last
  week) or marked (a month back) and labelled — unlabelled on phones, where the
  "Past week" chip carries the figure — and a crosshair reading each day's price
  and change from the day before. Default height (re-measured 2026-10-26 after
  the chart grew to 116px: 944/950px at frame widths 720/600, 956px at 343) fits the published `clamp(960px, calc(1640px - 131vw),
  1300px)`; keep it under 960px at 600px+ or the embed code has to change.
- **Statewide average is station-count weighted.** `compute_statewide()` weights
  each city's average by how many stations it reported, so the figure equals the
  pooled mean of all stations (market-weighted) rather than an equal-per-city mean.
  `low`/`high` remain the absolute min/max across cities. Both `scrape_gasbuddy()`
  and `recalculate_statewide()` go through this one helper.
- **Stale-city preservation.** If a city fails this run, `merge_with_previous()`
  carries forward the previous value, tags it `stale` + `stale_from`, and
  `recalculate_statewide()` recomputes averages. Stale entries are excluded from
  `gas_prices_history.json`.
- **Fail-soft on GasBuddy; EIA still lands.** If the GasBuddy scrape throws (or
  returns no cities, or is skipped), `refresh_summary()` rewrites `gas_prices.json`
  only to rebuild the `summary` blurb. `statewide`, `metros`, `price_date` and
  `scraped_at` are left as they were, so the widget's "Updated N ago" label keeps
  telling the truth about the station data; if the blurb comes out the same the
  file is not touched at all. EIA always runs.
- **History keys are dates, never strings.** Keys are `mm/dd/yy`; a string sort
  orders them month-major and mixes years (legacy entries were also written unpadded,
  which once sorted March *after* July and made the hero compare against a
  four-month-old price labeled "vs yesterday"). Use `history_key_date()` in Python
  and `historyKeyTime()` in the widgets. `normalize_history_keys()` self-heals legacy
  keys on write.
- **Day-over-day deltas name their real comparison.** Runs can miss days, so the
  widgets label the hero/metro delta "vs yesterday" only when the previous reading
  actually is the prior day; otherwise they name the date ("vs Jul 24").
- **History cap.** `gas_prices_history.json` is trimmed to the most recent 400 days,
  oldest-first **by parsed date**.
- **Cron is fixed UTC, not Central — and it drifts.** The backup workflow runs at
  `15:00` and `03:00` UTC. GitHub Actions cron ignores DST, so local times drift
  seasonally: 10 AM / 10 PM during CDT, 9 AM / 9 PM during CST. Worse, GitHub runs
  scheduled jobs **hours late under load** (observed 6–12h), so never design
  anything that assumes the CI and local runs can't overlap — they can and do (see
  "Where the update actually runs").
- **Output is validated before write.** `validate_output()` raises if the assembled
  data is missing keys or has an implausible statewide regular avg; the live file is
  preserved on failure (caught like any scrape error).
- **Every data file is written atomically** (`write_json()`: temp file + `os.replace`),
  so a crash mid-write can't leave a truncated file. And `update_history()` **refuses
  to overwrite a history file it can't parse** — `load_history()` returns `{}` on a
  parse error, and writing that back would have replaced months of daily readings
  with `{}` in one commit. The refusal is reported as a source problem (below).
- **The atomic rename retries on Windows.** `replace_file()` retries `os.replace`
  after 0.05/0.2/0.5/1s on `PermissionError`: antivirus or the indexer briefly
  holds a just-written file, and the rename failed about 1 run in 15 in the test
  suite (found 2026-12-11) - the same path the local standby runner uses for
  every data file. A lock that never clears still raises.
- **All "as of" dates are Wisconsin dates.** `central_date()` / `central_date_key()`
  (`America/Chicago`, via `tzdata` — Windows has no zone database) stamp
  `price_date` and history keys. The 03:00 UTC cron lands at
  10pm Central and used to label the evening's data with *tomorrow's* date.
  `scraped_at` stays a UTC instant.
- **Every source is freshness-checked, not just GasBuddy.** `source_problems()` runs
  at the end of each run against what's on disk (EIA
  weekly/context > 14 days, a missing Midwest year-ago, heating > 14 days but only between Oct 15 and Mar 31 —
  `in_heating_season()`), plus the history refusal above. Anything listed in
  `scrape_status.json["source_problems"]` makes **both** runners alert, even when
  GasBuddy was perfect. Before this, a renamed EIA code would
  have carried the old block forward forever while every run reported healthy.
- **CI skips GasBuddy when the data is already fresh.** The "Decide whether GasBuddy
  needs scraping" step sets `SKIP_GASBUDDY=1` if `gas_prices.json` is under 2h old
  with no stale metros; `main()` then runs the `refresh_summary()` path (blurb,
  EIA, heating, digest all still refresh) and reports
  `gasbuddy_skipped: true`, which the alert treats as healthy. Two full scrapes close
  together — a manual dispatch after the cron, or drift bunching runs — is exactly
  what trips the per-IP rate limit (it did on 2026-09-25).
- **Run heartbeat + alerting.** `main()` always writes `docs/scrape_status.json`
  (gitignored) with `gasbuddy_success`, `degraded`, fresh/stale counts, and failed
  cities. The workflow's "Alert on scrape failure" step reads it and opens (or
  auto-closes) one GitHub issue. It alerts on **failure** (0 fresh) *and* on a
  **degraded** run — `is_degraded()` flags when fewer than half the cities scraped
  fresh **or** when the run was cut short by the rate limit (a 14/22 rate-limited run
  called itself healthy on 2026-09-17); the file is still written either way.
  `run_health` is assembled in `scrape_gasbuddy()` and popped before `gas_prices.json`
  is written — it never lands in the live file. `write_status()` always seeds
  `cities_fresh`/`cities_total`/`failed_cities` so a scrape that aborts before
  reaching any city reports `0/22` rather than `?/?`, and records
  `notable_move` (the story nudge, see above).
- **Parsing is extracted for testability.** `parse_station_results()`,
  `extract_cheapest_stations()`, `weekly_benchmark()`, `build_summary()`,
  `history_key_date()`, `normalize_history_keys()`, and `latest_eia_value()` are pure
  functions covered by `tests/test_scrape.py`; run `pytest -q` after touching scraper
  logic. **Tests must not hit the network** — the `main()` tests stub
  `scrape_gasbuddy` and the EIA fetchers; if the suite suddenly takes
  seconds instead of ~0.5s, something is making a real request.
- **Widget logic is shared and tested.** Anything that computes (rather than draws)
  lives in `docs/widget-logic.js`, loaded by both widgets as `widget-logic.js?v=N` and
  tested by `npm run test:widget` (Node's built-in runner; CI job `widget-logic`). It
  exists because an untested inline helper labelled the state's cheapest/priciest
  **station** price with the city that had the lowest/highest **average** — wrong for
  5 of 8 fuel/extreme pairs the day it was caught. `extremeStations()` takes the city
  from the same `low`/`high` field as the price. Bump `?v=` in **both** widgets when
  the module's API changes: Pages caches it for ten minutes, and a new `index.html`
  must not meet a stale copy. If the file fails to load, the widgets show the same
  quiet "unavailable" state as a missing data file.
- **The data contract gates publishing.** `tests/data-contract.test.mjs` runs the
  real widget logic against the actual `docs/*.json` — every metro's fields, the
  history depth and key format, the EIA benchmarks, EIA/heating shapes. It runs in
  the Tests workflow against the committed files, and in the update workflow
  **against the scraper's fresh output before the commit**: on failure the previous
  data files are restored with `git checkout`, the digest renders from them,
  `CONTRACT_FAILED=1` joins the alert's problem list, and nothing broken reaches
  Pages. A scraper change that alters the JSON shape is the case it exists for —
  the no-network unit tests can't see real output. Extend it whenever the schema
  grows (it is the executable version of the "Output schema" section above).
- **A failed digest render alerts.** The render step has `id: render`; alert.sh
  reads `DIGEST_OUTCOME` and adds a problem-list entry when it failed, so a red
  render step is an issue rather than a red run nobody opens. The previous
  `digest.png` stays live meanwhile.
- **The alert and nudge logic are scripts, not YAML.** `scripts/alert.sh` and
  `scripts/nudge.sh` (inputs via env: `STATUS_FILE`, `PYTHON`, `CONTRACT_FAILED`,
  `DIGEST_OUTCOME`, `PUBLISH_FAILED`, `RUN_URL`; `OUTPUT`) are what the workflow
  runs. `tests/workflow-scripts.test.sh` drives every branch offline against a stub
  `gh` that answers canned queries and records writes (CI job `workflow-scripts`;
  locally `PYTHON=./.venv/Scripts/python.exe bash tests/workflow-scripts.test.sh`).
  **Never run these scripts, or any extracted workflow step, against the real `gh`
  to "see what they do"** — on 2026-09-26 that happened twice (once by sourcing an
  extracted step, once when the harness's stub fell off `PATH` under Git Bash) and
  each time posted bogus comments/issues on the real repo. The harness now aborts
  unless `command -v gh` resolves inside its temp dir; keep that guard.
- **A push is verified on the live site.** `scripts/verify-live.sh` (workflow step
  "Verify the live site", only after a push) polls the published `gas_prices.json`
  for up to ~4 min until its `scraped_at` is ≥ the committed one, and sets
  `PUBLISH_FAILED=1` for alert.sh otherwise — a stalled Pages deploy used to leave
  readers on old prices while every run reported healthy. The local runner does
  the same in PowerShell. A skip run re-commits the old `scraped_at`, so it passes
  at once.
- **A wrong-city scrape is not believed.** `quarantine_implausible()` drops any fresh
  metro whose regular average moved more than `CITY_MAX_MOVE` (15%) against the
  previous run — real run-to-run moves are 0–2% — so `merge_with_previous()` carries
  the previous figure forward, and the city is listed as a source problem (the run
  alerts). A GasBuddy search matching some other "Merrill" is the case it exists for.
- **Cloud runs queue and are bounded.** The update workflow has a `concurrency`
  group (runs never overlap — a dispatch during a drifted cron run would be two
  full scrapes from one IP plus a push race; `cancel-in-progress: false` so a run
  that scraped still publishes) and `timeout-minutes: 30` (a hung network call
  used to be able to hold the queue for GitHub's six-hour default).
- **API keys never reach the log.** `_RedactingFormatter` on the root logger rewrites
  `api_key=…` to `api_key=***` in every line, tracebacks included — requests'
  exception text carries the full URL, and `log.exception()` on a failed EIA call
  used to print the key into the Actions log. Keep new loggers on the root handler.
- **Every fetch times out at 15s** (`fetchJson()` in both widgets, `getJson()` in the
  digest, via `AbortSignal.timeout` where supported). A hung request now reaches the
  honest "unavailable" state — and, for the digest, `data-ready` — instead of
  "Loading…" forever.
- **Scraped text is escaped.** Station and city names reach the DOM through
  `L.esc()`; station addresses are tidied in the scraper (`tidy_address_part()` —
  title-cases a field only when GasBuddy sent it in ALL CAPS) and link to a Google
  Maps search (`L.mapsUrl()`).
- **Widget fails honestly.** If `gas_prices.json` can't be fetched, the widget shows
  a quiet "temporarily unavailable" state (no stale baked-in snapshot). The header
  shows a relative "Updated Nh ago" that turns amber past ~26h.
- **Iframe auto-resize contract.** Both widgets post `{type:'wpr-gas-height',height}`
  to `window.parent` on every render/resize — synchronously *and* on the next frame
  (background tabs never run `requestAnimationFrame`) — and re-post when pinged
  with `'wpr-gas-height?'`. `docs/embed.js` is the matching host side (trusts only
  its own serving origin, matches iframes by `e.source`) — **but WPR can't use it
  today.** Cloudflare's WAF in front of wausaupilotandreview.com 403s any post save
  containing a `<script` tag, *including* `<script src>` (verified 2026-09-15), and
  the editor reports it as "Updating failed. The response is not a valid JSON
  response." The README snippets are therefore **bare iframes**: compact fixed at
  610px (it's 604px at every width since its 2026-10-25 hero line + one-line
  headline — keep the headline `nowrap` or narrow frames grow it), full at
  `clamp(960px, calc(1640px - 131vw), 1300px)` (re-measured 2026-09-19 after the phone
  layout got shorter: Statewide tab is 1193/1108/1078/989/956/919/901px at frame
  widths 288/328/343/398/468/600/720). If you change either widget's default-tab
  height, re-measure and re-tune those numbers — pages embedded earlier still carry
  the older, taller clamp, which is harmless but leaves blank space on phones. embed.js only becomes usable if the site admin adds a
  Cloudflare exception for logged-in post saves. JSON fetches are cache-busted in
  10-min buckets, and fonts load non-blocking — keep these when editing either widget.
- **Newsletter digest image.** Email can't embed the live widget, so the update
  workflow renders `docs/digest.html` (a self-contained card reading the same JSON)
  to `docs/digest.png` via Playwright/Chromium, then commits it — served at a stable
  URL (`.../wpr-gas-prices/digest.png`) the newsletter `<img>`-embeds. The renderer
  waits for `body[data-ready]` (set after the card's fetch/render) so it never races
  the data. It's an **image for email**, not a data cache. Keep `digest.html` fonts
  non-blocking and the `data-ready` signal intact. The card also draws a 30-day
  statewide sparkline from `gas_prices_history.json` and a home-heating line from
  `eia_heating.json` (propane + heating oil, year-ago change, off-season caption;
  it loads `widget-logic.js` for the season logic and omits the line if either
  fails). Those fetches live inside the same `Promise.all` as the data fetch, so
  `data-ready` still means "everything drawn" — keep them there.
  - **Re-renders on both daily runs.** The Node / Playwright / render / commit steps
    carry `if: ${{ !cancelled() }}` so a hard scraper failure can't skip the digest —
    EIA may have refreshed even when GasBuddy didn't. The PNG only *commits*
    when its pixels actually change, so an unchanged day is a no-op, not churn.
  - **The digest leads with the widget's headline.** `L.statewideStory()` on regular
    (plus its "highest since …" line) sits under the masthead, so email, social card
    and widget say the same thing; omitted if `widget-logic.js` didn't load. The card
    uses lining tabular figures (Playfair's default old-style numerals mixed two
    styles of number on one card).
  - **Short card + text version.** `digest.html?layout=short` renders a card about a
    third as tall (headline, price, 30-day line, Wausau's cheapest) to
    `docs/digest-short.png`, and the full render also saves `body[data-alt]` — the
    card's facts as one paragraph — to `docs/digest.txt` (renderer's 6th argument)
    for image-blocked email readers and alt text. Both runners commit both. The 30-day
    line uses same-method readings over 30 *days* (it used to take 30 readings and
    printed changes past 99¢ as "−100¢"), with a price scale, dates and the
    headline's week shaded. With no same-method comparison yet the digest drops the
    headline and the social card says "Wisconsin regular gas today" plus a note.
  - **The social card rides along.** The same render step (`id: render`, so a failure
    alerts via `DIGEST_OUTCOME`) also renders `docs/social.html` → `docs/social.png`
    (`render-digest.mjs <url> <out> .social-card 1080 1`), and both runners commit it.
    Its headline is `L.statewideStory()` on regular, so it says what the widget says.
    Keep it exactly 1080×1080: the card overflows silently if text wraps.
  - **Old station prices are stated on the card.** When `price_date` is earlier
    than the day the card is rendered (GasBuddy blocked) an amber notice gives the
    date. Email readers can't check a timestamp — don't drop it.

## Commands

```bash
# install
pip install -r requirements.txt

# widget logic + data contract tests (Node built-in runner, no install needed)
npm run test:widget

# run the scraper (writes to docs/gas_prices.json by default)
python scrape_gas_prices.py

# custom output path
python scrape_gas_prices.py -o path/to/out.json

# EIA trend data (optional — skipped if key is unset)
export EIA_API_KEY=...        # Windows (cmd): set EIA_API_KEY=...

# preview the widget locally
cd docs && python -m http.server 8000   # then open http://localhost:8000
```

## Deployment

- **GitHub Pages**: Settings → Pages → Deploy from branch `main`, folder `/docs`.
- **Actions permissions**: Settings → Actions → General → Workflow permissions →
  "Read and write" (so the cron can commit updated JSON back).
- **Secret**: `EIA_API_KEY` in repo Settings → Secrets and variables → Actions.

## Development principles (apply to all changes here)

- Surgical changes only — minimal, focused fixes; fix root causes, not symptoms.
- One correct path, no fallbacks; one way to do a thing, not several.
- Throw/fail fast when preconditions aren't met (e.g. missing CSRF token already does this).
- Each function = one responsibility.
- Evidence-based debugging: add minimal, targeted logging (the script uses the
  `log` logger — reuse it rather than `print`).
- Clarity over backward-compatibility.

## Known follow-ups

- [x] Rewrite `README.md` to match the GasBuddy/curl_cffi reality.
- [x] Add a `.gitignore`.
- [x] **Port enhancements to `docs/index-compact.html`.** Now at parity: honest
  error state, relative-time freshness label, auto-resize `postMessage`,
  non-blocking fonts, cache-busting, ARIA, no-JS fallback. Also fixed its stale
  "Data via AAA" footer credit → GasBuddy. (It has no tabs/trends/sparklines by
  design.) Keep the two in sync going forward.
- [x] ~~Harden the Fuel Insights price regex.~~ Superseded: Fuel Insights is defunct
  (page no longer serves data) and was removed entirely; statewide comparisons now
  come from our own history.
- [x] ~~Decouple AAA from GasBuddy.~~ Superseded: AAA was retired on 2026-12-11.
- [x] **Fix date-ordering of history keys** in the scraper and both widgets.
- [ ] **Metro + per-station data still goes stale during a GasBuddy IP block.**
  The known fix is routing GasBuddy through a residential
  proxy (~$3–6/mo, one new repo secret) — deferred by choice, not blocked. If metro
  staleness starts mattering to the newsroom, that's the lever.
