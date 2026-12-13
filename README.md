# WPR Wisconsin Gas Prices Widget

**A zero-maintenance gas price widget for Wausau Pilot & Review.**

A scraper runs automatically in the cloud (GitHub Actions), updates a set of JSON
files twice daily, and the widget on the website reads that data. No servers to
manage, nothing to run by hand.

---

## How It Works

```
  GitHub Actions               GitHub Pages              WPR Website
  (runs twice daily)           (hosts the data)          (shows the widget)
 ┌────────────────┐          ┌────────────────┐         ┌──────────────────┐
 │ Scrapes        │          │ gas_prices.json│         │                  │
 │  • GasBuddy    │──saves──▶ │ + history      │◀─reads──│ Embedded widget  │
 │  • EIA trends  │          │ + EIA + cache  │         │ in WordPress     │
 └────────────────┘          └────────────────┘         └──────────────────┘
```

**Day-to-day involvement: none.** It just runs. If prices look stale on the widget,
check the **Actions** tab on GitHub.

---

## Where the Data Comes From

The scraper pulls from the cloud — no proxies, no paid services beyond a free API key:

1. **GasBuddy** — per-city station prices and names for 28 Wisconsin cities, via
   GasBuddy's GraphQL API. Uses `curl_cffi` (Chrome impersonation) to fetch like a
   real browser, so no proxy is required.
   Six smaller towns (Weston, Tomahawk, Medford, Minocqua, Shawano, Waupaca) were
   added Dec. 11, 2026. They are listed and mapped like the rest but are not part
   of the statewide average, which still covers the original 22 cities so its
   trend stays comparable.
2. **WPR's own daily record** of that GasBuddy average — the day, week and month
   changes. Nothing else has to be reachable for those.
3. **EIA** (U.S. Energy Information Administration) — weekly Midwest fuel-price
   trends, plus the U.S. national average and WTI crude for context. EIA also
   supplies the **year-ago** comparison (the Midwest average against the same week
   last year, always labelled "Midwest") and the **"Wisconsin and the region"**
   line. (Both came from AAA until its site began turning away automated
   requests on Dec. 4, 2026; AAA is no longer used.) WPR's own year-ago figure becomes possible in late
   November 2027, a year after in-town tracking began. Requires a free
   `EIA_API_KEY`; if it's missing, this part is simply skipped and everything else
   still works.
4. **EIA heating fuels** (same key) — the **Home Heating** tab: Wisconsin's weekly
   residential propane and heating-oil prices from EIA's dealer survey, which runs
   **October through March**, plus the monthly residential natural-gas price. These
   are statewide averages — nobody publishes per-dealer heating prices — so the tab
   shows the trend, the year-over-year change, and what filling a tank costs, and
   says plainly that your own quote depends on your dealer. Outside the survey
   season it shows last winter's final reading with a notice; the first October
   reading appears on its own.

If a city fails on a given run, its **previous price is carried forward** and marked
stale, so the widget never shows blank cities.

### Where it runs

The update runs **in the cloud**, twice a day, on GitHub Actions. It scrapes every
source, re-renders the newsletter image and publishes; the site updates a minute or so
later. Nothing on your machine has to be awake for it.

Your machine is the **standby**. Windows Task Scheduler (`WPRGasPrices-Update`) still
starts `scripts/update-gas-prices.ps1` at 7am and 7pm Central, but it now looks at the
published data first and exits in a second or two when that data is fresh. It only
does the full scrape when the cloud run hasn't delivered — data older than 10 hours,
or cities missing.

Why the standby exists: GasBuddy used to block GitHub's servers, which froze the
widget for five days in July 2026, and a home connection got through. That block has
been gone since mid-August. Running both anyway meant scraping four times a day, and
on September 17 GasBuddy rate-limited the home connection — the 7pm run got only 4 of
22 cities. The standby arrangement keeps the fallback without the extra load, and
switches over on its own if the cloud run ever stops delivering.

If a run is anything less than healthy — a scraper error, a failed push, a
*partial* scrape where cities fell back to carried-forward prices, any source
(EIA, the heating survey) that has quietly stopped updating, a city whose
price jumped implausibly in one run, a newsletter image that failed to render, or
a push that the live site never picked up — a GitHub issue is opened ("Local gas-price runner failing" for your machine, "Gas scraper needs
attention" for the cloud run), and closed again after the next healthy run. Task
Scheduler hides the console, so the issue is how a local problem reaches you.

**Story nudges:** when the statewide average moves enough to be newsworthy (5¢+ in a
day or 10¢+ in a week, by WPR's own daily tracking), a GitHub issue titled **"Fuel Watch: notable
gas-price move"** appears with a ready-to-quote sentence. If it's still open when the
figure changes by 5¢ or more, the new figure is added as a comment, so a bigger move
can never be swallowed by an unread issue — but a cent or two of daily drift stays
quiet. Closing it means you're done with that move; it comes back only when the
figure has changed by 5¢+ or a different kind of move (daily vs weekly) appears. It's
a heads-up, not an error.

To run it by hand at any time:

```bash
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\update-gas-prices.ps1
```

Add `-NoPush` to do everything except publish, which is useful for a dry run.

### When GasBuddy can't be reached

GasBuddy sits behind Cloudflare, which sometimes blocks GitHub's servers outright for
days at a stretch. When that happens the widget does **not** go blank or silently show
old numbers as if they were new:

- The EIA figures (Midwest, U.S., home heating) still refresh normally.
- Station-level and per-metro prices hold their last known values.
- The header switches to an amber "Updated N days ago", so the staleness is visible.
- An issue is opened on the repo saying which sources were reachable; it closes
  itself once a healthy run succeeds.

Nothing needs to be done by hand — it recovers on its own when the block lifts.

---

## One-Time Setup

> Already set up and running. This section is for rebuilding from scratch or moving
> the project to a new account.

### 1. Create the repository

Create a **public** repo named `wpr-gas-prices` (public is required for free GitHub
Pages) and push all the files in this project to it.

### 2. Enable GitHub Pages

Settings → **Pages** → Source: **Deploy from a branch** → branch `main`, folder
`/docs` → **Save**. After a minute the widget is live at:

`https://rowanflynnpilot.github.io/wpr-gas-prices/`

### 3. Enable Actions write permissions

Settings → **Actions** → **General** → **Workflow permissions** → **Read and write
permissions** → **Save**. This lets the scheduled scraper commit fresh data back to
the repo.

### 4. Add the EIA API key

Get a free key at [eia.gov/opendata](https://www.eia.gov/opendata/), then add it
under Settings → **Secrets and variables** → **Actions** → **New repository secret**:

- Name: `EIA_API_KEY`
- Value: *(your key)*

### 5. Test the scraper

**Actions** tab → **Update Gas Prices** → **Run workflow**. Wait 2–5 minutes (the
scraper paces itself to respect GasBuddy's rate limits). A green check means
`docs/gas_prices.json` now has fresh prices.

### 6. Embed on the WPR website

In WordPress, add a **Custom HTML** block where the widget should appear.

**Full widget** (720px, tabs, trends chart):

```html
<iframe src="https://rowanflynnpilot.github.io/wpr-gas-prices/" title="Wisconsin Gas Prices from Wausau Pilot &amp; Review" style="display:block;width:100%;max-width:720px;height:clamp(960px, calc(1640px - 131vw), 1300px);margin:0 auto;border:0;"></iframe>
```

**Compact widget** (360px, for sidebars and narrow spots):

```html
<iframe src="https://rowanflynnpilot.github.io/wpr-gas-prices/index-compact.html" title="Wisconsin Gas Prices from Wausau Pilot &amp; Review" style="display:block;width:100%;max-width:360px;height:610px;margin:0 auto;border:0;"></iframe>
```

Both were tested on wausaupilotandreview.com (Sept 2026): they save without error and
render in a post on the live theme.

**Opening on a specific tab or fuel.** Add options to the address to open the full
widget on a particular view, for example inside a story about heating costs:

| Add to the address | Opens on |
| --- | --- |
| `?tab=heating` | Home Heating (`&heat=heating_oil` for the heating-oil chart) |
| `?tab=trends` | Price Trends (`&range=12` for 12 months, `&range=season` for this year against the past five, `&range=gap` for diesel against regular) |
| `?tab=metro` | By Metro Area (map, calculator, city list) |
| `&fuel=diesel` | Any tab, on that fuel: `regular`, `mid_grade`, `premium`, `diesel` |
| `&area=central` | Leads with the Central Wisconsin average (Wausau, Mosinee, Merrill, Stevens Point, Wisconsin Rapids, Marshfield, Antigo) instead of the state's; `wausau` for Wausau alone. Readers can also switch with the picker beside the price |

The same addresses work as plain links. Each tab is a different height, so an embed
that opens on one needs its own height (measured Oct 25, 2026, with room for the
off-season heating banner):

```html
<iframe src="https://rowanflynnpilot.github.io/wpr-gas-prices/?tab=heating" title="Wisconsin home heating prices from Wausau Pilot &amp; Review" style="display:block;width:100%;max-width:720px;height:clamp(1150px, calc(1980px - 153vw), 1500px);margin:0 auto;border:0;"></iframe>
```

```html
<iframe src="https://rowanflynnpilot.github.io/wpr-gas-prices/?tab=trends" title="Wisconsin gas price trends from Wausau Pilot &amp; Review" style="display:block;width:100%;max-width:720px;height:clamp(960px, calc(1410px - 85vw), 1150px);margin:0 auto;border:0;"></iframe>
```

**Holiday travel line.** In the two weeks before Memorial Day, July Fourth,
Labor Day, Thanksgiving and Christmas, the Statewide tab and the newsletter card
add a line with the countdown, the cost of a fill-up at today's Wisconsin
average, and how Midwest prices compare with a year ago (EIA). It appears and
disappears by itself.

**Where prices are heading.** When wholesale gasoline (or diesel) on the Gulf
Coast averaged 5 cents or more above or below the week before, the Statewide tab shows a
"Wholesale, past week" chip, the Price Trends tab a short line, and the
newsletter card a sentence. Pump prices tend to follow wholesale prices: over
the past five years the Midwest average moved the same way the following week
about 2 times in 3. It is a signal, not a forecast, and it says nothing when
the week's move was small. Source: EIA daily spot prices.

**Minnesota and Chicago.** The "Wisconsin and the region" line on the Statewide
tab also marks Minnesota and the Chicago area (EIA's weekly survey, gasoline
only), next to the Midwest and U.S. averages. Chicago runs high because it sells
a cleaner-burning blend and has higher local taxes. EIA does not publish
separate figures for Iowa, Illinois or Michigan.

**Shopping around.** The fill-up calculator on the By Metro Area tab shows what
the gap between a city's cheapest and priciest station is worth on a tank, and
names the cities where shopping around pays most that day.

**What's in a gallon.** Under the Price Trends chart, a bar splits today's
Wisconsin average into crude oil, Wisconsin tax, federal tax and everything else
(refining, delivery and the station). Crude is EIA's weekly WTI price divided by
the 42 gallons in a barrel; the taxes are fixed rates (Wisconsin 32.9 cents,
federal 18.4 cents on gasoline and 24.4 on diesel). It is an estimate and is
labelled as one. If either tax rate changes, tell whoever maintains the code.

**Charts for stories.** The 30-day chart, the Price Trends chart, the metro map,
the home-heating chart and each city card have a **Save chart** button. It downloads the chart as a PNG with its
headline, source line and WPR's name, ready to place in a story or post.

**The numbers behind a chart.** Beside Save chart, a **Table** button opens the
chart's figures as rows, with **Download CSV** for a spreadsheet.

**Trip cost.** In the fill-up calculator, pick a second city under "Driving to"
to see what the drive costs in fuel, and whether to fill up before leaving.
Mileage is a typical figure for the vehicle type; road miles are city center to
city center.

**How old a station's price is.** Each listed station shows when a driver
reported its price ("3h ago"); one older than two days is marked. From about
January, a station that has had its city's lowest regular price on at least
half of the past month's days says so ("lowest 26 of 30 days"). From about
mid-February the calculator will also say whether any day of the week has
been reliably cheaper. Both stay silent until there are enough days to be fair.

**One city, for a local story.** Add `?city=` and the city's name to get a card for
just that city: its price, its 30-day line, where it stands against the state, and
its cheapest stations (measured Dec. 10, 2026). Any of the 28 cities works; use a
dash for a space (`?city=stevens-point`), and add `&fuel=diesel` to open on diesel.

```html
<iframe src="https://rowanflynnpilot.github.io/wpr-gas-prices/?city=wausau" title="Wausau gas prices from Wausau Pilot &amp; Review" style="display:block;width:100%;max-width:720px;height:clamp(900px, calc(1170px - 50vw), 1030px);margin:0 auto;border:0;"></iframe>
```

Each newsroom note on the trend chart adds about 20px; add that to the Price Trends
height if the chart carries several. The Metro tab is long (map, calculator, 22
cities), so link to it rather than embedding it. These two codes contain no script tag.
The Home Heating code was tested on wausaupilotandreview.com (Oct 25, 2026): it saves
as a draft without error and fits in the live theme on desktop and at 320–414px phone
widths, with room left for the off-season banner. The Price Trends code was tested the
same way and also saves cleanly and fits, but with less room to spare (about 20–30px),
so add about 20px per newsroom note on that chart.

> **Never put any `<script>` tag in a WPR embed — not even `<script src>`.**
> Cloudflare's firewall in front of wausaupilotandreview.com blocks the save request
> for any post containing one, and WordPress shows *"Updating failed. The response is
> not a valid JSON response."* That's what caused the intermittent JSON errors.
> So these snippets are bare iframes with no script:
>
> - The **compact** widget is 599px tall at every width, so it gets a fixed 610px.
> - The **full** widget grows taller as screens get narrower. The `clamp()` height is
>   960px on desktop and grows to ~1150px on phones. It was measured (Sept 19, 2026)
>   to fit the default Statewide tab from 320px-wide phones up to the 720px article
>   column. Taller tabs (By Metro Area) scroll inside the frame.
> - Pages embedded before Sept 19, 2026 use an older, taller height
>   (`clamp(930px, calc(1960px - 159vw), 1400px)`). It still works; it just leaves
>   about 200px of blank space under the widget on phones until the block is
>   re-pasted with the code above.
>
> `docs/embed.js` can resize the frame to the exact height on every tab, but it needs
> a `<script src>` tag. It only becomes usable if the site admin adds a Cloudflare
> WAF exception for logged-in post saves.

### 7. Newsletter image (email digest)

Email can't run the live widget, so the automation also bakes a fresh **PNG** twice a
day — the same data as a self-contained card — at a stable URL:

`https://rowanflynnpilot.github.io/wpr-gas-prices/digest.png`

Drop it into the newsletter as a normal image, with a text link below it to the full
tracker:

```html
<a href="https://wausaupilotandreview.com/wausau-gas-price-tracker/">
  <img src="https://rowanflynnpilot.github.io/wpr-gas-prices/digest.png"
       alt="Wisconsin gas prices" width="480" style="max-width:100%;height:auto;border:0;">
</a>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:14px 0 0;">
  <tr><td align="center">
    <a href="https://wausaupilotandreview.com/wausau-gas-price-tracker/"
       style="display:inline-block;padding:12px 28px;background:#3e847a;color:#ffffff;font-family:Arial,Helvetica,sans-serif;font-size:15px;font-weight:bold;line-height:1;text-decoration:none;border-radius:6px;">Access the full gas price tracker&nbsp;&rarr;</a>
  </td></tr>
</table>
```

The image is regenerated on every scheduled run (via a headless Chromium screenshot of
`docs/digest.html`), so it always shows the latest prices. Design lives in
`docs/digest.html`; the renderer is `scripts/render-digest.mjs`.

**A shorter version for the top of a newsletter.** The same runs also save a card about
a third as tall: the headline, the statewide price, the 30-day line and Wausau's
cheapest station, with a pointer to the full tracker.

`https://rowanflynnpilot.github.io/wpr-gas-prices/digest-short.png`

**A text version of the card.** Each run also saves the card's key facts as one
paragraph, for readers whose email blocks images:

`https://rowanflynnpilot.github.io/wpr-gas-prices/digest.txt`

Paste it under the image, or into the image's alt text, when building the
newsletter. It reads like: *"Wisconsin regular gas is down 23¢ in a week. Statewide
average for regular: $3.32 a gallon, November 21, 2026 (GasBuddy). Cheapest metro: …"*

### 8. Social media card

The same runs also bake a **1080×1080 square** for Facebook and Instagram posts:

`https://rowanflynnpilot.github.io/wpr-gas-prices/social.png`

It shows the statewide regular average, the week's headline (for example "Wisconsin
regular gas is up 30¢ in a week"), a 30-day line, and Wausau, the cheapest metro and
the priciest metro. Download it from that URL and attach it to a post, with a link to
the tracker page in the post text. Design lives in `docs/social.html`.

---

## Schedule

The scraper runs automatically twice daily on a **fixed UTC schedule** (12:00 and
17:00 UTC). GitHub Actions cron does not observe daylight saving, so the Central
local times shift with the season:

| | Central Daylight (Mar–Nov) | Central Standard (Nov–Mar) |
| --- | --- | --- |
| First run | 7:00 AM CDT | 6:00 AM CST |
| Second run | 12:00 PM CDT | 11:00 AM CST |

You can also trigger it anytime from the **Actions** tab. To change the timing, edit
the cron expressions in `.github/workflows/update-gas-prices.yml`
([crontab.guru](https://crontab.guru/) helps).

---

## What the Owner Needs to Know

**Day-to-day: nothing.** The widget updates itself — no logins, no buttons.

**If something seems wrong:**

1. **Prices look old?** → On github.com, open the repo → **Actions** tab. Green checks
   = fine. A red X = a run failed (send Rowan a screenshot).
2. **Widget not showing?** → Confirm the iframe embed is still in the WordPress page;
   WordPress updates sometimes drop Custom HTML blocks.
3. **Force an update?** → **Actions** → **Update Gas Prices** → **Run workflow**.

### How city prices are measured

Each city's average is the 20 gas stations nearest its city center, as listed on
GasBuddy. Until Nov. 21, 2026, it was the 20 cheapest stations in a much wider area,
which pulled in towns 30 or more miles away and made city prices look lower than
drivers in town actually paid. City and statewide averages rose when the method
changed. The widget never compares readings across that change: for two weeks after
it, the charts mark the switch and the headlines state today's price instead of a
trend.

### Adding a newsroom note to the trend chart

The Price Trends chart can show numbered markers that explain a spike or drop,
with a key under the chart. The notes live in `docs/annotations.json`, edited by hand:

1. On github.com, open `docs/annotations.json` and click the pencil (Edit).
2. Add one line per note inside the square brackets, separated by commas:

   ```json
   [
     { "date": "2026-08-02", "text": "Whiting refinery outage" },
     { "date": "2026-09-01", "text": "Labor Day travel", "fuels": ["regular"] }
   ]
   ```

   - `date` is the day the note marks, as `YYYY-MM-DD`.
   - `text` is up to 80 characters. Readers see it next to the date.
   - `fuels` is optional. Leave it out to show the note on every fuel, or list
     any of `"regular"`, `"mid_grade"`, `"premium"`, `"diesel"`.
3. Click **Commit changes**. The chart shows the note within about ten minutes.

A note only appears when its date falls inside the range being viewed (6 or 12
months). If a note is malformed, the **Tests** run on that commit fails and names
the note. The widget skips it rather than breaking.

---

## Local Development

```bash
pip install -r requirements.txt          # requests + curl_cffi

python scrape_gas_prices.py              # writes docs/gas_prices.json
python scrape_gas_prices.py -o out.json  # custom output path

# EIA trends (optional)
export EIA_API_KEY=...                    # Windows cmd: set EIA_API_KEY=...

# preview the widget
cd docs && python -m http.server 8000     # → http://localhost:8000
```

A local run takes a few minutes by design — the scraper batches cities and waits
between batches to avoid GasBuddy rate limits.

---

## Customization

**Which metros appear first** — edit `PRIORITY_METROS` near the top of
`scrape_gas_prices.py`:

```python
PRIORITY_METROS = ["Wausau", "Eau Claire", "Green Bay", "Appleton", "Madison", "Milwaukee"]
```

**Which cities are scraped** — edit the `CITIES` dictionary in the same file.

**Widget appearance** — edit the `:root` CSS variables at the top of
`docs/index.html`.

**Schedule** — edit the cron lines in `.github/workflows/update-gas-prices.yml`.

---

## Troubleshooting

| Problem | Likely cause / fix |
| --- | --- |
| Actions run shows a red X | Open the failed run's log. A "No CSRF token" error means GasBuddy changed their homepage and the scraper needs an update. |
| Some cities show as stale | Those cities failed this run; their last-known price is preserved. Usually self-corrects on the next run. |
| EIA trend data missing | Confirm the `EIA_API_KEY` secret is set. Without it, EIA data is skipped (everything else still works). |
| Prices unchanged for days | Check the Actions tab. If runs are green but data is flat, GasBuddy genuinely hasn't moved. |
| Widget won't load on WPR site | Check the browser console for errors and confirm GitHub Pages is enabled with the `/docs` folder. |

---

## Files Overview

| File | Purpose | Who edits it |
| --- | --- | --- |
| `scrape_gas_prices.py` | The scraper (GasBuddy + EIA) | Rowan |
| `requirements.txt` | Python dependencies (`requests`, `curl_cffi`) | Rarely |
| `.github/workflows/update-gas-prices.yml` | Automation schedule | Rowan |
| `docs/index.html` | The widget UI | Rowan |
| `docs/social.png` | Square social media card, rebuilt each run | **Never by hand** |
| `docs/annotations.json` | Newsroom notes on the trend chart | **The newsroom**, by hand (see above) |
| `docs/wi-outline.js` | Wisconsin outline for the Metro tab map | **Never by hand** — `scripts/build-wi-outline.py` makes it |
| `docs/gas_prices.json` | Live price data | **Never by hand** — the scraper owns it |
| `docs/gas_prices_history.json` | Daily history (last 400 days) | **Never by hand** |
| `docs/eia_weekly.json` | EIA weekly trend series | **Never by hand** |
| `docs/eia_context.json` | EIA national avg + WTI crude | **Never by hand** |
