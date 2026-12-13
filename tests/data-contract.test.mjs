// The data contract: does the JSON the scraper actually produced satisfy what the
// widgets and the digest card rely on? widget-logic.test.mjs proves the logic on
// synthetic data; this proves the *real* files feed it — a renamed field or a
// missing list would pass every other test and only break on the live site.
//
// Runs two ways: in the Tests workflow against the committed docs/*.json, and in
// the update workflow against the scraper's fresh output *before* it is
// committed (a failure there restores the previous files and alerts).
//
// Run: npm run test:widget
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const docs = new URL('../docs/', import.meta.url);
const load = name => JSON.parse(readFileSync(new URL(name, docs), 'utf8'));
const sandbox = { self: {} };
vm.runInNewContext(readFileSync(new URL('widget-logic.js', docs), 'utf8'), sandbox);
const L = sandbox.self.WprGasLogic;

const data = load('gas_prices.json');
const history = load('gas_prices_history.json');
const FUELS = ['regular', 'mid_grade', 'premium', 'diesel'];
const isPrice = v => typeof v === 'number' && v > 1 && v < 10;
const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

test('gas_prices.json: top-level shape the widgets read on every render', () => {
  for (const key of ['source', 'price_date', 'scraped_at', 'statewide', 'metros', 'priority_metros', 'summary']) {
    assert.ok(key in data, `missing top-level "${key}"`);
  }
  assert.match(data.price_date, /^\d{2}\/\d{2}\/\d{2}$/, 'price_date is mm/dd/yy');
  assert.ok(!isNaN(L.historyKeyTime(data.price_date)), 'price_date parses as a date');
  assert.ok(!isNaN(Date.parse(data.scraped_at)), 'scraped_at is an ISO timestamp');
  assert.ok(isPrice(data.statewide.current_avg.regular), 'statewide regular average is a plausible price');
  assert.ok(isPrice(data.statewide.low.regular) && isPrice(data.statewide.high.regular));
  assert.ok(data.summary.blurb.length > 80 && data.summary.headline.includes('$'), 'newsroom blurb + headline present');
});

test('gas_prices.json: every metro carries what the Metro tab and cards need', () => {
  const names = Object.keys(data.metros);
  // 22 until 2026-12-11, 28 once the six added towns have been scraped once.
  assert.ok(names.length >= 22, 'every long-standing city present (fresh or carried forward)');
  for (const n of names) assert.ok(L.CITY_COORDS[n], `${n}: has map coordinates`);
  for (const [name, m] of Object.entries(data.metros)) {
    assert.ok(isPrice(m.current_avg?.regular), `${name}: current_avg.regular`);
    assert.ok(isPrice(m.low?.regular) && isPrice(m.high?.regular), `${name}: low/high.regular`);
    assert.ok(m.low.regular <= m.current_avg.regular && m.current_avg.regular <= m.high.regular, `${name}: low ≤ avg ≤ high`);
    assert.ok(Array.isArray(m.stations) && m.stations.length > 0, `${name}: cheapest-stations list`);
    for (const st of m.stations) {
      if (st.record) {
        assert.ok(Number.isInteger(st.record.low_days) && Number.isInteger(st.record.days), `${name} ${st.name}: record counts are whole days`);
        assert.ok(st.record.low_days >= 1 && st.record.low_days <= st.record.days && st.record.days >= 21 && st.record.days <= 30, `${name} ${st.name}: record is 1..days of 21..30`);
      }
      // When each price was reported (from 2026-12-12; absent on a city carried forward from before).
      for (const [fuel, when] of Object.entries(st.posted || {})) {
        assert.ok(fuel in st.prices, `${name} ${st.name}: posted time for a fuel it prices (${fuel})`);
        assert.match(when, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/, `${name} ${st.name}: posted is a UTC instant`);
      }
      assert.ok(typeof st.name === 'string' && st.name.trim(), `${name}: station has a name`);
      assert.ok(isPrice(st.prices?.regular), `${name}: station "${st.name}" has a regular price`);
    }
    if (m.stale) assert.match(m.stale_from, /^\d{2}\/\d{2}\/\d{2}$/, `${name}: stale entries say since when`);
  }
  for (const p of data.priority_metros) assert.ok(names.includes(p), `priority metro "${p}" exists`);
});


test('widget logic produces sensible output from the real file', () => {
  for (const fuel of FUELS) {
    const { low, high } = L.extremeStations(data.metros, fuel);
    assert.ok(low && high, `${fuel}: extremes found`);
    assert.ok(low.city in data.metros && high.city in data.metros, `${fuel}: extreme cities are real metros`);
    assert.ok(low.price <= high.price);
  }
  assert.equal(L.sortMetroNames(data.metros, data.priority_metros, 'regular', 'cheapest').length, Object.keys(data.metros).length);
  assert.equal(L.sortMetroNames(data.metros, data.priority_metros, 'regular', 'featured')[0], 'Wausau');
  const fresh = L.freshness(data.scraped_at, data.price_date, Date.now());
  assert.match(fresh.text, /^Updated /);
  for (const st of data.metros.Wausau.stations) {
    assert.match(L.mapsUrl(st), /^https:\/\/www\.google\.com\/maps\/search\/\?api=1&query=/);
  }
});

test('gas_prices_history.json: dated keys, statewide series, enough depth for the widgets', () => {
  const keys = Object.keys(history);
  assert.ok(keys.length >= 60, `history has ${keys.length} days (the blurb milestone needs 60+)`);
  for (const k of keys) assert.ok(!isNaN(L.historyKeyTime(k)), `history key "${k}" is a date`);
  const sorted = L.sortedHistoryKeys(history);
  assert.equal(sorted.length, keys.length, 'no history key was dropped as unparseable');
  assert.ok(isPrice(history[sorted.at(-1)].statewide?.regular), 'latest day has statewide.regular');
  // The hero compares only same-method readings, so the first day of a new
  // sampling method (PRICE_METHOD) legitimately has nothing to compare against.
  const method = e => (typeof e?.method === 'number' ? e.method : 1);
  const todayT = L.historyKeyTime(data.price_date);
  const today = method(history[data.price_date] || history[sorted.at(-1)]);
  const comparable = sorted.some(k => L.historyKeyTime(k) < todayT && method(history[k]) === today
    && isPrice(history[k].statewide?.regular));
  const prev = L.previousReading(history, data.price_date, 'statewide', 'regular');
  if (comparable) assert.ok(prev && isPrice(prev.price), 'hero "vs yesterday" has something to compare against');
  else assert.equal(prev, null, 'no comparison across sampling methods');
  const daysBack = (L.historyKeyTime(sorted.at(-1)) - L.historyKeyTime(sorted[0])) / 864e5;
  assert.ok(daysBack <= 400, 'history cap of 400 days is respected');
});

test('eia_weekly.json + eia_context.json: the Trends chart and context strip', () => {
  const weekly = load('eia_weekly.json');
  for (const fuel of FUELS) {
    assert.ok(Array.isArray(weekly[fuel]) && weekly[fuel].length >= 52, `eia_weekly.${fuel} has a year+`);
    const last = weekly[fuel].at(-1);
    assert.match(last.date, ISO_DAY);
    assert.ok(isPrice(last.price));
  }
  const ctx = load('eia_context.json');
  // The benchmarks Wisconsin is set beside, and the year-ago row (all four fuels).
  for (const fuel of FUELS) {
    for (const region of ['midwest', 'national']) {
      const b = ctx[region]?.[fuel];
      assert.ok(b && isPrice(b.price) && ISO_DAY.test(b.as_of), `eia_context.${region}.${fuel}`);
    }
    const mw = ctx.midwest[fuel];
    assert.ok(isPrice(mw.year_ago) && ISO_DAY.test(mw.year_ago_as_of), `eia_context.midwest.${fuel} year ago`);
  }
  assert.ok(typeof ctx.wti === 'number' && ctx.wti > 10 && ctx.wti < 300 && ISO_DAY.test(ctx.wti_as_of), 'WTI + date');
  // Minnesota and Chicago arrive with the first run after 2026-12-11.
  for (const [place, fuels] of Object.entries(ctx.nearby || {})) {
    assert.ok(['minnesota', 'chicago'].includes(place), `nearby place ${place}`);
    for (const [fuel, b] of Object.entries(fuels)) {
      assert.ok(['regular', 'mid_grade', 'premium'].includes(fuel) && b.price > 1 && b.price < 10 && ISO_DAY.test(b.as_of), `nearby ${place} ${fuel}`);
    }
  }
  // Wholesale prices: when present they must be usable. `prior` (the average of
  // the five trading days before) arrives with the first run after 2026-12-12;
  // a block without it is simply not shown.
  for (const [kind, w] of Object.entries(ctx.wholesale || {})) {
    assert.ok(['gasoline', 'diesel'].includes(kind), `wholesale kind ${kind}`);
    assert.ok(w.price > 0.5 && w.price < 10 && ISO_DAY.test(w.as_of), `wholesale ${kind} price`);
    if ('prior' in w) assert.ok(w.prior > 0.5 && w.prior < 10 && ISO_DAY.test(w.prior_as_of), `wholesale ${kind} earlier average`);
  }
});

test('eia_heating.json: the Home Heating tab and digest line', () => {
  const heat = load('eia_heating.json');
  for (const fuel of ['propane', 'heating_oil']) {
    assert.ok(Array.isArray(heat[fuel]) && heat[fuel].length >= 100, `${fuel}: multi-season history`);
    const s = L.heatingSummary(heat[fuel], Date.now());
    assert.ok(s && isPrice(s.latest.price), `${fuel}: summary from real data`);
    assert.ok(L.seasonPoints(heat[fuel], s.season).length + L.seasonPoints(heat[fuel], s.season - 1).length >= 20,
      `${fuel}: enough points to draw a season`);
  }
  const gas = L.heatingSummary(heat.natural_gas, Date.now());
  assert.ok(gas && typeof gas.latest.price === 'number' && /^\d{4}-\d{2}$/.test(gas.latest.date), 'natural gas monthly');
});

test('every scraped metro can be placed on the map', () => {
  for (const name of Object.keys(data.metros)) {
    assert.ok(L.CITY_COORDS[name], `"${name}" has no coordinates in widget-logic.js CITY_COORDS`);
  }
  for (const name of L.CENTRAL_WI) assert.ok(name in data.metros, `central-region town "${name}" is not a scraped metro`);
});

test('station_history.json: stations by position, dated days, real cities', () => {
  const sh = load('station_history.json');
  assert.ok(Array.isArray(sh.stations) && sh.stations.length > 0, 'stations list');
  for (const st of sh.stations) assert.ok(Array.isArray(st) && st.length === 2 && typeof st[0] === 'string' && st[0], 'station is [name, address]');
  const keys = Object.keys(sh.days);
  assert.ok(keys.length >= 1 && keys.length <= 200, `${keys.length} days kept`);
  for (const k of keys) {
    assert.ok(!isNaN(L.historyKeyTime(k)), `day key "${k}" is a date`);
    for (const [city, rows] of Object.entries(sh.days[k].cities)) {
      assert.ok(city in L.CITY_COORDS, `${k}: "${city}" is a scraped city`);
      assert.ok(rows.length >= 1 && rows.length <= 8, `${k} ${city}: 1 to 8 stations`);
      for (const [i, price] of rows) assert.ok(Number.isInteger(i) && i >= 0 && i < sh.stations.length && isPrice(price), `${k} ${city}: [station index, price]`);
      for (let j = 1; j < rows.length; j++) assert.ok(rows[j][1] >= rows[j - 1][1], `${k} ${city}: cheapest first`);
    }
  }
});

test('road-miles.js: a road distance for every pair of scraped cities', () => {
  const box = { self: {} };
  vm.runInNewContext(readFileSync(new URL('road-miles.js', docs), 'utf8'), box);
  const table = box.self.WprRoadMiles, names = Object.keys(data.metros);
  for (const a of names) for (const b of names) {
    if (a === b) continue;
    const miles = L.roadMiles(table, a, b);
    assert.ok(miles >= 3 && miles <= 500, `${a} to ${b}: ${miles} road miles (re-run scripts/build-road-miles.py after adding a city)`);
  }
});
