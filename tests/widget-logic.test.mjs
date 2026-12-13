// Tests for docs/widget-logic.js — the exact file the browser loads, evaluated in
// a bare sandbox (it only needs `self`). Run: npm run test:widget
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const sandbox = { self: {} };
vm.runInNewContext(readFileSync(new URL('../docs/widget-logic.js', import.meta.url), 'utf8'), sandbox);
const L = sandbox.self.WprGasLogic;
const plain = v => JSON.parse(JSON.stringify(v)); // sandbox objects have a foreign prototype

const city = (avg, low, high, stations) => ({
  current_avg: { regular: avg }, low: { regular: low }, high: { regular: high },
  ...(stations ? { stations } : {}),
});

test('extremeStations names the city that owns the station price, not the average', () => {
  // The 2026-09-19 bug, reduced: Rhinelander has the highest AVERAGE, but the
  // priciest single station is in Merrill.
  const metros = {
    Milwaukee:   city(4.192, 3.79, 4.35),
    Rhinelander: city(4.506, 4.47, 4.59),
    Merrill:     city(4.495, 4.43, 4.79),
  };
  const { low, high } = L.extremeStations(metros, 'regular');
  assert.deepEqual(plain(low), { city: 'Milwaukee', price: 3.79 });
  assert.deepEqual(plain(high), { city: 'Merrill', price: 4.79 });
});

test('extremeStations names the station when it is in the stored list', () => {
  const metros = {
    Wausau: city(4.4, 4.19, 4.49, [
      { name: 'BP', address: '401 State Rd, Hatley', prices: { regular: 4.19 } },
      { name: 'Kolbe', prices: { regular: 4.3 } },
    ]),
  };
  const { low, high } = L.extremeStations(metros, 'regular');
  assert.equal(low.name, 'BP');
  assert.equal(high.name, undefined); // priciest stations are never in the cheapest-8 list
});

test('extremeStations skips metros missing the fuel and tolerates empty input', () => {
  const metros = { A: city(4, 3.9, 4.1), B: { current_avg: {}, low: {}, high: {} } };
  assert.equal(L.extremeStations(metros, 'regular').low.city, 'A');
  assert.deepEqual(plain(L.extremeStations({}, 'regular')), { low: null, high: null });
  assert.deepEqual(plain(L.extremeStations(null, 'diesel')), { low: null, high: null });
});

test('history keys sort by date, never as strings', () => {
  const history = { '7/24/26': {}, '3/18/26': {}, '12/01/25': {}, '07/25/26': {}, junk: {} };
  assert.deepEqual(plain(L.sortedHistoryKeys(history)), ['12/01/25', '3/18/26', '7/24/26', '07/25/26']);
});

test('previousReading skips today and gaps, and reports the key it used', () => {
  const history = {
    '07/22/26': { statewide: { regular: 3.5 } },
    '07/23/26': { Wausau: { regular: 3.6 } },          // no statewide that day
    '07/25/26': { statewide: { regular: 3.9 } },        // today
  };
  assert.deepEqual(plain(L.previousReading(history, '07/25/26', 'statewide', 'regular')),
    { price: 3.5, key: '07/22/26' });
  assert.equal(L.previousReading(history, '07/25/26', 'Madison', 'regular'), null);
  assert.equal(L.previousReading(null, '07/25/26', 'statewide', 'regular'), null);
});

test('comparisonLabel says "yesterday" only when it is', () => {
  assert.equal(L.comparisonLabel('07/25/26', '07/24/26'), 'vs yesterday');
  assert.equal(L.comparisonLabel('07/25/26', '07/22/26'), 'vs Jul 22');
  assert.equal(L.comparisonLabel('01/01/27', '12/31/26'), 'vs yesterday'); // across a year
  assert.equal(L.comparisonLabel('07/25/26', 'nonsense'), 'vs previous');
});

test('delta direction, sign and dead band', () => {
  assert.deepEqual(plain(L.delta(3.5, 3.4)), { text: '▲ +0.100', cls: 'up-color' });
  assert.deepEqual(plain(L.delta(3.4, 3.5)), { text: '▼ -0.100', cls: 'down-color' });
  assert.equal(L.delta(3.5, 3.5).cls, 'flat-color');
  assert.equal(L.delta(3.5004, 3.5).cls, 'flat-color'); // sub-0.001 is noise
  assert.deepEqual(plain(L.delta(null, 3.5)), { text: '—', cls: 'flat-color' });
  // Cents mode: whole cents, and a sub-half-cent move is flat, not "▲ 0¢".
  assert.deepEqual(plain(L.delta(4.433, 4.389, { cents: true })), { text: '▲ 4¢', cls: 'up-color' });
  assert.deepEqual(plain(L.delta(4.381, 4.39, { cents: true })), { text: '▼ 1¢', cls: 'down-color' });
  assert.deepEqual(plain(L.delta(4.433, 4.429, { cents: true })), { text: '— 0¢', cls: 'flat-color' });
});

test('freshness wording and the 26h stale threshold', () => {
  const at = '2026-09-19T07:50:00+00:00';
  const t = Date.parse(at);
  assert.equal(L.freshness(at, '09/19/26', t + 20 * 60e3).text, 'Updated just now');
  assert.equal(L.freshness(at, '09/19/26', t + 7 * 36e5).text, 'Updated 7h ago');
  assert.equal(L.freshness(at, '09/19/26', t + 25 * 36e5).stale, false);
  const old = L.freshness(at, '09/19/26', t + 50 * 36e5);
  assert.equal(old.text, 'Updated 2 days ago');
  assert.equal(old.stale, true);
  // No scraped_at: fall back to the price date rather than claiming freshness
  assert.match(L.freshness(undefined, '09/19/26', t).text, /^Updated /);
  assert.equal(L.freshness(undefined, '', t).text, 'Updated');
});

test('sortMetroNames: featured, cheapest, A–Z', () => {
  const metros = {
    Wausau: city(4.44), Antigo: city(4.44), Milwaukee: city(4.19),
    Madison: city(4.3), NoReg: { current_avg: {} },
  };
  assert.deepEqual(plain(L.sortMetroNames(metros, ['Wausau', 'Ghost', 'Madison'], 'regular', 'featured')),
    ['Wausau', 'Madison', 'Antigo', 'Milwaukee', 'NoReg']);
  assert.deepEqual(plain(L.sortMetroNames(metros, [], 'regular', 'cheapest')),
    ['Milwaukee', 'Madison', 'Antigo', 'Wausau', 'NoReg']); // ties A–Z, missing fuel last
  assert.deepEqual(plain(L.sortMetroNames(metros, [], 'regular', 'az')),
    ['Antigo', 'Madison', 'Milwaukee', 'NoReg', 'Wausau']);
});

test('mapsUrl builds an encoded Wisconsin-pinned search', () => {
  const url = L.mapsUrl({ name: "Casey's", address: '423 N 17th Ave, Wausau' });
  assert.equal(url,
    'https://www.google.com/maps/search/?api=1&query=' + encodeURIComponent("Casey's, 423 N 17th Ave, Wausau, WI"));
  assert.ok(L.mapsUrl({ name: 'BP' }).endsWith(encodeURIComponent('BP, WI')));
});

test('esc neutralises markup in scraped names', () => {
  assert.equal(L.esc('<img src=x onerror=alert(1)>'), '&lt;img src=x onerror=alert(1)&gt;');
  assert.equal(L.esc(`Casey's "General" & Co`), 'Casey&#39;s &quot;General&quot; &amp; Co');
  assert.equal(L.esc(null), '');
});

test('seasonOf / seasonLabel: July is the boundary', () => {
  assert.equal(L.seasonOf('2026-03-30'), 2025);
  assert.equal(L.seasonOf('2025-10-06'), 2025);
  assert.equal(L.seasonOf('2026-06'), 2025);   // month-only (natural gas)
  assert.equal(L.seasonOf('2026-07'), 2026);
  assert.equal(L.seasonOf('junk'), null);
  assert.equal(L.seasonLabel(2025), '2025–26');
  assert.equal(L.seasonLabel(2029), '2029–30');
});

test('heatingSummary: latest, previous, nearest year-ago within tolerance, in-season flag', () => {
  const series = [
    { date: '2025-03-31', price: 1.90 },   // 364 days before latest → year-ago match
    { date: '2025-03-24', price: 1.95 },
    { date: '2026-03-16', price: 2.059 },
    { date: '2026-03-23', price: 2.069 },
    { date: '2026-03-30', price: 2.066 },
    { date: '2026-03-02', price: 9.99, junk: true },
  ].sort(() => 0);
  const s = L.heatingSummary(series, Date.parse('2026-04-05T00:00:00Z'));
  assert.equal(s.latest.date, '2026-03-30');
  assert.equal(s.prev.date, '2026-03-23');
  assert.equal(s.yearAgo.date, '2025-03-31');
  assert.equal(s.inSeason, true);
  assert.equal(s.season, 2025);
  // Late September: the March reading is 25 weeks old → off-season
  assert.equal(L.heatingSummary(series, Date.parse('2026-09-25T00:00:00Z')).inSeason, false);
});

test('heatingSummary: no year-ago when the nearest point is outside ±10 days', () => {
  const series = [{ date: '2025-02-24', price: 1.8 }, { date: '2026-03-30', price: 2.0 }];
  assert.equal(L.heatingSummary(series, 0).yearAgo, null);
  assert.equal(L.heatingSummary([], 0), null);
  assert.equal(L.heatingSummary(null, 0), null);
  assert.equal(L.heatingSummary([{ date: 'bad', price: 1 }], 0), null);
});

test('seasonPoints keys each winter by days since 1 October', () => {
  const series = [
    { date: '2025-10-06', price: 1.7 }, { date: '2026-03-30', price: 2.0 },
    { date: '2024-10-07', price: 1.6 }, { date: '2025-03-31', price: 1.9 },
  ];
  const s25 = L.seasonPoints(series, 2025);
  assert.deepEqual(plain(s25.map(p => [p.day, p.price])), [[5, 1.7], [180, 2.0]]);
  const s24 = L.seasonPoints(series, 2024);
  assert.deepEqual(plain(s24.map(p => p.day)), [6, 181]);
  assert.deepEqual(plain(L.seasonPoints(series, 2023)), []);
});

test('fillCost rounds to whole dollars and rejects bad input', () => {
  assert.equal(L.fillCost(2.066, 400), 826);
  assert.equal(L.fillCost(4.323, 275), 1189);
  assert.equal(L.fillCost(null, 400), null);
  assert.equal(L.fillCost(2.0, undefined), null);
});

// ── Price Trends story ──────────────────────────────────────────────────
const day = 864e5;
const ser = (startIso, prices, stepDays = 1) => prices.map((price, i) => ({ t: Date.parse(startIso + 'T12:00:00Z') + i * stepDays * day, price }));

test('trendStory: Wisconsin leads, at a six-month high, with the Midwest gap', () => {
  const wi = ser('2026-04-26', [4.33, ...Array(180).fill(4.5), 5.00]);
  const mw = ser('2026-04-27', Array(26).fill(4.4).concat([4.62]), 7);
  const s = L.trendStory(wi, mw, 182, 'mid_grade');
  assert.equal(s.leadIsWI, true);
  assert.equal(s.headline, 'Wisconsin mid-grade is at its six-month high');
  assert.equal(s.dek, 'Up 67¢ since Apr 26, and running 38¢ above the Midwest average.');
  assert.equal(s.low.price, 4.33);
});

test('trendStory: never claims a 12-month high from a shorter history', () => {
  const wi = ser('2026-04-26', [4.33, 4.6, 5.0], 45);
  const s = L.trendStory(wi, [], 364, 'regular');
  assert.equal(s.headline, 'Wisconsin regular gas is at its highest since Apr 26');
  assert.equal(s.gap, null);
  assert.equal(s.dek, 'Up 67¢ since Apr 26.');
});

test('trendStory: under two months of readings is a change, not a record', () => {
  // Three weeks after the 2026-11-21 change of method the tab read "at its
  // lowest since Nov 21", which only named the day in-town tracking began.
  const wi = ser('2026-11-21', [3.43, 3.2, 3.08], 9);
  const s = L.trendStory(wi, ser('2026-11-23', [3.3, 3.17], 14), 182, 'regular');
  assert.equal(s.headline, 'Wisconsin regular gas is down 35¢ since Nov 21');
  assert.equal(s.isLow, false);
  assert.equal(s.dek, 'Running 9¢ below the Midwest average.');
});

test('trendStory: falling-but-not-a-low says the move and names the low', () => {
  const wi = ser('2026-05-01', [4.80, 4.10, 4.40]);
  const s = L.trendStory(wi, ser('2026-05-01', [4.5, 4.6], 7), 182, 'diesel');
  assert.equal(s.headline, 'Wisconsin diesel is down 40¢ since May 1');
  assert.equal(s.dek, 'Running 20¢ below the Midwest average, and the low was $4.10 on May 2.');
});

test('trendStory: falls back to the Midwest when Wisconsin history is missing', () => {
  const s = L.trendStory(null, ser('2026-01-05', [3.0, 2.8, 2.5], 35), 182, 'premium');
  assert.equal(s.leadIsWI, false);
  assert.match(s.headline, /^Midwest premium is at its/);
  assert.equal(s.gap, null);
  assert.equal(L.trendStory(null, [], 182, 'regular'), null);
});

test('valueAt interpolates inside the span only; readingAtOrBefore never looks ahead', () => {
  const mw = ser('2026-01-05', [3.0, 3.7], 7);
  assert.equal(L.valueAt(mw, mw[0].t + 3.5 * day), 3.35);
  assert.equal(L.valueAt(mw, mw[0].t - day), null);
  assert.equal(L.readingAtOrBefore(mw, mw[1].t - 1).price, 3.0);
  assert.equal(L.readingAtOrBefore(mw, mw[0].t - 1), null);
});

test('centsText and shortDate', () => {
  assert.equal(L.centsText(0.674), '67¢');
  assert.equal(L.centsText(-1.524), '$1.52');
  assert.equal(L.shortDate(Date.UTC(2026, 6, 8, 12)), 'Jul 8');
});

// ── Metro map ───────────────────────────────────────────────────────────
test('priceBin: diverging classes around the average, edges in whole cents', () => {
  const avg = 4.43;
  assert.deepEqual(plain([4.28, 4.29, 4.37, 4.38, 4.43, 4.48, 4.49, 4.57, 4.58].map(p => L.priceBin(p, avg))),
    [0, 1, 1, 2, 2, 2, 3, 3, 4]);
  assert.equal(L.PRICE_BINS.length, 5);
});

test('projectWI matches the generated outline projection', () => {
  const proj = { k: 0.71079947, minX: -66.034499, maxY: 47.081595, s: 81.869494, pad: 14 };
  const [x, y] = L.projectWI(44.959, -89.630, proj);      // Wausau sits mid-state
  assert.ok(x > 120 && x < 260 && y > 130 && y < 250, `Wausau at ${x},${y}`);
  const [sx, sy] = L.projectWI(46.721, -92.104, proj);    // Superior: far north-west
  assert.ok(sx < x && sy < y);
});

test('rankMetros + centralShare', () => {
  const m = n => ({ current_avg: { regular: n } });
  const ranked = L.rankMetros({ Wausau: m(4.43), Mosinee: m(4.69), 'Eau Claire': m(4.08), Marshfield: m(4.69), Madison: m(4.33) }, 'regular', 4.43);
  assert.deepEqual(plain(ranked.map(r => r.name)), ['Eau Claire', 'Madison', 'Wausau', 'Marshfield', 'Mosinee']);
  assert.equal(ranked[0].bin, 0);
  assert.deepEqual(plain(L.centralShare(ranked, 2)), { count: 2, of: 2 });
});

// Daily series helper: prices[i] is day i, counting from Mar 1, 2026 (UTC).
const daily = prices => prices.map((price, i) => ({ t: Date.UTC(2026, 2, 1) + i * 864e5, price }));

test('statewideStory: a week move leads, and names how long since it was this high', () => {
  // 40 days: high of 4.50 on day 5, then a slide, then a jump to 4.40 at the end.
  const p = Array.from({ length: 40 }, (_, i) => (i === 5 ? 4.5 : i < 32 ? 4.0 : 4.0 + (i - 32) * 0.05));
  const s = L.statewideStory(daily(p), 'regular');
  assert.equal(s.c7, 35);
  assert.equal(s.headline, 'Wisconsin regular gas is up 35¢ in a week');
  assert.equal(s.dek, '$4.35 a gallon today, the highest since Mar 6.');
});

test('statewideStory: month move when the week is quiet; steady when both are', () => {
  const month = daily(Array.from({ length: 35 }, (_, i) => (i < 20 ? 4.2 : 4.0)));
  assert.equal(L.statewideStory(month, 'diesel').headline, 'Wisconsin diesel is down 20¢ over the past month');
  const flat = daily(Array.from({ length: 35 }, (_, i) => 4 + (i % 2) * 0.01));
  assert.equal(L.statewideStory(flat, 'premium').headline, 'Wisconsin premium is holding steady');
});

test('statewideStory: record since tracking began, and no fake comparisons from short history', () => {
  const rising = daily(Array.from({ length: 45 }, (_, i) => 3 + i * 0.01));
  assert.equal(L.statewideStory(rising, 'regular').dek, '$3.44 a gallon today, the highest since WPR began tracking on Mar 1.');
  const short = daily([4.0, 4.1, 4.2]);
  const s = L.statewideStory(short, 'regular');
  assert.equal(s.c7, null);
  assert.equal(s.extreme, null);
  assert.equal(s.headline, 'Wisconsin regular gas averages $4.20 a gallon');   // nothing to compare with: state the level
});

test('mapFrames: bins against that day\'s average, carries a missing city a week, then drops it', () => {
  const day = d => `10/${String(d).padStart(2, '0')}/26`;
  const h = {};
  for (let d = 1; d <= 12; d++) h[day(d)] = { statewide: { regular: 4.0 }, Wausau: { regular: 4.0 + d * 0.01 } };
  h[day(1)].Merrill = { regular: 4.30 };        // Merrill reports once, on Oct 1
  const frames = L.mapFrames(h, 'regular', 60);
  assert.equal(frames.length, 12);
  assert.equal(frames[0].metros.Merrill.bin, 4);           // 30¢ above that day's 4.00
  assert.equal(frames[0].metros.Merrill.carried, false);
  assert.equal(frames[7].metros.Merrill.carried, true);    // Oct 8: 7 days old, still shown
  assert.equal(frames[8].metros.Merrill, undefined);       // Oct 9: older than a week, gone
  assert.equal(frames[11].metros.Wausau.price, 4.12);
  assert.equal(L.mapFrames(h, 'regular', 5).length, 5);    // window counts days back from the last
  assert.deepEqual(plain(L.mapFrames({}, 'regular')), []);
});

test('fillUp: today, a week ago from the city\'s own history, cheapest station, the year change', () => {
  const metros = { Wausau: { current_avg: { regular: 4.43 }, stations: [
    { name: 'BP', prices: { regular: 4.39 } }, { name: 'Amoco', address: '306 W Stewart Ave', prices: { regular: 4.14 } }] } };
  const history = { '10/18/26': { Wausau: { regular: 4.10 } }, '10/25/26': { Wausau: { regular: 4.43 } } };
  const f = L.fillUp({ metros, history, yearChange: 1.71, city: 'Wausau', fuel: 'regular', gallons: 15 });
  assert.equal(f.cost, 66.45);
  assert.equal(f.week.diff, 4.95);               // 15 × 33¢
  assert.equal(f.cheapest.name, 'Amoco');
  assert.equal(f.cheapest.save, 4.35);           // 15 × 29¢
  assert.equal(f.year, 25.65);                   // 15 × $1.71
  // No week-old reading (history too short) → no week comparison, not a wrong one.
  const g = L.fillUp({ metros, history: { '10/25/26': history['10/25/26'] }, city: 'Wausau', fuel: 'regular', gallons: 12 });
  assert.equal(g.week, null);
  assert.equal(g.year, null);
  assert.equal(L.fillUp({ metros, history, city: 'Nowhere', fuel: 'regular', gallons: 12 }), null);
});

test('notesInWindow: valid notes in range, for the fuel, oldest first; junk is dropped', () => {
  const notes = [
    { date: '2026-10-20', text: 'Refinery outage' },
    { date: '2026-09-01', text: 'Labor Day', fuels: ['regular'] },
    { date: '2026-02-30', text: 'impossible date' },
    { date: '2026-10-01', text: '' },
    { date: '10/05/26', text: 'wrong format' },
    { date: '2026-10-02', text: 'x'.repeat(81) },
    { date: '2026-10-03', text: 'bad fuel', fuels: ['jet'] },
    { date: '2025-01-01', text: 'out of range' },
  ];
  const start = Date.UTC(2026, 3, 1), end = Date.UTC(2026, 9, 25);
  assert.deepEqual(plain(L.notesInWindow(notes, start, end, 'regular').map(n => n.text)), ['Labor Day', 'Refinery outage']);
  assert.deepEqual(plain(L.notesInWindow(notes, start, end, 'diesel').map(n => n.text)), ['Refinery outage']);
  assert.deepEqual(plain(L.notesInWindow(null, start, end, 'regular')), []);
});

test('heatingStory: the bigger year-over-year move (in percent) leads, timed to the season', () => {
  const sum = (date, price, ya, inSeason = true) => ({ latest: { date, price }, yearAgo: ya == null ? null : { price: ya }, inSeason });
  const s = L.heatingStory([
    { label: 'Propane', sum: sum('2026-10-19', 1.94, 1.73) },        // +12%
    { label: 'Heating oil', sum: sum('2026-10-19', 5.786, 3.076) },  // +88%
  ]);
  assert.equal(s.headline, 'Heating oil is $2.71 higher than a year ago heading into winter');
  assert.equal(s.dek, 'Propane is 21¢ higher than a year ago. Statewide dealer averages, week of Oct 19.');
  assert.equal(L.heatingStory([{ label: 'Propane', sum: sum('2027-01-11', 2.0, 2.1) }]).headline, 'Propane is 10¢ lower than a year ago this winter');
  // December is midwinter, not 'heading into winter' (month >= 10 used to say so).
  assert.equal(L.heatingStory([{ label: 'Propane', sum: sum('2026-12-07', 2.0, 2.1) }]).headline, 'Propane is 10¢ lower than a year ago this winter');
  assert.equal(L.heatingStory([{ label: 'Propane', sum: sum('2027-03-15', 2.0, 2.1) }]).headline, 'Propane is 10¢ lower than a year ago as winter winds down');
  assert.equal(L.heatingStory([{ label: 'Propane', sum: sum('2026-03-30', 2.0, 1.8, false) }]).headline,
    'Propane ended last winter 20¢ higher than the winter before');
  assert.equal(L.heatingStory([{ label: 'Propane', sum: sum('2026-10-05', 1.82, null) }]).headline, 'Propane is $1.82 a gallon heading into winter');
  assert.equal(L.heatingStory([]), null);
});

test('sameWeekLastSeason: nearest day within tolerance, else nothing', () => {
  const prev = [{ day: 0, price: 1.7 }, { day: 14, price: 1.72 }, { day: 21, price: 1.73 }];
  assert.equal(L.sameWeekLastSeason(prev, 18).price, 1.73);
  assert.equal(L.sameWeekLastSeason(prev, 45), null);
  assert.equal(L.sameWeekLastSeason([], 5), null);
});

test('gapShare + gapContext: say so when today reverses the usual gap', () => {
  const wi = daily(Array.from({ length: 30 }, (_, i) => (i < 25 ? 3.9 : 4.3)));
  const mw = [{ t: wi[0].t, price: 4.0 }, { t: wi[29].t, price: 4.0 }];
  const share = L.gapShare(wi, mw);
  assert.deepEqual(plain(share), { above: 5, total: 30 });
  assert.equal(L.gapContext(share, 0.3), 'Wisconsin was below the Midwest on 25 of 30 days in this stretch.');
  assert.equal(L.gapContext(share, -0.1), '');                     // below now, below usually: nothing to add
  assert.equal(L.gapContext({ above: 1, total: 5 }, 0.3), '');      // too few days to generalize
});

test('sharpestWeek + lastMoveAsBig: biggest 7-day move, and when one that big last happened', () => {
  // A 20¢ week early on, flat, then a 30¢ week at the end.
  const p = Array.from({ length: 60 }, (_, i) => (i < 7 ? 3.8 + i * (0.2 / 7) : i < 53 ? 4.0 : 4.0 + (i - 52) * (0.3 / 7)));
  const s = daily(p);
  const w = L.sharpestWeek(s);
  assert.equal(Math.round(w.change * 100), 30);
  assert.equal(w.to.t, s[59].t);
  assert.equal(L.lastMoveAsBig(s, w), null);                        // nothing as big before it
  assert.ok(L.lastMoveAsBig(s, { from: s[59], to: s[59], change: 0.15 }) != null); // the early 20¢ week counts
  assert.equal(L.sharpestWeek(daily([4, 4.1])), null);
});

test('sampling method: no comparison spans a change of method', () => {
  // Nov 19-20 sampled the old (wide-area) way, Nov 21-22 the new (in-town) way.
  const h = {
    '11/19/26': { statewide: { regular: 3.30 }, Wausau: { regular: 3.50 } },
    '11/20/26': { statewide: { regular: 3.31 }, Wausau: { regular: 3.51 } },
    '11/21/26': { statewide: { regular: 3.45 }, Wausau: { regular: 3.66 }, method: 2 },
    '11/22/26': { statewide: { regular: 3.44 }, Wausau: { regular: 3.65 }, method: 2 },
  };
  assert.equal(L.methodSince(h), Date.UTC(2026, 10, 21));
  // Nov 22 compares with Nov 21 (same method); Nov 21 has no same-method day before it.
  assert.equal(L.previousReading(h, '11/22/26', 'statewide', 'regular').key, '11/21/26');
  assert.equal(L.previousReading(h, '11/21/26', 'statewide', 'regular'), null);
  // Old-method history keeps comparing among itself; one method means no break.
  assert.equal(L.previousReading(h, '11/20/26', 'statewide', 'regular').key, '11/19/26');
  assert.equal(L.methodSince({ '11/19/26': {}, '11/20/26': {} }), null);
});

test('changeLadder: WPR tracking for day, week and month; the year from the Midwest survey', () => {
  const day = 864e5, t = k => L.historyKeyTime(k);
  // 20 daily in-town readings ending 12/10/26, falling a cent a day from $3.27.
  const series = Array.from({ length: 20 }, (_, i) => ({ t: t('12/10/26') - (19 - i) * day, price: +(3.27 - i * 0.01).toFixed(2) }));
  const context = { midwest: { regular: { price: 3.166, as_of: '2026-12-07', year_ago: 2.946, year_ago_as_of: '2025-12-08' } } };
  const rows = (c = context) => plain(L.changeLadder({ series, context: c, fuel: 'regular', todayKey: '12/10/26' }));

  // 20 days of readings can't reach a month back: no month row, never a borrowed one.
  assert.deepEqual(rows(), [
    { key: 'yesterday', label: 'Yesterday', c: -1, then: 3.09, source: 'wpr' },
    { key: 'week_ago', label: 'A week ago', c: -7, then: 3.15, source: 'wpr' },
    { key: 'year_ago', label: 'A year ago', c: 22, then: 2.946, source: 'eia' },
  ]);
  // No survey, one that stopped updating, or no same week last year: WPR rows only.
  assert.deepEqual(rows({}).map(r => r.key), ['yesterday', 'week_ago']);
  assert.deepEqual(rows({ midwest: { regular: { ...context.midwest.regular, as_of: '2026-11-16' } } }).map(r => r.key), ['yesterday', 'week_ago']);
  assert.deepEqual(rows({ midwest: { regular: { price: 3.166, as_of: '2026-12-07' } } }).map(r => r.key), ['yesterday', 'week_ago']);
  assert.deepEqual(plain(L.midwestYear(context, 'regular', '12/10/26')), { now: 3.166, then: 2.946, diff: 3.166 - 2.946, c: 22 });
  assert.equal(L.midwestYear(context, 'diesel', '12/10/26'), null);
  // A missed day: no "yesterday" row rather than a two-day change under that name.
  const gap = series.filter(p => p.t !== t('12/09/26'));
  assert.deepEqual(plain(L.changeLadder({ series: gap, fuel: 'regular', todayKey: '12/10/26' })).map(r => r.key), ['week_ago']);
  assert.deepEqual(plain(L.changeLadder({ series: [], fuel: 'regular', todayKey: '12/10/26' })), []);
});

test('single-city view: matchCity, cityStanding and a city-named story', () => {
  const metros = {
    Wausau: city(3.13, 3.10, 3.19), 'Stevens Point': city(3.02, 2.99, 3.09),
    Sheboygan: city(2.92, 2.83, 3.05), Milwaukee: city(3.40, 3.19, 3.79), Antigo: { current_avg: {} },
  };
  assert.equal(L.matchCity(metros, 'wausau'), 'Wausau');
  assert.equal(L.matchCity(metros, 'Stevens-Point'), 'Stevens Point');
  assert.equal(L.matchCity(metros, 'stevens_point'), 'Stevens Point');
  assert.equal(L.matchCity(metros, 'Chicago'), null);
  assert.equal(L.matchCity(metros, ''), null);
  assert.equal(L.matchCity(metros, '<script>'), null);

  assert.deepEqual(plain(L.cityStanding(metros, 3.08, 'Wausau', 'regular')),
    { price: 3.13, gap: 5, rank: 3, total: 4, where: '5¢ above the state average' });
  assert.equal(L.cityStanding(metros, 3.08, 'Sheboygan', 'regular').where, '16¢ below the state average');
  assert.equal(L.cityStanding(metros, 2.92, 'Sheboygan', 'regular').where, 'level with the state average');
  assert.equal(L.cityStanding(metros, 3.08, 'Antigo', 'regular'), null);     // no price for the fuel
  assert.equal(L.cityStanding(metros, null, 'Wausau', 'regular').where, '');

  const series = ser('2026-12-01', [3.25, 3.24, 3.22, 3.21, 3.2, 3.19, 3.17, 3.15, 3.14, 3.13]);
  assert.equal(L.statewideStory(series, 'regular', 'Wausau').headline, 'Wausau regular gas is down 9¢ in a week');
  assert.match(L.statewideStory(series, 'regular').headline, /^Wisconsin regular gas/);
});

test('regionCompare: Wisconsin beside the EIA Midwest and U.S. averages', () => {
  const context = {
    midwest: { regular: { price: 3.166, as_of: '2026-12-07' }, diesel: { price: 5.161, as_of: '2026-12-07' } },
    national: { regular: { price: 3.464, as_of: '2026-12-07' }, diesel: { price: 5.286, as_of: '2026-11-16' } },
  };
  const cmp = L.regionCompare({ wi: 3.08, context, fuel: 'regular', todayKey: '12/10/26' });
  assert.deepEqual(plain(cmp.points), [
    { code: 'WI', name: 'Wisconsin', price: 3.08, me: true },
    { code: 'Midwest', name: 'Midwest average', price: 3.166 },
    { code: 'U.S.', name: 'U.S. average', price: 3.464 },
  ]);
  assert.equal(cmp.text, '9¢ below the Midwest, 38¢ below the U.S.');
  assert.equal(cmp.weekOf, 'Dec 7');
  // Minnesota and Chicago join the line where EIA has them; the sentence stays the same.
  const near = { ...context, nearby: {
    minnesota: { regular: { price: 3.181, as_of: '2026-12-07' } },
    chicago: { regular: { price: 3.692, as_of: '2026-12-07' }, premium: { price: 4.922, as_of: '2026-11-16' } } } };
  const n = L.regionCompare({ wi: 3.08, context: near, fuel: 'regular', todayKey: '12/10/26' });
  assert.equal(n.points.map(p => `${p.code} ${p.price}`).join(', '), 'WI 3.08, Midwest 3.166, U.S. 3.464, MN 3.181, Chicago 3.692');
  assert.equal(n.points[4].name, 'Chicago area');
  assert.equal(n.text, cmp.text);
  // No diesel series for either, and they never stand in for the missing averages.
  assert.equal(L.regionCompare({ wi: 5.2, context: near, fuel: 'diesel', todayKey: '12/10/26' }).points.length, 2);
  assert.equal(L.regionCompare({ wi: 4.3, context: near, fuel: 'premium', todayKey: '12/10/26' }), null);
  // A benchmark more than two weeks old is left out; above and level are said plainly.
  const d = L.regionCompare({ wi: 5.2, context, fuel: 'diesel', todayKey: '12/10/26' });
  assert.deepEqual(plain(d.points.map(p => p.code)), ['WI', 'Midwest']);
  assert.equal(d.text, '4¢ above the Midwest');
  assert.equal(L.regionCompare({ wi: 3.166, context, fuel: 'regular', todayKey: '12/10/26' }).text, 'level with the Midwest, 29¢ below the U.S.');
  // Nothing to set Wisconsin beside, or no Wisconsin figure: no strip.
  assert.equal(L.regionCompare({ wi: 3.08, context: {}, fuel: 'regular', todayKey: '12/10/26' }), null);
  assert.equal(L.regionCompare({ wi: 3.08, context, fuel: 'premium', todayKey: '12/10/26' }), null);
  assert.equal(L.regionCompare({ wi: null, context, fuel: 'regular', todayKey: '12/10/26' }), null);
});

test('chartFileName: says what the downloaded chart shows and which day', () => {
  assert.equal(L.chartFileName({ place: 'Wisconsin', fuel: 'regular', kind: '30 days', dateKey: '12/11/26' }),
    'wpr-wisconsin-regular-30-days-2026-12-11.png');
  assert.equal(L.chartFileName({ place: 'Stevens Point', fuel: 'mid_grade', kind: '6 months', dateKey: '1/5/27' }),
    'wpr-stevens-point-mid-grade-6-months-2027-01-05.png');
  // Nothing a file system would choke on, whatever the names contain.
  assert.equal(L.chartFileName({ place: '../La Crosse?', fuel: 'diesel', kind: 'trend', dateKey: 'bad' }),
    'wpr-la-crosse-diesel-trend.png');
  assert.equal(L.chartFileName({ fuel: 'regular', kind: 'trend', dateKey: '12/11/26' }), 'wpr-wisconsin-regular-trend-2026-12-11.png');
});

test('holidayLine: appears in the two weeks before a driving holiday, and only then', () => {
  const context = { midwest: { regular: { price: 3.17, as_of: '2026-12-07', year_ago: 2.72, year_ago_as_of: '2025-12-08' } } };
  const at = (todayKey, extra = {}) => L.holidayLine({ todayKey, price: 3.08, fuel: 'regular', gallons: 15, context, ...extra });

  const xmas = at('12/11/26');
  assert.equal(xmas.holiday, 'Christmas');
  assert.equal(xmas.days, 14);
  assert.deepEqual(plain(xmas.parts), ['Christmas is 14 days away', '15-gal fill-up about $46', 'Midwest up 45¢ on last year']);
  assert.equal(xmas.text, "Christmas is 14 days away. Filling a 15-gallon tank with regular gas costs about $46 at Wisconsin's average price. " +
    'Across the Midwest, prices are 45¢ a gallon higher than a year ago, about $7 more a tank, according to the EIA.');

  assert.equal(at('12/10/26'), null);            // 15 days out: not yet
  assert.equal(at('12/26/26'), null);            // the day after: gone
  assert.match(at('12/24/26').parts[0], /^Christmas is tomorrow$/);
  assert.match(at('12/25/26').parts[0], /^Christmas is today$/);

  // The movable holidays land on the right dates.
  assert.equal(at('5/25/26', { context: {} }).parts[0], 'Memorial Day is today');      // last Monday of May 2026
  assert.equal(at('5/31/27', { context: {} }).parts[0], 'Memorial Day is today');      // May 31, 2027 is a Monday
  assert.equal(at('9/7/26', { context: {} }).parts[0], 'Labor Day is today');          // first Monday of September
  assert.equal(at('11/26/26', { context: {} }).parts[0], 'Thanksgiving is today');     // fourth Thursday
  assert.equal(at('7/1/26', { context: {} }).parts[0], 'July Fourth is 3 days away');
  assert.equal(at('3/10/26'), null);

  // No recent EIA year-ago figure: the cost stands alone, nothing is invented.
  const bare = at('12/11/26', { context: {} });
  assert.equal(bare.parts.length, 2);
  assert.doesNotMatch(bare.text, /Midwest/);
  // A drop reads as one, and a small tank difference is given in cents.
  const down = at('12/11/26', { gallons: 12, context: { midwest: { regular: { price: 3.17, as_of: '2026-12-07', year_ago: 3.22 } } } });
  assert.equal(down.parts[2], 'Midwest down 5¢ on last year');
  assert.match(down.text, /5¢ a gallon lower than a year ago, about 60¢ less a tank/);
  // No price, no line.
  assert.equal(at('12/11/26', { price: null }), null);
});

test('wholesaleOutlook: last week\'s wholesale move, when it is big and recent enough to matter', () => {
  const context = { wholesale: {
    gasoline: { price: 2.479, as_of: '2026-12-08', prior: 2.532, prior_as_of: '2026-12-01' },
    diesel: { price: 3.353, as_of: '2026-12-08', prior: 3.641, prior_as_of: '2026-12-01' } } };
  const gas = L.wholesaleOutlook(context, 'regular', '12/11/26');
  assert.equal(gas.c, -5);
  assert.equal(gas.short, 'Wholesale gasoline fell 5¢ in the week to Dec 8; pump prices usually follow');
  assert.equal(gas.text, 'Wholesale gasoline on the Gulf Coast averaged 5¢ a gallon less in the week to Dec 8 than the week before, according to the EIA. ' +
    'Over the past five years, Midwest pump prices moved the same way the following week about 2 times in 3.');
  // Premium and mid-grade follow gasoline; diesel has its own series.
  assert.equal(L.wholesaleOutlook(context, 'premium', '12/11/26').c, -5);
  const diesel = L.wholesaleOutlook(context, 'diesel', '12/11/26');
  assert.equal(diesel.c, -29);
  assert.match(diesel.short, /^Wholesale diesel fell 29¢ /);
  // A rise reads as one.
  const up = L.wholesaleOutlook({ wholesale: { gasoline: { price: 2.70, as_of: '2026-12-08', prior: 2.50 } } }, 'regular', '12/11/26');
  assert.match(up.short, /^Wholesale gasoline rose 20¢ /);
  assert.match(up.text, /averaged 20¢ a gallon more in the week to Dec 8 than the week before/);
  // Under 5 cents is noise: say nothing.
  assert.equal(L.wholesaleOutlook({ wholesale: { gasoline: { price: 2.50, as_of: '2026-12-08', prior: 2.54 } } }, 'regular', '12/11/26'), null);
  // An old figure is not a forecast: more than ten days behind today's prices, nothing.
  assert.equal(L.wholesaleOutlook(context, 'regular', '12/19/26'), null);
  assert.ok(L.wholesaleOutlook(context, 'regular', '12/18/26'));
  // Missing data, missing earlier average: nothing.
  assert.equal(L.wholesaleOutlook({}, 'regular', '12/11/26'), null);
  assert.equal(L.wholesaleOutlook({ wholesale: { gasoline: { price: 2.5, as_of: '2026-12-08' } } }, 'regular', '12/11/26'), null);
  // A block written before 2026-12-12 compared one day with one day: not shown.
  assert.equal(L.wholesaleOutlook({ wholesale: { diesel: { price: 3.217, as_of: '2026-12-08', week_ago: 3.737, week_ago_as_of: '2026-12-01' } } }, 'diesel', '12/11/26'), null);
});

test('gallonBreakdown: crude, the two taxes and everything else add up to the pump price', () => {
  const context = { wti: 85.35, wti_as_of: '2026-12-04' };
  const b = L.gallonBreakdown(context, 'regular', 3.076, '12/11/26');
  assert.equal(b.total, 308);
  assert.equal(b.parts.map(p => [p.key, p.cents, p.share].join(' ')).join(', '),
    'crude 203 66, rest 54 18, state 33 11, federal 18 6');
  assert.equal(b.parts.reduce((n, p) => n + p.cents, 0), b.total);
  assert.equal(b.text, 'Of the $3.08 Wisconsin drivers pay for a gallon of regular gas, about $2.03 is the cost of crude oil, ' +
    '51¢ is state and federal tax, and 54¢ covers refining, delivery and the station.');
  // Diesel carries the higher federal tax.
  const d = L.gallonBreakdown(context, 'diesel', 5.178, '12/11/26');
  assert.equal(d.parts.map(p => p.cents).join(' '), '203 258 33 24');
  // A higher grade's premium lands in refining, not in crude or tax.
  assert.equal(L.gallonBreakdown(context, 'premium', 4.322, '12/11/26').parts.map(p => p.cents).join(' '), '203 178 33 18');
  // Crude price too old to set beside today's pump price, or missing: nothing.
  assert.equal(L.gallonBreakdown(context, 'regular', 3.076, '12/19/26'), null);
  assert.equal(L.gallonBreakdown({}, 'regular', 3.076, '12/11/26'), null);
  assert.equal(L.gallonBreakdown(context, 'regular', null, '12/11/26'), null);
  // Crude and tax alone exceed the pump price (a crude spike not yet at the pump): no split.
  assert.equal(L.gallonBreakdown({ wti: 120, wti_as_of: '2026-12-04' }, 'regular', 3.076, '12/11/26'), null);
});

test('shoppingSavings: what each city\'s cheapest-to-priciest gap is worth on a tank', () => {
  const m = (lo, hi, n, extra) => ({ low: { regular: lo }, high: { regular: hi }, station_count: { regular: n }, ...extra });
  const metros = {
    Wausau: m(3.08, 3.13, 18), Milwaukee: m(2.95, 3.79, 12), Merrill: m(2.96, 3.39, 19), Madison: m(2.99, 3.39, 15),
    'Eau Claire': m(2.94, 2.94, 19),
    Antigo: m(3.16, 3.39, 4),                    // too few stations for the gap to mean anything
    Racine: m(2.95, 3.19, 10, { stale: true }),  // carried forward from an earlier run
    Superior: { low: {}, high: {}, station_count: {} },
  };
  const rows = L.shoppingSavings(metros, 'regular', 15);
  assert.equal(rows.map(r => `${r.city} ${r.cents} ${r.save}`).join(', '),
    'Milwaukee 84 12.6, Merrill 43 6.45, Madison 40 6, Wausau 5 0.75, Eau Claire 0 0');
  assert.equal(L.shoppingStory(rows), 'Shopping around pays most in Milwaukee, where the cheapest and priciest stations are 84¢ a gallon apart ' +
    '($12.60 on this tank), then Merrill ($6.45) and Madison ($6.00).');
  // Only one city with a gap worth a detour; then none.
  assert.equal(L.shoppingStory(rows.filter(r => r.city !== 'Merrill' && r.city !== 'Madison')),
    'Shopping around pays most in Milwaukee, where the cheapest and priciest stations are 84¢ a gallon apart ($12.60 on this tank).');
  assert.equal(L.shoppingStory(rows.slice(3)), 'Stations are within 5¢ a gallon of each other in every city today, so shopping around saves little.');
  assert.equal(L.shoppingStory([]), null);
  assert.equal(L.shoppingSavings({}, 'regular', 15).length, 0);
  assert.equal(L.shoppingSavings(metros, 'diesel', 15).length, 0);
});

test('areaSeries: an area is the mean of its cities, a missed day borrows, methods never mix', () => {
  const central = L.AREAS.find(a => a.key === 'central'), state = L.AREAS.find(a => a.key === 'state');
  const day = (base, skip = [], method = 2) => {
    const e = { statewide: { regular: 3.0 }, method };
    central.cities.forEach((c, i) => { if (!skip.includes(c)) e[c] = { regular: base + i * 0.01 }; });
    return e;
  };
  const history = {
    '12/01/26': day(3.00, [], 1),           // old method
    '12/02/26': day(3.10),
    '12/03/26': day(3.20, ['Antigo']),      // Antigo missed: borrows 12/02
    '12/04/26': day(3.30),
  };
  const s = L.areaSeries(history, central, 'regular');
  assert.equal([...s.map(p => p.key)].join(), ['12/01/26', '12/02/26', '12/03/26', '12/04/26'].join());
  assert.equal(s[1].price, 3.13);           // 3.10 + mean(0..0.06)
  // Six cities at 3.20+i/100 and Antigo's 3.16 from the day before.
  assert.equal(s[2].price, Math.round((3.20 * 6 + 0.15 + 3.16) / 7 * 1000) / 1000);
  // A city missing on the first day of a method has nothing to borrow: no figure.
  const gap = { '12/01/26': day(3.00, [], 1), '12/02/26': day(3.10, ['Wausau']) };
  assert.equal([...L.areaSeries(gap, central, 'regular').map(p => p.key)].join(), ['12/01/26'].join());
  // Older than a week is not borrowed either.
  const old = { '12/01/26': day(3.10), '12/10/26': day(3.20, ['Wausau']) };
  assert.equal([...L.areaSeries(old, central, 'regular').map(p => p.key)].join(), ['12/01/26'].join());
  // The state is the recorded statewide figure; one city never borrows.
  assert.equal([...L.areaSeries(history, state, 'regular').map(p => p.price)].join(), [3, 3, 3, 3].join());
  const wausau = L.AREAS.find(a => a.key === 'wausau');
  assert.equal(L.areaSeries({ '12/02/26': day(3.10), '12/03/26': day(3.20, ['Wausau']) }, wausau, 'regular').length, 1);
});

test('areaToday: average, station extremes and metros for the area; null when a member is missing', () => {
  const central = L.AREAS.find(a => a.key === 'central');
  const metros = { Madison: { current_avg: { regular: 2.5 }, low: { regular: 2.0 }, high: { regular: 3.9 } } };
  central.cities.forEach((c, i) => { metros[c] = { current_avg: { regular: 3 + i * 0.01 }, low: { regular: 2.9 - i * 0.01 }, high: { regular: 3.2 + i * 0.01 } }; });
  const data = { statewide: { current_avg: { regular: 3.08 }, low: { regular: 2.0 }, high: { regular: 3.9 } }, metros };
  const a = L.areaToday(data, central, 'regular');
  assert.equal(a.price, 3.03);
  assert.equal(a.low, 2.84);
  assert.ok(Math.abs(a.high - 3.26) < 1e-9);
  assert.equal(Object.keys(a.metros).sort().join(), [...central.cities].sort().join());
  assert.equal(L.areaToday(data, central, 'diesel'), null);
  assert.equal(L.areaToday(data, L.AREAS[0], 'regular').price, 3.08);
  assert.equal(L.areaToday(data, L.AREAS[0], 'regular').low, 2.0);
});

test('seasonalNorm + seasonalStory: this week against the same week in the five years before', () => {
  const W = 7 * 864e5, end = Date.UTC(2026, 11, 7);
  // Six years and a bit of weekly points: each calendar year sits at its own level.
  const level = { 2020: 2.0, 2021: 3.0, 2022: 4.0, 2023: 3.2, 2024: 3.0, 2025: 2.8, 2026: 3.17 };
  const series = [];
  for (let t = end - 330 * W; t <= end; t += W) series.push({ t, price: level[new Date(t).getUTCFullYear()] });
  const rows = L.seasonalNorm(series);
  assert.equal(rows.length, 53);
  const r = rows.at(-1);
  assert.equal(r.price, 3.17);
  assert.equal(r.lo, 2.8);
  assert.equal(r.hi, 4.0);
  assert.ok(Math.abs(r.avg - 3.2) < 1e-9);
  assert.equal(r.past.map(p => p.year).join(), '2025,2024,2023,2022,2021');
  const s = L.seasonalStory(rows, 'regular');
  assert.equal(s.c, -3);
  assert.equal(s.headline, 'Midwest regular gas is about where it usually is in early December');
  assert.match(s.dek, /^\$3\.17 a gallon the week of Dec 7; the same week averaged \$3\.20 over the past 5 years \(\$2\.80 in 2025 to \$4\.00 in 2022\)\. Not adjusted for inflation\.$/);
  assert.equal(s.cheaperThan, 2);     // lower than 2022 and 2023 only
  assert.equal(s.pricierThan, 3);
  const high = series.map(p => (p.t === end ? { t: p.t, price: 3.75 } : p));
  assert.equal(L.seasonalStory(L.seasonalNorm(high), 'diesel').headline, 'Midwest diesel is 55¢ above the usual for early December');
  // Too little history for five full years back: no comparison at all.
  assert.equal(L.seasonalNorm(series.slice(-200)), null);
  assert.equal(L.seasonalStory(null, 'regular'), null);
});

test('heatGrid + heatStory: each city on each day against that day\'s state average', () => {
  const history = {
    '11/20/26': { statewide: { regular: 3.00 }, A: { regular: 9.99 } },                 // method 1: never mixed in
    '12/01/26': { method: 2, statewide: { regular: 3.00 }, A: { regular: 3.20 }, B: { regular: 2.80 }, C: { regular: 3.02 }, D: { regular: 3.01 } },
    '12/02/26': { method: 2, statewide: { regular: 3.10 }, A: { regular: 3.30 }, B: { regular: 2.90 }, D: { regular: 3.11 } },
    '12/03/26': { method: 2, statewide: { regular: 3.20 }, A: { regular: 3.36 }, B: { regular: 3.02 }, C: { regular: 3.20 }, D: { regular: 3.21 }, New: { regular: 3.90 } },
  };
  const g = L.heatGrid(history, 'regular');
  assert.equal(g.days.map(d => d.key).join(), '12/01/26,12/02/26,12/03/26');
  // Priciest first by average gap; cities short of readings follow, in the same order.
  assert.equal(g.rows.map(r => r.name).join(), 'A,D,B,New,C');
  const a = g.rows[0];
  assert.equal(a.cells.map(c => c.c).join(), '20,20,16');
  assert.equal(a.cells.map(c => c.bin).join(), '4,4,4');
  assert.equal(g.rows[4].cells[1], null);                       // C missed 12/02
  assert.equal(g.rows[2].cells.map(c => c.bin).join(), '0,0,0');
  const s = L.heatStory(g, 'regular');
  // "New" has one day of three, so it cannot lead the headline.
  assert.equal(s.headline, 'A has averaged 19¢ above the state over 3 days, B 19¢ below');
  assert.ok(s.dek.endsWith('2 cities were above the state average every day and 1 below it every day.'));
  assert.equal(L.heatGrid({ '12/01/26': { method: 2, statewide: { regular: 3 }, A: { regular: 3 } } }, 'regular'), null);
  assert.equal(L.heatGrid(history, 'diesel'), null);
});

test('dieselGap + dieselGapStory: the gap now, the usual gap, and the widest week', () => {
  const WEEK = 7 * 864e5, t0 = Date.UTC(2015, 0, 5);
  const n = 620;                                    // nearly 12 years of weeks
  const regular = Array.from({ length: n }, (_, i) => ({ t: t0 + i * WEEK, price: 3.00 }));
  // 50 cents apart, except one early spike (outside the window) and a wide finish.
  const diesel = regular.map((p, i) => ({ t: p.t, price: 3.50 + (i === 100 ? 2.50 : 0) + (i >= n - 4 ? 1.00 : 0) + (i === n - 2 ? 0.40 : 0) }));
  const g = L.dieselGap(diesel, regular);
  assert.ok(g.rows.length >= 260 && g.rows.length <= 262);
  assert.ok(Math.abs(g.last.gap - 1.5) < 1e-9);
  assert.equal(g.widest.t, t0 + (n - 2) * WEEK);    // widest of the window
  assert.equal(g.record.t, t0 + 100 * WEEK);        // but not of the record
  assert.equal(g.since.t, t0 + (n - 2) * WEEK);     // last week at least as wide as now
  const s = L.dieselGapStory(g, { diesel: 5.157, regular: 3.077 });
  assert.equal(s.c, 150);
  assert.equal(s.usual, 52);
  assert.equal(s.headline, 'Midwest diesel costs $1.50 more than regular, more than twice the usual gap');
  assert.ok(s.dek.includes('averaged 52¢ over the past 5 years') && s.dek.includes('widest at $1.90'));
  assert.ok(!s.dek.includes('back to'));            // not the record, so no record claim
  assert.ok(s.dek.endsWith("In Wisconsin today it is $2.08, by WPR's tracking."));
  // A flat gap is "about the usual"; the widest week of all time is called the record.
  const flat = regular.map(p => ({ t: p.t, price: p.price + 0.5 }));
  assert.equal(L.dieselGapStory(L.dieselGap(flat, regular)).headline, 'Midwest diesel costs 50¢ more than regular, about the usual gap');
  const rec = regular.map((p, i) => ({ t: p.t, price: p.price + (i === n - 3 ? 2 : 0.5) }));
  assert.ok(L.dieselGapStory(L.dieselGap(rec, regular)).dek.includes("the most in EIA's weekly figures back to 2015."));
  assert.equal(L.dieselGap(diesel.slice(-100), regular), null);   // under five years
});

test('toCsv: quoting, blanks, and no formulas from scraped text', () => {
  const csv = L.toCsv(['City', 'Price', 'Note'], [
    ['Wausau', 3.08, null],
    ['Fond du Lac, Wis.', '3.10', 'said "cheap"'],
    ['=HYPERLINK("x")', -0.07, '-7'],
    ['@home', '+12', 'two\nlines'],
  ]);
  assert.equal(csv, [
    'City,Price,Note',
    'Wausau,3.08,',
    '"Fond du Lac, Wis.",3.10,"said ""cheap"""',
    '"\'=HYPERLINK(""x"")",-0.07,-7',
    '\'@home,\'+12,"two\nlines"',
  ].join('\r\n') + '\r\n');
});

test('roadMiles + tripCost: the drive between two cities, and where to fill up', () => {
  const table = { 'Madison|Wausau': 143, 'Milwaukee|Wausau': 189 };
  assert.equal(L.roadMiles(table, 'Wausau', 'Madison'), 143);
  assert.equal(L.roadMiles(table, 'Madison', 'Wausau'), 143);
  assert.equal(L.roadMiles(table, 'Wausau', 'Wausau'), null);
  assert.equal(L.roadMiles(table, 'Wausau', 'Superior'), null);
  assert.equal(L.roadMiles(null, 'Wausau', 'Madison'), null);

  const metros = {
    Wausau: { current_avg: { regular: 3.09 } },
    Madison: { current_avg: { regular: 3.13 } },
    Milwaukee: { current_avg: { regular: 3.40 } },
  };
  const t = L.tripCost({ metros, table, from: 'Wausau', to: 'Milwaukee', fuel: 'regular', mpg: 28 });
  assert.equal(t.miles, 189);
  assert.equal(t.gallons, 6.75);
  assert.equal(t.cost, 20.86);
  assert.equal(t.round, 41.72);
  assert.deepEqual({ ...t.there }, { price: 3.40, c: 31, save: 2.09 });
  // Under 5 cents apart: nothing to say about where to fill up.
  assert.equal(L.tripCost({ metros, table, from: 'Wausau', to: 'Madison', fuel: 'regular', mpg: 28 }).there, null);
  // A carried-forward price is not compared.
  metros.Milwaukee.stale = true;
  assert.equal(L.tripCost({ metros, table, from: 'Wausau', to: 'Milwaukee', fuel: 'regular', mpg: 28 }).there, null);
  // No route, no fuel, no mpg: no figure.
  assert.equal(L.tripCost({ metros, table, from: 'Wausau', to: 'Superior', fuel: 'regular', mpg: 28 }), null);
  assert.equal(L.tripCost({ metros, table, from: 'Wausau', to: 'Madison', fuel: 'diesel', mpg: 28 }), null);
  assert.equal(L.tripCost({ metros, table, from: 'Wausau', to: 'Madison', fuel: 'regular', mpg: 0 }), null);
  for (const v of L.VEHICLES) assert.ok(v.mpg > 10 && v.mpg < 50, `${v.key} has a typical mpg`);
});

test('priceAge: how long ago a station price was reported', () => {
  const now = Date.parse('2026-12-13T01:00:00Z');
  assert.deepEqual({ ...L.priceAge('2026-12-13T00:29:49Z', now) }, { hours: (now - Date.parse('2026-12-13T00:29:49Z')) / 36e5, text: 'within the hour', old: false });
  assert.equal(L.priceAge('2026-12-12T17:38:58Z', now).text, '7h ago');
  assert.equal(L.priceAge('2026-12-11T20:00:00Z', now).text, '1 day ago');
  assert.equal(L.priceAge('2026-12-11T20:00:00Z', now).old, false);
  const old = L.priceAge('2026-12-10T00:00:00Z', now);
  assert.equal(old.text, '3 days ago');
  assert.equal(old.old, true);
  // A clock a few minutes ahead is not an error; a time well in the future is.
  assert.equal(L.priceAge('2026-12-13T01:20:00Z', now).text, 'within the hour');
  assert.equal(L.priceAge('2026-12-14T01:20:00Z', now), null);
  for (const bad of [undefined, null, '', 'soon', 12]) assert.equal(L.priceAge(bad, now), null);
});

test('stationRecord: said only for a station lowest on half the days, with three weeks behind it', () => {
  assert.equal(L.stationRecord({ low_days: 26, days: 30 }).short, 'lowest 26 of 30 days');
  assert.match(L.stationRecord({ low_days: 11, days: 21 }).text, /alone or tied, on 11 of the 21 days/);
  assert.equal(L.stationRecord({ low_days: 10, days: 21 }), null);   // under half
  assert.equal(L.stationRecord({ low_days: 20, days: 20 }), null);   // too few days
  for (const bad of [undefined, null, {}, { low_days: 31, days: 30 }, { low_days: '26', days: 30 }]) assert.equal(L.stationRecord(bad), null);
});

test('weekdayPattern + weekdayStory: a weekday is named only when it is real', () => {
  const DAY = 864e5, start = Date.UTC(2026, 10, 22);   // a Sunday
  // A steady fall of half a cent a day, Mondays 2 cents under and Thursdays 2 cents over.
  const make = (days, effect, noise = () => 0) => Array.from({ length: days }, (_, i) => {
    const t = start + i * DAY, dow = new Date(t).getUTCDay();
    return { t, price: 3.5 - i * 0.005 + (effect[dow] || 0) / 100 + noise(i) / 100 };
  });
  const p = L.weekdayPattern(make(98, { 1: -2, 4: 2 }));
  assert.equal(p.weeks, 13);            // the first and last three days have no full week around them
  assert.equal(p.cheapest.name, 'Monday');
  assert.equal(p.cheapest.c, -2);
  assert.equal(p.priciest.name, 'Thursday');
  assert.equal(L.weekdayStory(p, 'regular'),
    'Over the past 13 weeks, Wisconsin regular gas has run about 2¢ below its weekly average on Mondays and about 2¢ above it on Thursdays.');

  // Too short a record: nothing at all.
  assert.equal(L.weekdayPattern(make(60, { 1: -2 })), null);
  assert.equal(L.weekdayStory(null, 'regular'), null);

  // A falling month with no weekday effect: the trend is not mistaken for one.
  const flat = L.weekdayPattern(make(98, {}));
  assert.equal(flat.cheapest, null);
  assert.equal(flat.priciest, null);
  assert.equal(L.weekdayStory(flat, 'diesel'), 'No day of the week has been reliably cheaper for Wisconsin diesel over the past 13 weeks.');

  // One freak Tuesday (20 cents under) moves the average but not the share of weeks.
  const freak = L.weekdayPattern(make(98, {}, i => (i === 44 ? -20 : 0)));
  assert.equal(freak.cheapest, null);

  // Only a pricier day found: the sentence still names its yardstick.
  const high = L.weekdayPattern(make(98, { 5: 3 }));
  assert.equal(high.cheapest, null);
  assert.equal(L.weekdayStory(high, 'regular'), 'Over the past 13 weeks, Wisconsin regular gas has run about 3¢ above its weekly average on Fridays.');

  // Missing days are tolerated; a weekday that was never read is not.
  assert.ok(L.weekdayPattern(make(120, { 1: -2 }).filter((_, i) => i % 17 !== 0)));
  assert.equal(L.weekdayPattern(make(120, { 1: -2 }).filter(q => new Date(q.t).getUTCDay() !== 3)), null);
});
