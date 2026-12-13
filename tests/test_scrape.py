"""Unit tests for the pure (no-network) logic in scrape_gas_prices.py.

These guard the parts most likely to break silently when GasBuddy changes its
markup or response shape: station-price aggregation, cheapest-station extraction,
history-based comparisons, the newsroom blurb, stale-city preservation, history
capping, and output validation.

Run: pytest -q
"""
import json

import pytest

import scrape_gas_prices as s


# ---------------------------------------------------------------------------
# parse_station_results
# ---------------------------------------------------------------------------

def _station(*prices):
    """Build a GasBuddy station node from (fuelProduct, credit_price) pairs."""
    return {"prices": [{"fuelProduct": fp, "credit": {"price": p}, "cash": None}
                       for fp, p in prices]}


def test_parse_station_results_basic_aggregation():
    results = [
        _station(("regular_gas", 3.00), ("premium_gas", 4.00)),
        _station(("regular_gas", 3.50)),
    ]
    out = s.parse_station_results(results)
    assert out["current_avg"]["regular"] == 3.25
    assert out["low"]["regular"] == 3.0
    assert out["high"]["regular"] == 3.5
    assert out["station_count"]["regular"] == 2
    assert out["current_avg"]["premium"] == 4.0


def test_parse_station_results_filters_out_of_range_prices():
    # 0.00 (placeholder) and 99.99 (garbage) must be dropped; only 3.10 counts.
    results = [_station(("regular_gas", 0.0), ("regular_gas", 99.99), ("regular_gas", 3.10))]
    out = s.parse_station_results(results)
    assert out["station_count"]["regular"] == 1
    assert out["current_avg"]["regular"] == 3.1


def test_parse_station_results_prefers_credit_over_cash():
    node = {"prices": [{"fuelProduct": "regular_gas",
                        "credit": {"price": 3.20}, "cash": {"price": 3.05}}]}
    out = s.parse_station_results([node])
    assert out["current_avg"]["regular"] == 3.2


def test_parse_station_results_falls_back_to_cash():
    node = {"prices": [{"fuelProduct": "regular_gas",
                        "credit": None, "cash": {"price": 3.05}}]}
    out = s.parse_station_results([node])
    assert out["current_avg"]["regular"] == 3.05


def test_parse_station_results_none_when_empty():
    assert s.parse_station_results([]) is None


def test_parse_station_results_none_when_no_regular():
    # Only premium present — widget requires regular, so this city is unusable.
    assert s.parse_station_results([_station(("premium_gas", 4.0))]) is None


# ---------------------------------------------------------------------------
# extract_cheapest_stations
# ---------------------------------------------------------------------------

def _named(name, reg, line1="123 Main St", locality="Wausau", extra=()):
    prices = [{"fuelProduct": "regular_gas", "credit": {"price": reg}, "cash": None}]
    for fp, p in extra:
        prices.append({"fuelProduct": fp, "credit": {"price": p}, "cash": None})
    return {"name": name, "address": {"line1": line1, "locality": locality}, "prices": prices}


def test_extract_cheapest_stations_sorted_with_address():
    results = [_named("Kwik Trip", 3.69), _named("Costco", 3.59), _named("BP", 3.99)]
    out = s.extract_cheapest_stations(results)
    assert [st["name"] for st in out] == ["Costco", "Kwik Trip", "BP"]
    assert out[0]["prices"]["regular"] == 3.59
    assert out[0]["address"] == "123 Main St, Wausau"


def test_extract_cheapest_stations_respects_limit():
    results = [_named(f"Station {i}", 3.0 + i / 100) for i in range(20)]
    assert len(s.extract_cheapest_stations(results, limit=5)) == 5


def test_extract_cheapest_stations_skips_unnamed_and_no_regular():
    results = [
        {"name": "", "address": {}, "prices": [{"fuelProduct": "regular_gas", "credit": {"price": 3.1}}]},
        {"name": "Diesel Only", "prices": [{"fuelProduct": "diesel", "credit": {"price": 4.0}}]},
        _named("Good", 3.5),
    ]
    out = s.extract_cheapest_stations(results)
    assert [st["name"] for st in out] == ["Good"]


def test_extract_cheapest_stations_keeps_all_fuel_prices():
    results = [_named("Kwik Trip", 3.69, extra=[("diesel", 4.59), ("premium_gas", 4.29)])]
    st0 = s.extract_cheapest_stations(results)[0]
    assert st0["prices"] == {"regular": 3.69, "diesel": 4.59, "premium": 4.29}


# ---------------------------------------------------------------------------
# merge_with_previous + recalculate_statewide
# ---------------------------------------------------------------------------

def _city(reg):
    return {"current_avg": {"regular": reg}, "low": {"regular": reg},
            "high": {"regular": reg}}


def test_merge_preserves_failed_city_as_stale():
    data = {"metros": {"Wausau": _city(4.0)}, "statewide": {}}
    prev = {"price_date": "06/01/26", "metros": {"Madison": _city(3.6)}}
    s.merge_with_previous(data, prev)

    assert data["metros"]["Madison"]["stale"] is True
    assert data["metros"]["Madison"]["stale_from"] == "06/01/26"
    # statewide recomputed across both cities: mean(4.0, 3.6) = 3.8
    assert data["statewide"]["current_avg"]["regular"] == 3.8


def test_merge_does_not_overwrite_fresh_city():
    data = {"metros": {"Wausau": _city(4.0)}, "statewide": {}}
    prev = {"price_date": "06/01/26", "metros": {"Wausau": _city(9.9)}}
    s.merge_with_previous(data, prev)
    assert data["metros"]["Wausau"]["current_avg"]["regular"] == 4.0
    assert "stale" not in data["metros"]["Wausau"]


def test_merge_noop_without_previous():
    data = {"metros": {"Wausau": _city(4.0)}, "statewide": {}}
    s.merge_with_previous(data, {})
    assert list(data["metros"]) == ["Wausau"]


# ---------------------------------------------------------------------------
# update_history
# ---------------------------------------------------------------------------

def test_update_history_excludes_stale_and_records_statewide(tmp_path):
    data = {
        "price_date": "06/03/26",
        "statewide": {"current_avg": {"regular": 3.9}},
        "metros": {
            "Wausau": _city(4.0),
            "Madison": {**_city(3.6), "stale": True, "stale_from": "06/01/26"},
        },
    }
    s.update_history(data, str(tmp_path))
    hist = json.loads((tmp_path / "gas_prices_history.json").read_text())
    assert hist["06/03/26"]["statewide"]["regular"] == 3.9
    assert "Wausau" in hist["06/03/26"]
    assert "Madison" not in hist["06/03/26"]  # stale excluded


def test_update_history_caps_at_400_days(tmp_path):
    from datetime import date, timedelta

    hist_path = tmp_path / "gas_prices_history.json"
    start = date(2025, 1, 1)
    days = [start + timedelta(days=i) for i in range(405)]
    seed = {d.strftime("%m/%d/%y"): {"statewide": {"regular": 3.0}} for d in days}
    hist_path.write_text(json.dumps(seed))

    today = (days[-1] + timedelta(days=1)).strftime("%m/%d/%y")
    data = {"price_date": today, "statewide": {"current_avg": {"regular": 3.9}}, "metros": {}}
    s.update_history(data, str(tmp_path))
    hist = json.loads(hist_path.read_text())

    assert len(hist) == 400
    assert today in hist                                # newest kept
    assert days[0].strftime("%m/%d/%y") not in hist     # oldest trimmed
    # Trimming must be chronological: the 6 oldest days go, nothing newer.
    assert days[6].strftime("%m/%d/%y") in hist
    assert days[5].strftime("%m/%d/%y") not in hist


def test_update_history_trims_by_date_not_string(tmp_path):
    """A string sort would keep December and drop January of the following year."""
    hist_path = tmp_path / "gas_prices_history.json"
    seed = {
        "12/30/25": {"statewide": {"regular": 3.0}},   # oldest by date, LAST by string
        "01/02/26": {"statewide": {"regular": 3.1}},
        "01/03/26": {"statewide": {"regular": 3.2}},
    }
    hist_path.write_text(json.dumps(seed))

    data = {"price_date": "01/04/26", "statewide": {"current_avg": {"regular": 3.3}},
            "metros": {}}
    s.update_history(data, str(tmp_path))
    hist = json.loads(hist_path.read_text())
    assert len(hist) == 4  # under the 400 cap, nothing trimmed
    # The real guarantee: chronological order is recoverable from the keys.
    ordered = sorted(hist, key=s.history_key_date)
    assert ordered == ["12/30/25", "01/02/26", "01/03/26", "01/04/26"]


def test_normalize_history_keys_pads_legacy_and_drops_junk():
    normalized = s.normalize_history_keys({
        "3/18/26": {"statewide": {"regular": 3.0}},    # legacy unpadded
        "07/27/26": {"statewide": {"regular": 3.8}},   # already canonical
        "not-a-date": {"statewide": {"regular": 9.9}}, # unplaceable on a timeline
    })
    assert set(normalized) == {"03/18/26", "07/27/26"}
    assert normalized["03/18/26"]["statewide"]["regular"] == 3.0


def test_history_key_date_orders_across_years():
    keys = ["3/18/26", "12/30/25", "07/27/26", "01/02/26"]
    assert sorted(keys, key=s.history_key_date) == \
        ["12/30/25", "01/02/26", "3/18/26", "07/27/26"]


def test_update_history_normalizes_existing_file(tmp_path):
    hist_path = tmp_path / "gas_prices_history.json"
    hist_path.write_text(json.dumps({"3/18/26": {"statewide": {"regular": 3.0}}}))
    data = {"price_date": "07/27/26", "statewide": {"current_avg": {"regular": 3.8}},
            "metros": {}}
    s.update_history(data, str(tmp_path))
    hist = json.loads(hist_path.read_text())
    assert set(hist) == {"03/18/26", "07/27/26"}  # legacy key self-healed


# ---------------------------------------------------------------------------
# validate_output
# ---------------------------------------------------------------------------

def _valid_output():
    return {
        "source": "GasBuddy", "price_date": "06/03/26", "scraped_at": "2026-06-03T00:00:00+00:00",
        "statewide": {"current_avg": {"regular": 3.9}},
        "metros": {"Wausau": _city(3.9)},
    }


def test_validate_output_accepts_good_data():
    s.validate_output(_valid_output())  # should not raise


@pytest.mark.parametrize("mutate", [
    lambda d: d.pop("metros"),
    lambda d: d.update(metros={}),
    lambda d: d["statewide"]["current_avg"].update(regular=0.0),
    lambda d: d["statewide"]["current_avg"].update(regular="N/A"),
    lambda d: d.pop("scraped_at"),
])
def test_validate_output_rejects_bad_data(mutate):
    d = _valid_output()
    mutate(d)
    with pytest.raises(ValueError):
        s.validate_output(d)


# ---------------------------------------------------------------------------
# compute_statewide (station-count weighted)
# ---------------------------------------------------------------------------

def test_compute_statewide_weights_by_station_count():
    metros = {
        "Big":   {"current_avg": {"regular": 4.00}, "low": {"regular": 3.9},
                  "high": {"regular": 4.1}, "station_count": {"regular": 30}},
        "Small": {"current_avg": {"regular": 3.00}, "low": {"regular": 2.9},
                  "high": {"regular": 3.1}, "station_count": {"regular": 10}},
    }
    sw = s.compute_statewide(metros)
    # weighted: (4.00*30 + 3.00*10) / 40 = 3.75  (unweighted would be 3.50)
    assert sw["current_avg"]["regular"] == 3.75
    assert sw["low"]["regular"] == 2.9   # absolute min across cities
    assert sw["high"]["regular"] == 4.1  # absolute max across cities


def test_compute_statewide_leaves_local_only_towns_out_of_the_average():
    """Adding small towns must not move the statewide series; their station
    extremes still count."""
    metros = {
        "Wausau":   {"current_avg": {"regular": 3.00}, "low": {"regular": 2.9},
                     "high": {"regular": 3.1}, "station_count": {"regular": 20}},
        "Minocqua": {"current_avg": {"regular": 3.40}, "low": {"regular": 3.2},
                     "high": {"regular": 3.6}, "station_count": {"regular": 20}},
    }
    assert "Minocqua" in s.LOCAL_ONLY_CITIES
    sw = s.compute_statewide(metros)
    assert sw["current_avg"]["regular"] == 3.00
    assert sw["low"]["regular"] == 2.9
    assert sw["high"]["regular"] == 3.6
    assert s.LOCAL_ONLY_CITIES <= set(s.CITIES)


def test_compute_statewide_defaults_weight_when_count_missing():
    metros = {
        "A": _city(4.0),  # no station_count -> weight defaults to 1
        "B": _city(3.0),
    }
    sw = s.compute_statewide(metros)
    assert sw["current_avg"]["regular"] == 3.5


# ---------------------------------------------------------------------------
# build_summary (newsroom blurb)
# ---------------------------------------------------------------------------

def test_build_summary_full():
    data = {
        "price_date": "06/04/26", "method": s.PRICE_METHOD,
        "statewide": {"current_avg": {"regular": 3.92}},   # GasBuddy headline number
        "aaa": {                                            # AAA: year-ago only
            "as_of": "06/04/26",
            "current": {"regular": 4.07}, "week_ago": {"regular": 4.33},
            "month_ago": {"regular": 4.37}, "year_ago": {"regular": 2.97},
        },
        "metros": {"Madison": _city(3.68), "Wausau": _city(4.41)},
    }
    hist = _synth_history("06/03/26", 40, 4.30, overrides={"05/28/26": 4.18})
    midwest = {"regular": {"price": 4.02, "as_of": "2026-06-01", "year_ago": 2.92, "year_ago_as_of": "2025-06-02"}}
    out = s.build_summary(data, hist, midwest)
    assert out["as_of"] == "June 4, 2026"
    assert out["headline"] == "Wisconsin gas averages $3.92/gal"
    b = out["blurb"]
    assert "averaging $3.92 a gallon across Wisconsin" in b
    assert "according to GasBuddy" in b
    # Week and month come from WPR's own history of the headline figure.
    assert "That is 26¢ lower than a week ago and 38¢ lower than a month ago, by WPR's daily tracking." in b
    # dollars, not "110¢"; and named as the Midwest's, never as Wisconsin's
    assert "Across the Midwest, regular is $1.10 higher than a year ago, according to the EIA's weekly survey." in b
    assert "AAA" not in b
    assert "lowest metro average in Madison ($3.68)" in b
    assert "highest in Wausau ($4.41)" in b


def test_build_summary_year_ago_is_the_midwest_survey_and_only_while_recent():
    data = {
        "price_date": "12/10/26", "method": 2,
        "statewide": {"current_avg": {"regular": 3.08}},
        "aaa": {"as_of": "12/10/26", "current": {"regular": 3.16}, "year_ago": {"regular": 2.63}},
        "metros": {"Madison": _city(3.0)},
    }
    hist = {"12/03/26": {"statewide": {"regular": 3.16}, "method": 2},
            "11/10/26": {"statewide": {"regular": 3.75}}}            # old method: never compared
    b = s.build_summary(data, hist)["blurb"]
    assert "That is 8¢ lower than a week ago, by WPR's daily tracking." in b
    assert "month ago" not in b and "year ago" not in b and "AAA" not in b   # AAA is never quoted
    mw = {"regular": {"price": 3.166, "as_of": "2026-12-07", "year_ago": 2.95, "year_ago_as_of": "2025-12-08"}}
    assert ("Across the Midwest, regular is 22¢ higher than a year ago, according to the EIA's weekly survey."
            in s.build_summary(data, hist, mw)["blurb"])
    # A survey that stopped updating is not quoted beside today's price.
    mw["regular"]["as_of"] = "2026-11-16"
    assert "year ago" not in s.build_summary(data, hist, mw)["blurb"]
    # No reading near the same week last year: no year-ago claim.
    assert "year ago" not in s.build_summary(data, hist, {"regular": {"price": 3.166, "as_of": "2026-12-07"}})["blurb"]


def test_weekly_benchmark_pairs_the_latest_week_with_the_same_week_last_year():
    weeks = [{"date": "2025-12-01", "price": 2.9}, {"date": "2025-12-08", "price": 2.95},
             {"date": "2025-12-15", "price": 3.0}, {"date": "2026-11-30", "price": 3.2},
             {"date": "2026-12-07", "price": 3.1664}]
    assert s.weekly_benchmark(weeks) == {"price": 3.166, "as_of": "2026-12-07",
                                         "year_ago": 2.95, "year_ago_as_of": "2025-12-08"}
    # Nothing within ten days of 52 weeks back: the level alone.
    assert s.weekly_benchmark(weeks[3:]) == {"price": 3.166, "as_of": "2026-12-07"}
    assert s.weekly_benchmark([{"date": "2025-10-01", "price": 2.8}] + weeks[3:]) == {"price": 3.166, "as_of": "2026-12-07"}
    assert s.weekly_benchmark([]) is None and s.weekly_benchmark(None) is None
    assert s.weekly_benchmark([{"date": "bad", "price": 1}, {"price": 2}]) is None


DIESEL_SPOT = [("2026-11-24", "3.636"), ("2026-11-25", "3.623"), ("2026-11-27", "3.649"), ("2026-11-30", "3.562"),
               ("2026-12-01", "3.737"), ("2026-12-02", "3.607"), ("2026-12-03", "3.423"), ("2026-12-04", "3.307"),
               ("2026-12-07", "3.21"), ("2026-12-08", "3.217")]


def test_spot_week_change_averages_the_last_five_trading_days_and_the_five_before():
    rows = [{"period": d, "value": v} for d, v in DIESEL_SPOT]
    # One day against one day read -52 cents here (12-01 was a one-day spike).
    assert s.spot_week_change(rows) == {"price": 3.353, "as_of": "2026-12-08",
                                        "prior": 3.641, "prior_as_of": "2026-12-01"}
    # Older days in the response are ignored; order does not matter.
    extra = [{"period": "2026-11-20", "value": "9.9"}] + rows[::-1]
    assert s.spot_week_change(extra) == s.spot_week_change(rows)
    # Fewer than two full windows: no comparison, not a thin one.
    assert s.spot_week_change(rows[1:]) is None
    # A hole in the series would compare this week with a month ago: nothing.
    holed = [{"period": "2026-10-2%d" % i, "value": "3.9"} for i in range(5)] + rows[5:]
    assert s.spot_week_change(holed) is None
    assert s.spot_week_change([]) is None and s.spot_week_change(None) is None
    assert s.spot_week_change([{"period": "bad", "value": 1}, {"value": 2}, {"period": "2026-12-08", "value": None}]) is None


def test_eia_context_holds_minnesota_and_chicago(tmp_path, monkeypatch):
    monkeypatch.setenv("EIA_API_KEY", "x")
    monkeypatch.setattr(s.time, "sleep", lambda n: None)
    def fake_get(url, params=None, timeout=None):
        if "SMN" not in url:
            return _EiaResp({"response": {"data": []}})
        assert "YORD" in url and "EPD2D" not in url          # one request, gasoline only
        rows = [{"period": "2026-11-30", "duoarea": "SMN", "product": "EPMR", "value": "9"},
                {"period": "2026-12-07", "duoarea": "SMN", "product": "EPMR", "value": "3.181"},
                {"period": "2026-12-07", "duoarea": "SMN", "product": "EPMP", "value": "4.097"},
                {"period": "2026-12-07", "duoarea": "YORD", "product": "EPMR", "value": "3.692"}]
        return _EiaResp({"response": {"data": rows}})
    monkeypatch.setattr(s.requests, "get", fake_get)
    s.fetch_eia_context(str(tmp_path))
    out = json.loads((tmp_path / "eia_context.json").read_text(encoding="utf-8"))
    assert out["nearby"] == {
        "minnesota": {"regular": {"price": 3.181, "as_of": "2026-12-07"}, "premium": {"price": 4.097, "as_of": "2026-12-07"}},
        "chicago": {"regular": {"price": 3.692, "as_of": "2026-12-07"}}}


def test_eia_context_holds_wholesale_prices(tmp_path, monkeypatch):
    monkeypatch.setenv("EIA_API_KEY", "x")
    monkeypatch.setattr(s.time, "sleep", lambda n: None)
    def fake_get(url, params=None, timeout=None):
        if "frequency=daily" not in url:
            return _EiaResp({"response": {"data": []}})
        rows = [{"period": d, "series": s.WHOLESALE_SERIES["diesel"], "value": v} for d, v in DIESEL_SPOT]
        rows += [{"period": d, "series": s.WHOLESALE_SERIES["gasoline"], "value": "2.5"} for d, _ in DIESEL_SPOT]
        return _EiaResp({"response": {"data": rows}})
    monkeypatch.setattr(s.requests, "get", fake_get)
    s.fetch_eia_context(str(tmp_path))
    out = json.loads((tmp_path / "eia_context.json").read_text(encoding="utf-8"))
    assert out["wholesale"]["gasoline"] == {"price": 2.5, "as_of": "2026-12-08", "prior": 2.5, "prior_as_of": "2026-12-01"}
    assert out["wholesale"]["diesel"]["prior"] == 3.641
    # A later run where the request fails keeps these values.
    def failing(url, params=None, timeout=None):
        raise s.requests.exceptions.ReadTimeout("read timed out")
    monkeypatch.setattr(s.requests, "get", failing)
    s.fetch_eia_context(str(tmp_path))
    assert json.loads((tmp_path / "eia_context.json").read_text(encoding="utf-8"))["wholesale"] == out["wholesale"]


def test_eia_context_holds_midwest_and_national_for_every_fuel(tmp_path, monkeypatch):
    monkeypatch.setenv("EIA_API_KEY", "x")
    monkeypatch.setattr(s.time, "sleep", lambda n: None)
    weekly = {f: [{"date": "2025-12-08", "price": 3.0}, {"date": "2026-12-07", "price": 3.2}] for f in s.EIA_PRODUCTS}
    (tmp_path / "eia_weekly.json").write_text(json.dumps(weekly), encoding="utf-8")
    (tmp_path / "eia_context.json").write_text(json.dumps({"wti": 80.0, "wti_as_of": "2026-11-27"}), encoding="utf-8")
    def fake_get(url, params=None, timeout=None):
        if "RWTC" in url:
            raise s.requests.exceptions.ReadTimeout("read timed out")
        rows = [{"period": "2026-11-30", "product": c, "value": "9"} for c in s.EIA_PRODUCTS.values()]
        rows += [{"period": "2026-12-07", "product": c, "value": str(3.4 + i / 10)}
                 for i, c in enumerate(s.EIA_PRODUCTS.values())]
        return _EiaResp({"response": {"data": rows}})
    monkeypatch.setattr(s.requests, "get", fake_get)
    s.fetch_eia_context(str(tmp_path))
    out = json.loads((tmp_path / "eia_context.json").read_text(encoding="utf-8"))
    assert out["midwest"]["diesel"] == {"price": 3.2, "as_of": "2026-12-07", "year_ago": 3.0, "year_ago_as_of": "2025-12-08"}
    assert out["national"]["regular"] == {"price": 3.4, "as_of": "2026-12-07"}
    assert out["national"]["diesel"] == {"price": 3.7, "as_of": "2026-12-07"}
    assert (out["wti"], out["wti_as_of"]) == (80.0, "2026-11-27")       # failed series: last run's value
    assert s.load_midwest(str(tmp_path)) == out["midwest"]
    assert s.load_midwest(str(tmp_path / "nowhere")) == {}


def test_history_reading_takes_the_nearest_day_within_slack():
    hist = {"06/01/26": {"statewide": {"regular": 3.10}, "method": 2},
            "05/27/26": {"statewide": {"regular": 3.00}, "method": 2},
            "05/26/26": {"statewide": {"regular": 2.90}, "method": 2}}
    assert s.history_reading(hist, "06/04/26", 7, method=2) == 3.00     # 8 days back, nearest
    assert s.history_reading(hist, "06/04/26", 1, 0, method=2) is None  # no reading yesterday
    assert s.history_reading(hist, "06/04/26", 7, method=1) is None     # other method
    assert s.history_reading(hist, "bad", 7) is None


def test_build_summary_no_trend_without_aaa():
    data = {
        "price_date": "06/04/26",
        "statewide": {"current_avg": {"regular": 3.50}},
        "metros": {"Madison": _city(3.50)},  # one metro -> no metro clause; no aaa -> no trend
    }
    out = s.build_summary(data)
    assert "AAA" not in out["blurb"] and "tracking" not in out["blurb"]
    assert "metro average" not in out["blurb"]
    assert out["blurb"].endswith("according to GasBuddy.")


def test_build_summary_empty_without_regular():
    assert s.build_summary({"statewide": {"current_avg": {}}}) == {}


# ---------------------------------------------------------------------------
# latest_eia_value
# ---------------------------------------------------------------------------

def test_latest_eia_value_picks_most_recent():
    rows = [
        {"period": "2026-05-18", "value": "4.05"},
        {"period": "2026-06-01", "value": "4.10"},
        {"period": "2026-05-25", "value": "4.08"},
    ]
    assert s.latest_eia_value(rows) == ("2026-06-01", 4.10)


def test_latest_eia_value_skips_nulls_and_handles_empty():
    assert s.latest_eia_value([{"period": "2026-06-01", "value": None}]) is None
    assert s.latest_eia_value([]) is None


# ---------------------------------------------------------------------------
# is_degraded
# ---------------------------------------------------------------------------

def test_is_degraded_thresholds():
    assert s.is_degraded({"cities_total": 22, "cities_fresh": 1}) is True
    assert s.is_degraded({"cities_total": 22, "cities_fresh": 10}) is True   # < half
    assert s.is_degraded({"cities_total": 22, "cities_fresh": 11}) is False  # exactly half
    assert s.is_degraded({"cities_total": 22, "cities_fresh": 20}) is False
    assert s.is_degraded(None) is False
    assert s.is_degraded({}) is False


def test_build_summary_metro_clause_ranks_plausible_incl_stale():
    data = {
        "price_date": "06/04/26",
        "statewide": {"current_avg": {"regular": 3.92}},
        "metros": {
            "Madison": _city(3.68),
            "Wausau": {**_city(4.41), "stale": True},   # stale but plausible -> still ranked
            "Ghost": _city(0.50),                       # implausible price -> excluded
            "NoReg": {"current_avg": {}},               # no regular -> excluded
        },
    }
    b = s.build_summary(data)["blurb"]
    assert "Ghost" not in b and "NoReg" not in b
    assert "lowest metro average in Madison ($3.68)" in b
    assert "highest in Wausau ($4.41)" in b   # stale city still appears


# ---------------------------------------------------------------------------
# history_extreme_note — "highest since ..." milestone for the blurb
# ---------------------------------------------------------------------------

def _synth_history(end_key, days, price, overrides=None):
    """`days` daily statewide readings ending at end_key, all at `price`."""
    from datetime import timedelta
    end = s.history_key_date(end_key)
    hist = {}
    for i in range(days):
        d = end - timedelta(days=i)
        hist[d.strftime("%m/%d/%y")] = {"statewide": {"regular": price}, "method": s.PRICE_METHOD}
    for k, v in (overrides or {}).items():
        hist[k] = {"statewide": {"regular": v}, "method": s.PRICE_METHOD}
    return hist


def test_extreme_note_highest_since_named_date():
    hist = _synth_history("06/03/26", 90, 3.50, overrides={"04/20/26": 4.05})
    assert s.history_extreme_note(hist, 4.00, "06/04/26") == "the highest since April 20"


def test_extreme_note_alltime_high_names_tracking_span():
    hist = _synth_history("06/03/26", 90, 3.50)
    assert s.history_extreme_note(hist, 4.00, "06/04/26") == \
        "the highest in WPR's 3 months of tracking"


def test_extreme_note_quiet_when_milestone_is_recent_or_history_thin():
    # Yesterday was higher, and lower days are 2 days back — nothing to say.
    hist = _synth_history("06/03/26", 90, 3.50, overrides={"06/03/26": 4.05})
    assert s.history_extreme_note(hist, 4.00, "06/04/26") == ""
    # Under 60 days of history: stay quiet even at an all-time high.
    hist = _synth_history("06/03/26", 30, 3.50)
    assert s.history_extreme_note(hist, 4.00, "06/04/26") == ""


def test_build_summary_includes_extreme_clause():
    data = {
        "price_date": "06/04/26", "method": s.PRICE_METHOD,
        "statewide": {"current_avg": {"regular": 4.00}},
        "metros": {"Wausau": _city(4.0), "Madison": _city(3.9)},
    }
    hist = _synth_history("06/03/26", 90, 3.50)
    blurb = s.build_summary(data, hist)["blurb"]
    assert "according to GasBuddy — the highest in WPR's 3 months of tracking." in blurb
    # And without history the clause is simply absent (legacy behavior).
    assert "months of tracking" not in s.build_summary(data)["blurb"]


# ---------------------------------------------------------------------------
# detect_notable_move — the story nudge
# ---------------------------------------------------------------------------

def _move_data(cur, price_date="06/10/26"):
    return {"price_date": price_date, "method": s.PRICE_METHOD,
            "statewide": {"current_avg": {"regular": cur}}}


def _move_hist(**days):
    return {k.replace("_", "/"): {"statewide": {"regular": v}, "method": s.PRICE_METHOD}
            for k, v in days.items()}


def test_detect_notable_move_week_jump():
    move = s.detect_notable_move(_move_data(3.97), _move_hist(**{"06_03_26": 3.85, "06_09_26": 3.95}))
    assert move["period"] == "week"
    assert move["delta"] == 0.12
    assert "jumped 12¢ in the past week" in move["text"]
    assert "$3.85 -> $3.97" in move["text"]
    assert s.parse_nudge_text(move["text"]) == {"period": "week", "cents": 12, "up": True} or         s.parse_nudge_text(move["text"])   # the sentence stays readable by the nudge check


def test_detect_notable_move_bigger_day_drop_beats_qualifying_week():
    move = s.detect_notable_move(_move_data(3.60), _move_hist(**{"06_09_26": 3.72, "06_03_26": 3.70}))
    assert move["period"] == "day"
    assert move["delta"] == -0.12
    assert "dropped 12¢ since yesterday" in move["text"]


def test_detect_notable_move_none_below_thresholds_or_without_history():
    hist = _move_hist(**{"06_09_26": 3.87, "06_03_26": 3.82})
    assert s.detect_notable_move(_move_data(3.90), hist) is None
    assert s.detect_notable_move(_move_data(3.90), {}) is None
    assert s.detect_notable_move({}, hist) is None
    assert s.detect_notable_move(None, hist) is None
    # "Yesterday" means yesterday: a reading two days back is not a day move.
    assert s.detect_notable_move(_move_data(3.90), _move_hist(**{"06_08_26": 3.70})) is None
    # A reading sampled the old way is never compared.
    old = {"06/09/26": {"statewide": {"regular": 3.50}}}
    assert s.detect_notable_move(_move_data(3.90), old) is None


# ---------------------------------------------------------------------------
# main() integration (offline — scrape_gasbuddy / fetch_eia_data stubbed)
# ---------------------------------------------------------------------------

def test_main_writes_status_and_strips_run_health(tmp_path, monkeypatch):
    out = tmp_path / "gas_prices.json"

    def fake_scrape():
        return {
            "source": "GasBuddy", "source_url": "x", "state": "Wisconsin",
            "price_date": "06/03/26", "scraped_at": "2026-06-03T00:00:00+00:00",
            "statewide": {"current_avg": {"regular": 3.9}, "low": {"regular": 3.8},
                          "high": {"regular": 4.0}},
            "metros": {"Wausau": _city(3.9)},
            "priority_metros": ["Wausau"],
            "run_health": {"cities_total": 15, "cities_fresh": 1,
                           "failed_cities": ["Madison"]},
        }

    monkeypatch.setattr(s, "scrape_gasbuddy", fake_scrape)
    monkeypatch.setattr(s, "fetch_eia_data", lambda out_dir: False)
    monkeypatch.setattr(s, "fetch_eia_context", lambda out_dir: None)
    monkeypatch.setattr(s, "fetch_eia_heating", lambda out_dir: False)
    monkeypatch.setattr(s.sys, "argv", ["scrape_gas_prices.py", "-o", str(out)])
    s.main()

    live = json.loads(out.read_text(encoding="utf-8"))
    assert "run_health" not in live  # transient key stripped from the live file
    assert live["statewide"]["current_avg"]["regular"] == 3.9

    status = json.loads((tmp_path / "scrape_status.json").read_text(encoding="utf-8"))
    assert status["gasbuddy_success"] is True
    assert status["cities_fresh"] == 1
    assert status["cities_stale_preserved"] == 0
    assert status["eia_updated"] is False


def test_main_reports_failure_when_scrape_raises(tmp_path, monkeypatch):
    out = tmp_path / "gas_prices.json"

    def boom():
        raise RuntimeError("No CSRF token")

    monkeypatch.setattr(s, "scrape_gasbuddy", boom)
    monkeypatch.setattr(s, "fetch_eia_data", lambda out_dir: True)
    monkeypatch.setattr(s, "fetch_eia_context", lambda out_dir: None)
    monkeypatch.setattr(s, "fetch_eia_heating", lambda out_dir: False)
    monkeypatch.setattr(s.sys, "argv", ["scrape_gas_prices.py", "-o", str(out)])
    s.main()

    assert not out.exists()  # live file untouched on total failure
    status = json.loads((tmp_path / "scrape_status.json").read_text(encoding="utf-8"))
    assert status["gasbuddy_success"] is False
    assert status["eia_updated"] is True
    # A hard failure must report real numbers, not "?/?" — the alert step prints these.
    assert status["cities_fresh"] == 0
    assert status["cities_total"] == len(s.CITIES)


# ---------------------------------------------------------------------------
# GasBuddy blocked or skipped: station data stays exactly as published
# ---------------------------------------------------------------------------

def _published():
    return {
        "source": "GasBuddy", "price_date": "07/27/26",
        "scraped_at": "2026-07-27T18:24:37+00:00",
        "statewide": {"current_avg": {"regular": 3.823}},
        "metros": {"Wausau": _city(3.9), "Madison": _city(3.7)},
        # Left behind by runs from before AAA was retired (2026-12-11).
        "aaa": {"as_of": "07/27/26", "current": {"regular": 3.884}},
        "neighbors": {"as_of": "07/27/26", "states": {}},
    }


def _run_main(monkeypatch, out, scrape):
    monkeypatch.setattr(s, "scrape_gasbuddy", scrape)
    monkeypatch.setattr(s, "fetch_eia_data", lambda out_dir: True)
    monkeypatch.setattr(s, "fetch_eia_context", lambda out_dir: None)
    monkeypatch.setattr(s, "fetch_eia_heating", lambda out_dir: False)
    monkeypatch.setattr(s.sys, "argv", ["scrape_gas_prices.py", "-o", str(out)])
    s.main()
    return (json.loads(out.read_text(encoding="utf-8")),
            json.loads((out.parent / "scrape_status.json").read_text(encoding="utf-8")))


def _boom():
    raise RuntimeError("No CSRF token")


def test_main_keeps_station_data_and_rebuilds_the_blurb_when_gasbuddy_fails(tmp_path, monkeypatch):
    out = tmp_path / "gas_prices.json"
    out.write_text(json.dumps(_published()), encoding="utf-8")
    (tmp_path / "eia_context.json").write_text(json.dumps({"midwest": {"regular": {
        "price": 3.9, "as_of": "2026-07-27", "year_ago": 3.0, "year_ago_as_of": "2025-07-28"}}}), encoding="utf-8")
    live, status = _run_main(monkeypatch, out, _boom)

    # GasBuddy-derived fields stay exactly as they were, so the widget's freshness
    # label keeps telling the truth about the station data.
    assert live["price_date"] == "07/27/26"
    assert live["scraped_at"] == "2026-07-27T18:24:37+00:00"
    assert live["statewide"]["current_avg"]["regular"] == 3.823
    assert set(live["metros"]) == {"Wausau", "Madison"}
    assert "Across the Midwest, regular is 90¢ higher than a year ago" in live["summary"]["blurb"]
    assert "aaa" not in live and "neighbors" not in live       # retired blocks are dropped
    assert status["gasbuddy_success"] is False
    assert "aaa_updated" not in status and "aaa_only" not in status


def test_main_leaves_file_untouched_when_nothing_would_change(tmp_path, monkeypatch):
    out = tmp_path / "gas_prices.json"
    previous = {k: v for k, v in _published().items() if k not in ("aaa", "neighbors")}
    previous["summary"] = s.build_summary(previous)
    original = json.dumps(previous)
    out.write_text(original, encoding="utf-8")
    _run_main(monkeypatch, out, _boom)
    assert out.read_text(encoding="utf-8") == original  # byte-for-byte untouched


def test_main_keeps_station_data_when_every_city_comes_back_empty(tmp_path, monkeypatch):
    """GasBuddy answers but returns no cities: same outcome as a hard failure."""
    out = tmp_path / "gas_prices.json"
    out.write_text(json.dumps(_published()), encoding="utf-8")
    live, status = _run_main(monkeypatch, out, lambda: {
        "source": "GasBuddy", "source_url": "x", "state": "Wisconsin",
        "price_date": "08/01/26", "scraped_at": "2026-08-01T13:00:00+00:00",
        "statewide": {"current_avg": {}}, "metros": {}, "priority_metros": [],
        "run_health": {"cities_total": 22, "cities_fresh": 0,
                       "failed_cities": ["Wausau"]},
    })
    assert live["price_date"] == "07/27/26"            # station data preserved
    assert live["statewide"]["current_avg"]["regular"] == 3.823
    assert status["gasbuddy_success"] is False


def test_refresh_summary_noop_without_previous_file(tmp_path):
    out = tmp_path / "gas_prices.json"
    assert s.refresh_summary(str(out), {}) is False
    assert not out.exists()


def test_a_fresh_scrape_carries_no_aaa_block(tmp_path, monkeypatch):
    out = tmp_path / "gas_prices.json"
    out.write_text(json.dumps(_published()), encoding="utf-8")
    live, _ = _run_main(monkeypatch, out, lambda: {
        "source": "GasBuddy", "source_url": "x", "state": "Wisconsin",
        "price_date": "08/01/26", "scraped_at": "2026-08-01T13:00:00+00:00",
        "statewide": {"current_avg": {"regular": 3.9}},
        "metros": {"Wausau": _city(3.9), "Madison": _city(3.7)}, "priority_metros": ["Wausau"],
        "run_health": {"cities_total": 22, "cities_fresh": 22, "failed_cities": []},
    })
    assert live["price_date"] == "08/01/26"
    assert "aaa" not in live and "neighbors" not in live


# ---------------------------------------------------------------------------
# Rate-limit handling — Retry-After + the IP-wide circuit breaker
# ---------------------------------------------------------------------------

class _Resp:
    """Minimal stand-in for a curl_cffi response."""

    def __init__(self, status, headers=None, body=None):
        self.status_code = status
        self.headers = headers or {}
        self._body = body or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._body


class _Session:
    """Replays a queued list of responses and counts the requests made."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = 0

    def post(self, *a, **kw):
        self.calls += 1
        self.last_json = kw.get("json")
        return self._responses.pop(0) if self._responses else _Resp(200, body={})


_ONE_STATION = {"data": {"locationBySearchTerm": {"stations": {"results": [
    {"name": "Kwik Trip", "address": {"line1": "1 Main St", "locality": "Wausau"},
     "prices": [{"fuelProduct": "regular_gas", "credit": {"price": "3.59"}}]},
]}}}}


def test_retry_after_prefers_the_server_header():
    assert s.retry_after_seconds("441", 0) == 441
    assert s.retry_after_seconds(" 30 ", 2) == 30


def test_retry_after_falls_back_to_backoff_when_absent_or_unparseable():
    assert s.retry_after_seconds(None, 0) == 8
    assert s.retry_after_seconds(None, 2) == 24
    # HTTP-date form and junk both fall through to the backoff for that attempt
    assert s.retry_after_seconds("Wed, 21 Oct 2026 07:28:00 GMT", 1) == 16
    assert s.retry_after_seconds("0", 1) == 16


def test_long_retry_after_raises_immediately_without_retrying(monkeypatch):
    """A multi-minute ban must not be retried into — that's what kept it alive."""
    slept = []
    monkeypatch.setattr(s.time, "sleep", lambda n: slept.append(n))
    sess = _Session([_Resp(429, {"Retry-After": "441"})])
    with pytest.raises(s.RateLimited) as exc:
        s.scrape_city_graphql(sess, "Wausau", "Wausau, WI", {})
    assert exc.value.retry_after == 441
    assert sess.calls == 1     # no retry
    assert slept == []         # and no waiting


def test_short_window_is_waited_out_then_succeeds(monkeypatch):
    slept = []
    monkeypatch.setattr(s.time, "sleep", lambda n: slept.append(n))
    sess = _Session([_Resp(429, {"Retry-After": "5"}), _Resp(200, body=_ONE_STATION)])
    data = s.scrape_city_graphql(sess, "Wausau", "Wausau, WI", {})
    assert data["current_avg"]["regular"] == 3.59
    assert slept == [5]


def test_exhausted_retries_become_rate_limited(monkeypatch):
    monkeypatch.setattr(s.time, "sleep", lambda n: None)
    sess = _Session([_Resp(429, {"Retry-After": "5"})] * 3)
    with pytest.raises(s.RateLimited):
        s.scrape_city_graphql(sess, "Wausau", "Wausau, WI", {})
    assert sess.calls == 3


def test_scrape_gasbuddy_stops_at_the_first_rate_limit(monkeypatch):
    """One 429 ends the run: the limit is per-IP, so the other 21 cities would
    only feed the window. Whatever was already scraped is kept."""
    monkeypatch.setattr(s.time, "sleep", lambda n: None)
    monkeypatch.setattr(s, "establish_session", lambda: (object(), "token"))
    seen = []

    def fake_city(session, city_name, search_term, headers):
        seen.append(city_name)
        if len(seen) == 1:
            return {"current_avg": {"regular": 3.5}, "low": {"regular": 3.5},
                    "high": {"regular": 3.5}, "station_count": {"regular": 4}}
        raise s.RateLimited(441)

    monkeypatch.setattr(s, "scrape_city_graphql", fake_city)
    data = s.scrape_gasbuddy()

    assert len(seen) == 2                      # stopped at the first RateLimited
    assert list(data["metros"]) == [seen[0]]   # the good city survives
    health = data["run_health"]
    assert health["rate_limited"] is True
    assert health["rate_limit_wait"] == 441
    assert health["cities_fresh"] == 1
    assert len(health["failed_cities"]) == len(s.CITIES) - 1


def test_rate_limited_run_counts_as_degraded_even_when_most_cities_landed():
    """14/22 with the run cut short is not a healthy run — it alerts."""
    assert s.is_degraded({"cities_total": 22, "cities_fresh": 14, "rate_limited": True}) is True
    assert s.is_degraded({"cities_total": 22, "cities_fresh": 14, "rate_limited": False}) is False


# ---------------------------------------------------------------------------
# tidy_address_part — calm down ALL-CAPS station addresses
# ---------------------------------------------------------------------------

def test_tidy_address_titlecases_only_shouting_fields():
    assert s.tidy_address_part("401 STATE RD") == "401 State Rd"
    assert s.tidy_address_part("WAUSAU") == "Wausau"
    # Already-fine input is left exactly alone
    assert s.tidy_address_part("423 N 17th Ave") == "423 N 17th Ave"
    assert s.tidy_address_part("McDonald St") == "McDonald St"


def test_tidy_address_keeps_compass_points_highways_and_ordinals():
    assert s.tidy_address_part("1811 N 17TH AVE") == "1811 N 17th Ave"
    assert s.tidy_address_part("W5490 CTH A") == "W5490 CTH A"
    assert s.tidy_address_part("2200 US HIGHWAY 51") == "2200 US Highway 51"


def test_tidy_address_passes_through_empty_and_numeric():
    assert s.tidy_address_part("") == ""
    assert s.tidy_address_part("54401") == "54401"


def test_extract_cheapest_stations_tidies_the_address():
    results = [_named("BP", 4.19, line1="401 STATE RD", locality="HATLEY")]
    assert s.extract_cheapest_stations(results)[0]["address"] == "401 State Rd, Hatley"


# ---------------------------------------------------------------------------
# parse_eia_rows — heating-fuel series
# ---------------------------------------------------------------------------

def test_parse_eia_rows_sorts_ascending_and_drops_junk():
    rows = [
        {"period": "2026-03-30", "value": "2.066"},
        {"period": "2026-03-16", "value": 2.059},
        {"period": "2026-03-23", "value": None},        # missing value
        {"period": None, "value": "1.5"},               # missing period
        {"period": "2026-03-09", "value": "n/a"},       # unparseable
    ]
    assert s.parse_eia_rows(rows) == [{"date": "2026-03-16", "price": 2.059},
                                      {"date": "2026-03-30", "price": 2.066}]
    assert s.parse_eia_rows([]) == []
    assert s.parse_eia_rows(None) == []


def test_fetch_eia_heating_skips_without_key_and_writes_partial(tmp_path, monkeypatch):
    monkeypatch.delenv("EIA_API_KEY", raising=False)
    assert s.fetch_eia_heating(str(tmp_path)) is False

    monkeypatch.setenv("EIA_API_KEY", "x")

    class _R:
        def __init__(self, payload, fail=False):
            self._p, self._fail = payload, fail
        def raise_for_status(self):
            if self._fail:
                raise RuntimeError("HTTP 500")
        def json(self):
            return self._p

    def fake_get(url, params=None, timeout=None):
        if "natural-gas" in url:
            return _R({}, fail=True)                       # one series down
        return _R({"response": {"data": [{"period": "2026-03-30", "value": "2.066"}]}})

    monkeypatch.setattr(s.requests, "get", fake_get)
    monkeypatch.setattr(s.time, "sleep", lambda n: None)     # EIA retry waits
    assert s.fetch_eia_heating(str(tmp_path)) is True
    out = json.loads((tmp_path / "eia_heating.json").read_text(encoding="utf-8"))
    assert out["propane"] == [{"date": "2026-03-30", "price": 2.066}]
    assert out["heating_oil"] == [{"date": "2026-03-30", "price": 2.066}]
    assert "natural_gas" not in out                        # no previous file: absent, not fatal
    assert "fetched_at" in out

    # With a previous file, a series that fails this run keeps its last values.
    prev_gas = [{"date": "2026-08", "price": 18.56}]
    (tmp_path / "eia_heating.json").write_text(json.dumps({**out, "natural_gas": prev_gas}), encoding="utf-8")
    assert s.fetch_eia_heating(str(tmp_path)) is True
    out = json.loads((tmp_path / "eia_heating.json").read_text(encoding="utf-8"))
    assert out["natural_gas"] == prev_gas


# ---------------------------------------------------------------------------
# Robustness: Central dates, atomic writes, history guard, source freshness,
# and the SKIP_GASBUDDY path
# ---------------------------------------------------------------------------

from datetime import date, datetime, timedelta, timezone


def test_central_date_is_the_wisconsin_calendar_day():
    # 03:20 UTC on the 26th is 10:20pm CDT on the 25th — the old UTC stamp said 26.
    assert s.central_date(datetime(2026, 9, 26, 3, 20, tzinfo=timezone.utc)) == date(2026, 9, 25)
    assert s.central_date_key(datetime(2026, 9, 26, 3, 20, tzinfo=timezone.utc)) == "09/25/26"
    # Winter (CST, UTC-6): 05:30 UTC on Jan 15 is still Jan 14 in Wisconsin.
    assert s.central_date(datetime(2026, 1, 15, 5, 30, tzinfo=timezone.utc)) == date(2026, 1, 14)
    # Daytime is unaffected.
    assert s.central_date(datetime(2026, 9, 26, 15, 0, tzinfo=timezone.utc)) == date(2026, 9, 26)


def test_write_json_is_atomic_and_round_trips(tmp_path):
    target = tmp_path / "x.json"
    target.write_text("old", encoding="utf-8")
    s.write_json(str(target), {"a": [1, 2], "u": "¢"})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": [1, 2], "u": "¢"}
    assert not (tmp_path / "x.json.tmp").exists()      # temp file renamed away
    s.write_json(str(target), {"b": 1}, indent=2)
    assert target.read_text(encoding="utf-8").startswith("{\n  ")


def test_write_json_retries_a_rename_windows_briefly_refuses(tmp_path, monkeypatch):
    real, calls, waits = s.os.replace, [], []
    def flaky(src, dst):
        calls.append(src)
        if len(calls) < 3:
            raise PermissionError(5, "Access is denied")
        real(src, dst)
    monkeypatch.setattr(s.os, "replace", flaky)
    monkeypatch.setattr(s.time, "sleep", waits.append)
    target = tmp_path / "x.json"
    s.write_json(str(target), {"a": 1})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}
    assert len(calls) == 3 and waits == list(s.REPLACE_RETRY_WAITS[:2])
    # A lock that never clears is still an error, not a silent loss.
    def locked(src, dst):
        raise PermissionError(5, "Access is denied")
    monkeypatch.setattr(s.os, "replace", locked)
    with pytest.raises(PermissionError):
        s.write_json(str(target), {"a": 2})
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}


def test_update_history_refuses_to_overwrite_an_unparseable_file(tmp_path):
    hist = tmp_path / "gas_prices_history.json"
    hist.write_text('{"06/01/26": {"statewide": {"regular": 3.5}}', encoding="utf-8")  # truncated
    before = hist.read_bytes()
    data = {"price_date": "06/03/26", "statewide": {"current_avg": {"regular": 3.9}},
            "metros": {"Wausau": _city(4.0)}}
    assert s.update_history(data, str(tmp_path)) is False
    assert hist.read_bytes() == before                  # byte-for-byte untouched
    # A genuinely empty/missing file is still fine to start from.
    hist.unlink()
    assert s.update_history(data, str(tmp_path)) is True
    assert "06/03/26" in json.loads(hist.read_text(encoding="utf-8"))


def _fresh_sources(today):
    iso = today.isoformat()
    return (
        {"regular": [{"date": iso, "price": 3.9}]},
        {"national": {"regular": {"price": 3.5, "as_of": iso}},
         "midwest": {"regular": {"price": 3.2, "as_of": iso, "year_ago": 3.0, "year_ago_as_of": iso}}},
        {"propane": [{"date": iso, "price": 2.0}]},
    )


def test_source_problems_quiet_when_everything_is_fresh():
    today = date(2026, 11, 20)
    assert s.source_problems(*_fresh_sources(today), today) == []


def test_source_problems_flags_each_stale_or_missing_source():
    today = date(2026, 11, 20)
    weekly, ctx, heat = _fresh_sources(today)
    del ctx["midwest"]["regular"]["year_ago"]          # the year-ago row would vanish
    weekly["regular"][-1]["date"] = "2026-10-26"       # 25 days: over 14
    heat["propane"][-1]["date"] = "2026-10-05"         # 46 days, in season
    out = s.source_problems(weekly, ctx, heat, today)
    assert "EIA Midwest year-ago comparison: no data" in out
    assert any(p.startswith("EIA Midwest weekly: last updated 2026-10-26 (25 days") for p in out)
    assert any(p.startswith("EIA heating fuels (in season): last updated 2026-10-05") for p in out)
    assert not any(p.startswith("EIA national") for p in out)


def test_source_problems_ignores_heating_out_of_season():
    # Late September: March's last reading is 6 months old and that's expected.
    today = date(2026, 9, 26)
    weekly, ctx, heat = _fresh_sources(today)
    heat["propane"][-1]["date"] = "2026-03-30"
    assert s.source_problems(weekly, ctx, heat, today) == []
    assert s.in_heating_season(date(2026, 10, 14)) is False   # grace for the first survey
    assert s.in_heating_season(date(2026, 10, 15)) is True
    assert s.in_heating_season(date(2027, 3, 31)) is True
    assert s.in_heating_season(date(2027, 4, 1)) is False


def test_main_skip_gasbuddy_leaves_station_data_without_scraping(tmp_path, monkeypatch):
    out = tmp_path / "gas_prices.json"
    previous = {
        "source": "GasBuddy", "price_date": "09/26/26",
        "scraped_at": "2026-09-26T08:20:00+00:00",
        "statewide": {"current_avg": {"regular": 4.29}},
        "metros": {"Wausau": _city(4.3)},
    }
    out.write_text(json.dumps(previous), encoding="utf-8")

    def must_not_run():
        raise AssertionError("scrape_gasbuddy must not be called when SKIP_GASBUDDY is set")

    monkeypatch.setenv("SKIP_GASBUDDY", "1")
    monkeypatch.setattr(s, "scrape_gasbuddy", must_not_run)
    monkeypatch.setattr(s, "fetch_eia_data", lambda out_dir: False)
    monkeypatch.setattr(s, "fetch_eia_context", lambda out_dir: None)
    monkeypatch.setattr(s, "fetch_eia_heating", lambda out_dir: False)
    monkeypatch.setattr(s.sys, "argv", ["scrape_gas_prices.py", "-o", str(out)])
    s.main()

    live = json.loads(out.read_text(encoding="utf-8"))
    assert live["scraped_at"] == "2026-09-26T08:20:00+00:00"  # station data untouched
    status = json.loads((tmp_path / "scrape_status.json").read_text(encoding="utf-8"))
    assert status["gasbuddy_skipped"] is True
    assert status["gasbuddy_success"] is False
    assert isinstance(status["source_problems"], list)


# ---------------------------------------------------------------------------
# Nudge repeat rule — comment only on a 5¢+ change of the figure
# ---------------------------------------------------------------------------

def test_parse_nudge_text_takes_the_last_move_and_tolerates_mojibake():
    thread = ("Wisconsin regular dropped 10¢ in the past week (AAA statewide: $3.92 -> $3.81).\n\n"
              "This is a story nudge. Wisconsin regular jumped 33Â¢ in the past week (AAA ...).\n"
              "Closed by Rowan — seen.")
    assert s.parse_nudge_text(thread) == {"period": "week", "delta": 0.33}
    assert s.parse_nudge_text("Wisconsin regular dropped 7? since yesterday (AAA ...)") ==         {"period": "day", "delta": -0.07}
    assert s.parse_nudge_text("nothing here") is None
    assert s.parse_nudge_text("") is None


def test_nudge_is_new_only_on_a_five_cent_shift_or_a_different_period():
    said = "Wisconsin regular jumped 33¢ in the past week (AAA statewide: $4.01 -> $4.34)."
    assert s.nudge_is_new({"period": "week", "delta": 0.34}, said) is False   # 1¢ drift
    assert s.nudge_is_new({"period": "week", "delta": 0.30}, said) is False   # 3¢
    assert s.nudge_is_new({"period": "week", "delta": 0.38}, said) is True    # exactly 5¢
    assert s.nudge_is_new({"period": "week", "delta": 0.25}, said) is True    # 8¢ the other way
    assert s.nudge_is_new({"period": "week", "delta": -0.11}, said) is True   # direction flip
    assert s.nudge_is_new({"period": "day", "delta": 0.06}, said) is True     # different story
    assert s.nudge_is_new({"period": "week", "delta": 0.34}, "no move stated") is True


def test_nudge_check_cli(tmp_path, monkeypatch, capsys):
    status = tmp_path / "scrape_status.json"
    status.write_text(json.dumps({"notable_move": {"period": "week", "delta": 0.34,
                                                   "text": "Wisconsin regular jumped 34¢ in the past week (...)"}}),
                      encoding="utf-8")
    monkeypatch.setattr(s.sys, "argv", ["scrape_gas_prices.py", "--nudge-check", "-o", str(tmp_path / "gas_prices.json")])
    monkeypatch.setattr(s.sys, "stdin", __import__("io").StringIO("Wisconsin regular jumped 33¢ in the past week (...)"))
    s.main()
    assert capsys.readouterr().out.strip() == "same"

    monkeypatch.setattr(s.sys, "stdin", __import__("io").StringIO("Wisconsin regular jumped 20¢ in the past week (...)"))
    s.main()
    assert capsys.readouterr().out.strip() == "new"

    status.write_text(json.dumps({"notable_move": None}), encoding="utf-8")
    monkeypatch.setattr(s.sys, "stdin", __import__("io").StringIO(""))
    s.main()
    assert capsys.readouterr().out.strip() == "none"


# ---------------------------------------------------------------------------
# quarantine_implausible — a wrong-city scrape must not be believed
# ---------------------------------------------------------------------------

def test_quarantine_drops_a_city_that_jumped_too_far_and_keeps_the_rest():
    data = {"metros": {"Merrill": _city(5.60), "Wausau": _city(4.44), "NewCity": _city(4.0)}}
    prev = {"metros": {"Merrill": _city(4.50), "Wausau": _city(4.40)}}
    suspects = s.quarantine_implausible(data, prev)
    assert list(data["metros"]) == ["Wausau", "NewCity"]      # Merrill dropped, no-history city kept
    assert suspects == ["Merrill: implausible +24% move in one run ($4.50 -> $5.60); previous figure carried forward"]
    # After the merge the previous Merrill figure is what gets published, flagged stale.
    s.merge_with_previous(data, {**prev, "price_date": "09/25/26"})
    assert data["metros"]["Merrill"]["current_avg"]["regular"] == 4.50
    assert data["metros"]["Merrill"]["stale"] is True


def test_quarantine_tolerates_real_moves_and_missing_references():
    data = {"metros": {"Wausau": _city(4.50), "Madison": _city(3.80)}}
    prev = {"metros": {"Wausau": _city(4.00), "Madison": {"current_avg": {}}}}   # +12.5%: large but allowed
    assert s.quarantine_implausible(data, prev) == []
    assert list(data["metros"]) == ["Wausau", "Madison"]
    assert s.quarantine_implausible(data, {}) == []


# ---------------------------------------------------------------------------
# Log redaction — the EIA key must never reach the Actions log
# ---------------------------------------------------------------------------

def test_log_formatter_redacts_api_keys_in_messages_and_tracebacks():
    import logging
    fmt = s._RedactingFormatter("%(message)s")
    rec = logging.LogRecord("t", logging.ERROR, __file__, 1,
                            "fetch failed for url: https://api.eia.gov/v2/x?api_key=SECRET123&frequency=weekly", None, None)
    assert "SECRET123" not in fmt.format(rec)
    assert "api_key=***&frequency=weekly" in fmt.format(rec)

    try:
        raise RuntimeError("500 Server Error for url: https://api.eia.gov/?api_key=SECRET456")
    except RuntimeError:
        import sys
        rec = logging.LogRecord("t", logging.ERROR, __file__, 1, "EIA fetch failed", None, sys.exc_info())
    out = fmt.format(rec)
    assert "SECRET456" not in out and "Traceback" in out     # traceback kept, key gone



# ---------------------------------------------------------------------------
# In-town sampling (PRICE_METHOD 2): searches carry the city center, and nothing
# compares readings taken by different methods.
# ---------------------------------------------------------------------------

def test_city_search_carries_the_city_center(monkeypatch):
    """Without lat/lng GasBuddy returned the cheapest stations 30+ miles out."""
    sess = _Session([_Resp(200, body=_ONE_STATION)])
    s.scrape_city_graphql(sess, "Wausau", "Wausau, WI", {})
    v = sess.last_json["variables"]
    assert (v["lat"], v["lng"]) == s.CITY_CENTERS["Wausau"]
    assert v["search"] == "Wausau, WI"


def test_every_city_has_a_center_matching_the_map():
    import re
    from pathlib import Path
    js = (Path(__file__).parent.parent / "docs" / "widget-logic.js").read_text(encoding="utf-8")
    block = js[js.index("const CITY_COORDS = {"):]
    block = block[: block.index("};")]
    coords = {name: (float(a), float(b)) for name, a, b in
              re.findall(r"'([^']+)': \[([-\d.]+), ([-\d.]+)\]", block)}
    assert set(s.CITY_CENTERS) == set(s.CITIES)
    assert coords == s.CITY_CENTERS


def test_local_only_towns_match_the_widget():
    import re
    from pathlib import Path
    js = (Path(__file__).parent.parent / "docs" / "widget-logic.js").read_text(encoding="utf-8")
    listed = re.search(r"const LOCAL_ONLY = \[([^\]]+)\]", js).group(1)
    assert set(re.findall(r"'([^']+)'", listed)) == set(s.LOCAL_ONLY_CITIES)


def test_history_days_record_their_method(tmp_path):
    data = {"price_date": "11/21/26", "method": 2,
            "statewide": {"current_avg": {"regular": 3.4}}, "metros": {"Wausau": _city(3.5)}}
    assert s.update_history(data, str(tmp_path))
    hist = json.loads((tmp_path / "gas_prices_history.json").read_text())
    assert hist["11/21/26"]["method"] == 2


def test_extreme_note_ignores_days_sampled_another_way():
    hist = _synth_history("06/03/26", 90, 3.50, overrides={"04/20/26": 4.05})
    hist["04/20/26"]["method"] = 1                      # the only higher day: old method
    assert s.history_extreme_note(hist, 4.00, "06/04/26", 2) == "the highest in WPR's 3 months of tracking"
    assert s.history_extreme_note(hist, 4.00, "06/04/26", 1) == ""   # too few method-1 days


def test_quarantine_stands_down_when_the_method_changes():
    data = {"method": 2, "metros": {"Merrill": _city(5.60)}}
    prev = {"method": 1, "metros": {"Merrill": _city(4.50)}}
    assert s.quarantine_implausible(data, prev) == []
    assert "Merrill" in data["metros"]


# ---------------------------------------------------------------------------
# EIA: retries, and a failed series keeps its previous values. One timed-out
# series used to roll back the whole run's data (five runs, Oct 28 - Nov 19).
# ---------------------------------------------------------------------------

class _EiaResp:
    def __init__(self, payload=None, fail=None):
        self._p, self._fail = payload or {}, fail
    def raise_for_status(self):
        if self._fail:
            raise self._fail
    def json(self):
        return self._p


def test_eia_get_retries_then_succeeds(monkeypatch):
    calls, slept = [], []
    def fake_get(url, params=None, timeout=None):
        calls.append(timeout)
        if len(calls) < 3:
            raise s.requests.exceptions.ReadTimeout("read timed out")
        return _EiaResp({"response": {"data": []}})
    monkeypatch.setattr(s.requests, "get", fake_get)
    monkeypatch.setattr(s.time, "sleep", lambda n: slept.append(n))
    assert s.eia_get("https://api.eia.gov/x") == {"response": {"data": []}}
    assert len(calls) == 3 and slept == list(s.EIA_RETRY_WAITS)
    assert calls[0] == s.EIA_TIMEOUT


def test_eia_get_gives_up_after_the_last_attempt(monkeypatch):
    monkeypatch.setattr(s.requests, "get", lambda *a, **k: _EiaResp(fail=RuntimeError("HTTP 503")))
    monkeypatch.setattr(s.time, "sleep", lambda n: None)
    with pytest.raises(RuntimeError):
        s.eia_get("https://api.eia.gov/x")


def test_carry_forward_series_fills_only_what_is_missing():
    result = {"regular": [1], "premium": [2]}
    prev = {"regular": [0], "mid_grade": [9], "diesel": [8]}
    assert s.carry_forward_series(result, prev, ["regular", "mid_grade", "premium", "diesel"]) == ["mid_grade", "diesel"]
    assert result == {"regular": [1], "premium": [2], "mid_grade": [9], "diesel": [8]}
    assert s.carry_forward_series({}, None, ["regular"]) == []


def test_weekly_file_keeps_a_series_that_timed_out(tmp_path, monkeypatch):
    """The 2026-11-19 failure: 'regular' timed out and the file was written without it."""
    monkeypatch.setenv("EIA_API_KEY", "x")
    monkeypatch.setattr(s.time, "sleep", lambda n: None)
    prev_regular = [{"date": "2025-11-17", "price": 2.9}]
    (tmp_path / "eia_weekly.json").write_text(json.dumps({"regular": prev_regular}), encoding="utf-8")
    def fake_get(url, params=None, timeout=None):
        if "EPMR" in url:
            raise s.requests.exceptions.ReadTimeout("read timed out")
        return _EiaResp({"response": {"data": [{"period": "2026-11-17", "value": "3.5"}]}})
    monkeypatch.setattr(s.requests, "get", fake_get)
    assert s.fetch_eia_data(str(tmp_path)) is True
    out = json.loads((tmp_path / "eia_weekly.json").read_text(encoding="utf-8"))
    assert out["regular"] == prev_regular
    assert out["diesel"] == [{"date": "2026-11-17", "price": 3.5}]


def _listed_station(name, address, regular):
    return {"name": name, "address": address, "prices": {"regular": regular, "diesel": regular + 1}}


def test_station_day_indexes_the_cheapest_stations_of_each_fresh_city():
    stations = [["Costco", "423 N 17th Ave, Wausau"]]
    metros = {
        "Wausau": {"stations": [_listed_station("Costco", "423 N 17th Ave, Wausau", 2.999)]
                   + [_listed_station(f"S{i}", f"{i} Main St, Wausau", 3.0 + i / 100) for i in range(7)]},
        "Merrill": {"stale": True, "stations": [_listed_station("Krist", "1 E Main St, Merrill", 2.95)]},
        "Antigo": {"stations": []},
    }
    day = s.station_day(metros, stations)
    assert list(day) == ["Wausau"]                       # stale and station-less cities are left out
    assert day["Wausau"][0] == [0, 2.999]                # the station already on file keeps its position
    assert len(day["Wausau"]) == s.STATION_HISTORY_TOP
    assert stations[1] == ["S0", "0 Main St, Wausau"] and len(stations) == s.STATION_HISTORY_TOP


def test_update_station_history_appends_trims_and_refuses_a_broken_file(tmp_path):
    path = tmp_path / "station_history.json"
    data = {"price_date": "12/12/26", "method": 2,
            "metros": {"Wausau": {"stations": [_listed_station("Costco", "423 N 17th Ave, Wausau", 2.999)]}}}
    assert s.update_station_history(data, str(tmp_path)) is True
    data["price_date"] = "12/13/26"
    data["metros"]["Wausau"]["stations"].insert(0, _listed_station("Kwik Trip", "1 Grand Ave, Wausau", 2.949))
    assert s.update_station_history(data, str(tmp_path)) is True
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["stations"] == [["Costco", "423 N 17th Ave, Wausau"], ["Kwik Trip", "1 Grand Ave, Wausau"]]
    assert saved["days"]["12/12/26"] == {"method": 2, "cities": {"Wausau": [[0, 2.999]]}}
    assert saved["days"]["12/13/26"]["cities"]["Wausau"] == [[1, 2.949], [0, 2.999]]
    # Oldest days go first once the cap is reached, by date.
    saved["days"] = {(s.date(2025, 1, 1) + s.timedelta(days=i)).strftime("%m/%d/%y"): {"method": 2, "cities": {}}
                     for i in range(s.STATION_HISTORY_DAYS)}
    path.write_text(json.dumps(saved), encoding="utf-8")
    assert s.update_station_history(data, str(tmp_path)) is True
    days = json.loads(path.read_text(encoding="utf-8"))["days"]
    assert len(days) == s.STATION_HISTORY_DAYS and "12/13/26" in days and "01/01/25" not in days
    # A file that will not parse is left byte-for-byte as it was.
    path.write_text('{"stations": [["Costco"', encoding="utf-8")
    before = path.read_bytes()
    assert s.update_station_history(data, str(tmp_path)) is False
    assert path.read_bytes() == before


# ---------------------------------------------------------------------------
# posted_time / the age of a station price
# ---------------------------------------------------------------------------
def test_posted_time_normalises_to_utc_seconds():
    assert s.posted_time("2026-12-12T17:38:58.001Z") == "2026-12-12T17:38:58Z"
    assert s.posted_time("2026-12-12T11:38:58-06:00") == "2026-12-12T17:38:58Z"
    for bad in (None, "", "yesterday", 1765561138, "2026-12-12T17:38:58"):
        assert s.posted_time(bad) is None


def test_extract_cheapest_stations_keeps_when_each_price_was_reported():
    results = [
        {"name": "Citgo", "address": {"line1": "1 Main St", "locality": "Wausau"}, "prices": [
            {"fuelProduct": "regular_gas", "credit": {"price": 3.05, "postedTime": "2026-12-13T00:29:49.369Z"}},
            {"fuelProduct": "diesel", "credit": {"price": 5.19, "postedTime": None}},
            # A price of 0 is "no price": neither it nor its time is kept.
            {"fuelProduct": "premium_gas", "credit": {"price": 0, "postedTime": "2026-12-01T00:00:00Z"}},
        ]},
        {"name": "Old Query Shape", "prices": [{"fuelProduct": "regular_gas", "credit": {"price": 3.10}}]},
    ]
    out = s.extract_cheapest_stations(results)
    assert out[0]["prices"] == {"regular": 3.05, "diesel": 5.19}
    assert out[0]["posted"] == {"regular": "2026-12-13T00:29:49Z"}
    assert "posted" not in out[1]


# ---------------------------------------------------------------------------
# station_records / add_station_records
# ---------------------------------------------------------------------------
def _station_days(n, start=date(2026, 12, 1), method=2):
    """n consecutive days: station 0 lowest alone except every 5th day, when 1 ties it."""
    days = {}
    for i in range(n):
        d = start + timedelta(days=i)
        tie = i % 5 == 0
        days[d.strftime("%m/%d/%y")] = {"method": method, "cities": {
            "Wausau": [[0, 3.05], [1, 3.05 if tie else 3.09], [2, 3.12]]}}
    return days


STATIONS = [["Holiday", "306 S 18th Ave, Wausau"], ["Citgo", "102 N 3rd Ave, Wausau"], ["BP", "1 Main St, Wausau"]]


def test_station_records_counts_lowest_days_ties_included():
    days = _station_days(25)
    out = s.station_records(days, STATIONS, "Wausau", "12/25/26", 2)
    assert out[("Holiday", "306 S 18th Ave, Wausau")] == {"low_days": 25, "days": 25}
    assert out[("Citgo", "102 N 3rd Ave, Wausau")] == {"low_days": 5, "days": 25}
    assert ("BP", "1 Main St, Wausau") not in out


def test_station_records_needs_enough_days_and_the_same_method():
    assert s.station_records(_station_days(20), STATIONS, "Wausau", "12/20/26", 2) == {}
    # 25 days recorded, but only the last 10 with today's sampling method.
    days = _station_days(15, method=1)
    days.update(_station_days(10, start=date(2026, 12, 16)))
    assert s.station_records(days, STATIONS, "Wausau", "12/25/26", 2) == {}
    # A city the history never recorded.
    assert s.station_records(_station_days(25), STATIONS, "Merrill", "12/25/26", 2) == {}


def test_station_records_window_is_thirty_days_and_compares_whole_cents():
    days = _station_days(40)
    out = s.station_records(days, STATIONS, "Wausau", "01/09/27", 2)
    assert out[("Holiday", "306 S 18th Ave, Wausau")]["days"] == 30
    # 3.049 and 3.051 both show as $3.05: a tie.
    days = {k: {"method": 2, "cities": {"Wausau": [[0, 3.049], [1, 3.051]]}} for k in _station_days(21)}
    out = s.station_records(days, STATIONS, "Wausau", "12/21/26", 2)
    assert out[("Citgo", "102 N 3rd Ave, Wausau")] == {"low_days": 21, "days": 21}


def test_add_station_records_tags_fresh_cities_only(tmp_path):
    s.write_json(str(tmp_path / "station_history.json"), {"stations": STATIONS, "days": _station_days(25)})
    listed = lambda: [{"name": "Holiday", "address": "306 S 18th Ave, Wausau", "prices": {"regular": 3.05}},
                      {"name": "BP", "address": "1 Main St, Wausau", "prices": {"regular": 3.12}, "record": {"low_days": 9, "days": 30}}]
    data = {"price_date": "12/25/26", "method": 2, "metros": {
        "Wausau": {"stations": listed()},
        "Merrill": {"stale": True, "stations": [{"name": "Holiday", "address": "306 S 18th Ave, Wausau", "prices": {"regular": 3.05}}]}}}
    s.add_station_records(data, str(tmp_path))
    wausau = data["metros"]["Wausau"]["stations"]
    assert wausau[0]["record"] == {"low_days": 25, "days": 25}
    assert "record" not in wausau[1]            # an old tag does not outlive its record
    assert "record" not in data["metros"]["Merrill"]["stations"][0]
