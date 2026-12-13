// Pure logic shared by index.html and index-compact.html — no DOM, no fetch, no
// clock (callers pass `now`), so tests/widget-logic.test.mjs can run this exact
// file under Node. It exists because an untested inline helper once paired the
// state's cheapest STATION price with the city that had the lowest AVERAGE, and
// the widget named the wrong city for weeks.
//
// Both widgets load it as `widget-logic.js?v=N`. Bump N in both whenever a
// function is added or its contract changes: Pages caches this file for ten
// minutes, and a fresh index.html must never meet a stale copy of its logic.
(function () {
  'use strict';

  const FUELS = ['regular', 'mid_grade', 'premium', 'diesel'];

  function esc(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, ch => (
      { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
    ));
  }

  // History keys are 'm/d/yy' and older ones aren't zero-padded, so a plain string
  // sort interleaves months and years (it once put March after July and compared
  // the hero against a four-month-old price). Always order by parsed date.
  function historyKeyTime(key) {
    const m = /^(\d{1,2})\/(\d{1,2})\/(\d{2})$/.exec(key || '');
    return m ? Date.UTC(2000 + +m[3], +m[1] - 1, +m[2]) : NaN;
  }

  function sortedHistoryKeys(history) {
    return Object.keys(history || {})
      .filter(k => !isNaN(historyKeyTime(k)))
      .sort((a, b) => historyKeyTime(a) - historyKeyTime(b));
  }

  // Most recent reading before today for one series ('statewide' or a metro name),
  // with the key it came from. Runs can miss days, so callers label the real gap.
  // How a history day's metro prices were sampled (scrape_gas_prices.PRICE_METHOD):
  // 1 = the 20 cheapest stations in GasBuddy's wide search area (until 2026-11-21),
  // 2 = the 20 stations nearest the city center. Readings from different methods
  // are never compared: the switch moved every average at once, at no pump.
  const methodOf = entry => (entry && typeof entry.method === 'number' ? entry.method : 1);
  function currentMethod(history, todayKey) {
    const keys = sortedHistoryKeys(history);
    return methodOf(history?.[todayKey] || history?.[keys[keys.length - 1]]);
  }
  // When the latest method began (ms), or null if history holds only one method.
  function methodSince(history) {
    const keys = sortedHistoryKeys(history);
    if (!keys.length) return null;
    const m = methodOf(history[keys[keys.length - 1]]);
    for (let i = keys.length - 2; i >= 0; i--) {
      if (methodOf(history[keys[i]]) !== m) return historyKeyTime(keys[i + 1]);
    }
    return null;
  }

  function previousReading(history, todayKey, series, fuel) {
    const keys = sortedHistoryKeys(history);
    const m = currentMethod(history, todayKey), todayT = historyKeyTime(todayKey);
    for (let i = keys.length - 1; i >= 0; i--) {
      if (keys[i] === todayKey || historyKeyTime(keys[i]) > todayT || methodOf(history[keys[i]]) !== m) continue;
      const v = history[keys[i]]?.[series]?.[fuel];
      if (typeof v === 'number') return { price: v, key: keys[i] };
    }
    return null;
  }

  // "vs yesterday" only when it really is yesterday; otherwise name the date.
  function comparisonLabel(todayKey, prevKey) {
    const todayT = historyKeyTime(todayKey);
    const prevT = historyKeyTime(prevKey);
    if (isNaN(todayT) || isNaN(prevT)) return 'vs previous';
    if (Math.round((todayT - prevT) / 864e5) === 1) return 'vs yesterday';
    const d = new Date(prevT);
    return `vs ${d.toLocaleString('en-US', { month: 'short', timeZone: 'UTC' })} ${d.getUTCDate()}`;
  }

  // `cents: true` gives whole cents ("▲ 2¢") for rows that show prices to the cent;
  // a change that rounds to 0¢ is flat there, so the arrow never disagrees with the text.
  function delta(current, previous, { cents = false } = {}) {
    if (current == null || previous == null) return { text: '—', cls: 'flat-color' };
    const diff = current - previous;
    if (cents) {
      const c = Math.round(diff * 100);
      return {
        text: c > 0 ? `▲ ${c}¢` : c < 0 ? `▼ ${-c}¢` : '— 0¢',
        cls: c > 0 ? 'up-color' : c < 0 ? 'down-color' : 'flat-color',
      };
    }
    const up = diff > 0.001, down = diff < -0.001;
    return {
      text: `${up ? '▲' : down ? '▼' : '—'} ${diff > 0 ? '+' : ''}${diff.toFixed(3)}`,
      cls: up ? 'up-color' : down ? 'down-color' : 'flat-color',
    };
  }

  // Relative "Updated N ago"; `stale` past ~26h turns the header amber.
  function freshness(scrapedAt, priceDate, nowMs) {
    let ts = scrapedAt ? new Date(scrapedAt).getTime() : NaN;
    if (isNaN(ts)) ts = historyKeyTime(priceDate);
    if (isNaN(ts)) return { text: `Updated ${priceDate || ''}`.trim(), stale: false, title: '' };
    const hours = (nowMs - ts) / 36e5;
    let rel;
    if (hours < 1) rel = 'just now';
    else if (hours < 24) rel = `${Math.max(1, Math.round(hours))}h ago`;
    else { const days = Math.round(hours / 24); rel = `${days} day${days === 1 ? '' : 's'} ago`; }
    return { text: `Updated ${rel}`, stale: hours > 26, title: new Date(ts).toLocaleString() };
  }

  // How long ago a driver reported a station's price (`posted`: the scraper's UTC
  // instant). Old past 48 hours: prices here move a few cents a day, so a
  // two-day-old report may no longer be what the pump says. No time, an
  // unreadable one, or one from the future: no claim.
  const PRICE_OLD_HOURS = 48;
  function priceAge(posted, nowMs) {
    const t = typeof posted === 'string' ? Date.parse(posted) : NaN;
    if (isNaN(t)) return null;
    const hours = (nowMs - t) / 36e5;
    if (hours < -1) return null;
    let text;
    if (hours < 1) text = 'within the hour';
    else if (hours < 24) text = `${Math.round(hours)}h ago`;
    else { const days = Math.round(hours / 24); text = `${days} day${days === 1 ? '' : 's'} ago`; }
    return { hours, text, old: hours > PRICE_OLD_HOURS };
  }

  // Where the state's cheapest and priciest single STATION prices actually are.
  // These are station-level extremes (metros[city].low / .high), so the city must
  // come from the same field — never from the averages. `name` is filled in when
  // the station is among that city's stored cheapest-stations list.
  function extremeStations(metros, fuel) {
    let low = null, high = null;
    for (const [city, m] of Object.entries(metros || {})) {
      const lo = m?.low?.[fuel], hi = m?.high?.[fuel];
      if (typeof lo === 'number' && (!low || lo < low.price)) low = { city, price: lo };
      if (typeof hi === 'number' && (!high || hi > high.price)) high = { city, price: hi };
    }
    for (const end of [low, high]) {
      if (!end) continue;
      const hit = (metros[end.city].stations || []).find(st => st?.prices?.[fuel] === end.price);
      if (hit) end.name = hit.name;
    }
    return { low, high };
  }

  // Metro tab ordering. 'featured' = WPR's priority list first, then the rest as
  // scraped; 'cheapest' = by the active fuel's average (cities without that fuel
  // last); 'az' = alphabetical.
  function sortMetroNames(metros, priority, fuel, mode) {
    const names = Object.keys(metros || {});
    if (mode === 'az') return names.sort((a, b) => a.localeCompare(b));
    if (mode === 'cheapest') {
      const price = n => metros[n]?.current_avg?.[fuel];
      return names.sort((a, b) => {
        const pa = price(a), pb = price(b);
        if (pa == null || pb == null) return (pa == null) - (pb == null) || a.localeCompare(b);
        return pa - pb || a.localeCompare(b);
      });
    }
    const featured = (priority || []).filter(n => metros[n]);
    return [...featured, ...names.filter(n => !featured.includes(n))];
  }

  // Google Maps search link for a station. GasBuddy gives no coordinates, so the
  // query is name + street + locality, pinned to Wisconsin.
  function mapsUrl(station) {
    const query = [station?.name, station?.address, 'WI'].filter(Boolean).join(', ');
    return 'https://www.google.com/maps/search/?api=1&query=' + encodeURIComponent(query);
  }

  // ── Home Heating tab (EIA weekly propane / heating oil, monthly natural gas) ──
  // Survey weeks run October–March; a "season" is named by its starting year, and
  // the boundary is July so a late-March point and the next October's point never
  // share one. ISO dates ('2026-03-30') and months ('2026-06') both parse.
  const MS_DAY = 864e5;
  function isoTime(date) {
    const m = /^(\d{4})-(\d{2})(?:-(\d{2}))?$/.exec(date || '');
    return m ? Date.UTC(+m[1], +m[2] - 1, m[3] ? +m[3] : 1) : NaN;
  }
  function seasonOf(date) {
    const m = /^(\d{4})-(\d{2})/.exec(date || '');
    if (!m) return null;
    const y = +m[1], mo = +m[2];
    return mo >= 7 ? y : y - 1;
  }
  function seasonLabel(startYear) {
    return `${startYear}–${String(startYear + 1).slice(-2)}`;
  }

  // Latest reading plus the comparisons the newsroom quotes. `yearAgo` is the
  // reading nearest 52 weeks earlier, within ±10 days, so a skipped survey week
  // doesn't silently compare against a different month. `inSeason` is whether the
  // latest reading is recent (≤ 21 days), i.e. the survey is currently running.
  function heatingSummary(series, nowMs) {
    if (!Array.isArray(series) || !series.length) return null;
    const pts = series.filter(p => p && typeof p.price === 'number' && !isNaN(isoTime(p.date)))
      .sort((a, b) => isoTime(a.date) - isoTime(b.date));
    if (!pts.length) return null;
    const latest = pts[pts.length - 1];
    const t = isoTime(latest.date);
    const prev = pts.length > 1 ? pts[pts.length - 2] : null;
    const target = t - 364 * MS_DAY;
    let yearAgo = null;
    for (const p of pts) {
      const gap = Math.abs(isoTime(p.date) - target);
      if (gap <= 10 * MS_DAY && (!yearAgo || gap < Math.abs(isoTime(yearAgo.date) - target))) yearAgo = p;
    }
    return {
      latest, prev, yearAgo,
      inSeason: nowMs - t <= 21 * MS_DAY,
      season: seasonOf(latest.date),
    };
  }

  // Points for one season, with `day` = days since 1 October of that season so two
  // winters can share an x-axis.
  function seasonPoints(series, startYear) {
    const oct1 = Date.UTC(startYear, 9, 1);
    return (series || [])
      .filter(p => p && typeof p.price === 'number' && seasonOf(p.date) === startYear)
      .map(p => ({ day: Math.round((isoTime(p.date) - oct1) / MS_DAY), price: p.price, date: p.date }))
      .sort((a, b) => a.day - b.day);
  }

  // "$828" style cost of a delivery. A 500-gallon propane tank is filled to 80%,
  // so the everyday "fill the tank" number is 400 gallons.
  function fillCost(pricePerGallon, gallons) {
    if (typeof pricePerGallon !== 'number' || typeof gallons !== 'number') return null;
    return Math.round(pricePerGallon * gallons);
  }

  // Common residential tank sizes and the delivery that "fills" each. Propane tanks
  // are filled to 80% (the rest is vapor space); heating-oil deliveries are quoted
  // as the tank's capacity, as before.
  const HEATING_TANKS = {
    propane: [{ gallons: 250, fill: 200 }, { gallons: 500, fill: 400 }, { gallons: 1000, fill: 800 }],
    heating_oil: [{ gallons: 275, fill: 275 }, { gallons: 330, fill: 330 }],
  };

  // Last winter's reading nearest the same day of the season (± `tol` days): the
  // honest "this week last year" for a chart that overlays two winters.
  function sameWeekLastSeason(prevPoints, day, tol = 10) {
    let best = null;
    for (const p of prevPoints || []) {
      const gap = Math.abs(p.day - day);
      if (gap <= tol && (!best || gap < Math.abs(best.day - day))) best = p;
    }
    return best;
  }

  // Headline for the Home Heating tab: the fuel whose year-over-year move is
  // largest in percent leads; the other fuel goes in the dek. `items` are
  // [{ label, sum }] with `sum` from heatingSummary().
  function heatingStory(items) {
    const ok = (items || []).filter(i => i && i.sum);
    if (!ok.length) return null;
    const pct = i => (i.sum.yearAgo ? Math.abs(i.sum.latest.price / i.sum.yearAgo.price - 1) : -1);
    const lead = ok.slice().sort((a, b) => pct(b) - pct(a))[0];
    const month = new Date(isoTime(lead.sum.latest.date)).getUTCMonth() + 1;
    // October-November: heading into winter; December-February: this winter; March: winding down.
    const phase = !lead.sum.inSeason ? '' : month === 10 || month === 11 ? ' heading into winter'
      : month === 12 || month <= 2 ? ' this winter' : ' as winter winds down';
    const move = i => {
      const d = i.sum.latest.price - i.sum.yearAgo.price;
      return Math.abs(d) < 0.005 ? 'about where it was a year ago' : `${centsText(d)} ${d > 0 ? 'higher' : 'lower'} than a year ago`;
    };
    const headline = lead.sum.yearAgo
      ? (lead.sum.inSeason ? `${lead.label} is ${move(lead)}${phase}` : `${lead.label} ended last winter ${move(lead).replace('than a year ago', 'than the winter before')}`)
      : `${lead.label} is $${lead.sum.latest.price.toFixed(2)} a gallon${phase}`;
    const other = ok.find(i => i !== lead && i.sum.yearAgo);
    const dek = [
      other ? `${other.label} is ${move(other)}.` : '',
      `Statewide dealer averages, week of ${shortDate(isoTime(lead.sum.latest.date))}.`,
    ].filter(Boolean).join(' ');
    return { lead: lead.label, headline, dek };
  }

  // ── Shared formatting ──
  const MONTHS =['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
  function shortDate(ms) {
    const d = new Date(ms);
    return `${MONTHS[d.getUTCMonth()]} ${d.getUTCDate()}`;
  }
  // A price difference the way a reporter would write it: "67¢", "$1.52".
  function centsText(diff) {
    const c = Math.round(Math.abs(diff) * 100);
    return c >= 100 ? '$' + (c / 100).toFixed(2) : c + '¢';
  }

  // ── Price Trends chart ──
  // Series are [{ t: ms, price }] sorted ascending. Wisconsin is WPR's own daily
  // statewide tracking (the reason the widget exists) and leads the chart; the
  // weekly EIA Midwest series is the benchmark. The chart used to do the reverse,
  // and its loudest number — "−5.3%" in green — described the Midwest from its May
  // peak while Wisconsin sat at a six-month high.
  const FUEL_PHRASE = { regular: 'regular gas', mid_grade: 'mid-grade', premium: 'premium', diesel: 'diesel' };

  // Value of a series at time t by linear interpolation; null outside its span.
  function valueAt(series, t) {
    if (!series || !series.length || t < series[0].t || t > series[series.length - 1].t) return null;
    let lo = 0, hi = series.length - 1;
    while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (series[mid].t <= t) lo = mid; else hi = mid; }
    const a = series[lo], b = series[hi];
    return b.t === a.t ? a.price : a.price + (b.price - a.price) * (t - a.t) / (b.t - a.t);
  }

  // Latest reading at or before t — the honest value for a weekly series in a tooltip.
  function readingAtOrBefore(series, t) {
    let best = null;
    for (const p of series || []) { if (p.t <= t) best = p; else break; }
    return best;
  }

  // Everything the chart says in words and tiles, computed once. `windowDays` is
  // the range shown (182 or 364); a series that doesn't cover it is described by
  // its first date rather than claiming a "12-month high" from five months of data.
  function trendStory(wi, mw, windowDays, fuel) {
    const leadIsWI = Array.isArray(wi) && wi.length >= 2;
    const lead = leadIsWI ? wi : mw;
    if (!Array.isArray(lead) || lead.length < 2) return null;
    const first = lead[0], last = lead[lead.length - 1];
    let low = first, high = first;
    for (const p of lead) { if (p.price < low.price) low = p; if (p.price > high.price) high = p; }
    const change = last.price - first.price;
    const mwLast = leadIsWI && Array.isArray(mw) && mw.length ? mw[mw.length - 1] : null;
    const gap = mwLast ? last.price - mwLast.price : null;
    const covers = (last.t - first.t) >= (windowDays - 10) * MS_DAY;
    const span = windowDays <= 200 ? 'six-month' : '12-month';
    // A record needs a record to beat: under two months of readings (a new
    // history, or the weeks after a change of sampling method) "the lowest since
    // Nov 21" only names the day tracking began, so it is reported as a change.
    const deep = covers || (last.t - first.t) >= 60 * MS_DAY;
    const isHigh = deep && last.price >= high.price - 0.0005 && change > 0.005;
    const isLow = deep && last.price <= low.price + 0.0005 && change < -0.005;
    const subject = `${leadIsWI ? 'Wisconsin' : 'Midwest'} ${FUEL_PHRASE[fuel] || fuel}`;
    const since = shortDate(first.t);
    const dir = change > 0 ? 'up' : 'down';

    let headline;
    if (isHigh) headline = covers ? `${subject} is at its ${span} high` : `${subject} is at its highest since ${since}`;
    else if (isLow) headline = covers ? `${subject} is at its ${span} low` : `${subject} is at its lowest since ${since}`;
    else if (Math.abs(change) < 0.005) headline = `${subject} is about where it was on ${since}`;
    else headline = `${subject} is ${dir} ${centsText(change)} since ${since}`;

    const parts = [];
    if (isHigh || isLow) parts.push(`${dir} ${centsText(change)} since ${since}`);
    if (gap != null) parts.push(Math.abs(gap) < 0.005
      ? 'level with the Midwest average'
      : `running ${centsText(gap)} ${gap > 0 ? 'above' : 'below'} the Midwest average`);
    if (!isHigh && !isLow && low.t !== last.t && low.t !== first.t) parts.push(`the low was $${low.price.toFixed(2)} on ${shortDate(low.t)}`);
    let dek = parts.length > 1 ? parts.slice(0, -1).join(', ') + ', and ' + parts[parts.length - 1] : (parts[0] || '');
    dek = dek ? dek.charAt(0).toUpperCase() + dek.slice(1) + '.' : '';

    return { leadIsWI, first, last, low, high, change, mwLast, gap, covers, isHigh, isLow, headline, dek };
  }

  // How many of Wisconsin's daily readings sat above the Midwest weekly line
  // (interpolated), counting only days the Midwest series covers.
  function gapShare(wi, mw) {
    let above = 0, total = 0;
    for (const p of wi || []) {
      const m = valueAt(mw, p.t);
      if (m == null) continue;
      total += 1;
      if (p.price > m + 0.005) above += 1;
    }
    return { above, total };
  }
  // A sentence for the dek when today's gap reverses the usual one; '' otherwise.
  function gapContext(share, gap) {
    if (!share || share.total < 14 || gap == null) return '';
    const frac = share.above / share.total;
    if (gap > 0.005 && frac < 0.4) return `Wisconsin was below the Midwest on ${share.total - share.above} of ${share.total} days in this stretch.`;
    if (gap < -0.005 && frac > 0.6) return `Wisconsin was above the Midwest on ${share.above} of ${share.total} days in this stretch.`;
    return '';
  }

  // The biggest seven-day move in a daily series: { from, to, change } where the
  // earlier reading is 5–10 days back (runs miss days). null under ~2 weeks of data.
  function sharpestWeek(series) {
    let best = null;
    for (const p of series || []) {
      const q = readingAtOrBefore(series, p.t - 7 * MS_DAY);
      if (!q || p.t - q.t > 10 * MS_DAY || p.t - q.t < 5 * MS_DAY) continue;
      const change = p.price - q.price;
      if (!best || Math.abs(change) > Math.abs(best.change)) best = { from: q, to: p, change };
    }
    return best;
  }
  // When an equally large same-direction weekly move last happened before `move`,
  // in the full history: its end time, or null if there was none ("fastest yet").
  function lastMoveAsBig(series, move) {
    if (!move) return null;
    let found = null;
    for (const p of series || []) {
      if (p.t >= move.from.t) break;
      const q = readingAtOrBefore(series, p.t - 7 * MS_DAY);
      if (!q || p.t - q.t > 10 * MS_DAY || p.t - q.t < 5 * MS_DAY) continue;
      const c = p.price - q.price;
      if (Math.sign(c) === Math.sign(move.change) && Math.abs(c) >= Math.abs(move.change) - 0.0005) found = p.t;
    }
    return found;
  }

  // ── Metro map ──
  // City coordinates for the scraped cities (CITIES in scrape_gas_prices.py).
  // The data contract test fails if the scraper gains a city that isn't here.
  const CITY_COORDS = {
    'Wausau': [44.959, -89.630], 'Stevens Point': [44.524, -89.574],
    'Wisconsin Rapids': [44.384, -89.817], 'Marshfield': [44.669, -90.172],
    'Rhinelander': [45.637, -89.412], 'Merrill': [45.180, -89.683],
    'Mosinee': [44.793, -89.703], 'Antigo': [45.140, -89.152],
    'Weston': [44.891, -89.548], 'Tomahawk': [45.471, -89.730],
    'Medford': [45.139, -90.340], 'Minocqua': [45.871, -89.711],
    'Shawano': [44.782, -88.609], 'Waupaca': [44.358, -89.086],
    'Eau Claire': [44.811, -91.498], 'Green Bay': [44.519, -88.020],
    'Appleton': [44.262, -88.415], 'Madison': [43.073, -89.401],
    'Milwaukee': [43.039, -87.906], 'La Crosse': [43.801, -91.240],
    'Fond du Lac': [43.775, -88.439], 'Janesville': [42.683, -89.019],
    'Kenosha': [42.585, -87.821], 'Oshkosh': [44.025, -88.543],
    'Racine': [42.726, -87.783], 'Sheboygan': [43.751, -87.714],
    'Superior': [46.721, -92.104], 'Waukesha': [43.012, -88.232],
  };
  // Towns listed and mapped but left out of the statewide average (must match
  // LOCAL_ONLY_CITIES in scrape_gas_prices.py; a pytest checks). The Metro tab
  // says how many cities the average covers.
  const LOCAL_ONLY = ['Weston', 'Tomahawk', 'Medford', 'Minocqua', 'Shawano', 'Waupaca'];
  // The towns ringed as "Central Wisconsin" on the map — WPR's home region.
  const CENTRAL_WI = ['Wausau', 'Mosinee', 'Merrill', 'Stevens Point', 'Wisconsin Rapids', 'Marshfield', 'Antigo'];

  // The projection docs/wi-outline.js was drawn with (scripts/build-wi-outline.py).
  function projectWI(lat, lon, proj) {
    return [proj.pad + (lon * proj.k - proj.minX) * proj.s, proj.pad + (proj.maxY - lat) * proj.s];
  }

  // Diverging classes around the state average: one question, above or below.
  // Gray means "about the same" (within 5¢); never a hue at the midpoint.
  const PRICE_BINS = ['15¢+ below', '5–15¢ below', 'within 5¢', '5–15¢ above', '15¢+ above'];
  function priceBin(price, average) {
    const c = Math.round((price - average) * 100);   // whole cents, so edges don't wobble on float noise
    if (c <= -15) return 0;
    if (c < -5) return 1;
    if (c <= 5) return 2;
    if (c < 15) return 3;
    return 4;
  }

  // Metros for one fuel, cheapest first, each with its bin.
  function rankMetros(metros, fuel, average) {
    return Object.entries(metros || {})
      .filter(([, m]) => typeof m?.current_avg?.[fuel] === 'number')
      .map(([name, m]) => ({ name, price: m.current_avg[fuel], bin: priceBin(m.current_avg[fuel], average) }))
      .sort((a, b) => a.price - b.price || a.name.localeCompare(b.name));
  }

  // How many of the n priciest metros sit in the ringed central region.
  function centralShare(ranked, n = 6) {
    const top = ranked.slice(-n);
    return { count: top.filter(m => CENTRAL_WI.includes(m.name)).length, of: top.length };
  }

  // ── Newsroom notes on the trend chart ──
  // docs/annotations.json is edited by hand: [{ "date": "YYYY-MM-DD", "text": "...",
  // "fuels": ["regular", ...] (optional, default all) }]. Anything malformed is
  // skipped here (and fails the data contract test), never drawn.
  const NOTE_MAX = 80;
  function validNote(n) {
    // The round trip rejects impossible dates like 2026-02-30, which Date.UTC would roll over.
    return !!n && typeof n.date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(n.date)
      && new Date(isoTime(n.date)).toISOString().slice(0, 10) === n.date
      && typeof n.text === 'string' && n.text.trim().length > 0 && n.text.length <= NOTE_MAX
      && (n.fuels === undefined || (Array.isArray(n.fuels) && n.fuels.every(f => FUELS.includes(f))));
  }
  function notesInWindow(notes, startMs, endMs, fuel) {
    return (Array.isArray(notes) ? notes : [])
      .filter(validNote)
      .filter(n => !n.fuels || n.fuels.includes(fuel))
      .map(n => ({ t: isoTime(n.date), text: n.text.trim() }))
      .filter(n => n.t >= startMs && n.t <= endMs)
      .sort((a, b) => a.t - b.t);
  }

  // ── Fill-up calculator ──
  // Typical usable tank sizes, in gallons. A reader's own tank will differ; the
  // widget says these are typical.
  const VEHICLES = [
    // mpg: a typical combined figure for the class (trip cost); like the tank
    // sizes, a round number the calculator states, not any one model's rating.
    { key: 'compact', label: 'Compact car', gallons: 12, mpg: 33 },
    { key: 'sedan', label: 'Midsize sedan', gallons: 15, mpg: 28 },
    { key: 'suv', label: 'SUV', gallons: 19, mpg: 24 },
    { key: 'pickup', label: 'Pickup', gallons: 26, mpg: 19 },
  ];
  const dollars = v => Math.round(v * 100) / 100;
  // What filling up costs in one city today, and against a week ago (the city's
  // own history, same source), the cheapest listed station, and a year ago
  // (`yearChange`: dollars a gallon, from midwestYear() — our per-city history
  // is shorter than a year).
  function fillUp({ metros, history, yearChange, city, fuel, gallons }) {
    const m = metros?.[city];
    const price = m?.current_avg?.[fuel];
    if (typeof price !== 'number' || !(gallons > 0)) return null;
    const cost = dollars(price * gallons);

    let week = null;
    const keys = sortedHistoryKeys(history);
    if (keys.length) {
      const m = methodOf(history[keys[keys.length - 1]]);
      const series = keys.filter(k => methodOf(history[k]) === m)
        .map(k => ({ t: historyKeyTime(k), price: history[k]?.[city]?.[fuel] }))
        .filter(p => typeof p.price === 'number');
      const lastT = historyKeyTime(keys[keys.length - 1]);
      const p = readingAtOrBefore(series, lastT - 7 * MS_DAY);
      if (p && lastT - p.t <= 10 * MS_DAY) week = { t: p.t, diff: dollars(cost - p.price * gallons) };
    }

    const st = (m.stations || []).filter(s => typeof s.prices?.[fuel] === 'number')
      .sort((a, b) => a.prices[fuel] - b.prices[fuel])[0];
    const cheapest = st ? { name: st.name, address: st.address || '', price: st.prices[fuel], save: dollars(cost - st.prices[fuel] * gallons) } : null;

    const year = typeof yearChange === 'number' ? dollars(yearChange * gallons) : null;
    return { city, price, gallons, cost, week, cheapest, year };
  }

  // ── Shopping around ──
  // What the gap between a city's cheapest and priciest station is worth on one
  // tank. `low`/`high` are across the stations GasBuddy returned nearest the city
  // center that reported the fuel (`station_count`), so a city needs at least
  // SHOP_MIN_STATIONS of them for the gap to mean anything; carried-forward
  // (stale) cities are left out. Sorted biggest saving first.
  const SHOP_MIN_STATIONS = 5, SHOP_WORTH_CENTS = 10;
  function shoppingSavings(metros, fuel, gallons) {
    const rows = [];
    for (const [city, m] of Object.entries(metros || {})) {
      const lo = m?.low?.[fuel], hi = m?.high?.[fuel], n = m?.station_count?.[fuel];
      if (m?.stale || typeof lo !== 'number' || typeof hi !== 'number' || !(n >= SHOP_MIN_STATIONS)) continue;
      const cents = Math.round(hi * 100) - Math.round(lo * 100);
      if (cents < 0) continue;
      rows.push({ city, low: lo, high: hi, stations: n, cents, save: dollars(cents * gallons / 100) });
    }
    return rows.sort((a, b) => b.cents - a.cents || (a.city < b.city ? -1 : 1));
  }
  // One sentence naming where the gap is widest. Says so plainly when no city has
  // a gap worth a detour.
  function shoppingStory(rows) {
    if (!rows || !rows.length) return null;
    const usd = v => '$' + v.toFixed(2);
    const top = rows.filter(r => r.cents >= SHOP_WORTH_CENTS).slice(0, 3);
    if (!top.length) return `Stations are within ${centsText(rows[0].cents / 100)} a gallon of each other in every city today, so shopping around saves little.`;
    const [a, ...rest] = top;
    return `Shopping around pays most in ${a.city}, where the cheapest and priciest stations are ${centsText(a.cents / 100)} a gallon apart (${usd(a.save)} on this tank)`
      + (rest.length ? `, then ${rest.map(r => `${r.city} (${usd(r.save)})`).join(' and ')}` : '') + '.';
  }

  // ── Map time-lapse ──
  // One frame per history day for the last `days` days: each metro's price and
  // bin against that day's statewide average. Stale cities are left out of the
  // history file, so a metro missing on a day shows its latest reading from the
  // previous week (marked `carried`); older than that it is absent from the frame.
  function mapFrames(history, fuel, days = 60) {
    const keys = sortedHistoryKeys(history);
    if (!keys.length) return [];
    const lastT = historyKeyTime(keys[keys.length - 1]);
    const latest = {};               // city -> { t, price } as of the frame being built
    const frames = [];
    for (const k of keys) {
      const t = historyKeyTime(k), day = history[k] || {};
      for (const [name, v] of Object.entries(day)) {
        if (name !== 'statewide' && typeof v?.[fuel] === 'number') latest[name] = { t, price: v[fuel] };
      }
      const avg = day.statewide?.[fuel];
      if (t < lastT - (days - 1) * MS_DAY || typeof avg !== 'number') continue;
      const metros = {};
      for (const [name, r] of Object.entries(latest)) {
        if (t - r.t > 7 * MS_DAY) continue;
        metros[name] = { price: r.price, bin: priceBin(r.price, avg), carried: r.t !== t };
      }
      frames.push({ key: k, t, avg, metros });
    }
    return frames;
  }

  // ── Statewide tab headline ──
  // `series` is WPR's daily statewide reading for one fuel, [{ t: ms, price }]
  // sorted ascending: the same source as the header price and the 30-day chart
  // under the headline, so the three can't disagree.
  // ── Single-city view (?city=Wausau) ──
  // Which metro a ?city= value names: case-insensitive, with "-" or "_" for the
  // spaces ("stevens-point"). null for anything that isn't a scraped city.
  function matchCity(metros, value) {
    const want = String(value || '').toLowerCase().replace(/[-_+]/g, ' ').trim();
    return want ? (Object.keys(metros || {}).find(n => n.toLowerCase() === want) || null) : null;
  }
  // Where one city stands today: its average, the gap to the state average in
  // cents, and its rank among the metros with a price (1 = cheapest; ties share
  // the better rank). null when the city has no price for this fuel.
  function cityStanding(metros, stateAvg, city, fuel) {
    const price = metros?.[city]?.current_avg?.[fuel];
    if (typeof price !== 'number') return null;
    const all = Object.keys(metros).map(n => metros[n]?.current_avg?.[fuel]).filter(v => typeof v === 'number');
    const rank = all.filter(v => v < price - 0.0005).length + 1;
    const gap = typeof stateAvg === 'number' ? Math.round((price - stateAvg) * 100) : null;
    const where = gap == null ? '' : gap === 0 ? 'level with the state average'
      : `${centsText(gap / 100)} ${gap > 0 ? 'above' : 'below'} the state average`;
    return { price, gap, rank, total: all.length, where };
  }

  // ── Where prices are heading: last week's wholesale move ──
  // eia_context.json["wholesale"] holds EIA's daily Gulf Coast spot price for
  // gasoline and diesel as two averages: the last five trading days (`price`)
  // and the five before (`prior`). Averages, because one day against one day put
  // a one-day spike straight into the figure. A move of 5 cents or more is worth
  // telling readers about: measured over five years on those averages
  // (2026-12-12), the Midwest pump average moved the same way the following week
  // about 2 times in 3 (66% gasoline, 70% diesel). Mid-grade and premium follow
  // gasoline. Null when the move is smaller, the price is more than
  // WHOLESALE_KEEP_DAYS older than today's station prices (EIA publishes it a
  // few days late), or the block has no `prior` (written before 2026-12-12).
  const WHOLESALE_MIN_CENTS = 5, WHOLESALE_KEEP_DAYS = 10;
  function wholesaleOutlook(context, fuel, todayKey) {
    const kind = fuel === 'diesel' ? 'diesel' : 'gasoline';
    const w = context?.wholesale?.[kind];
    if (!w || typeof w.price !== 'number' || typeof w.prior !== 'number') return null;
    const age = eiaAge(w.as_of, todayKey);
    if (age == null || age > WHOLESALE_KEEP_DAYS) return null;
    const c = Math.round(w.price * 100) - Math.round(w.prior * 100);
    if (Math.abs(c) < WHOLESALE_MIN_CENTS) return null;
    const amount = centsText(c / 100), to = shortDate(isoTime(w.as_of));
    return {
      c, kind, asOf: w.as_of,
      short: `Wholesale ${kind} ${c > 0 ? 'rose' : 'fell'} ${amount} in the week to ${to}; pump prices usually follow`,
      text: `Wholesale ${kind} on the Gulf Coast averaged ${amount} a gallon ${c > 0 ? 'more' : 'less'} in the week to ${to} than the week before, according to the EIA. ` +
        'Over the past five years, Midwest pump prices moved the same way the following week about 2 times in 3.',
    };
  }

  // ── What's in a gallon ──
  // Splits today's Wisconsin average into what can be stated as fact: crude oil
  // (WTI per barrel / 42 gallons), the two taxes, and everything else. The
  // "everything else" is deliberately one part: EIA's wholesale prices are for
  // the Gulf Coast, not the terminals Wisconsin stations buy from, so a
  // refining-vs-retail split here would be invented.
  // Taxes, cents per gallon (checked 2026-12-11): federal 18.4 gasoline / 24.4
  // diesel, unchanged since 1993 (EIA); Wisconsin 30.9 motor fuel tax (unchanged
  // since 2006) + 2.0 petroleum inspection fee (Wis. Stat. 168.12). Update these
  // if either changes - Congress had gas-tax-holiday bills in committee in 2026.
  const FUEL_TAXES = {
    gasoline: { federal: 18.4, state: 32.9 },
    diesel: { federal: 24.4, state: 32.9 },
  };
  const GALLONS_PER_BARREL = 42;
  function gallonBreakdown(context, fuel, price, todayKey) {
    if (!context || typeof context.wti !== 'number' || typeof price !== 'number') return null;
    const age = eiaAge(context.wti_as_of, todayKey);
    if (age == null || age > EIA_KEEP_DAYS) return null;
    const tax = FUEL_TAXES[fuel === 'diesel' ? 'diesel' : 'gasoline'];
    const total = Math.round(price * 100);
    const crude = Math.round(context.wti / GALLONS_PER_BARREL * 100);
    const federal = Math.round(tax.federal), state = Math.round(tax.state);
    const rest = total - crude - federal - state;
    if (rest <= 0 || crude <= 0) return null;       // crude and pump prices out of step: no honest split
    const part = (key, label, cents) => ({ key, label, cents, share: Math.round(cents / total * 100) });
    const parts = [
      part('crude', 'Crude oil', crude),
      part('rest', 'Refining, delivery and the station', rest),
      part('state', 'Wisconsin tax', state),
      part('federal', 'Federal tax', federal),
    ];
    const m = c => centsText(c / 100);
    return {
      total, parts, tax, wti: context.wti, wtiAsOf: context.wti_as_of,
      text: `Of the ${m(total)} Wisconsin drivers pay for a gallon of ${FUEL_PHRASE[fuel] || fuel}, about ${m(crude)} is the cost of crude oil, ` +
        `${m(state + federal)} is state and federal tax, and ${m(rest)} covers refining, delivery and the station.`,
    };
  }

  // ── Holiday travel line ──
  // In the two weeks before a driving holiday: how far off it is, what a tank
  // costs at today's Wisconsin average, and how Midwest prices compare with a
  // year ago (EIA; WPR's own year-ago needs a year of in-town readings). Null
  // outside those windows. `parts` are short phrases for one scannable line;
  // `text` is the same thing as a sentence.
  const HOLIDAY_LEAD_DAYS = 14;
  const nthWeekday = (y, month, weekday, n) => Date.UTC(y, month, 1 + ((weekday - new Date(Date.UTC(y, month, 1)).getUTCDay() + 7) % 7) + 7 * (n - 1));
  const HOLIDAYS = [
    // Last Monday of May = the Monday before June's first Monday.
    ['Memorial Day', y => nthWeekday(y, 5, 1, 1) - 7 * MS_DAY],
    ['July Fourth', y => Date.UTC(y, 6, 4)],
    ['Labor Day', y => nthWeekday(y, 8, 1, 1)],
    ['Thanksgiving', y => nthWeekday(y, 10, 4, 4)],
    ['Christmas', y => Date.UTC(y, 11, 25)],
  ];
  function holidayLine({ todayKey, price, fuel, gallons, context }) {
    const t = historyKeyTime(todayKey);
    if (isNaN(t) || typeof price !== 'number' || !(gallons > 0)) return null;
    const year = new Date(t).getUTCFullYear();
    for (const [name, when] of HOLIDAYS) {
      const days = Math.round((when(year) - t) / MS_DAY);
      if (days < 0 || days > HOLIDAY_LEAD_DAYS) continue;
      const lead = days === 0 ? `${name} is today` : days === 1 ? `${name} is tomorrow` : `${name} is ${days} days away`;
      const cost = '$' + Math.round(price * gallons);
      const what = FUEL_PHRASE[fuel] || 'gas';
      const parts = [lead, `${gallons}-gal fill-up about ${cost}`];
      let text = `${lead}. Filling a ${gallons}-gallon tank with ${what} costs about ${cost} at Wisconsin's average price.`;
      const yr = midwestYear(context, fuel, todayKey);
      if (yr && yr.c !== 0) {
        const dir = yr.c > 0 ? 'up' : 'down', word = yr.c > 0 ? 'higher' : 'lower';
        const tank = Math.abs(yr.c) * gallons / 100;
        const tankText = tank >= 1 ? '$' + Math.round(tank) : Math.round(tank * 100) + '¢';
        parts.push(`Midwest ${dir} ${centsText(yr.diff)} on last year`);
        text += ` Across the Midwest, prices are ${centsText(yr.diff)} a gallon ${word} than a year ago, about ${tankText} ${yr.c > 0 ? 'more' : 'less'} a tank, according to the EIA.`;
      }
      return { holiday: name, days, parts, text };
    }
    return null;
  }

  // File name for a downloaded chart image: what it shows and the day of its
  // data, so a folder of them sorts and nobody has to open one to know what it
  // is. "wpr-stevens-point-mid-grade-30-days-2026-12-11.png"
  function chartFileName({ place, fuel, kind, dateKey }) {
    const slug = v => String(v || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
    const t = historyKeyTime(dateKey);
    const day = isNaN(t) ? '' : new Date(t).toISOString().slice(0, 10);
    return ['wpr', slug(place) || 'wisconsin', slug(fuel), slug(kind), day].filter(Boolean).join('-') + '.png';
  }

  // ── Station track record ──
  // `record` is written by the scraper (station_records(): days this station had
  // the city's lowest regular price, alone or tied, of the days recorded in the
  // last 30). Said only for a station that was lowest on at least half of them,
  // and only with three weeks of days behind it.
  const RECORD_MIN_DAYS = 21;
  function stationRecord(record) {
    const n = record?.low_days, m = record?.days;
    if (!Number.isInteger(n) || !Number.isInteger(m) || m < RECORD_MIN_DAYS || n > m || n * 2 < m) return null;
    return {
      short: `lowest ${n} of ${m} days`,
      text: `Had the lowest regular price among the stations nearest the city center, alone or tied, on ${n} of the ${m} days WPR recorded in the past month.`,
    };
  }

  // ── Best day of the week ──
  // Does a weekday run cheaper? Each day is compared with the average of the seven
  // days centered on it (so a rising or falling month does not masquerade as a
  // weekday effect), and the gaps are averaged by weekday. Nothing is returned
  // until every weekday has `minWeeks` readings; a weekday is named only when its
  // average gap shows as a cent or more AND it ran that way in two weeks of three.
  // Otherwise the honest finding is that no day has been reliably cheaper.
  const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
  const WEEKDAY_MIN_WEEKS = 12, WEEKDAY_MIN_SHARE = 2 / 3;
  function weekdayPattern(series, minWeeks = WEEKDAY_MIN_WEEKS) {
    const byDay = new Map((series || []).filter(p => typeof p.price === 'number').map(p => [Math.round(p.t / MS_DAY), p.price]));
    const gaps = WEEKDAYS.map(() => []);
    for (const [d, price] of byDay) {
      const near = [];
      for (let k = -3; k <= 3; k++) if (byDay.has(d + k)) near.push(byDay.get(d + k));
      if (near.length < 6) continue;
      gaps[new Date(d * MS_DAY).getUTCDay()].push((price - near.reduce((a, b) => a + b, 0) / near.length) * 100);
    }
    const weeks = Math.min(...gaps.map(g => g.length));
    if (weeks < minWeeks) return null;
    const days = gaps.map((g, dow) => {
      const mean = g.reduce((a, b) => a + b, 0) / g.length;
      return { dow, name: WEEKDAYS[dow], n: g.length, mean, c: Math.round(mean),
        below: g.filter(v => v < 0).length / g.length, above: g.filter(v => v > 0).length / g.length };
    });
    const low = days.reduce((a, b) => (b.mean < a.mean ? b : a)), high = days.reduce((a, b) => (b.mean > a.mean ? b : a));
    return { weeks, days,
      cheapest: low.c <= -1 && low.below >= WEEKDAY_MIN_SHARE ? low : null,
      priciest: high.c >= 1 && high.above >= WEEKDAY_MIN_SHARE ? high : null };
  }
  function weekdayStory(p, fuel, place = 'Wisconsin') {
    if (!p) return null;
    const what = `${place} ${(FUEL_PHRASE[fuel] || fuel)}`, c = n => `${Math.abs(n)}¢`;
    if (!p.cheapest && !p.priciest) return `No day of the week has been reliably cheaper for ${what} over the past ${p.weeks} weeks.`;
    const parts = [];
    if (p.cheapest) parts.push(`about ${c(p.cheapest.c)} below its weekly average on ${p.cheapest.name}s`);
    if (p.priciest) parts.push(`about ${c(p.priciest.c)} above it on ${p.priciest.name}s`);
    return `Over the past ${p.weeks} weeks, ${what} has run ${parts.join(' and ')}.`.replace('above it on', p.cheapest ? 'above it on' : 'above its weekly average on');
  }

  // ── Trip cost (fill-up calculator) ──
  // Road miles between two tracked cities, from docs/road-miles.js (generated by
  // scripts/build-road-miles.py: OpenStreetMap roads, city center to city center).
  function roadMiles(table, a, b) {
    if (!table || !a || !b || a === b) return null;
    const v = table[a < b ? `${a}|${b}` : `${b}|${a}`];
    return typeof v === 'number' && v > 0 ? v : null;
  }
  // What the drive costs in fuel: miles / the vehicle's typical mpg, at the
  // starting city's average. `there` compares the destination's average, in
  // displayed cents, so "fill up before you leave" is only said when it is true
  // (5 cents or more, and neither figure carried forward from an earlier day).
  const TRIP_MIN_GAP_CENTS = 5;
  function tripCost({ metros, table, from, to, fuel, mpg }) {
    const miles = roadMiles(table, from, to);
    const price = metros?.[from]?.current_avg?.[fuel];
    if (miles == null || typeof price !== 'number' || !(mpg > 0)) return null;
    const gallons = miles / mpg, cost = dollars(gallons * price);
    const dest = metros?.[to], destPrice = dest?.current_avg?.[fuel];
    let there = null;
    if (typeof destPrice === 'number' && !dest.stale && !metros[from].stale) {
      const c = Math.round(destPrice * 100) - Math.round(price * 100);
      if (Math.abs(c) >= TRIP_MIN_GAP_CENTS) there = { price: destPrice, c, save: dollars(Math.abs(c) / 100 * gallons) };
    }
    return { from, to, miles, gallons, price, cost, round: dollars(cost * 2), there };
  }

  // A chart's figures as CSV text (RFC 4180: CRLF rows, quotes doubled). Text that
  // a spreadsheet would run as a formula (station and city names are scraped) is
  // defused with a leading apostrophe; numbers are left alone.
  function toCsv(head, rows) {
    const cell = v => {
      if (v == null) return '';
      let s = String(v);
      if (typeof v !== 'number' && /^[=+\-@\t\r]/.test(s) && !/^-?\d+(\.\d+)?$/.test(s)) s = "'" + s;
      return /[",\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
    };
    return [head, ...rows].map(r => r.map(cell).join(',')).join('\r\n') + '\r\n';
  }

  // ── "Change since…" rows (Statewide tab, newsletter card) ──
  // Yesterday, a week and a month come from WPR's own daily series (the header's
  // figure, same sampling method); a period that series can't reach yet has no
  // row. The year is EIA's weekly Midwest average against the same week last
  // year (midwestYear): WPR's in-town record is younger than a year, and it is
  // the region's figure, so every caller labels it. (AAA supplied these until
  // its site shut out scrapers on 2026-12-04; it was retired on 2026-12-11.)
  const EIA_KEEP_DAYS = 14;
  // Days from an EIA survey date (ISO) to a history key; null if either is bad.
  function eiaAge(iso, todayKey) {
    const a = isoTime(iso), b = historyKeyTime(todayKey);
    return isNaN(a) || isNaN(b) ? null : Math.round((b - a) / MS_DAY);
  }
  const eiaRecent = (b, todayKey) => {
    const age = b && typeof b.price === 'number' ? eiaAge(b.as_of, todayKey) : null;
    return age != null && age <= EIA_KEEP_DAYS;
  };
  // The Midwest's year-over-year change for one fuel, from eia_context.json:
  // { now, then, diff (dollars), c (cents) }. null when the survey is more than
  // two weeks older than today's prices or has no same-week reading last year.
  function midwestYear(context, fuel, todayKey) {
    const b = context?.midwest?.[fuel];
    if (!eiaRecent(b, todayKey) || typeof b.year_ago !== 'number') return null;
    return { now: b.price, then: b.year_ago, diff: b.price - b.year_ago, c: Math.round((b.price - b.year_ago) * 100) };
  }
  // Wisconsin's average beside EIA's weekly Midwest and U.S. averages (this
  // replaced a neighboring-states line). Wisconsin is WPR's
  // station average, the other two are a weekly survey: callers say so.
  // { points: [{code, name, price, me?}], weekOf, text } or null without at
  // least one recent benchmark.
  function regionCompare({ wi, context, fuel, todayKey }) {
    if (typeof wi !== 'number') return null;
    const points = [{ code: 'WI', name: 'Wisconsin', price: wi, me: true }];
    const parts = [];
    let asOf = null;
    for (const [key, code, name, the] of [['midwest', 'Midwest', 'Midwest average', 'the Midwest'], ['national', 'U.S.', 'U.S. average', 'the U.S.']]) {
      const b = context?.[key]?.[fuel];
      if (!eiaRecent(b, todayKey)) continue;
      points.push({ code, name, price: b.price });
      asOf = asOf || b.as_of;
      // From the cents a reader sees ($3.08 and $3.46 are 38¢ apart, not 39¢).
      const c = Math.round(wi * 100) - Math.round(b.price * 100);
      parts.push(c === 0 ? `level with ${the}` : `${centsText(c / 100)} ${c > 0 ? 'above' : 'below'} ${the}`);
    }
    if (points.length < 2) return null;
    // Next door: Minnesota and the Chicago area, where EIA surveys them (gasoline
    // only). Points on the line, not part of the sentence - it would run long.
    for (const [key, code, name] of [['minnesota', 'MN', 'Minnesota'], ['chicago', 'Chicago', 'Chicago area']]) {
      const b = context?.nearby?.[key]?.[fuel];
      if (eiaRecent(b, todayKey)) points.push({ code, name, price: b.price, extra: true });
    }
    return { points, weekOf: shortDate(isoTime(asOf)), text: parts.join(', ') };
  }
  function changeLadder({ series, context, fuel, todayKey }) {
    const last = Array.isArray(series) && series.length ? series[series.length - 1] : null;
    const cents = (now, then) => Math.round((now - then) * 100);
    const own = (days, slack) => {
      if (!last) return null;
      const p = readingAtOrBefore(series, last.t - days * MS_DAY + MS_DAY / 2);
      const back = p ? (last.t - p.t) / MS_DAY : null;
      return p && back >= days - 0.5 && back <= days + slack + 0.5 ? p : null;
    };
    const rows = [];
    for (const [key, label, days, slack] of [['yesterday', 'Yesterday', 1, 0], ['week_ago', 'A week ago', 7, 3], ['month_ago', 'A month ago', 30, 3]]) {
      const p = own(days, slack);
      if (p) rows.push({ key, label, c: cents(last.price, p.price), then: p.price, source: 'wpr' });
    }
    const year = midwestYear(context, fuel, todayKey);
    if (year) rows.push({ key: 'year_ago', label: 'A year ago', c: year.c, then: year.then, source: 'eia' });
    return rows;
  }

  // ── Areas: whose average the Statewide tab and the header lead with ──
  // A reader near Wausau cares more about Central Wisconsin than about a figure
  // that is mostly Milwaukee and Madison. An area with `cities` is the plain mean
  // of those cities' averages: history keeps no station counts, and since every
  // city is the 20 stations nearest its center the weights would be near equal.
  // Members are cities tracked the whole time and in the statewide average too
  // (none of LOCAL_ONLY), so the area's line never jumps because a town joined.
  const AREAS = [
    { key: 'state', name: 'Wisconsin', avg: 'State Avg', short: 'State' },
    { key: 'central', name: 'Central Wisconsin', avg: 'Central Wis. Avg', short: 'Central Wis.', cities: CENTRAL_WI },
    { key: 'wausau', name: 'Wausau', avg: 'Wausau Avg', short: 'Wausau', cities: ['Wausau'] },
  ];
  // A member city that missed a day lends its reading from up to this many days
  // back (same sampling method only), as the map time-lapse does. Without it one
  // failed city would move a seven-city mean by cents that no pump moved.
  const AREA_BORROW_DAYS = 7;
  const mean3 = vals => Math.round(vals.reduce((a, b) => a + b, 0) / vals.length * 1000) / 1000;
  // [{ t, price, key }] for an area, oldest first. A day with a member still
  // missing after borrowing has no figure. One-city areas never borrow.
  function areaSeries(history, area, fuel) {
    const keys = sortedHistoryKeys(history), out = [];
    const borrow = area.cities && area.cities.length > 1 ? AREA_BORROW_DAYS : 0;
    keys.forEach((k, i) => {
      const day = history[k], t = historyKeyTime(k);
      let price;
      if (!area.cities) price = day?.statewide?.[fuel];
      else {
        const vals = [];
        for (const c of area.cities) {
          let v = day?.[c]?.[fuel];
          for (let j = i - 1; typeof v !== 'number' && j >= 0 && t - historyKeyTime(keys[j]) <= borrow * MS_DAY; j--) {
            if (methodOf(history[keys[j]]) === methodOf(day)) v = history[keys[j]]?.[c]?.[fuel];
          }
          if (typeof v !== 'number') return;
          vals.push(v);
        }
        price = mean3(vals);
      }
      if (typeof price === 'number') out.push({ t, price, key: k });
    });
    return out;
  }
  // Today's figures for an area from gas_prices.json: its average, the cheapest
  // and priciest station price, and the metros it covers. null when a member
  // city has no price for the fuel (the caller falls back to the state).
  function areaToday(data, area, fuel) {
    if (!area.cities) {
      const s = data?.statewide;
      return typeof s?.current_avg?.[fuel] === 'number'
        ? { price: s.current_avg[fuel], low: s.low?.[fuel] ?? null, high: s.high?.[fuel] ?? null, metros: data.metros || {} } : null;
    }
    const metros = {}, vals = [], lows = [], highs = [];
    for (const c of area.cities) {
      const m = data?.metros?.[c], v = m?.current_avg?.[fuel];
      if (typeof v !== 'number') return null;
      metros[c] = m; vals.push(v);
      if (typeof m.low?.[fuel] === 'number') lows.push(m.low[fuel]);
      if (typeof m.high?.[fuel] === 'number') highs.push(m.high[fuel]);
    }
    return { price: mean3(vals), low: lows.length ? Math.min(...lows) : null, high: highs.length ? Math.max(...highs) : null, metros };
  }

  // ── Is this normal for the time of year? ──
  // The last year of a weekly series, each week beside the same week in each of
  // the `years` before it: the lowest, the highest and their mean. Built for the
  // EIA Midwest series (WPR's own history is far too short). Not adjusted for
  // inflation, and every use says so. null without `years` full years behind it.
  const MS_YEAR = 365.25 * MS_DAY;
  function seasonalNorm(series, years = 5, weeks = 52) {
    if (!Array.isArray(series) || series.length < 2) return null;
    const last = series[series.length - 1], rows = [];
    for (const p of series) {
      if (p.t < last.t - weeks * 7 * MS_DAY) continue;
      const past = [];
      for (let k = 1; k <= years; k++) {
        const v = valueAt(series, p.t - k * MS_YEAR);
        if (v == null) return null;
        past.push({ year: new Date(p.t - k * MS_YEAR).getUTCFullYear(), price: v });
      }
      const prices = past.map(x => x.price);
      rows.push({ t: p.t, price: p.price, lo: Math.min(...prices), hi: Math.max(...prices),
        avg: prices.reduce((a, b) => a + b, 0) / prices.length, past });
    }
    return rows.length >= 2 ? rows : null;
  }
  const MONTHS_LONG = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  function seasonalStory(rows, fuel) {
    if (!rows || !rows.length) return null;
    const r = rows[rows.length - 1], d = new Date(r.t), n = r.past.length;
    const when = `${d.getUTCDate() <= 10 ? 'early ' : d.getUTCDate() <= 20 ? 'mid-' : 'late '}${MONTHS_LONG[d.getUTCMonth()]}`;
    const c = Math.round(r.price * 100) - Math.round(r.avg * 100);   // from the displayed cents
    const lo = r.past.reduce((a, x) => (x.price < a.price ? x : a)), hi = r.past.reduce((a, x) => (x.price > a.price ? x : a));
    const subject = `Midwest ${FUEL_PHRASE[fuel] || fuel}`;
    const headline = Math.abs(c) < 5 ? `${subject} is about where it usually is in ${when}`
      : `${subject} is ${centsText(c / 100)} ${c > 0 ? 'above' : 'below'} the usual for ${when}`;
    const dek = `$${r.price.toFixed(2)} a gallon the week of ${shortDate(r.t)}; the same week averaged $${r.avg.toFixed(2)} over the past ${n} years `
      + `($${lo.price.toFixed(2)} in ${lo.year} to $${hi.price.toFixed(2)} in ${hi.year}). Not adjusted for inflation.`;
    return { last: r, c, when, lo, hi, headline, dek, years: n,
      cheaperThan: r.past.filter(x => Math.round(r.price * 100) < Math.round(x.price * 100)).length,
      pricierThan: r.past.filter(x => Math.round(r.price * 100) > Math.round(x.price * 100)).length,
      weeksAbove: rows.filter(x => x.price > x.avg).length, weeks: rows.length };
  }

  // ── City-by-day grid (Metro tab) ──
  // Every city on every day of the last `days`, each against THAT day's statewide
  // average: who is reliably dear or cheap, and for how long. Same-method days
  // only. Rows run priciest to cheapest by their average gap; a city with no
  // reading on a day has a null cell (stale cities are not written to history).
  // A city read on fewer than four days in five (`full: false`, a town added
  // last week) sorts after the rest: two days' average is not a ranking.
  function heatGrid(history, fuel, days = 30) {
    const keys = sortedHistoryKeys(history);
    if (!keys.length) return null;
    const lastKey = keys[keys.length - 1], lastT = historyKeyTime(lastKey), m = methodOf(history[lastKey]);
    const cols = keys.filter(k => historyKeyTime(k) >= lastT - (days - 1) * MS_DAY && methodOf(history[k]) === m
      && typeof history[k]?.statewide?.[fuel] === 'number')
      .map(k => ({ key: k, t: historyKeyTime(k), avg: history[k].statewide[fuel] }));
    if (cols.length < 3) return null;
    const need = Math.max(3, Math.ceil(cols.length * 0.8));
    const names = new Set();
    for (const c of cols) for (const n of Object.keys(history[c.key])) if (n !== 'statewide' && n !== 'method' && typeof history[c.key][n]?.[fuel] === 'number') names.add(n);
    const rows = [...names].map(name => {
      const cells = cols.map(c => {
        const price = history[c.key][name]?.[fuel];
        return typeof price === 'number' ? { price, c: Math.round((price - c.avg) * 100), bin: priceBin(price, c.avg) } : null;
      });
      const have = cells.filter(Boolean);
      return { name, cells, n: have.length, full: have.length >= need, mean: have.reduce((a, x) => a + x.c, 0) / have.length,
        above: have.filter(x => x.c > 0).length, below: have.filter(x => x.c < 0).length };
    }).sort((a, b) => b.full - a.full || b.mean - a.mean || a.name.localeCompare(b.name));
    return rows.length ? { days: cols, rows } : null;
  }
  // The headline names the two ends; only cities read on most of the days count,
  // so a town tracked for two days can't lead.
  function heatStory(grid, fuel) {
    if (!grid) return null;
    const n = grid.days.length, full = grid.rows.filter(r => r.full);
    if (full.length < 2) return null;
    const top = full[0], bottom = full[full.length - 1];
    const cents = r => centsText(Math.round(r.mean) / 100);
    const everyAbove = full.filter(r => r.above === r.n).length, everyBelow = full.filter(r => r.below === r.n).length;
    const headline = top.mean >= 1 && bottom.mean <= -1
      ? `${top.name} has averaged ${cents(top)} above the state over ${n} days, ${bottom.name} ${cents(bottom)} below`
      : `City ${FUEL_PHRASE[fuel] || fuel} prices have stayed close to the state average for ${n} days`;
    const were = k => `${k} ${k === 1 ? 'city was' : 'cities were'}`;
    const dek = [`Each square is one city on one day, colored by its gap to that day's statewide average.`,
      everyAbove && everyBelow ? `${were(everyAbove)} above the state average every day and ${everyBelow} below it every day.`
        : everyAbove ? `${were(everyAbove)} above the state average every day.` : everyBelow ? `${were(everyBelow)} below the state average every day.` : '']
      .filter(Boolean).join(' ');
    return { top, bottom, days: n, everyAbove, everyBelow, headline, dek };
  }

  // ── Diesel against regular (Price Trends, diesel only) ──
  // The gap between EIA's weekly Midwest diesel and regular averages: the last
  // `years` as rows, with the window's average and widest week, the widest week
  // in the whole record, and the last earlier week at least as wide as now.
  function dieselGap(diesel, regular, years = 5) {
    if (!Array.isArray(diesel) || !Array.isArray(regular)) return null;
    const reg = new Map(regular.map(p => [p.t, p.price]));
    const all = diesel.filter(p => reg.has(p.t)).map(p => ({ t: p.t, price: p.price, regular: reg.get(p.t), gap: p.price - reg.get(p.t) }));
    if (all.length < 2) return null;
    const last = all[all.length - 1], rows = all.filter(p => p.t >= last.t - years * MS_YEAR);
    if (rows.length < 2 || last.t - rows[0].t < (years - 0.1) * MS_YEAR) return null;
    const widest = arr => arr.reduce((a, p) => (p.gap > a.gap ? p : a));
    let since = null;
    for (let i = all.length - 2; i >= 0; i--) if (all[i].gap >= last.gap - 0.0005) { since = all[i]; break; }
    return { rows, last, years, avg: rows.reduce((a, p) => a + p.gap, 0) / rows.length,
      widest: widest(rows), record: widest(all), since, firstYear: new Date(all[0].t).getUTCFullYear() };
  }
  // `wi`: Wisconsin's averages today ({ diesel, regular }, WPR's own), optional.
  function dieselGapStory(g, wi) {
    if (!g) return null;
    const r = g.last, y = t => new Date(t).getUTCFullYear();
    const c = Math.round(r.price * 100) - Math.round(r.regular * 100), usual = Math.round(g.avg * 100);   // displayed cents
    const text = v => centsText(v / 100), week = t => `${shortDate(t)}, ${y(t)}`;
    const headline = `Midwest diesel costs ${text(c)} more than regular`
      + (c >= usual * 2 ? ', more than twice the usual gap' : c - usual >= 10 ? `, ${text(c - usual)} more than usual`
        : usual - c >= 10 ? `, ${text(usual - c)} less than usual` : ', about the usual gap');
    const wide = Math.round(g.widest.price * 100) - Math.round(g.widest.regular * 100), isRecord = g.record.t === g.widest.t;
    const wiC = wi && typeof wi.diesel === 'number' && typeof wi.regular === 'number'
      ? Math.round(wi.diesel * 100) - Math.round(wi.regular * 100) : null;
    const dek = `The gap averaged ${text(usual)} over the past ${g.years} years and was widest at ${text(wide)} the week of ${week(g.widest.t)}`
      + (isRecord ? `, the most in EIA's weekly figures back to ${g.firstYear}.` : '.')
      + (wiC != null ? ` In Wisconsin today it is ${text(wiC)}, by WPR's tracking.` : '');
    return { c, usual, wide, wiC, isRecord, headline, dek };
  }

  function dateSince(t, lastT) {
    const d = new Date(t);
    return lastT - t > 300 * MS_DAY ? `${MONTHS[d.getUTCMonth()]} ${d.getUTCDate()}, ${d.getUTCFullYear()}` : shortDate(t);
  }
  // `place` names whose series it is: the state by default, or one city for the
  // single-city view (?city=Wausau).
  function statewideStory(series, fuel, place = 'Wisconsin') {
    if (!Array.isArray(series) || series.length < 1) return null;
    const last = series[series.length - 1];
    // A comparison only counts when the reading really is about that far back.
    const back = (days, minDays) => {
      const p = readingAtOrBefore(series, last.t - days * MS_DAY);
      return p && last.t - p.t <= (days + 3) * MS_DAY && last.t - p.t >= minDays * MS_DAY ? p : null;
    };
    const wk = back(7, 5), mo = back(30, 25);
    const cents = p => (p ? Math.round((last.price - p.price) * 100) : null);
    const c7 = cents(wk), c30 = cents(mo);

    // "Highest since …": the latest earlier reading at or above today's, if it
    // is at least two weeks back; none at all means the highest we've recorded.
    const first = series[0];
    let extreme = null;
    for (const kind of ['high', 'low']) {
      let since = null;
      for (let i = series.length - 2; i >= 0; i--) {
        const p = series[i];
        if (kind === 'high' ? p.price >= last.price - 0.0005 : p.price <= last.price + 0.0005) { since = p; break; }
      }
      if (since && last.t - since.t >= 14 * MS_DAY) { extreme = { kind, since: since.t }; break; }
      if (!since && last.t - first.t >= 30 * MS_DAY) { extreme = { kind, since: null }; break; }
    }

    const subject = `${place} ${FUEL_PHRASE[fuel] || fuel}`;
    const move = (c, period) => `${subject} is ${c > 0 ? 'up' : 'down'} ${centsText(c / 100)} ${period}`;
    const headline = c7 != null && Math.abs(c7) >= 5 ? move(c7, 'in a week')
      : c30 != null && Math.abs(c30) >= 5 ? move(c30, 'over the past month')
      // No reading far enough back to compare with (new history, or a change of
      // sampling method): state the level rather than claim it's steady.
      : c7 == null && c30 == null ? `${subject} averages $${last.price.toFixed(2)} a gallon`
      : `${subject} is holding steady`;

    let dek = `$${last.price.toFixed(2)} a gallon today`;
    if (extreme) {
      const word = extreme.kind === 'high' ? 'highest' : 'lowest';
      dek += extreme.since
        ? `, the ${word} since ${dateSince(extreme.since, last.t)}`
        : `, the ${word} since WPR began tracking on ${dateSince(first.t, last.t)}`;
    }
    dek += '.';
    return { last, wk, mo, c7, c30, extreme, headline, dek };
  }

  self.WprGasLogic = {
    FUELS, esc, historyKeyTime, sortedHistoryKeys, previousReading, comparisonLabel, methodOf, methodSince,
    delta, freshness, extremeStations, sortMetroNames, mapsUrl,
    isoTime, seasonOf, seasonLabel, heatingSummary, seasonPoints, fillCost,
    shortDate, centsText, valueAt, readingAtOrBefore, trendStory, statewideStory, matchCity, cityStanding, changeLadder, chartFileName, holidayLine, wholesaleOutlook, gallonBreakdown, FUEL_TAXES, shoppingSavings, shoppingStory, EIA_KEEP_DAYS, midwestYear, regionCompare, mapFrames, VEHICLES, fillUp, NOTE_MAX, validNote, notesInWindow, HEATING_TANKS, sameWeekLastSeason, heatingStory, gapShare, gapContext, sharpestWeek, lastMoveAsBig,
    AREAS, areaSeries, areaToday, seasonalNorm, seasonalStory,
    heatGrid, heatStory, dieselGap, dieselGapStory, toCsv, roadMiles, tripCost, priceAge, stationRecord, weekdayPattern, weekdayStory,
    CITY_COORDS, CENTRAL_WI, LOCAL_ONLY, projectWI, PRICE_BINS, priceBin, rankMetros, centralShare,
  };
})();
